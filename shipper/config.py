import socket
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse


@dataclass(frozen=True)
class ShipperConfig:
    receiver_url: str
    transport: str
    paths: tuple[str, ...]
    hostname: str
    poll_interval: float
    flush_interval: float
    batch_size: int
    request_timeout: float
    state_file: Path
    start_at: str
    quic_ca_file: Path | None
    quic_server_name: str | None
    quic_insecure_skip_verify: bool
    quic_sender_binary: Path

    @classmethod
    def load(cls, path: Path) -> "ShipperConfig":
        with path.open("rb") as config_file:
            document = tomllib.load(config_file)

        settings = document.get("shipper")
        if not isinstance(settings, dict):
            raise ValueError("missing [shipper] configuration section")

        paths = settings.get("paths")
        if not isinstance(paths, list) or not paths:
            raise ValueError("shipper.paths must be a non-empty array of paths or globs")
        if not all(isinstance(item, str) and item for item in paths):
            raise ValueError("every shipper.paths item must be a non-empty string")

        receiver_url = settings.get("receiver_url")
        if not isinstance(receiver_url, str):
            raise ValueError("shipper.receiver_url is required")
        parsed_url = urlparse(receiver_url)
        transport = settings.get("transport", "quic")
        if transport != "quic":
            raise ValueError(
                "shipper.transport must be 'quic'; HTTP ingestion is no longer supported"
            )
        if parsed_url.scheme != "quic" or not parsed_url.hostname or not parsed_url.port:
            raise ValueError("receiver_url must be a quic://host:port URL")

        start_at = settings.get("start_at", "end")
        if start_at not in ("beginning", "end"):
            raise ValueError("shipper.start_at must be 'beginning' or 'end'")

        state_file = Path(
            settings.get("state_file", "/var/lib/log-tap-shipper/state.json")
        )
        hostname = settings.get("hostname", socket.gethostname())
        if not isinstance(hostname, str) or not hostname.strip():
            raise ValueError("shipper.hostname must be a non-empty string")
        insecure_skip_verify = settings.get("quic_insecure_skip_verify", False)
        if not isinstance(insecure_skip_verify, bool):
            raise ValueError(
                "shipper.quic_insecure_skip_verify must be true or false"
            )

        config = cls(
            receiver_url=receiver_url,
            transport=transport,
            paths=tuple(paths),
            hostname=hostname,
            poll_interval=cls._positive_number(settings, "poll_interval", 0.5),
            flush_interval=cls._positive_number(settings, "flush_interval", 2.0),
            batch_size=cls._positive_int(settings, "batch_size", 500),
            request_timeout=cls._positive_number(settings, "request_timeout", 10.0),
            state_file=state_file,
            start_at=start_at,
            quic_ca_file=(
                Path(settings["quic_ca_file"])
                if isinstance(settings.get("quic_ca_file"), str)
                else None
            ),
            quic_server_name=cls._optional_string(settings, "quic_server_name"),
            quic_insecure_skip_verify=insecure_skip_verify,
            quic_sender_binary=Path(
                settings.get(
                    "quic_sender_binary",
                    "/opt/log-tap/bin/log-tap-quic-send",
                )
            ),
        )
        if config.batch_size > 10_000:
            raise ValueError("shipper.batch_size cannot exceed 10000")
        return config

    @staticmethod
    def _positive_number(
        settings: dict[object, object], name: str, default: float
    ) -> float:
        value = settings.get(name, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            raise ValueError(f"shipper.{name} must be a positive number")
        return float(value)

    @staticmethod
    def _positive_int(settings: dict[object, object], name: str, default: int) -> int:
        value = settings.get(name, default)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"shipper.{name} must be a positive integer")
        return value

    @staticmethod
    def _optional_string(
        settings: dict[object, object], name: str
    ) -> str | None:
        value = settings.get(name)
        if value is None:
            return None
        if not isinstance(value, str) or not value:
            raise ValueError(f"shipper.{name} must be a non-empty string")
        return value
