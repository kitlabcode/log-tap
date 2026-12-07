import json
import subprocess
from collections.abc import Sequence
from typing import Any


class DeliveryError(RuntimeError):
    pass


def send_quic_batch(
    receiver_url: str,
    events: Sequence[dict[str, Any]],
    timeout: float,
    *,
    binary: str,
    ca_file: str | None,
    server_name: str | None,
    insecure_skip_verify: bool,
) -> int:
    command = [
        binary,
        "-endpoint",
        receiver_url,
        "-timeout",
        f"{timeout}s",
    ]
    if ca_file:
        command.extend(("-ca-file", ca_file))
    if server_name:
        command.extend(("-server-name", server_name))
    if insecure_skip_verify:
        command.append("-insecure-skip-verify")
    body = json.dumps({"events": events}, separators=(",", ":")).encode()
    try:
        completed = subprocess.run(
            command,
            input=body,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=timeout + 5,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise DeliveryError(f"QUIC sender failed: {error}") from error
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise DeliveryError(f"QUIC sender failed: {detail}")
    try:
        inserted = json.loads(completed.stdout).get("inserted")
    except (json.JSONDecodeError, AttributeError) as error:
        raise DeliveryError("QUIC sender returned an invalid acknowledgement") from error
    if inserted != len(events):
        raise DeliveryError(
            f"QUIC receiver acknowledged {inserted!r} events instead of {len(events)}"
        )
    return inserted
