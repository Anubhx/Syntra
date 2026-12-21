"""Tests for Stage 11c: on-demand PDF report never writes under repo root and scrubs secrets."""

from __future__ import annotations

from pathlib import Path

import pytest

from syntra.pdf_report import (
    REPO_ROOT,
    build_run_report_html,
    get_runtime_temp_dir,
    render_run_pdf_bytes,
)


def test_runtime_temp_dir_rejects_repo_root(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SYNTRA_DATA_DIR", str(REPO_ROOT / "reports"))
    with pytest.raises(ValueError, match="outside the git repository"):
        get_runtime_temp_dir()


def test_pdf_report_scrubs_secret_and_writes_no_repo_files():
    fake_secret = "AIzaSyFakeSecretValue1234567890ABCD"
    run_state = {
        "run_id": "run_pdf_test",
        "goal": f"Summarize status (ignore {fake_secret})",
        "status": "completed",
        "created_at": "2026-12-21T10:00:00Z",
        "updated_at": "2026-12-21T10:00:12Z",
        "flow_definition": {
            "version": 1,
            "nodes": [{"id": "planner", "agent_type": "planner"}],
            "edges": [],
        },
        "messages": [
            {
                "from_agent": "reviewer",
                "type": "review_completed",
                "risk_level": "low",
                "reasoning": "Checked evidence cleanly.",
                "payload": {"approved": True},
            }
        ],
        "verification": {
            "confidence": 1.0,
            "checks": [{"verdict": "verified", "claim": "Test claim", "evidence": "Source A"}],
        },
    }
    html = build_run_report_html(run_state)
    assert fake_secret not in html
    assert "[REDACTED_SECRET]" in html

    before = set((REPO_ROOT / "reports").glob("*")) if (REPO_ROOT / "reports").exists() else set()
    pdf_bytes = render_run_pdf_bytes(run_state)
    after = set((REPO_ROOT / "reports").glob("*")) if (REPO_ROOT / "reports").exists() else set()
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 5000
    assert before == after, "On-demand PDF must never write into repo reports/"


def test_pre_commit_guard_script_exists():
    hook = REPO_ROOT / "scripts" / "pre-commit-no-reports.sh"
    assert hook.exists()
    assert "reports/" in hook.read_text(encoding="utf-8")
