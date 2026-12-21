#!/usr/bin/env bash
# Stage 11c pre-commit guard: block newly staged PDFs under reports/
set -euo pipefail

NEW_REPORTS=$(git diff --cached --name-only --diff-filter=A | grep -E '^reports/.*\.pdf$' || true)
if [ -n "$NEW_REPORTS" ]; then
  echo "BLOCKED: New PDF reports must be served on-demand from /api/runs/{id}/report.pdf, not committed under reports/:"
  echo "$NEW_REPORTS"
  exit 1
fi
