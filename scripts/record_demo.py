"""Record the README GIF: the sample run on the public landing page.

    cd ui && npm run build && cd .. && .venv/bin/python scripts/record_demo.py

Needs ffmpeg and Playwright's Chromium. It signs in to nothing, calls no AI and touches no database:
the page's sample runs in the browser.
"""

from __future__ import annotations

import http.server
import subprocess
import tempfile
import threading
from functools import partial
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "ui" / "dist"
OUT = ROOT / "assets" / "demo" / "syntra-demo.gif"
MAX_BYTES = 8 * 1024 * 1024
SIZE = {"width": 1280, "height": 800}


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_args: object) -> None:
        pass


def record(url: str, folder: Path) -> tuple[Path, float]:
    """Returns the video and how many seconds to skip while the page loads."""
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        context = browser.new_context(viewport=SIZE, record_video_dir=str(folder), record_video_size=SIZE)
        page = context.new_page()
        page.goto(url)
        page.locator(".living").wait_for(timeout=30_000)
        # The drifting light changes every pixel of every frame; the still glow behind it keeps the GIF small.
        page.add_style_tag(content=".ambient { visibility: hidden !important; }")
        skip = page.evaluate("performance.now()") / 1000
        gate = page.locator(".node-gate")
        gate.get_by_role("button", name="Send back").wait_for(timeout=20_000)
        page.wait_for_timeout(1800)
        gate.get_by_role("button", name="Send back").click()
        gate.get_by_role("button", name="Approve").wait_for(timeout=10_000)
        page.wait_for_timeout(1600)
        gate.get_by_role("button", name="Approve").click()
        page.locator(".node-execute.is-done").wait_for(timeout=10_000)
        page.wait_for_timeout(1600)
        page.get_by_role("link", name="Human control").click()
        page.wait_for_timeout(1800)
        page.locator(".fork").get_by_role("button", name="Approve", exact=True).click()
        page.wait_for_timeout(2400)
        video = Path(page.video.path())
        context.close()
        browser.close()
    return video, skip


def to_gif(video: Path, skip: float, width: int, fps: int, colors: int) -> int:
    graph = (
        f"fps={fps},scale={width}:-1:flags=lanczos,split[a][b];"
        f"[a]palettegen=max_colors={colors}:stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle"
    )
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{skip:.2f}", "-i", str(video), "-filter_complex", graph, str(OUT)], check=True)
    return OUT.stat().st_size


def main() -> None:
    if not (DIST / "index.html").exists():
        raise SystemExit("Build the UI first: cd ui && npm run build")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(DIST)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            video, skip = record(f"http://localhost:{server.server_port}/", Path(tmp))
            for width, fps, colors in ((1200, 12, 128), (1080, 10, 96), (960, 10, 64), (800, 8, 64)):
                size = to_gif(video, skip, width, fps, colors)
                print(f"{width}px, {fps} fps, {colors} colours: {size / 1_048_576:.1f} MB")
                if size <= MAX_BYTES:
                    return
            raise SystemExit("The GIF is still over 8 MB.")
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
