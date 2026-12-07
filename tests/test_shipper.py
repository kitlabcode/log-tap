import json
import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from shipper.config import ShipperConfig
from shipper.main import run
from shipper import setup
from shipper.tail import LogTailer


class ConfigTests(unittest.TestCase):
    def test_loads_valid_config_and_default_hostname(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "shipper.toml")
            path.write_text(
                """
[shipper]
receiver_url = "quic://receiver.test:8788/ingest"
paths = ["/var/log/messages"]
hostname = "node-1"
batch_size = 10
"""
            )

            config = ShipperConfig.load(path)

            self.assertEqual(config.hostname, "node-1")
            self.assertEqual(config.batch_size, 10)
            self.assertEqual(config.paths, ("/var/log/messages",))

    def test_rejects_invalid_receiver_url(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "shipper.toml")
            path.write_text(
                '[shipper]\nreceiver_url = "not-a-url"\npaths = ["/var/log/messages"]\n'
            )

            with self.assertRaisesRegex(ValueError, "quic://"):
                ShipperConfig.load(path)

    def test_quic_transport_is_default(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "shipper.toml")
            path.write_text(
                """
[shipper]
receiver_url = "quic://192.0.2.20:8788/ingest"
paths = ["/var/log/messages"]
"""
            )

            config = ShipperConfig.load(path)

            self.assertEqual(config.transport, "quic")

    def test_loads_quic_transport_options(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "shipper.toml")
            path.write_text(
                """
[shipper]
receiver_url = "quic://log-tap.lab:8788/ingest"
transport = "quic"
paths = ["/var/log/messages"]
quic_ca_file = "/etc/log-tap/quic-ca.crt"
quic_server_name = "log-tap.lab"
"""
            )

            config = ShipperConfig.load(path)

            self.assertEqual(config.transport, "quic")
            self.assertEqual(
                config.quic_ca_file, Path("/etc/log-tap/quic-ca.crt")
            )
            self.assertEqual(config.quic_server_name, "log-tap.lab")

    def test_rejects_http_url_in_quic_mode(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "shipper.toml")
            path.write_text(
                """
[shipper]
receiver_url = "http://receiver.test:8787/ingest"
transport = "quic"
paths = ["/var/log/messages"]
"""
            )

            with self.assertRaisesRegex(ValueError, "quic://"):
                ShipperConfig.load(path)

    def test_rejects_http_transport(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "shipper.toml")
            path.write_text(
                '[shipper]\nreceiver_url = "http://receiver.test:8787/ingest"\n'
                'transport = "http"\npaths = ["/var/log/messages"]\n'
            )

            with self.assertRaisesRegex(ValueError, "HTTP ingestion is no longer supported"):
                ShipperConfig.load(path)

    def test_rejects_quic_url_without_port(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "shipper.toml")
            path.write_text(
                '[shipper]\nreceiver_url = "quic://receiver.test/ingest"\n'
                'paths = ["/var/log/messages"]\n'
            )

            with self.assertRaisesRegex(ValueError, "quic://"):
                ShipperConfig.load(path)


class TailerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name)
        self.log = self.directory / "service.log"
        self.state = self.directory / "state.json"
        self.log.write_text("old line\n")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def make_tailer(self, start_at: str = "end") -> LogTailer:
        return LogTailer(
            (str(self.directory / "*.log"),),
            "node-1",
            self.state,
            start_at,
        )

    def test_starts_at_end_then_reads_complete_appended_lines(self) -> None:
        tailer = self.make_tailer()
        self.assertEqual(tailer.read_new_lines(), [])

        with self.log.open("ab") as log_file:
            log_file.write(b"partial")
        self.assertEqual(tailer.read_new_lines(), [])

        with self.log.open("ab") as log_file:
            log_file.write(b" line\nnext\n")
        events = tailer.read_new_lines()

        self.assertEqual([event["line"] for event in events], ["partial line", "next"])
        self.assertTrue(all(event["host"] == "node-1" for event in events))
        self.assertTrue(all(event["source_file"] == str(self.log) for event in events))

    def test_reads_truncated_file_from_beginning(self) -> None:
        tailer = self.make_tailer("beginning")
        self.assertEqual(tailer.read_new_lines()[0]["line"], "old line")
        self.log.write_text("new line\n")

        events = tailer.read_new_lines()

        self.assertEqual([event["line"] for event in events], ["new line"])

    def test_detects_replaced_file(self) -> None:
        tailer = self.make_tailer()
        tailer.read_new_lines()
        replacement = self.directory / "replacement"
        replacement.write_text("rotated line\n")
        os.replace(replacement, self.log)

        events = tailer.read_new_lines()

        self.assertEqual([event["line"] for event in events], ["rotated line"])

    def test_state_round_trips(self) -> None:
        tailer = self.make_tailer("beginning")
        tailer.read_new_lines()
        tailer.save_state()

        persisted = json.loads(self.state.read_text())
        restored = self.make_tailer("beginning")

        self.assertEqual(restored.state[str(self.log)], persisted[str(self.log)])


class ShipperTests(unittest.TestCase):
    def test_sends_batches_via_quic_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "shipper.toml")
            path.write_text(
                '[shipper]\nreceiver_url = "quic://receiver.test:8788/ingest"\n'
                'paths = ["/var/log/messages"]\nbatch_size = 1\n'
            )
            config = ShipperConfig.load(path)
            stop = Event()
            event = {"host": "node-1", "source_file": "/var/log/messages", "line": "test"}

            with patch("shipper.main.LogTailer") as tailer, patch(
                "shipper.main.send_quic_batch", side_effect=lambda *args, **kwargs: stop.set()
            ) as send, self.assertNoLogs("log-tap.shipper", level="INFO"):
                tailer.return_value.read_new_lines.return_value = [event]
                run(config, stop)

            send.assert_called_once()
            self.assertEqual(send.call_args.args[:2], (config.receiver_url, [event]))
            tailer.return_value.save_state.assert_called_once()


class SetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        directory = Path(self.temporary.name)
        self.config = directory / "shipper.toml"
        self.certificate = directory / "quic-ca.crt"
        self.example = directory / "shipper.toml.example"
        self.source = directory / "receiver.crt"
        self.example.write_text("default config\n")
        self.config.write_text("default config\n")
        self.source.write_text("test certificate")
        self.args = SimpleNamespace(
            receiver="quic://receiver.test:8788/ingest",
            ca_file=self.source,
            paths=["/var/log/📋.log"],
            server_name=None,
            replace=False,
        )
        self.constants = patch.multiple(
            setup, CONFIG=self.config, CERTIFICATE=self.certificate, EXAMPLE=self.example
        )
        self.constants.start()
        self.addCleanup(self.constants.stop)
        self.root = patch("shipper.setup.os.geteuid", return_value=0)
        self.root.start()
        self.addCleanup(self.root.stop)

    def test_configures_quic_and_starts_service(self) -> None:
        with patch("shipper.setup.ssl.create_default_context") as context, patch(
            "shipper.setup.subprocess.run"
        ) as systemctl:
            setup.configure(self.args)

        config = ShipperConfig.load(self.config)
        self.assertEqual(config.receiver_url, self.args.receiver)
        self.assertEqual(config.paths, tuple(self.args.paths))
        self.assertEqual(config.quic_ca_file, self.certificate)
        self.assertEqual(self.certificate.read_text(), "test certificate")
        context.return_value.load_verify_locations.assert_called_once_with(
            cafile=str(self.source)
        )
        self.assertEqual(systemctl.call_count, 2)

    def test_preserves_custom_configuration_without_replace(self) -> None:
        self.config.write_text("custom configuration")
        with patch("shipper.setup.ssl.create_default_context"), patch(
            "shipper.setup.subprocess.run"
        ) as systemctl:
            with self.assertRaisesRegex(ValueError, "--replace"):
                setup.configure(self.args)
        self.assertEqual(self.config.read_text(), "custom configuration")
        self.assertFalse(self.certificate.exists())
        systemctl.assert_not_called()

    def test_rejects_bad_certificate_before_changing_config(self) -> None:
        with patch("shipper.setup.subprocess.run") as systemctl:
            with self.assertRaises(OSError):
                setup.configure(self.args)
        self.assertEqual(self.config.read_text(), "default config\n")
        self.assertFalse(self.certificate.exists())
        systemctl.assert_not_called()


if __name__ == "__main__":
    unittest.main()
