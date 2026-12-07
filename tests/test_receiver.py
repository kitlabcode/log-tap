import io
import sys
import unittest
from unittest.mock import Mock
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parents[1] / "receiver"))

from server import ReceiverHandler  # noqa: E402


class FakeStorage:
    def __init__(self) -> None:
        self.inserted: list[dict[str, Any]] = []
        self.query: dict[str, Any] = {}

    def insert_events(self, events: list[dict[str, Any]]) -> int:
        self.inserted.extend(events)
        return len(events)

    def query_events(self, **filters: Any) -> list[dict[str, Any]]:
        self.query = filters
        return [
            {
                "id": 1,
                "received_at": "2026-12-07T15:30:00+00:00",
                "host": "node-1",
                "source_file": "/var/log/messages",
                "payload": {"line": "matched line"},
            }
        ]

    def query_filter_values(self) -> dict[str, list[str]]:
        return {
            "hosts": ["node-1"],
            "source_files": ["/var/log/messages"],
        }


class HandlerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.storage = FakeStorage()

    def make_handler(
        self, path: str, body: bytes = b""
    ) -> tuple[ReceiverHandler, Mock]:
        handler = object.__new__(ReceiverHandler)
        handler.path = path
        handler.rfile = io.BytesIO(body)
        handler.headers = {"Content-Length": str(len(body))}
        handler.storage = self.storage
        response = Mock()
        handler._send_json = response
        return handler, response

    def test_filtered_query(self) -> None:
        query, query_response = self.make_handler(
            "/api/logs?host=node-1&q=matched&limit=20"
        )
        query.do_GET()
        document = query_response.call_args.args[1]
        self.assertEqual(document["events"][0]["payload"]["line"], "matched line")
        self.assertEqual(self.storage.query["host"], ["node-1"])
        self.assertEqual(self.storage.query["query"], "matched")
        self.assertEqual(self.storage.query["limit"], 20)

    def test_http_ingestion_is_unavailable(self) -> None:
        handler, response = self.make_handler(
            "/ingest", b'{"events":[{"host":"node-1"}]}'
        )
        handler.do_POST()

        response.assert_called_once_with(404, {"error": "not found"})
        self.assertEqual(self.storage.inserted, [])
        self.assertTrue(handler.close_connection)

    def test_filter_values_are_available_for_ui_suggestions(self) -> None:
        handler, response = self.make_handler("/api/filters")

        handler.do_GET()

        response.assert_called_once_with(
            200,
            {
                "hosts": ["node-1"],
                "source_files": ["/var/log/messages"],
            },
        )

    def test_multiple_hosts_and_sources_are_parsed(self) -> None:
        handler, response = self.make_handler(
            "/api/logs?host=node-1,node-2&source_file=%2Fvar%2Flog%2Fa.log"
            "&source_file=%2Fvar%2Flog%2Fb.log"
        )

        handler.do_GET()

        self.assertEqual(response.call_args.args[0], 200)
        self.assertEqual(self.storage.query["host"], ["node-1", "node-2"])
        self.assertEqual(
            self.storage.query["source_file"],
            ["/var/log/a.log", "/var/log/b.log"],
        )


if __name__ == "__main__":
    unittest.main()
