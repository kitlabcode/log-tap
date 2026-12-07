import argparse
import logging
import signal
import time
from pathlib import Path
from threading import Event

from .client import DeliveryError, send_quic_batch
from .config import ShipperConfig
from .tail import LogTailer

LOGGER = logging.getLogger("log-tap.shipper")


def run(config: ShipperConfig, stop: Event | None = None) -> None:
    stop = stop or Event()
    tailer = LogTailer(
        config.paths,
        config.hostname,
        config.state_file,
        config.start_at,
    )
    pending: list[dict[str, object]] = []
    last_flush = time.monotonic()
    max_pending = max(config.batch_size * 10, 10_000)

    while not stop.is_set():
        cycle_started = time.monotonic()
        if len(pending) < max_pending:
            pending.extend(tailer.read_new_lines())

        should_flush = (
            len(pending) >= config.batch_size
            or (pending and time.monotonic() - last_flush >= config.flush_interval)
        )
        if should_flush:
            batch = pending[: config.batch_size]
            try:
                send_quic_batch(
                    config.receiver_url,
                    batch,
                    config.request_timeout,
                    binary=str(config.quic_sender_binary),
                    ca_file=(
                        str(config.quic_ca_file) if config.quic_ca_file else None
                    ),
                    server_name=config.quic_server_name,
                    insecure_skip_verify=config.quic_insecure_skip_verify,
                )
            except DeliveryError:
                LOGGER.exception("batch delivery failed; retaining %d events", len(batch))
            else:
                del pending[: len(batch)]
                if not pending:
                    tailer.save_state()
                LOGGER.debug("delivered %d events", len(batch))
            last_flush = time.monotonic()

        elapsed = time.monotonic() - cycle_started
        stop.wait(max(0.0, config.poll_interval - elapsed))

    if pending:
        LOGGER.warning(
            "stopping with %d undelivered events; they will be reread after restart",
            len(pending),
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Tail local logs into log-tap")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("/etc/log-tap/shipper.toml"),
        help="path to the TOML configuration file",
    )
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    args = parse_args()
    stop = Event()

    for signal_number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signal_number, lambda _number, _frame: stop.set())

    try:
        config = ShipperConfig.load(args.config)
        LOGGER.info("shipping %d path pattern(s) to %s", len(config.paths), config.receiver_url)
        run(config, stop)
    except (OSError, ValueError) as error:
        LOGGER.error("shipper configuration failed: %s", error)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
