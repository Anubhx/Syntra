"""Stage 9: Record a genuine 4K-sourced demo walkthrough of Syntra and convert to a palette-optimized GIF."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "assets" / "demo"
OUT_GIF = OUT_DIR / "syntra-demo.gif"
MAX_BYTES = 8 * 1024 * 1024  # 8 MB
PORT = 8019
BASE_URL = f"http://127.0.0.1:{PORT}"

DEMO_OVERLAY_JS = r"""
(() => {
  if (document.getElementById('syntra-demo-cursor')) return;

  const style = document.createElement('style');
  style.textContent = `
    #syntra-demo-cursor {
      position: fixed;
      top: 0;
      left: 0;
      width: 24px;
      height: 24px;
      margin: -12px 0 0 -12px;
      border-radius: 999px;
      background: hsla(214, 92%, 78%, 0.92);
      border: 3px solid hsl(214, 34%, 7%);
      box-shadow: 0 0 0 2px hsla(214, 88%, 74%, 0.55), 0 6px 18px hsla(214, 62%, 4%, 0.65);
      pointer-events: none;
      z-index: 2147483647;
      transform: translate3d(1920px, 1080px, 0);
      transition: transform 40ms linear;
      will-change: transform;
    }
    .syntra-demo-ripple {
      position: fixed;
      width: 20px;
      height: 20px;
      margin: -10px 0 0 -10px;
      border-radius: 999px;
      border: 3px solid hsla(214, 92%, 82%, 0.95);
      background: hsla(214, 85%, 72%, 0.22);
      pointer-events: none;
      z-index: 2147483646;
      animation: syntraRipple 520ms cubic-bezier(0.22, 1, 0.36, 1) forwards;
    }
    @keyframes syntraRipple {
      0% { transform: scale(0.8); opacity: 0.95; }
      100% { transform: scale(4.2); opacity: 0; }
    }
    .syntra-cam-wrap {
      transform-origin: 50% 50%;
      transition: transform 520ms cubic-bezier(0.22, 1, 0.36, 1);
      will-change: transform;
    }
  `;
  document.head.appendChild(style);

  const shell = document.querySelector('.app-shell') || document.body;
  shell.classList.add('syntra-cam-wrap');

  const dot = document.createElement('div');
  dot.id = 'syntra-demo-cursor';
  document.body.appendChild(dot);

  let cx = window.innerWidth / 2;
  let cy = window.innerHeight / 2;

  const moveDot = (x, y) => {
    cx = x;
    cy = y;
    dot.style.transform = `translate3d(${x}px, ${y}px, 0)`;
  };

  window.addEventListener('mousemove', (e) => moveDot(e.clientX, e.clientY), { passive: true });
  window.addEventListener('mousedown', (e) => {
    moveDot(e.clientX, e.clientY);
    const ripple = document.createElement('div');
    ripple.className = 'syntra-demo-ripple';
    ripple.style.left = `${e.clientX}px`;
    ripple.style.top = `${e.clientY}px`;
    document.body.appendChild(ripple);
    setTimeout(() => ripple.remove(), 600);
  }, { passive: true });

  window.__syntraZoomTo = (selector, scale = 1.65) => {
    const target = document.querySelector(selector);
    if (!target || !shell) return;
    const rect = target.getBoundingClientRect();
    const ox = rect.left + rect.width / 2;
    const oy = rect.top + rect.height / 2;
    shell.style.transformOrigin = `${ox}px ${oy}px`;
    shell.style.transform = `scale(${scale})`;
  };

  window.__syntraZoomReset = () => {
    if (!shell) return;
    shell.style.transform = 'scale(1)';
  };
})();
"""


def wait_for_server(url: str, timeout_s: float = 15.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=2) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError(f"Server did not become healthy at {url}")


def smooth_move_and_click(page, locator, steps: int = 18, hold_after_ms: int = 300) -> None:
    box = locator.bounding_box()
    if not box:
        raise RuntimeError("Target element has no bounding box")
    tx = box["x"] + box["width"] / 2
    ty = box["y"] + box["height"] / 2
    page.mouse.move(tx, ty, steps=steps)
    page.wait_for_timeout(160)
    page.mouse.click(tx, ty)
    page.wait_for_timeout(hold_after_ms)


def convert_to_palette_gif(src_video: Path, dst_gif: Path, width: int, fps: int, max_colors: int = 192) -> int:
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as pal_file:
        pal_path = Path(pal_file.name)
    try:
        vf_base = f"fps={fps},scale={width}:-1:flags=lanczos"
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(src_video),
                "-vf", f"{vf_base},palettegen=max_colors={max_colors}:stats_mode=diff",
                str(pal_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(src_video), "-i", str(pal_path),
                "-lavfi", f"{vf_base} [x]; [x][1:v] paletteuse=dither=sierra2_4a:diff_mode=rectangle",
                str(dst_gif),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return dst_gif.stat().st_size
    finally:
        if pal_path.exists():
            pal_path.unlink()


def probe_video(path: Path) -> dict[str, object]:
    out = subprocess.check_output(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height,r_frame_rate,duration",
            "-of", "json", str(path),
        ],
        text=True,
    )
    streams = json.loads(out).get("streams", [])
    return streams[0] if streams else {}


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="syntra_demo_"))
    server = subprocess.Popen(
        [str(ROOT / ".venv" / "bin" / "uvicorn"), "syntra.api:app", "--host", "127.0.0.1", "--port", str(PORT)],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    video_path: Path | None = None
    try:
        wait_for_server(BASE_URL)
        print(f"Server ready at {BASE_URL}")

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                viewport={"width": 3840, "height": 2160},
                device_scale_factor=1,
                record_video_dir=str(tmp_dir),
                record_video_size={"width": 3840, "height": 2160},
            )
            page = context.new_page()
            # Slightly scale root typography so UI fills a genuine 4K canvas comfortably & legibly
            page.goto(BASE_URL, wait_until="networkidle")
            page.add_style_tag(content=".shell-inner { max-width: 1920px; zoom: 1.55; }")
            page.evaluate(DEMO_OVERLAY_JS)

            # (a) Idle state showing full Agent Graph
            page.mouse.move(1920, 1080, steps=1)
            page.wait_for_timeout(1600)

            # (b) Trigger a demo high-risk run; watch Planner -> Researcher -> Reviewer animate
            run_btn = page.get_by_role("button", name="Run High-Risk")
            smooth_move_and_click(page, run_btn, steps=20, hold_after_ms=400)

            # Wait for HITL Approval Gate to pause the run
            approve_btn = page.get_by_role("button", name="Approve", exact=True)
            approve_btn.wait_for(state="visible", timeout=15000)
            page.wait_for_timeout(700)

            # (c) Zoom smoothly into HITL approval panel over ~520ms (eased), hold so reasoning reads clearly
            page.evaluate("window.__syntraZoomTo('section[aria-labelledby=\"hitl-title\"]', 1.48)")
            page.wait_for_timeout(1600)

            # Click Approve with visible cursor overlay & ripple
            smooth_move_and_click(page, approve_btn, steps=16, hold_after_ms=700)

            # Zoom back out as Executor runs
            page.evaluate("window.__syntraZoomReset()")
            page.wait_for_timeout(1400)

            # (d) Pan/zoom into Key Rotation panel to show simulated 429 rotation state
            page.evaluate("window.__syntraZoomTo('section[aria-labelledby=\"keys-title\"]', 1.45)")
            page.wait_for_timeout(2000)

            # (e) Zoom back out to full completed graph & populated Event Log
            page.evaluate("window.__syntraZoomReset()")
            page.wait_for_timeout(2200)

            video_path = Path(page.video.path())
            context.close()
            browser.close()

        src_info = probe_video(video_path)
        print(f"Raw video captured: {video_path.name} — {src_info}")

        # Iterate down from 4K -> 1440p -> 1080p -> 720p to stay <= 8MB
        attempts = [
            (3840, 15, 192),
            (2560, 15, 192),
            (1920, 15, 192),
            (1920, 15, 128),
            (1600, 15, 128),
            (1280, 15, 128),
        ]
        chosen = None
        for width, fps, colors in attempts:
            size = convert_to_palette_gif(video_path, OUT_GIF, width=width, fps=fps, max_colors=colors)
            mb = size / (1024 * 1024)
            print(f"  Tried {width}w @ {fps}fps ({colors} colors) -> {mb:.2f} MB")
            if size <= MAX_BYTES:
                chosen = (width, fps, colors, size)
                break

        if chosen is None:
            raise RuntimeError("Could not fit GIF under 8 MB across configured presets.")

        gif_info = probe_video(OUT_GIF)
        print(
            json.dumps(
                {
                    "output": str(OUT_GIF),
                    "source_stream": src_info,
                    "shipped_width": gif_info.get("width", chosen[0]),
                    "shipped_height": gif_info.get("height"),
                    "shipped_fps": chosen[1],
                    "palette_colors": chosen[2],
                    "size_bytes": chosen[3],
                    "size_mb": round(chosen[3] / (1024 * 1024), 2),
                },
                indent=2,
            )
        )
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
