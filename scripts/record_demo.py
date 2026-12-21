"""Record a genuine 4K-sourced Loom-style walkthrough of Syntra and convert to a palette-optimized GIF."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "assets" / "demo"
OUT_GIF = OUT_DIR / "syntra-demo.gif"
MAX_BYTES = 8 * 1024 * 1024  # 8 MB repo budget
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
      background: rgba(15, 118, 110, 0.94);
      border: 3px solid #ffffff;
      box-shadow: 0 0 0 2px rgba(15, 118, 110, 0.45), 0 8px 20px rgba(15, 45, 42, 0.35);
      pointer-events: none;
      z-index: 2147483647;
      transform: translate3d(1920px, 1080px, 0);
      transition: transform 35ms linear;
      will-change: transform;
    }
    .syntra-demo-ripple {
      position: fixed;
      width: 22px;
      height: 22px;
      margin: -11px 0 0 -11px;
      border-radius: 999px;
      border: 3px solid rgba(15, 118, 110, 0.92);
      background: rgba(15, 118, 110, 0.22);
      pointer-events: none;
      z-index: 2147483646;
      animation: syntraRipple 540ms cubic-bezier(0.22, 1, 0.36, 1) forwards;
    }
    @keyframes syntraRipple {
      0% { transform: scale(0.75); opacity: 0.95; }
      100% { transform: scale(4.2); opacity: 0; }
    }
    .syntra-cam-wrap {
      transform-origin: 50% 50%;
      transition: transform 620ms cubic-bezier(0.22, 1, 0.36, 1);
      will-change: transform;
    }
  `;
  document.head.appendChild(style);

  const shell = document.querySelector('.app-shell') || document.body;
  shell.classList.add('syntra-cam-wrap');

  const dot = document.createElement('div');
  dot.id = 'syntra-demo-cursor';
  document.body.appendChild(dot);

  const moveDot = (x, y) => {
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

  window.__syntraZoomTo = (selector, scale = 1.45) => {
    const target = document.querySelector(selector);
    if (!target || !shell) return;
    target.scrollIntoView({ behavior: 'instant', block: 'center' });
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


def smooth_move_and_click(page, locator, steps: int = 20, hold_after_ms: int = 300) -> None:
    locator.scroll_into_view_if_needed()
    box = locator.bounding_box()
    if not box:
        raise RuntimeError("Target element has no bounding box")
    tx = box["x"] + box["width"] / 2
    ty = box["y"] + box["height"] / 2
    page.mouse.move(tx, ty, steps=steps)
    page.wait_for_timeout(140)
    page.mouse.click(tx, ty)
    page.wait_for_timeout(hold_after_ms)


def convert_to_mp4(src_video: Path, dst_mp4: Path, fps: int = 30) -> int:
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(src_video),
            "-vf", f"fps={fps},scale=3840:2160:flags=lanczos",
            "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-pix_fmt", "yuv420p",
            str(dst_mp4),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return dst_mp4.stat().st_size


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

    env = os.environ.copy()
    # Keep production Neon DB clean during synthetic demo capture
    env["DATABASE_URL"] = ""
    env["NEON_DATABASE_URL"] = ""

    server = subprocess.Popen(
        [str(ROOT / ".venv" / "bin" / "uvicorn"), "syntra.api:app", "--host", "127.0.0.1", "--port", str(PORT)],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    signin_url = os.environ.pop("SYNTRA_SIGNIN_URL", "").strip()
    mp4_out_env = os.environ.get("SYNTRA_MP4_OUT", "").strip()

    video_path: Path | None = None
    try:
        wait_for_server(BASE_URL)
        print(f"Server ready at {BASE_URL}")

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            storage_state_path = tmp_dir / "clerk_state.json"

            # Phase 1: Authenticate off-camera so the 4K recording opens cleanly on the Syntra hero.
            if signin_url:
                auth_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
                auth_page = auth_ctx.new_page()
                auth_page.goto(signin_url, wait_until="domcontentloaded", timeout=30000)
                auth_page.locator(".cl-userButtonTrigger, [data-testid='user-button']").first.wait_for(
                    state="visible", timeout=20000
                )
                auth_ctx.storage_state(path=str(storage_state_path))
                auth_ctx.close()

            # Phase 2: Record genuine 4K (3840x2160) Loom-style walkthrough
            context = browser.new_context(
                viewport={"width": 3840, "height": 2160},
                device_scale_factor=1,
                storage_state=str(storage_state_path) if storage_state_path.exists() else None,
                record_video_dir=str(tmp_dir),
                record_video_size={"width": 3840, "height": 2160},
            )
            page = context.new_page()

            # Force POST /api/runs to use zero-quota demo transport while keeping real Clerk + FastAPI
            def _force_demo_mode(route):
                if route.request.method == "POST":
                    try:
                        body = json.loads(route.request.post_data or "{}")
                    except Exception:
                        body = {}
                    body["mode"] = "demo"
                    body["risk_profile"] = "high"
                    route.continue_(post_data=json.dumps(body))
                else:
                    route.continue_()

            page.route("**/api/runs", _force_demo_mode)
            page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30000)

            # Wait for Clerk UserButton and hero input to settle cleanly
            page.get_by_role("textbox", name="Run goal").wait_for(state="visible", timeout=15000)
            if signin_url:
                page.locator(".cl-userButtonTrigger, [data-testid='user-button']").first.wait_for(
                    state="visible", timeout=15000
                )
            # Apply 4K Loom zoom & cursor overlay immediately before holding on the opening hero frame
            page.add_style_tag(content=".console-focused { max-width: 1180px; zoom: 1.85; }")
            page.evaluate(DEMO_OVERLAY_JS)
            page.mouse.move(1920, 1080, steps=1)
            page.wait_for_timeout(1200)

            # (b) Move cursor to goal input, click with ripple, type a goal cleanly, click Run
            goal_input = page.get_by_role("textbox", name="Run goal")
            smooth_move_and_click(page, goal_input, steps=18, hold_after_ms=220)
            page.keyboard.type("Promote updated routing table to production pool", delay=28)
            page.wait_for_timeout(350)

            run_btn = page.get_by_role("button", name="Run", exact=True)
            smooth_move_and_click(page, run_btn, steps=16, hold_after_ms=400)

            # (c) Wait for HITL Approval Gate to pause the run
            approve_btn = page.get_by_role("button", name="Approve", exact=True)
            approve_btn.wait_for(state="visible", timeout=20000)
            page.wait_for_timeout(700)

            # Zoom smoothly into HITL approval gate card so reasoning reads clearly
            page.evaluate("window.__syntraZoomTo('section[aria-labelledby=\"hitl-title\"]', 1.32)")
            page.wait_for_timeout(1500)

            # Click Approve with visible cursor & ripple
            smooth_move_and_click(page, approve_btn, steps=16, hold_after_ms=650)

            # Zoom back out as Executor finishes and Result + Agent Graph appear
            page.evaluate("window.__syntraZoomReset()")
            page.get_by_role("heading", name="Result").wait_for(state="visible", timeout=15000)
            page.wait_for_timeout(1100)

            # (d) Zoom into Result + Verified badge briefly, then Event Log
            page.evaluate("window.__syntraZoomTo('section[aria-labelledby=\"run-output-title\"]', 1.24)")
            page.wait_for_timeout(1400)
            page.evaluate("window.__syntraZoomTo('section[aria-labelledby=\"event-log-title\"]', 1.26)")
            page.wait_for_timeout(1400)

            # (e) Reset zoom to show full completed workspace + Past executions
            page.evaluate("window.__syntraZoomReset()")
            page.evaluate("window.scrollTo({ top: 0, behavior: 'smooth' })")
            page.wait_for_timeout(1800)

            video_path = Path(page.video.path())
            context.close()
            browser.close()

        src_info = probe_video(video_path)
        print(f"Raw 4K video captured: {video_path.name} — {src_info}")

        if mp4_out_env:
            mp4_path = Path(mp4_out_env)
            mp4_path.parent.mkdir(parents=True, exist_ok=True)
            mp4_bytes = convert_to_mp4(video_path, mp4_path, fps=30)
            print(f"4K MP4 exported: {mp4_path} ({mp4_bytes / (1024 * 1024):.2f} MB)")

        # Iterate down from 4K -> 1440p -> 1080p -> 720p to stay <= 8 MB for README GIF
        attempts = [
            (3840, 15, 192),
            (2560, 15, 192),
            (1920, 15, 192),
            (1600, 15, 128),
            (1440, 15, 128),
            (1600, 12, 128),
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
