"""Stage 10b tests: verify branded stage PDF and full-run PDF generators."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _count_pdf_pages(data: bytes) -> int:
    # Matches PDF page objects (/Type /Page but not /Type /Pages)
    return len(re.findall(rb"/Type\s*/Page\b(?!s)", data))


def test_generate_stage_report_produces_valid_pdf(tmp_path: Path):
    sample_md = tmp_path / "STATUS.md"
    sample_md.write_text(
        "## Stage 1 — Sample Setup\n"
        "- **Completed:** 2026-12-21\n"
        "- **Result:** Passed with `0` failures.\n",
        encoding="utf-8",
    )
    out_pdf = tmp_path / "stage-01-sample.pdf"
    res = subprocess.run(
        ["node", "scripts/generate-stage-report.mjs", "1", "--input", str(sample_md), "--output", str(out_pdf)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    assert out_pdf.exists()
    data = out_pdf.read_bytes()
    assert data.startswith(b"%PDF-")
    assert len(data) > 5000
    assert _count_pdf_pages(data) >= 1


def test_full_run_report_has_at_least_one_page_per_stage():
    full_pdf = ROOT / "reports" / "syntra-full-run-report.pdf"
    assert full_pdf.exists(), "Expected reports/syntra-full-run-report.pdf to exist"
    data = full_pdf.read_bytes()
    assert data.startswith(b"%PDF-")
    assert _count_pdf_pages(data) >= 9
