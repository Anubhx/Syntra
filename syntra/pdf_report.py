"""On-demand PDF report generators: plain-language Results report & Technical Trace report.

Both render completely in memory using Playwright page.pdf() and ui/src/tokens.css.
Neither ever writes inside the git working tree.
"""

from __future__ import annotations

import html
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
TOKENS_PATH = REPO_ROOT / "ui" / "src" / "tokens.css"

SECRET_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"sk-[0-9A-Za-z]{20,}"),
    re.compile(r"tvly-[0-9A-Za-z\-_]{12,}"),
    re.compile(r"GEMINI_(?:API_)?KEY_?\d+\s*=\s*\S+"),
    re.compile(r"TAVILY_API_KEY\s*=\s*\S+"),
    re.compile(r"\*\*\*\*[A-Za-z0-9_-]{4}"),
]

AGENT_WORD_SCRUB = re.compile(r"\b(planner|researcher|reviewer|executor)\b", re.IGNORECASE)
SOURCE_LABEL_MAP = {
    "curated_culinary_databases": "curated dining guides and reviews",
    "runtime_state": "current system records",
    "runtime_config": "configured system settings",
    "internal_config": "internal reference documentation",
    "event_log": "recent activity records",
    "policy": "applicable guidelines",
    "runbook": "operational guidelines",
}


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


def _plain_text(val: Any) -> str:
    """Strip agent-type words, braces, and secrets for the non-technical Results report."""
    text = scrub_secrets(str(val))
    text = text.replace("{", "").replace("}", "")
    text = AGENT_WORD_SCRUB.sub("system", text)
    return html.escape(text.strip())


def _human_date(raw_ts: Any) -> str:
    if not raw_ts:
        return datetime.now().strftime("%B %d, %Y")
    try:
        dt = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
        return dt.strftime("%B %d, %Y")
    except ValueError:
        return datetime.now().strftime("%B %d, %Y")


def _clean_question(goal: str) -> str:
    cleaned = re.sub(r"\s+", " ", goal).strip()
    if not cleaned:
        return "Summary"
    return cleaned[0].upper() + cleaned[1:]


def _human_source(raw: str) -> str:
    key = raw.strip().lower()
    if key in SOURCE_LABEL_MAP:
        return SOURCE_LABEL_MAP[key]
    return re.sub(r"[_\-]+", " ", raw).strip() or "gathered references"


def _confidence_sentence(verification: dict[str, Any] | None) -> str:
    if not verification or not verification.get("total_claims"):
        return "This answer was not checked against sources."
    total = int(verification.get("total_claims", 0))
    verified = int(verification.get("verified_claims", 0))
    flagged = int(verification.get("flagged_claims", 0))
    if flagged == 0:
        return "All claims in this answer were checked against the sources gathered."
    return (
        f"{verified} of {total} claims were confirmed; "
        f"{flagged} could not be verified and are marked below."
    )


def build_results_report_html(run_state: dict[str, Any]) -> str:
    """Plain-language user-facing Results HTML — zero agent names, risk levels, IDs, or raw JSON."""
    tokens_css = TOKENS_PATH.read_text(encoding="utf-8") if TOKENS_PATH.exists() else ""
    run_id = _esc(run_state.get("run_id", ""))
    question = _plain_text(_clean_question(str(run_state.get("goal", ""))))
    execution = run_state.get("execution") or {}
    research = run_state.get("research") or {}
    verification = run_state.get("verification") or {}
    findings = research.get("findings") or []

    answer_text = _plain_text(
        execution.get("result_summary")
        or (run_state.get("review") or {}).get("proposed_action")
        or "No summary was produced for this request."
    )

    items_html = ""
    exec_items = execution.get("items") or []
    if exec_items:
        item_rows = []
        for item in exec_items:
            if not isinstance(item, dict):
                continue
            title = _plain_text(item.get("company_name") or item.get("title") or item.get("name") or "Listing")
            link = str(item.get("apply_link") or item.get("url") or "")
            link = link if link.lower().startswith(("http://", "https://")) else ""
            notes = _plain_text(item.get("notes") or item.get("summary") or "")
            link_part = f' — <a href="{_esc(link)}">{_esc(link)}</a>' if link else ""
            notes_part = f" · {notes}" if notes else ""
            item_rows.append(f"<li><strong>{title}</strong>{link_part}{notes_part}</li>")
        if item_rows:
            items_html = f"<ul>{''.join(item_rows)}</ul>"

    finding_items = ""
    if not items_html and findings:
        rows = "".join(
            f"<li><strong>{_plain_text(f.get('topic', 'Item'))}:</strong> {_plain_text(f.get('summary', ''))}</li>"
            for f in findings
        )
        finding_items = f"<ul>{rows}</ul>"

    unique_sources: list[str] = []
    for f in findings:
        label = _plain_text(_human_source(str(f.get("source", ""))))
        if label and label not in unique_sources:
            unique_sources.append(label)
    if not unique_sources:
        unique_sources = ["general reference knowledge"]

    source_list = "".join(f"<li>{src}</li>" for src in unique_sources)
    confidence_line = _plain_text(_confidence_sentence(verification))
    date_label = _esc(_human_date(run_state.get("updated_at") or run_state.get("created_at")))

    note = _origin_note(run_state)
    origin_html = f"<p><strong>{note}</strong></p>" if note else ""

    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>{question}</title>
    <style>
      {tokens_css}
      @page {{ size: A4; margin: 20mm 18mm; }}
      body {{
        background: #FFFFFF;
        color: var(--ink-primary);
        font-family: var(--font-sans);
        font-size: 13.5px;
        line-height: 1.65;
        margin: 0;
      }}
      h1 {{
        font-family: var(--font-display);
        font-size: 24px;
        font-weight: 700;
        color: var(--ink-primary);
        letter-spacing: -0.02em;
        margin: 0 0 16px;
        line-height: 1.25;
      }}
      p {{ margin: 0 0 12px; color: var(--ink-primary); }}
      ul {{ margin: 8px 0 16px 20px; padding: 0; }}
      li {{ margin: 6px 0; color: var(--ink-primary); }}
      hr {{
        border: none;
        border-top: 1px solid var(--border-default);
        margin: 20px 0;
      }}
      .meta-block {{
        background: var(--bg-elevated);
        border: 1px solid var(--border-subtle);
        border-radius: 10px;
        padding: 14px 16px;
      }}
      .footer {{
        font-size: 11px;
        color: var(--ink-muted);
        font-style: italic;
        margin-top: 16px;
      }}
    </style>
  </head>
  <body>
    <main>
      <h1>{question}</h1>
      {origin_html}
      <p>{answer_text}</p>
      {items_html}
      {finding_items}
      {_decisions_html(run_state)}
      <hr />
      <div class="meta-block">
        <p><strong>Confidence:</strong> {confidence_line}</p>
        <p style="margin-bottom: 4px;"><strong>Sources considered:</strong></p>
        <ul style="margin-bottom: 0;">{source_list}</ul>
      </div>
      <hr />
      <p class="footer">Generated by Syntra · {date_label} · ref {run_id}</p>
    </main>
  </body>
</html>"""


DEMO_NOTE = "Demo: this is a fixed sample. No AI model was called and nothing was carried out."
LIVE_NOTE = "Written by AI. Syntra has no access to outside systems, so nothing outside this report was changed."
_SAID = {"approve": "Approved", "edit": "Approved with changes", "reject": "Rejected", "send_back": "Sent back"}


def _origin_note(run_state: dict[str, Any]) -> str:
    return {"demo": DEMO_NOTE, "live": LIVE_NOTE}.get(run_state.get("ai_mode") or "", "")


def _decision_lines(run_state: dict[str, Any]) -> list[str]:
    """One line per human decision, from the approval record."""
    lines = []
    for d in run_state.get("decisions") or []:
        if d.get("decision") not in _SAID:
            continue
        who = d.get("decided_by_email") or d.get("decided_by", "")
        if d.get("identity") != "verified_session":
            who = f"{who} (identity not verified)"
        action = d.get("edited_action") or (d.get("context") or {}).get("proposed_action", "")
        lines.append(f"{_SAID[d['decision']]} by {who} at {str(d.get('decided_at', ''))[:16].replace('T', ' ')} UTC: {action}")
    return lines


def _decisions_html(run_state: dict[str, Any]) -> str:
    items = "".join(f"<li>{_plain_text(line)}</li>" for line in _decision_lines(run_state))
    return f"<p><strong>Approval record:</strong></p><ul>{items}</ul>" if items else ""


def build_run_report_html(run_state: dict[str, Any]) -> str:
    """Technical Trace HTML — full per-agent reasoning, payloads, risks, claims, and revisions."""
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
    revisions = run_state.get("revisions") or []

    flow_rows = "".join(
        f"<tr><td><code>{_esc(n.get('id'))}</code></td><td>{_esc(n.get('agent_type'))}</td>"
        f"<td>{'yes' if n.get('manual_checkpoint') else 'no'}</td></tr>"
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

    revision_html = ""
    if revisions:
        rev_items = "".join(
            f"<li><strong>Revision {_esc(r.get('revision', i + 2))}</strong> "
            f"(from <code>{_esc(r.get('rerun_from'))}</code>): {_esc(r.get('feedback', ''))}</li>"
            for i, r in enumerate(revisions)
        )
        revision_html = f'<section class="card"><h3>Revision History</h3><ul>{rev_items}</ul></section>'

    note = _origin_note(run_state)
    origin_html = f"<p><strong>{note}</strong></p>" if note else ""

    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>Technical Trace — {run_id}</title>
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
      <div class="brand">Technical Trace — {run_id}</div>
      <div class="meta">{status}</div>
    </header>
    <section class="card">
      <h3>Execution Summary</h3>
      <p><strong>Goal:</strong> {goal}</p>
      <p class="meta">Started: {created_at} · Updated: {updated_at}</p>
      <p class="meta">Flow v{_esc(flow.get('version', 1))}: {edge_text}</p>
      <table>
        <thead><tr><th>Node ID</th><th>Agent Type</th><th>Manual Checkpoint</th></tr></thead>
        <tbody>{flow_rows}</tbody>
      </table>
    </section>
    {origin_html}
    {_decisions_html(run_state)}
    {revision_html}
    {''.join(msg_sections)}
  </body>
</html>"""


def _plain_text_pdf_fallback(title: str, lines: list[str]) -> bytes:
    """Pure-Python minimal PDF 1.4 generator when Playwright/Chromium is unavailable (e.g., serverless)."""
    safe_lines = [title, ""] + lines[:45]
    text_ops = ["BT", "/F1 11 Tf", "50 760 Td", "15 TL"]
    for raw in safe_lines:
        escaped = (
            raw.encode("latin-1", "replace")
            .decode("latin-1")
            .replace("\\", "\\\\")
            .replace("(", "\\(")
            .replace(")", "\\)")
        )[:105]
        text_ops.append(f"({escaped}) Tj T*")
    text_ops.append("ET")
    stream = "\n".join(text_ops).encode("latin-1")

    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1") + stream + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    return bytes(out)


def _html_to_pdf_bytes(html_doc: str, *, fallback_title: str = "Syntra Report", fallback_lines: list[str] | None = None) -> bytes:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return _plain_text_pdf_fallback(fallback_title, fallback_lines or ["Syntra Report"])

    _ = get_runtime_temp_dir()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                # Report text comes from the web and the model, so the page may not run code or reach anything.
                page = browser.new_context(java_script_enabled=False, offline=True).new_page()
                page.set_content(html_doc, wait_until="load")
                return page.pdf(
                    format="A4",
                    print_background=True,
                    margin={"top": "12mm", "right": "12mm", "bottom": "12mm", "left": "12mm"},
                )
            finally:
                browser.close()
    except Exception:
        return _plain_text_pdf_fallback(fallback_title, fallback_lines or ["Syntra Report"])


def render_results_pdf_bytes(run_state: dict[str, Any]) -> bytes:
    summary = (run_state.get("execution") or {}).get("result_summary") or ""
    lines = [f"Goal: {scrub_secrets(str(run_state.get('goal', '')))}", f"Status: {run_state.get('status', '')}"]
    if summary:
        lines.append(f"Result: {scrub_secrets(str(summary))}")
    lines += [_origin_note(run_state), *(scrub_secrets(line) for line in _decision_lines(run_state))]
    return _html_to_pdf_bytes(
        build_results_report_html(run_state),
        fallback_title="Syntra Results Report",
        fallback_lines=lines,
    )


def render_run_pdf_bytes(run_state: dict[str, Any], *, report_type: str = "results") -> bytes:
    """Render either 'results' (default, non-technical) or 'technical' PDF in memory."""
    if report_type == "technical":
        lines = [
            f"Run: {run_state.get('run_id', '')}",
            f"Goal: {scrub_secrets(str(run_state.get('goal', '')))}",
            f"Status: {run_state.get('status', '')}",
            _origin_note(run_state),
            *(scrub_secrets(line) for line in _decision_lines(run_state)),
        ]
        return _html_to_pdf_bytes(
            build_run_report_html(run_state),
            fallback_title=f"Syntra Technical Trace - {run_state.get('run_id', '')}",
            fallback_lines=lines,
        )
    return render_results_pdf_bytes(run_state)
