"""Tests for Stage 11d: collapsed /api/system/health never exposes key internals."""

from __future__ import annotations

from fastapi.testclient import TestClient

from syntra.api import app


def test_system_health_schema_never_exposes_key_internals():
    client = TestClient(app)
    res = client.get("/api/system/health")
    assert res.status_code == 200
    body = res.json()
    assert set(body.keys()).issubset({"status", "message"})
    assert body["status"] in ("ok", "degraded", "blocked")
    serialized = str(body).lower()
    for forbidden in ("key", "slot", "cooldown", "masked", "timestamp", "count", "aiza"):
        assert forbidden not in serialized
