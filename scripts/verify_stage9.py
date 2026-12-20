"""Stage 9 verification: assert demo GIF exists, fits <= 8MB, and README links to it cleanly."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GIF_PATH = ROOT / "assets" / "demo" / "syntra-demo.gif"
README_PATH = ROOT / "README.md"
MAX_BYTES = 8 * 1024 * 1024


def main() -> None:
    if not GIF_PATH.exists():
        print(f"FAIL: Missing GIF at {GIF_PATH}")
        sys.exit(1)

    size = GIF_PATH.stat().st_size
    if size <= 0:
        print(f"FAIL: GIF is empty: {GIF_PATH}")
        sys.exit(1)
    if size > MAX_BYTES:
        print(f"FAIL: GIF exceeds 8 MB ({size} bytes)")
        sys.exit(1)

    readme = README_PATH.read_text(encoding="utf-8")
    match = re.search(r"!\[[^\]]+\]\((\./assets/demo/syntra-demo\.gif)\)", readme)
    if not match:
        print("FAIL: README.md does not contain a markdown image link with alt text to ./assets/demo/syntra-demo.gif")
        sys.exit(1)

    resolved = (README_PATH.parent / match.group(1)).resolve()
    if not resolved.exists():
        print(f"FAIL: Broken README link resolved to {resolved}")
        sys.exit(1)

    print(f"OK: {GIF_PATH.relative_to(ROOT)} exists ({size / (1024 * 1024):.2f} MB <= 8.00 MB)")
    print(f"OK: README.md links cleanly to {match.group(1)}")
    print("Stage 9 verification PASSED.")


if __name__ == "__main__":
    main()
