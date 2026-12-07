package main

import (
	"context"
	"crypto/tls"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"
	"unicode/utf8"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/quic-go/quic-go"
)

const maxBatchBytes = 10 * 1024 * 1024

type envelope struct {
	Events []map[string]any `json:"events"`
}

type acknowledgement struct {
	Inserted int `json:"inserted"`
}

func main() {
	dsn := os.Getenv("DATABASE_URL")
	address := env("QUIC_ADDRESS", ":8788")
	certFile := os.Getenv("QUIC_CERT_FILE")
	keyFile := os.Getenv("QUIC_KEY_FILE")
	if dsn == "" || certFile == "" || keyFile == "" {
		log.Fatal("DATABASE_URL, QUIC_CERT_FILE, and QUIC_KEY_FILE are required")
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()
	pool, err := pgxpool.New(ctx, dsn)
	if err != nil {
		log.Fatal(err)
	}
	defer pool.Close()

	certificate, err := tls.LoadX509KeyPair(certFile, keyFile)
	if err != nil {
		log.Fatalf("load QUIC certificate: %v", err)
	}
	tlsConfig := &tls.Config{
		Certificates: []tls.Certificate{certificate},
		MinVersion:   tls.VersionTLS13,
		NextProtos:   []string{"log-tap-quic-v1"},
	}
	listener, err := quic.ListenAddr(address, tlsConfig, nil)
	if err != nil {
		log.Fatal(err)
	}
	defer listener.Close()
	log.Printf("QUIC receiver listening on %s", address)

	for {
		conn, err := listener.Accept(ctx)
		if err != nil {
			if ctx.Err() != nil {
				return
			}
			log.Printf("accept QUIC connection: %v", err)
			continue
		}
		go handleConnection(ctx, pool, conn)
	}
}

func handleConnection(ctx context.Context, pool *pgxpool.Pool, conn *quic.Conn) {
	for {
		stream, err := conn.AcceptStream(ctx)
		if err != nil {
			return
		}
		go handleStream(ctx, pool, stream)
	}
}

func handleStream(ctx context.Context, pool *pgxpool.Pool, stream *quic.Stream) {
	requestCtx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()

	var length uint32
	if err := binary.Read(stream, binary.BigEndian, &length); err != nil {
		log.Printf("read QUIC batch length: %v", err)
		_ = stream.Close()
		return
	}
	if length > maxBatchBytes {
		log.Printf("QUIC batch exceeds %d bytes", maxBatchBytes)
		_ = stream.Close()
		return
	}
	payload := make([]byte, length)
	if _, err := io.ReadFull(stream, payload); err != nil {
		log.Printf("read QUIC batch: %v", err)
		_ = stream.Close()
		return
	}

	events, err := decodeBatch(payload)
	if err != nil {
		log.Printf("invalid QUIC batch: %v", err)
		_ = stream.Close()
		return
	}
	inserted, err := insertBatch(requestCtx, pool, events)
	if err != nil {
		log.Printf("insert QUIC batch: %v", err)
		_ = stream.Close()
		return
	}
	response, _ := json.Marshal(acknowledgement{Inserted: inserted})
	_ = binary.Write(stream, binary.BigEndian, uint32(len(response)))
	_, _ = stream.Write(response)
	_ = stream.Close()
}

func decodeBatch(payload []byte) ([]map[string]any, error) {
	if !utf8.Valid(payload) {
		return nil, fmt.Errorf("batch must be UTF-8")
	}
	var batch envelope
	if err := json.Unmarshal(payload, &batch); err != nil {
		return nil, fmt.Errorf("decode JSON: %w", err)
	}
	if batch.Events == nil {
		return nil, fmt.Errorf("events must be an array")
	}
	if len(batch.Events) > 10_000 {
		return nil, fmt.Errorf("batch exceeds 10000 events")
	}
	for index, event := range batch.Events {
		host, hostOK := event["host"].(string)
		source, sourceOK := event["source_file"].(string)
		_, lineOK := event["line"].(string)
		if !hostOK || strings.TrimSpace(host) == "" ||
			!sourceOK || strings.TrimSpace(source) == "" || !lineOK {
			return nil, fmt.Errorf("event %d has invalid host, source_file, or line", index)
		}
		if utf8.RuneCountInString(host) > 255 || utf8.RuneCountInString(source) > 4096 {
			return nil, fmt.Errorf("event %d host or source_file is too long", index)
		}
	}
	return batch.Events, nil
}

func insertBatch(ctx context.Context, pool *pgxpool.Pool, events []map[string]any) (int, error) {
	tx, err := pool.Begin(ctx)
	if err != nil {
		return 0, err
	}
	defer tx.Rollback(ctx)
	for _, event := range events {
		host := event["host"].(string)
		source := event["source_file"].(string)
		encoded, err := json.Marshal(event)
		if err != nil {
			return 0, err
		}
		if _, err := tx.Exec(
			ctx,
			"INSERT INTO log_events (host, source_file, payload) VALUES ($1, $2, $3::jsonb)",
			host,
			source,
			encoded,
		); err != nil {
			return 0, err
		}
	}
	if err := tx.Commit(ctx); err != nil {
		return 0, err
	}
	return len(events), nil
}

func env(name, fallback string) string {
	if value := os.Getenv(name); value != "" {
		return value
	}
	return fallback
}
