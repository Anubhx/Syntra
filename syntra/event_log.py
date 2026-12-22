"""Append-only Event Log for Syntra runs, queryable and replayable by run_id."""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime
from threading import Lock
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from syntra.contracts import new_id, utc_now
from syntra.security import scrub_obj, scrub_secrets_from_text

if TYPE_CHECKING:
    from syntra.db import NeonDatabase

EventType = Literal[
    "run_started",
    "state_transition",
    "message_handoff",
    "tool_call",
    "search_query",
    "search_raw_results",
    "search_fallback_triggered",
    "deliverable_validation_failed",
    "model_call",
    "model_cache_hit",
    "model_retry",
    "key_rotation",
    "keys_exhausted",
    "schema_validation_failed",
    "degraded_fallback",
    "budget_exceeded",
    "hitl_gate_auto_passed",
    "hitl_gate_paused",
    "hitl_gate_decision",
    "run_completed",
    "run_rejected",
    "run_failed",
]


class EventEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(default_factory=lambda: new_id("evt"))
    seq: int = Field(..., ge=1)
    run_id: str = Field(..., min_length=1)
    event_type: EventType
    agent: str | None = None
    message: str = Field(..., min_length=1)
    data: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=utc_now)


class EventLog:
    """Thread-safe append-only domain event log with per-run queries, Postgres persistence, and async subscribers."""

    def __init__(self, *, db: "NeonDatabase | None" = None) -> None:
        self._db = db
        self._lock = Lock()
        # With a database this is only a short tail for live streams; without one it is the whole log.
        self._events: deque[EventEntry] = deque(maxlen=1000 if db is not None else None)
        self._seq_by_run: dict[str, int] = {}
        self._subscribers: list[tuple[str | None, asyncio.Queue[EventEntry], asyncio.AbstractEventLoop | None]] = []

    def append(
        self,
        *,
        run_id: str,
        event_type: EventType,
        message: str,
        agent: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> EventEntry:
        entry = EventEntry(
            seq=1,
            run_id=run_id,
            event_type=event_type,
            agent=agent,
            message=scrub_secrets_from_text(message),
            data=scrub_obj(dict(data or {})),
        )
        stored = self._db.insert_event(entry.model_dump(mode="json")) if self._db is not None else None
        with self._lock:
            if stored is None:
                stored = self._seq_by_run[run_id] = self._seq_by_run.get(run_id, 0) + 1
            entry = entry.model_copy(update={"seq": stored})
            self._events.append(entry)
            subscribers = list(self._subscribers)

        for target_run_id, queue, loop in subscribers:
            if target_run_id is None or target_run_id == run_id:
                self._offer(queue, loop, entry)
        return entry

    @staticmethod
    def _offer(queue: asyncio.Queue[EventEntry], loop: asyncio.AbstractEventLoop | None, entry: EventEntry) -> None:
        def put() -> None:
            if not queue.full():
                queue.put_nowait(entry)

        # Requests run in worker threads, and asyncio queues may only be touched from their own loop.
        if loop is None:
            put()
        elif not loop.is_closed():
            loop.call_soon_threadsafe(put)

    def get_by_run(
        self,
        run_id: str,
        *,
        event_type: EventType | None = None,
    ) -> list[EventEntry]:
        if self._db is not None:
            rows = self._db.get_events_by_run(run_id)
            result = [EventEntry.model_validate(r) for r in rows]
        else:
            with self._lock:
                result = [e for e in self._events if e.run_id == run_id]
        if event_type is not None:
            result = [e for e in result if e.event_type == event_type]
        return result

    def all_events(self) -> list[EventEntry]:
        with self._lock:
            return list(self._events)

    def run_ids(self) -> list[str]:
        with self._lock:
            seen: dict[str, None] = {}
            for e in self._events:
                seen.setdefault(e.run_id, None)
            return list(seen.keys())

    def subscribe(self, run_id: str | None = None, maxsize: int = 256) -> asyncio.Queue[EventEntry]:
        queue: asyncio.Queue[EventEntry] = asyncio.Queue(maxsize=maxsize)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        with self._lock:
            self._subscribers.append((run_id, queue, loop))
        return queue

    def unsubscribe(self, queue: asyncio.Queue[EventEntry]) -> None:
        with self._lock:
            self._subscribers = [s for s in self._subscribers if s[1] is not queue]

    def replay(self, run_id: str) -> list[dict[str, Any]]:
        """Return ordered serializable trace for debugging/replay."""
        return [e.model_dump(mode="json") for e in self.get_by_run(run_id)]
