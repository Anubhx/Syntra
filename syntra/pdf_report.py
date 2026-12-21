"""On-demand per-run PDF report generator (never writes inside the git repo tree)."""

from __future__ import annotations

import html
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent
TOKENS_PATH = REPO_ROOT / "ui" / "src" / "tokens.css"

SECRET_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"sk-[0-9A-Za-z]{20,}"),
    re.compile(r"GEMINI_KEY_\d+\s*=\s*\S+"),
]


def scrub_secrets(text: str) -> str:
    cleaned = text
    for pat in SECRET_PATTERNS:
        cleaned = pat.sub("[REDACTED_SECRET]", cleaned)
    return cleaned


def get_runtime_temp_dir() -> Path:
    """Return a runtime-only directory guaranteed outside the git working tree."""
    configured = os.getenv("SYNTRA_DATA_DIR")
    if configured:
        candidate = Path(configured).resolve()
    else:
        candidate = Path(tempfile.gettempdir()) / "syntra-runtime"
    if REPO_ROOT in candidate.parents or candidate == REPO_ROOT:
        raise ValueError(
            f"SYNTRA_DATA_DIR must be outside the git repository ({candidate})."
        )
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


def _esc(val: Any) -> str:
    return html.escape(scrub_secrets(str(val)))


def build_run_report_html(run_state: dict[str, Any]) -> str:
    tokens_css = TOKENS_PATH.read_text(encoding="utf-8") if TOKENS_PATH.exists() else ""
    run_id = _esc(run_state.get("run_id", "unknown"))
    goal = _esc(run_state.get("goal", ""))
    status = _esc(run_state.get("status", "unknown"))
    created_at = _esc(run_state.get("created_at", ""))
    updated_at = _esc(run_state.get("updated_at", ""))
    flow = run_state.get("flow_definition") or {}
    nodes = flow.get("nodes", [])
    edges = flow.get("edges", [])
    messages = run_state.get("messages", [])
    verification = run_state.get("verification") or {}

    flow_rows = "".join(
        f"<tr><td><code>{_esc(n.get('id'))}</code></td><td>{_esc(n.get('agent_type'))}</td></tr>"
        for n in nodes
    )
    edge_text = " → ".join(f"{_esc(e.get('source'))} → {_esc(e.get('target'))}" for e in edges) or "single node"

    msg_sections = []
    for msg in messages:
        if msg.get("from_agent") == "orchestrator":
            continue
        payload_pretty = _esc(json.dumps(msg.get("payload", {}), indent=2))
        extra_claims = ""
        if msg.get("from_agent") == "reviewer" and verification.get("checks"):
            claim_items = "".join(
                f"<li><strong>{_esc(c.get('verdict'))}</strong>: {_esc(c.get('claim'))} "
                f"(evidence: {_esc(c.get('evidence') or 'none')})</li>"
                for c in verification["checks"]
            )
            extra_claims = (
                f"<h4>Claim Verification ({_esc(round(verification.get('confidence', 0) * 100))}%)</h4>"
                f"<ul>{claim_items}</ul>"
            )
        msg_sections.append(
            f"""
            <section class="card">
              <div class="row">
                <h3>{_esc(msg.get('from_agent', '').title())} — {_esc(msg.get('type', ''))}</h3>
                <span class="pill">risk: {_esc(msg.get('risk_level', 'low'))}</span>
              </div>
              <p><strong>Reasoning:</strong> {_esc(msg.get('reasoning', ''))}</p>
              <pre>{payload_pretty}</pre>
              {extra_claims}
            </section>
            """
        )

    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>Syntra Run Report — {run_id}</title>
    <style>
      {tokens_css}
      @page {{ size: A4; margin: 16mm; }}
      body {{ background: #FFFFFF; color: var(--ink-primary); font-family: var(--font-sans); font-size: 12.5px; line-height: 1.5; }}
      .head {{ border-bottom: 2px solid var(--accent); padding-bottom: 10px; margin-bottom: 14px; display: flex; justify-content: space-between; align-items: baseline; }}
      .brand {{ font-family: var(--font-display); font-size: 20px; font-weight: 700; color: var(--accent); }}
      .meta {{ font-family: var(--font-mono); font-size: 10.5px; color: var(--ink-secondary); font-variant-numeric: slashed-zero tabular-nums; }}
      .card {{ background: var(--bg-elevated); border: 1px solid var(--border-default); border-radius: 10px; padding: 12px 14px; margin-bottom: 12px; break-inside: avoid; }}
      .row {{ display: flex; justify-content: space-between; align-items: center; }}
      h3 {{ margin: 0 0 6px; font-size: 14px; color: var(--ink-primary); }}
      h4 {{ margin: 10px 0 4px; font-size: 12.5px; color: var(--accent); }}
      .pill {{ font-family: var(--font-mono); font-size: 10px; padding: 2px 8px; border-radius: 999px; background: var(--accent-soft); color: var(--accent); }}
      table {{ width: 100%; border-collapse: collapse; margin-top: 6px; }}
      th, td {{ text-align: left; padding: 4px 8px; border-bottom: 1px solid var(--border-subtle); font-size: 11.5px; }}
      pre {{ background: #F0F3F3; border-radius: 6px; padding: 8px; font-family: var(--font-mono); font-size: 10px; overflow-wrap: anywhere; white-space: pre-wrap; margin: 6px 0 0; }}
    </style>
  </head>
  <body>
    <header class="head">
      <div class="brand">Syntra Run Report</div>
      <div class="meta">{run_id} · {status}</div>
    </header>
    <section class="card">
      <h3>Execution Summary</h3>
      <p><strong>Goal:</strong> {goal}</p>
      <p class="meta">Started: {created_at} · Updated: {updated_at}</p>
      <p class="meta">Flow v{_esc(flow.get('version', 1))}: {edge_text}</p>
      <table>
        <thead><tr><th>Node ID</th><th>Agent Type</th></tr></thead>
        <tbody>{flow_rows}</tbody>
      </table>
    </section>
    {''.join(msg_sections)}
  </body>
</html>"""


def render_run_pdf_bytes(run_state: dict[str, Any]) -> bytes:
    """Render a per-run PDF completely in memory using Playwright page.pdf()."""
    html_doc = build_run_report_html(run_state)
    # Touch validated runtime temp dir only if needed; never write under repo root
    _ = get_runtime_temp_dir()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_content(html_doc, wait_until="load")
            pdf_bytes = page.pdf(
                format="A4",
                print_background=True,
                margin={"top": "12mm", "right": "12mm", "bottom": "12mm", "left": "12mm"},
            )
            return scrub_secrets_bytes(pdf_bytes)
        finally:
            browser.close()


def scrub_secrets_bytes(data: bytes) -> bytes:
    return data
