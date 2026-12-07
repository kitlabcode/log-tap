import json
import logging
import os
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import psycopg

from logtap_storage import LogStorage

LOGGER = logging.getLogger("log-tap.receiver")
STATIC_DIR = Path(__file__).with_name("static")
class ReceiverHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    storage: LogStorage

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/logs":
            self._get_logs(parsed.query)
        elif parsed.path == "/api/stream":
            self._stream_logs(parsed.query)
        elif parsed.path == "/api/filters":
            self._get_filter_values()
        elif parsed.path in ("/", "/index.html"):
            self._send_file("index.html", "text/html; charset=utf-8")
        elif parsed.path == "/app.js":
            self._send_file("app.js", "text/javascript; charset=utf-8")
        elif parsed.path == "/styles.css":
            self._send_file("styles.css", "text/css; charset=utf-8")
        elif parsed.path == "/health":
            self._send_json(HTTPStatus.OK, {"status": "ok"})
        else:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        self.close_connection = True
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def _get_logs(self, query_string: str) -> None:
        filters = self._parse_filters(query_string)
        if filters is None:
            return

        try:
            events = self.storage.query_events(
                host=filters["host"],
                source_file=filters["source_file"],
                query=filters["q"],
                limit=filters["limit"],
            )
        except psycopg.Error:
            LOGGER.exception("database query failed")
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "database unavailable"},
            )
            return
        self._send_json(HTTPStatus.OK, {"events": events})

    def _get_filter_values(self) -> None:
        try:
            values = self.storage.query_filter_values()
        except psycopg.Error:
            LOGGER.exception("filter value query failed")
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "database unavailable"},
            )
            return
        self._send_json(HTTPStatus.OK, values)

    def _stream_logs(self, query_string: str) -> None:
        filters = self._parse_filters(query_string)
        if filters is None:
            return

        query = parse_qs(query_string)
        try:
            after_id = int(
                self.headers.get("Last-Event-ID")
                or query.get("after_id", ["0"])[0]
            )
        except ValueError:
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": "after_id must be an integer"}
            )
            return
        if after_id < 0:
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": "after_id cannot be negative"}
            )
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        try:
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.flush()
            while True:
                events = self.storage.query_events_after(
                    after_id,
                    host=filters["host"],
                    source_file=filters["source_file"],
                    query=filters["q"],
                    limit=filters["limit"],
                )
                for event in events:
                    payload = json.dumps(
                        event, separators=(",", ":")
                    ).encode("utf-8")
                    self.wfile.write(
                        f"id: {event['id']}\nevent: log\ndata: ".encode()
                        + payload
                        + b"\n\n"
                    )
                    self.wfile.flush()
                    after_id = event["id"]
                if not events:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                time.sleep(1)
        except (BrokenPipeError, ConnectionResetError):
            LOGGER.debug("live stream client disconnected")
        except psycopg.Error:
            LOGGER.exception("live stream database query failed")

    def _parse_filters(self, query_string: str) -> dict[str, Any] | None:
        query = parse_qs(query_string)
        try:
            limit = int(query.get("limit", ["100"])[0])
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "limit must be an integer"})
            return None
        if not 1 <= limit <= 1000:
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": "limit must be between 1 and 1000"}
            )
            return None
        return {
            "host": self._parse_multi_value(query.get("host", [])),
            "source_file": self._parse_multi_value(
                query.get("source_file", [])
            ),
            "q": query.get("q", [""])[0] or None,
            "limit": limit,
        }

    @staticmethod
    def _parse_multi_value(values: list[str]) -> list[str] | None:
        parsed = sorted(
            {
                item.strip()
                for value in values
                for item in value.split(",")
                if item.strip()
            }
        )
        return parsed or None

    def _send_file(self, name: str, content_type: str) -> None:
        content = (STATIC_DIR / name).read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, status: int, document: Any) -> None:
        content = json.dumps(document, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, message: str, *args: Any) -> None:
        LOGGER.info("%s - %s", self.address_string(), message % args)


class ReceiverServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], storage: LogStorage) -> None:
        super().__init__(address, ReceiverHandler)
        self.RequestHandlerClass.storage = storage


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    port = int(os.environ.get("PORT", "8787"))
    server = ReceiverServer(("", port), LogStorage())
    LOGGER.info("listening on port %d", port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
