#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "Checking Python 3.11+ and Node..."
python3 - <<'PY'
import sys
assert sys.version_info >= (3, 11), f"Need Python 3.11+, got {sys.version}"
print(f"Python OK: {sys.version.split()[0]}")
PY
node --version

echo "Checking virtual environment..."
test -x ".venv/bin/python"
.venv/bin/python -c "import pydantic, fastapi, httpx, yaml, pytest; print('Venv deps OK')"

echo "Checking reference skill folders..."
for dir in reference/agents-best-practices reference/ui-ux-pro-max-skill reference/unslop; do
  test -d "$dir" || { echo "MISSING: $dir"; exit 1; }
  test -n "$(ls -A "$dir")" || { echo "EMPTY: $dir"; exit 1; }
  echo "OK: $dir"
done

echo "Checking agents-best-practices required entries..."
test -f reference/agents-best-practices/SKILL.md
test -f reference/agents-best-practices/icon.jpeg
test -d reference/agents-best-practices/references
echo "OK: SKILL.md, icon.jpeg, references/"

echo "Checking extracted convention docs (>20 lines each)..."
for doc in DOCS/conventions-agents.md DOCS/conventions-ui.md DOCS/conventions-anti-slop.md; do
  test -f "$doc" || { echo "MISSING: $doc"; exit 1; }
  lines=$(wc -l < "$doc" | tr -d ' ')
  if [ "$lines" -le 20 ]; then
    echo "TOO SHORT ($lines lines): $doc"
    exit 1
  fi
  echo "OK: $doc ($lines lines)"
done

echo "Checking .gitignore excludes secrets and local-only folders..."
for pat in ".env" ".env.local" "DOCS/" "STATUS.md" "reference/"; do
  grep -qxF "$pat" .gitignore || { echo "Missing from .gitignore: $pat"; exit 1; }
done
echo "OK: .gitignore verified"

echo "Stage 1 verification PASSED."
