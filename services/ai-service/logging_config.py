"""Structured JSON logging configuration using the Python standard library only."""

from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
import sys
from typing import TextIO

# Holds the active request or SQS message trace_id across the call stack.
trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)


def get_trace_id() -> str | None:
    """Return the trace_id for the current request or background message."""
    return trace_id_var.get()


def set_trace_id(trace_id: str | None):
    """Store trace_id in the contextvar and return a reset token."""
    return trace_id_var.set(trace_id)


def reset_trace_id(token) -> None:
    """Restore the previous trace_id value in the contextvar."""
    trace_id_var.reset(token)


class JsonFormatter(logging.Formatter):
    """Formats every log record as a single JSON line."""

    def __init__(self, service_name: str):
        super().__init__()
        self.service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        """Convert a standard LogRecord into a compact JSON string."""
        log_entry: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "service": self.service_name,
        }

        trace_id = getattr(record, "trace_id", None) or get_trace_id()
        if trace_id:
            log_entry["trace_id"] = trace_id

        log_entry["message"] = record.getMessage()

        # Attach structured HTTP fields on access log lines emitted by middleware.
        for field in ("method", "path", "status", "duration_ms"):
            value = getattr(record, field, None)
            if value is not None:
                log_entry[field] = value

        if record.exc_info:
            log_entry["exc_info"] = self.formatException(record.exc_info)

        return json.dumps(log_entry, ensure_ascii=False)


def setup_logging(service_name: str, stream: TextIO | None = None) -> None:
    """Configure root logging to emit one JSON object per line."""
    root = logging.getLogger()
    root.setLevel(logging.INFO)

    # Keep pytest's caplog handler if active; replace all plain-text handlers.
    root.handlers = [
        h for h in root.handlers if type(h).__name__ == "LogCaptureHandler"
    ]

    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter(service_name))
    root.addHandler(handler)

    # Route uvicorn startup/shutdown logs through the JSON root logger,
    # and silence uvicorn.access because RequestContextMiddleware logs requests.
    for logger_name in ("uvicorn", "uvicorn.error"):
        uv_logger = logging.getLogger(logger_name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True

    uv_access = logging.getLogger("uvicorn.access")
    uv_access.handlers.clear()
    uv_access.propagate = False
    uv_access.disabled = True

    for noisy_logger in ("httpx", "httpcore"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)
