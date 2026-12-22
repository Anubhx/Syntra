"""Neon Postgres persistence store for Syntra runs, append-only events, flows, and HITL outcomes."""

from __future__ import annotations

import logging
import os
from datetime import timedelta
from pathlib import Path
from queue import Empty, LifoQueue
from threading import BoundedSemaphore
from typing import Any, Callable, TypeVar

import psycopg
from dotenv import dotenv_values
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from syntra.guards import RunLimitReached, RunLimits

logger = logging.getLogger("syntra.db")


def _load_env_var(names: tuple[str, ...], env_files: list[Path] | None = None) -> str | None:
    """Resolve the first matching variable from env or .env.local/.env without logging secrets."""
    for key in names:
        val = os.getenv(key)
        if val and val.strip():
            return val.strip()

    for path in env_files or [Path(".env.local"), Path(".env")]:
        if path.exists():
            vals = dotenv_values(path)
            for key in names:
                raw = vals.get(key)
                if raw and raw.strip():
                    return raw.strip()
    return None


def load_database_url(env_files: list[Path] | None = None) -> str | None:
    """Resolve pooled DATABASE_URL / NEON_DATABASE_URL for application queries."""
    return _load_env_var(("DATABASE_URL", "NEON_DATABASE_URL"), env_files=env_files)


def load_unpooled_database_url(env_files: list[Path] | None = None) -> str | None:
    """Resolve direct DATABASE_URL_UNPOOLED for schema migrations/DDL, falling back to DATABASE_URL."""
    return _load_env_var(
        ("DATABASE_URL_UNPOOLED", "DATABASE_URL", "NEON_DATABASE_URL"),
        env_files=env_files,
    )


SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS syntra_runs (
        run_id TEXT PRIMARY KEY,
        user_id TEXT,
        goal TEXT NOT NULL,
        status TEXT NOT NULL,
        active_agent TEXT,
        risk_level TEXT NOT NULL DEFAULT 'low',
        steps_taken INTEGER NOT NULL DEFAULT 0,
        grounded BOOLEAN NOT NULL DEFAULT TRUE,
        stop_reason TEXT,
        state_json JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_syntra_runs_user_updated
    ON syntra_runs (user_id, updated_at DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_syntra_runs_updated
    ON syntra_runs (updated_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS syntra_events (
        event_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        seq INTEGER NOT NULL,
        event_type TEXT NOT NULL,
        agent TEXT,
        message TEXT NOT NULL,
        data JSONB NOT NULL DEFAULT '{}'::jsonb,
        timestamp TIMESTAMPTZ NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_syntra_events_run_seq
    ON syntra_events (run_id, seq ASC)
    """,
    """
    CREATE TABLE IF NOT EXISTS syntra_flows (
        session_id TEXT PRIMARY KEY,
        version INTEGER NOT NULL DEFAULT 1,
        definition JSONB NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS syntra_hitl_outcomes (
        gate_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        decision TEXT NOT NULL,
        decided_by TEXT NOT NULL,
        risk_level TEXT NOT NULL,
        proposed_action TEXT NOT NULL,
        edited_action TEXT,
        feedback TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '',
        outcome_json JSONB NOT NULL,
        decided_at TIMESTAMPTZ NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_syntra_hitl_run
    ON syntra_hitl_outcomes (run_id, decided_at DESC)
    """,
    # Kept outside state_json so an older version of Syntra can still read every run (it refuses unknown keys).
    "ALTER TABLE syntra_runs ADD COLUMN IF NOT EXISTS ai_mode TEXT",
    "ALTER TABLE syntra_runs ADD COLUMN IF NOT EXISTS workflow_id TEXT",
    """
    CREATE TABLE IF NOT EXISTS syntra_flow_members (
        session_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('editor', 'viewer')),
        added_by TEXT NOT NULL,
        added_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (session_id, user_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_syntra_flow_members_user
    ON syntra_flow_members (user_id)
    """,
    # Approval records are written once. Changing or removing one is refused by the database itself.
    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'syntra_outcomes_append_only') THEN
            CREATE OR REPLACE FUNCTION syntra_refuse_outcome_change() RETURNS trigger AS $fn$
            BEGIN
                RAISE EXCEPTION 'Approval records are append-only.';
            END
            $fn$ LANGUAGE plpgsql;
            CREATE TRIGGER syntra_outcomes_append_only
                BEFORE UPDATE OR DELETE ON syntra_hitl_outcomes
                FOR EACH ROW EXECUTE FUNCTION syntra_refuse_outcome_change();
            CREATE TRIGGER syntra_outcomes_no_truncate
                BEFORE TRUNCATE ON syntra_hitl_outcomes
                FOR EACH STATEMENT EXECUTE FUNCTION syntra_refuse_outcome_change();
        END IF;
    END
    $$
    """,
)

T = TypeVar("T")
RUN_META = ("ai_mode", "workflow_id")
_RUN_COLUMNS = "state_json, ai_mode, workflow_id"
_SUMMARY_COLUMNS = "run_id, user_id, goal, status, active_agent, risk_level, grounded, stop_reason, ai_mode, workflow_id, created_at, updated_at"
_BUSY = "status IN ('pending', 'running') AND updated_at > NOW() - interval '5 minutes'"
_SCHEMA_LOCK = 7_308_126  # one instance migrates at a time


def _run_from_row(row: dict[str, Any]) -> dict[str, Any]:
    return {**row["state_json"], **{k: row[k] for k in RUN_META}}


def _lock_account(cur: psycopg.Cursor[dict[str, Any]], user_id: str | None) -> None:
    """Until this transaction ends, nobody else can count or add runs for this account."""
    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"runs:{user_id}",))


def _insert_outcome(cur: psycopg.Cursor[dict[str, Any]], outcome: dict[str, Any], *, on_conflict: str = "") -> None:
    ctx = outcome.get("context") or {}
    cur.execute(
        f"""
        INSERT INTO syntra_hitl_outcomes (
            gate_id, run_id, decision, decided_by, risk_level,
            proposed_action, edited_action, feedback, notes,
            outcome_json, decided_at
        ) VALUES (
            %(gate_id)s, %(run_id)s, %(decision)s, %(decided_by)s, %(risk_level)s,
            %(proposed_action)s, %(edited_action)s, %(feedback)s, %(notes)s,
            %(outcome_json)s, %(decided_at)s
        )
        {on_conflict}
        """,
        {
            "gate_id": outcome["gate_id"],
            "run_id": outcome["run_id"],
            "decision": outcome["decision"],
            "decided_by": outcome["decided_by"],
            "risk_level": ctx.get("risk_level", "medium"),
            "proposed_action": ctx.get("proposed_action", ""),
            "edited_action": outcome.get("edited_action"),
            "feedback": outcome.get("feedback", ""),
            "notes": outcome.get("notes", ""),
            "outcome_json": Jsonb(outcome),
            "decided_at": outcome["decided_at"],
        },
    )


class NeonDatabase:
    """Postgres store with a small connection pool, so one slow query doesn't hold up every request."""

    def __init__(self, dsn: str, *, migration_dsn: str | None = None, max_connections: int = 5) -> None:
        self._dsn = dsn
        self._migration_dsn = migration_dsn or dsn
        self._idle: LifoQueue[psycopg.Connection[dict[str, Any]]] = LifoQueue()
        self._slots = BoundedSemaphore(max_connections)

    def _connect(self) -> psycopg.Connection[dict[str, Any]]:
        return psycopg.connect(
            self._dsn,
            autocommit=True,
            row_factory=dict_row,
            connect_timeout=10,
            prepare_threshold=None,  # Neon's pooler hands each statement to any backend
        )

    def _idle_connection(self) -> psycopg.Connection[dict[str, Any]] | None:
        while True:
            try:
                conn = self._idle.get_nowait()
            except Empty:
                return None
            if not conn.closed:
                return conn

    def _execute(self, fn: Callable[[psycopg.Connection[dict[str, Any]]], T]) -> T:
        if not self._slots.acquire(timeout=10):
            raise psycopg.OperationalError("All database connections are busy.")
        try:
            conn = self._idle_connection() or self._connect()
            for attempt in (1, 2):
                try:
                    result = fn(conn)
                    break
                except (psycopg.OperationalError, psycopg.InterfaceError):
                    # The server closed it while idle (Neon sleeps, functions freeze). Others are likely gone too.
                    conn.close()
                    while (stale := self._idle_connection()) is not None:
                        stale.close()
                    if attempt == 2:
                        raise
                    conn = self._connect()
                except BaseException:
                    self._idle.put(conn)
                    raise
            self._idle.put(conn)
            return result
        finally:
            self._slots.release()

    def init_schema(self) -> None:
        """Apply schema DDL using the direct (unpooled) connection when configured."""
        with psycopg.connect(self._migration_dsn, row_factory=dict_row, connect_timeout=10) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK,))
                for stmt in SCHEMA_STATEMENTS:
                    cur.execute(stmt)

    def admit_run(self, state_dict: dict[str, Any], limits: RunLimits) -> None:
        """Store a new run if the account is within its limits, checked and stored as one step."""
        user_id = state_dict.get("user_id")

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> None:
            with conn.transaction(), conn.cursor() as cur:
                _lock_account(cur, user_id)
                cur.execute(
                    f"""
                    SELECT count(*) FILTER (WHERE created_at > NOW() - interval '1 minute') AS minute,
                           count(*) FILTER (WHERE {_BUSY}) AS running,
                           count(*) FILTER (WHERE created_at > NOW() - interval '1 day') AS day
                    FROM syntra_runs WHERE user_id = %s AND updated_at > NOW() - interval '1 day'
                    """,
                    (user_id,),
                )
                used = cur.fetchone() or {}
                for kind, limit in (("day", limits.per_day), ("running", limits.running), ("minute", limits.per_minute)):
                    if used[kind] >= limit:
                        raise RunLimitReached(kind)
                self._write_run(cur, state_dict)

        self._execute(_op)

    def upsert_run(self, state_dict: dict[str, Any]) -> None:
        def _op(conn: psycopg.Connection[dict[str, Any]]) -> None:
            with conn.cursor() as cur:
                self._write_run(cur, state_dict)

        self._execute(_op)

    @staticmethod
    def _write_run(cur: psycopg.Cursor[dict[str, Any]], state_dict: dict[str, Any]) -> None:
        cur.execute(
            """
            INSERT INTO syntra_runs (
                run_id, user_id, goal, status, active_agent,
                risk_level, steps_taken, grounded, stop_reason,
                state_json, ai_mode, workflow_id, created_at, updated_at
            ) VALUES (
                %(run_id)s, %(user_id)s, %(goal)s, %(status)s, %(active_agent)s,
                %(risk_level)s, %(steps_taken)s, %(grounded)s, %(stop_reason)s,
                %(state_json)s, %(ai_mode)s, %(workflow_id)s, %(created_at)s, %(updated_at)s
            )
            ON CONFLICT (run_id) DO UPDATE SET
                user_id = COALESCE(EXCLUDED.user_id, syntra_runs.user_id),
                goal = EXCLUDED.goal,
                status = EXCLUDED.status,
                active_agent = EXCLUDED.active_agent,
                risk_level = EXCLUDED.risk_level,
                steps_taken = EXCLUDED.steps_taken,
                grounded = EXCLUDED.grounded,
                stop_reason = EXCLUDED.stop_reason,
                state_json = EXCLUDED.state_json,
                ai_mode = COALESCE(EXCLUDED.ai_mode, syntra_runs.ai_mode),
                workflow_id = COALESCE(EXCLUDED.workflow_id, syntra_runs.workflow_id),
                updated_at = EXCLUDED.updated_at
            """,
            {
                "run_id": state_dict["run_id"],
                "user_id": state_dict.get("user_id"),
                "goal": state_dict["goal"],
                "status": state_dict["status"],
                "active_agent": state_dict.get("active_agent"),
                "risk_level": state_dict.get("risk_level", "low"),
                "steps_taken": int(state_dict.get("steps_taken", 0)),
                "grounded": bool(state_dict.get("grounded", True)),
                "stop_reason": state_dict.get("stop_reason"),
                "state_json": Jsonb({k: v for k, v in state_dict.items() if k not in RUN_META}),
                "ai_mode": state_dict.get("ai_mode"),
                "workflow_id": state_dict.get("workflow_id"),
                "created_at": state_dict["created_at"],
                "updated_at": state_dict["updated_at"],
            },
        )

    def close_abandoned(self, silent_for: timedelta, reason: str) -> list[dict[str, Any]]:
        """Fail runs still marked as working that nothing has touched for `silent_for`."""

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> list[dict[str, Any]]:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    UPDATE syntra_runs
                    SET status = 'failed', active_agent = NULL, stop_reason = %(reason)s, updated_at = NOW(),
                        state_json = state_json || jsonb_build_object(
                            'status', 'failed', 'active_agent', NULL, 'stop_reason', %(reason)s::text, 'updated_at', NOW())
                    WHERE status IN ('pending', 'running') AND updated_at < NOW() - %(silent)s
                    RETURNING {_RUN_COLUMNS}
                    """,
                    {"reason": reason, "silent": silent_for},
                )
                return [_run_from_row(row) for row in cur.fetchall()]

        return self._execute(_op)

    def claim_gate(
        self, run_id: str, gate_id: str, outcome: dict[str, Any] | None = None, *, max_running: int | None = None
    ) -> dict[str, Any] | None:
        """Flip a run from awaiting_hitl to running; returns None if another caller got there first.

        The approval record is written in the same transaction, so a gate is never decided without one.
        With `max_running`, raises RunLimitReached (and changes nothing) if the account is already that busy.
        """

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any] | None:
            with conn.transaction(), conn.cursor() as cur:
                cur.execute(
                    f"""
                    UPDATE syntra_runs
                    SET status = 'running',
                        state_json = state_json || '{{"status": "running", "pending_gate": null}}'::jsonb,
                        updated_at = NOW()
                    WHERE run_id = %s
                      AND status = 'awaiting_hitl'
                      AND state_json->'pending_gate'->>'gate_id' = %s
                    RETURNING {_RUN_COLUMNS}, user_id
                    """,
                    (run_id, gate_id),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                if max_running is not None:
                    owner = row["user_id"]
                    _lock_account(cur, owner)
                    cur.execute(f"SELECT count(*) AS n FROM syntra_runs WHERE user_id = %s AND run_id <> %s AND {_BUSY}", (owner, run_id))
                    if cur.fetchone()["n"] >= max_running:
                        raise RunLimitReached("running")  # undoes the update above
                if outcome is not None:
                    _insert_outcome(cur, outcome)
                return _run_from_row(row)

        return self._execute(_op)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any] | None:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT {_RUN_COLUMNS} FROM syntra_runs WHERE run_id = %s",
                    (run_id,),
                )
                row = cur.fetchone()
                return _run_from_row(row) if row else None

        return self._execute(_op)

    def list_runs(self, *, user_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        def _op(conn: psycopg.Connection[dict[str, Any]]) -> list[dict[str, Any]]:
            with conn.cursor() as cur:
                if user_id is not None:
                    cur.execute(
                        f"""
                        SELECT {_RUN_COLUMNS} FROM syntra_runs
                        WHERE user_id = %s
                        ORDER BY created_at DESC
                        LIMIT %s
                        """,
                        (user_id, limit),
                    )
                else:
                    cur.execute(
                        f"""
                        SELECT {_RUN_COLUMNS} FROM syntra_runs
                        ORDER BY created_at DESC
                        LIMIT %s
                        """,
                        (limit,),
                    )
                # Newest `limit` rows, returned oldest first.
                return [_run_from_row(row) for row in cur.fetchall()][::-1]

        return self._execute(_op)

    def run_summaries(self, user_id: str, limit: int = 100) -> list[dict[str, Any]]:
        """What a list shows, without each run's evidence and messages. Runs waiting for a person always fit."""

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> list[dict[str, Any]]:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT {_SUMMARY_COLUMNS} FROM syntra_runs WHERE user_id = %s
                    ORDER BY (status = 'awaiting_hitl') DESC, created_at DESC LIMIT %s
                    """,
                    (user_id, limit),
                )
                return sorted(cur.fetchall(), key=lambda r: r["created_at"])

        return self._execute(_op)

    def waiting_runs(self, user_id: str, gate_id: str | None = None) -> list[dict[str, Any]]:
        def _op(conn: psycopg.Connection[dict[str, Any]]) -> list[dict[str, Any]]:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT {_RUN_COLUMNS} FROM syntra_runs
                    WHERE user_id = %(user)s AND status = 'awaiting_hitl'
                      AND (%(gate)s::text IS NULL OR state_json->'pending_gate'->>'gate_id' = %(gate)s)
                    ORDER BY created_at DESC LIMIT 100
                    """,
                    {"user": user_id, "gate": gate_id},
                )
                return [_run_from_row(row) for row in cur.fetchall()]

        return self._execute(_op)

    def insert_event(self, entry_dict: dict[str, Any]) -> int:
        """Append an event and return its number, counted here so servers taking turns on a run agree."""

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> int:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO syntra_events (event_id, run_id, seq, event_type, agent, message, data, timestamp)
                    SELECT %(event_id)s, %(run_id)s, COALESCE(MAX(seq), 0) + 1, %(event_type)s, %(agent)s, %(message)s, %(data)s, %(timestamp)s
                    FROM syntra_events WHERE run_id = %(run_id)s
                    RETURNING seq
                    """,
                    {
                        "event_id": entry_dict["event_id"],
                        "run_id": entry_dict["run_id"],
                        "event_type": entry_dict["event_type"],
                        "agent": entry_dict.get("agent"),
                        "message": entry_dict["message"],
                        "data": Jsonb(entry_dict.get("data") or {}),
                        "timestamp": entry_dict["timestamp"],
                    },
                )
                return int(cur.fetchone()["seq"])

        return self._execute(_op)

    def get_events_by_run(self, run_id: str) -> list[dict[str, Any]]:
        def _op(conn: psycopg.Connection[dict[str, Any]]) -> list[dict[str, Any]]:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT event_id, run_id, seq, event_type, agent, message, data, timestamp
                    FROM syntra_events
                    WHERE run_id = %s
                    ORDER BY seq ASC, timestamp ASC
                    """,
                    (run_id,),
                )
                return list(cur.fetchall())

        return self._execute(_op)

    def save_flow(self, session_id: str, flow_dict: dict[str, Any], *, base_version: int | None) -> bool:
        """Write only if the stored version is still `base_version` (None: not stored yet)."""

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> bool:
            with conn.cursor() as cur:
                if base_version is None:
                    cur.execute(
                        """
                        INSERT INTO syntra_flows (session_id, version, definition, updated_at)
                        VALUES (%s, %s, %s, NOW())
                        ON CONFLICT (session_id) DO NOTHING
                        """,
                        (session_id, flow_dict["version"], Jsonb(flow_dict)),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE syntra_flows
                        SET version = %s, definition = %s, updated_at = NOW()
                        WHERE session_id = %s AND version = %s
                        """,
                        (flow_dict["version"], Jsonb(flow_dict), session_id, base_version),
                    )
                return cur.rowcount == 1

        return self._execute(_op)

    def get_flow(self, session_id: str) -> dict[str, Any] | None:
        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any] | None:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT definition FROM syntra_flows WHERE session_id = %s",
                    (session_id,),
                )
                row = cur.fetchone()
                return row["definition"] if row else None

        return self._execute(_op)

    def insert_hitl_outcome(self, outcome_dict: dict[str, Any]) -> None:
        def _op(conn: psycopg.Connection[dict[str, Any]]) -> None:
            with conn.cursor() as cur:
                _insert_outcome(cur, outcome_dict, on_conflict="ON CONFLICT (gate_id) DO NOTHING")

        self._execute(_op)

    def list_hitl_outcomes(self, run_id: str) -> list[dict[str, Any]]:
        def _op(conn: psycopg.Connection[dict[str, Any]]) -> list[dict[str, Any]]:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT outcome_json FROM syntra_hitl_outcomes
                    WHERE run_id = %s
                    ORDER BY decided_at ASC
                    """,
                    (run_id,),
                )
                return [row["outcome_json"] for row in cur.fetchall()]

        return self._execute(_op)

    def list_flow_members(self, session_id: str) -> list[dict[str, Any]]:
        def _op(conn: psycopg.Connection[dict[str, Any]]) -> list[dict[str, Any]]:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT user_id, role FROM syntra_flow_members WHERE session_id = %s ORDER BY added_at, user_id",
                    (session_id,),
                )
                return list(cur.fetchall())

        return self._execute(_op)

    def list_shared_flows(self, user_id: str) -> list[dict[str, Any]]:
        def _op(conn: psycopg.Connection[dict[str, Any]]) -> list[dict[str, Any]]:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT session_id, role FROM syntra_flow_members WHERE user_id = %s ORDER BY added_at, session_id",
                    (user_id,),
                )
                return list(cur.fetchall())

        return self._execute(_op)

    def set_flow_member(self, session_id: str, user_id: str, role: str | None, *, by: str) -> None:
        """Add or change a member; role None removes them."""

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> None:
            with conn.cursor() as cur:
                if role is None:
                    cur.execute(
                        "DELETE FROM syntra_flow_members WHERE session_id = %s AND user_id = %s", (session_id, user_id)
                    )
                else:
                    cur.execute(
                        """
                        INSERT INTO syntra_flow_members (session_id, user_id, role, added_by)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (session_id, user_id) DO UPDATE SET role = EXCLUDED.role, added_by = EXCLUDED.added_by
                        """,
                        (session_id, user_id, role, by),
                    )

        self._execute(_op)
