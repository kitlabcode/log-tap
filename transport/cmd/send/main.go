package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/binary"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net/url"
	"os"
	"time"

	"github.com/quic-go/quic-go"
)

type acknowledgement struct {
	Inserted int `json:"inserted"`
}

func main() {
	endpoint := flag.String("endpoint", "", "QUIC endpoint, quic://host:8788/ingest")
	caFile := flag.String("ca-file", "", "PEM CA certificate")
	serverName := flag.String("server-name", "", "TLS server name override")
	insecure := flag.Bool("insecure-skip-verify", false, "disable TLS verification for lab testing")
	timeout := flag.Duration("timeout", 10*time.Second, "connection timeout")
	flag.Parse()

	address, tlsName, err := parseEndpoint(*endpoint, *serverName)
	if err != nil {
		fail(err)
	}
	tlsConfig, err := clientTLS(tlsName, *caFile, *insecure)
	if err != nil {
		fail(err)
	}
	payload, err := io.ReadAll(os.Stdin)
	if err != nil {
		fail(fmt.Errorf("read batch: %w", err))
	}

	ctx, cancel := context.WithTimeout(context.Background(), *timeout)
	defer cancel()
	conn, err := quic.DialAddr(ctx, address, tlsConfig, nil)
	if err != nil {
		fail(fmt.Errorf("dial QUIC receiver: %w", err))
	}
	defer conn.CloseWithError(0, "done")

	stream, err := conn.OpenStreamSync(ctx)
	if err != nil {
		fail(fmt.Errorf("open QUIC stream: %w", err))
	}
	if err := binary.Write(stream, binary.BigEndian, uint32(len(payload))); err != nil {
		fail(fmt.Errorf("write batch length: %w", err))
	}
	if _, err := stream.Write(payload); err != nil {
		fail(fmt.Errorf("write batch: %w", err))
	}
	if err := stream.Close(); err != nil {
		fail(fmt.Errorf("close request stream: %w", err))
	}

	var responseLength uint32
	if err := binary.Read(stream, binary.BigEndian, &responseLength); err != nil {
		fail(fmt.Errorf("read response length: %w", err))
	}
	if responseLength > 1024 {
		fail(fmt.Errorf("response exceeds 1024 bytes"))
	}
	response := make([]byte, responseLength)
	if _, err := io.ReadFull(stream, response); err != nil {
		fail(fmt.Errorf("read response: %w", err))
	}
	var ack acknowledgement
	if err := json.Unmarshal(response, &ack); err != nil {
		fail(fmt.Errorf("decode acknowledgement: %w", err))
	}
	fmt.Printf("{\"inserted\":%d}\n", ack.Inserted)
}

func parseEndpoint(endpoint, overrideName string) (string, string, error) {
	parsed, err := url.Parse(endpoint)
	if err != nil || parsed.Scheme != "quic" || parsed.Host == "" {
		return "", "", fmt.Errorf("endpoint must be quic://host:port")
	}
	name := overrideName
	if name == "" {
		name = parsed.Hostname()
	}
	return parsed.Host, name, nil
}

func clientTLS(serverName, caFile string, insecure bool) (*tls.Config, error) {
	config := &tls.Config{
		MinVersion:         tls.VersionTLS13,
		ServerName:         serverName,
		NextProtos:         []string{"log-tap-quic-v1"},
		InsecureSkipVerify: insecure, //nolint:gosec -- explicit lab-only config
	}
	if caFile == "" {
		return config, nil
	}
	pem, err := os.ReadFile(caFile)
	if err != nil {
		return nil, fmt.Errorf("read CA file: %w", err)
	}
	roots, err := x509.SystemCertPool()
	if err != nil {
		roots = x509.NewCertPool()
	}
	if !roots.AppendCertsFromPEM(pem) {
		return nil, fmt.Errorf("CA file contains no certificates")
	}
	config.RootCAs = roots
	return config, nil
}

func fail(err error) {
	fmt.Fprintln(os.Stderr, "log-tap-quic-send:", err)
	os.Exit(1)
}
