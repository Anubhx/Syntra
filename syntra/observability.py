"""Structured JSON logging and run trace replay utilities."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from syntra.event_log import EventLog


class JsonLogFormatter(logging.Formatter):
    """Formats standard Python log records as single-line JSON for observability."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True)


def configure_structured_logging(level: str = "INFO") -> logging.Logger:
    root = logging.getLogger("syntra")
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    if not any(isinstance(getattr(h, "formatter", None), JsonLogFormatter) for h in root.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        root.addHandler(handler)
    return root


def format_run_replay(event_log: EventLog, run_id: str) -> str:
    """Render an ordered, human-readable replay transcript for debugging a run."""
    entries = event_log.get_by_run(run_id)
    if not entries:
        return f"No events recorded for run '{run_id}'."
    lines = [f"Replay trace for {run_id} ({len(entries)} events):"]
    for entry in entries:
        ts = entry.timestamp.strftime("%H:%M:%S.%f")[:-3]
        actor = entry.agent or "system"
        lines.append(f"  [{entry.seq:02d}] {ts}  {entry.event_type:<24}  ({actor})  {entry.message}")
    return "\n".join(lines)
