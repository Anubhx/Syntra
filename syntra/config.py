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
