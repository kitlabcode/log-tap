import argparse
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

CONFIG = Path("/etc/log-tap/shipper.toml")
CERTIFICATE = Path("/etc/log-tap/quic-ca.crt")
EXAMPLE = Path("/opt/log-tap/share/shipper.toml.example")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Configure and start log-tap shipper")
    parser.add_argument("--receiver", required=True, help="QUIC receiver URL")
    parser.add_argument("--ca-file", required=True, type=Path, help="trusted receiver certificate")
    parser.add_argument("--path", action="append", dest="paths", help="log path or glob; repeatable")
    parser.add_argument("--server-name", help="certificate DNS name or IP, if different from the URL")
    parser.add_argument("--replace", action="store_true", help="replace an existing custom configuration")
    return parser.parse_args()


def configure(args: argparse.Namespace) -> None:
    if os.geteuid() != 0:
        raise ValueError("run log-tap-setup as root")

    url = urlparse(args.receiver)
    if url.scheme != "quic" or not url.hostname or not url.port:
        raise ValueError("--receiver must be a quic://host:port URL")
    paths = args.paths or ["/var/log/messages"]
    if any(not path.strip() for path in paths):
        raise ValueError("--path cannot be empty")

    ssl.create_default_context().load_verify_locations(cafile=str(args.ca_file))
    lines = [
        "[shipper]",
        f"receiver_url = {json.dumps(args.receiver, ensure_ascii=False)}",
        f"paths = {json.dumps(paths, ensure_ascii=False)}",
        f"quic_ca_file = {json.dumps(str(CERTIFICATE), ensure_ascii=False)}",
        'start_at = "end"',
    ]
    if args.server_name:
        lines.append(f"quic_server_name = {json.dumps(args.server_name, ensure_ascii=False)}")
    content = "\n".join(lines) + "\n"

    if CONFIG.exists() and not args.replace:
        existing = CONFIG.read_text(encoding="utf-8")
        if existing != content and (
            not EXAMPLE.exists() or existing != EXAMPLE.read_text(encoding="utf-8")
        ):
            raise ValueError(f"{CONFIG} has a custom configuration; use --replace to overwrite it")

    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    if args.ca_file.resolve() != CERTIFICATE.resolve():
        with tempfile.NamedTemporaryFile(dir=CERTIFICATE.parent, delete=False) as temporary:
            temp_certificate = Path(temporary.name)
            try:
                with args.ca_file.open("rb") as source:
                    shutil.copyfileobj(source, temporary)
                temporary.flush()
                os.fchmod(temporary.fileno(), 0o644)
                os.replace(temp_certificate, CERTIFICATE)
            finally:
                temp_certificate.unlink(missing_ok=True)

    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=CONFIG.parent, delete=False
    ) as temporary:
        temp_config = Path(temporary.name)
        try:
            temporary.write(content)
            temporary.flush()
            os.fchmod(temporary.fileno(), 0o640)
            os.replace(temp_config, CONFIG)
        finally:
            temp_config.unlink(missing_ok=True)

    subprocess.run(["systemctl", "enable", "log-tap-shipper.service"], check=True)
    subprocess.run(["systemctl", "restart", "log-tap-shipper.service"], check=True)
    print("Configured and started log-tap-shipper.service")


def main() -> None:
    try:
        configure(parse_args())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"log-tap-setup: {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
