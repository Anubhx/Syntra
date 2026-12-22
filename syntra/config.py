"""Where Syntra is running, and what that means for missing services."""

from __future__ import annotations

import os


def is_deployed() -> bool:
    """True on a real deployment, where a missing service must stop work instead of being simulated."""
    if os.getenv("SYNTRA_ENV", "").strip().lower() == "production":
        return True
    return os.getenv("VERCEL") == "1" and os.getenv("VERCEL_ENV", "") != "development"


def allowed_origins() -> list[str]:
    """Other sites that may call the API from a browser. The UI is same-origin, so the default is none."""
    return [o.strip() for o in os.getenv("SYNTRA_ALLOWED_ORIGINS", "").split(",") if o.strip()]


def run_seconds() -> float:
    """How long agents may work before a run stops itself.

    Vercel ends the whole process at `maxDuration` (60s in vercel.json), with no chance to save. Startup and
    database writes come out of that too, so agents get less.
    """
    return 45.0 if os.getenv("VERCEL") == "1" else 60.0


def runs_per_day() -> int:
    """New runs one account may start in 24 hours. Every run spends shared Gemini and search quota."""
    try:
        return max(1, int(os.getenv("SYNTRA_RUNS_PER_DAY", "")))
    except ValueError:
        return 50
