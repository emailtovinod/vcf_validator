"""Event logging: JSON lines to a file, readable lines to the console, secrets redacted in both."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

LOGGER_NAME = "vks_validator"
log = logging.getLogger(LOGGER_NAME)

_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key|client-key-data)\b(\s*[=:]\s*)(\"[^\"]+\"|\S+)"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"),
]
MASK = "***REDACTED***"


class Redactor:
    """Replaces registered secret values and secret-looking patterns in any text."""

    def __init__(self) -> None:
        self._values: set[str] = set()

    def register(self, value: str | None) -> None:
        if value and len(value) >= 4:
            self._values.add(value)

    def clean(self, text: str) -> str:
        for value in sorted(self._values, key=len, reverse=True):
            text = text.replace(value, MASK)
        text = _PATTERNS[0].sub(MASK, text)
        text = _PATTERNS[1].sub(lambda m: f"{m.group(1)} {MASK}", text)
        text = _PATTERNS[2].sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", text)
        return _PATTERNS[3].sub(MASK, text)

    def clean_obj(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.clean(obj)
        if isinstance(obj, dict):
            return {k: self.clean_obj(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.clean_obj(v) for v in obj]
        return obj


REDACTOR = Redactor()

_STANDARD = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}


def _extras(record: logging.LogRecord) -> dict[str, Any]:
    return {k: v for k, v in record.__dict__.items() if k not in _STANDARD}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "event": getattr(record, "event", "log"),
            "message": record.getMessage(),
        }
        entry.update({k: v for k, v in _extras(record).items() if k != "event"})
        if record.exc_info and record.exc_info[1] is not None:
            entry["exception"] = f"{type(record.exc_info[1]).__name__}: {record.exc_info[1]}"
        return json.dumps(REDACTOR.clean_obj(entry), default=str, sort_keys=False)


class ConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        stamp = datetime.fromtimestamp(record.created, UTC).strftime("%H:%M:%SZ")
        check = getattr(record, "check_id", "")
        target = getattr(record, "target", "")
        where = f" {check}" + (f"@{target}" if target else "") if check else ""
        return REDACTOR.clean(f"{stamp} {record.levelname:<7}{where} {record.getMessage()}")


def setup_logging(log_file: Path | None, verbosity: int = 0, run_id: str = "") -> None:
    """Configure handlers. ``verbosity``: -2 errors only, -1 quiet, 0 normal, 1 debug on console."""
    log.handlers.clear()
    log.setLevel(logging.DEBUG)
    log.propagate = False
    console = logging.StreamHandler(sys.stderr)
    console.setLevel({-2: logging.ERROR, -1: logging.WARNING, 0: logging.INFO}.get(verbosity, logging.DEBUG))
    console.setFormatter(ConsoleFormatter())
    log.addHandler(console)
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, mode="w", encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(JsonFormatter())
        log.addHandler(file_handler)
    if run_id:
        for handler in log.handlers:
            handler.addFilter(_RunIdFilter(run_id))


class _RunIdFilter(logging.Filter):
    def __init__(self, run_id: str) -> None:
        super().__init__()
        self.run_id = run_id

    def filter(self, record: logging.LogRecord) -> bool:
        record.run_id = self.run_id
        return True


def close_logging() -> None:
    for handler in list(log.handlers):
        handler.flush()
        handler.close()
        log.removeHandler(handler)


def event(name: str, message: str, level: int = logging.INFO, **fields: Any) -> None:
    """Emit one structured event. ``name`` is a stable identifier, listed in TROUBLESHOOTING.md."""
    exc = fields.pop("exc_info", None)
    log.log(level, message, exc_info=exc, extra={"event": name, **fields})
