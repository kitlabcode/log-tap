import glob
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger("log-tap.shipper.tail")


class LogTailer:
    def __init__(
        self,
        patterns: tuple[str, ...],
        hostname: str,
        state_file: Path,
        start_at: str = "end",
    ) -> None:
        self.patterns = patterns
        self.hostname = hostname
        self.state_file = state_file
        self.start_at = start_at
        self.state = self._load_state()

    def read_new_lines(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for source_file in self._matched_files():
            try:
                events.extend(self._read_file(Path(source_file)))
            except OSError:
                LOGGER.exception("cannot read %s", source_file)
        return events

    def save_state(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_file.with_suffix(f"{self.state_file.suffix}.tmp")
        content = json.dumps(self.state, sort_keys=True, separators=(",", ":"))
        temporary.write_text(content)
        os.replace(temporary, self.state_file)

    def _load_state(self) -> dict[str, dict[str, int | str]]:
        try:
            document = json.loads(self.state_file.read_text())
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError):
            LOGGER.exception("cannot load tail state from %s", self.state_file)
            raise

        if not isinstance(document, dict):
            raise ValueError(f"invalid state file structure: {self.state_file}")
        state: dict[str, dict[str, int | str]] = {}
        for path, value in document.items():
            if not isinstance(path, str) or not isinstance(value, dict):
                continue
            if all(
                key in value and isinstance(value[key], int)
                for key in ("device", "inode", "offset")
            ):
                state[path] = value
        return state

    def _matched_files(self) -> list[str]:
        matches: set[str] = set()
        for pattern in self.patterns:
            matches.update(path for path in glob.glob(pattern, recursive=True))
        return sorted(path for path in matches if Path(path).is_file())

    def _read_file(self, path: Path) -> list[dict[str, Any]]:
        source_file = str(path)
        file_stat = path.stat()
        identity = (file_stat.st_dev, file_stat.st_ino)
        saved = self.state.get(source_file)
        saved_signature = (
            saved.get("signature") if saved and isinstance(saved.get("signature"), str)
            else None
        )
        signature = saved_signature or self._file_signature(path)

        if saved and (saved["device"], saved["inode"]) == identity:
            offset = int(saved["offset"])
            if file_stat.st_size < offset:
                LOGGER.info("detected truncation in %s", source_file)
                offset = 0
                signature = self._file_signature(path)
            elif saved_signature and self._file_signature(
                path, len(saved_signature) // 2
            ) != saved_signature:
                LOGGER.info("detected in-place replacement in %s", source_file)
                offset = 0
                signature = self._file_signature(path)
        elif saved:
            LOGGER.info("detected rotation in %s", source_file)
            offset = 0
            signature = self._file_signature(path)
        else:
            offset = file_stat.st_size if self.start_at == "end" else 0

        events: list[dict[str, Any]] = []
        with path.open("rb") as log_file:
            log_file.seek(offset)
            while raw_line := log_file.readline():
                if not raw_line.endswith(b"\n"):
                    break
                offset = log_file.tell()
                events.append(
                    {
                        "host": self.hostname,
                        "source_file": source_file,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "line": raw_line.rstrip(b"\r\n").decode(
                            "utf-8", errors="replace"
                        ),
                    }
                )

        self.state[source_file] = {
            "device": identity[0],
            "inode": identity[1],
            "offset": offset,
            "signature": signature,
        }
        return events

    @staticmethod
    def _file_signature(path: Path, length: int = 128) -> str:
        with path.open("rb") as log_file:
            return log_file.read(length).hex()
