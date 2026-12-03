#!/usr/bin/env python3
"""End-to-end browser test: publish a synthetic teacher screen with WHIP, compose
it with the synthetic camera, then watch the program in a WebRTC TV page and an
HLS TV page.

This is not a pytest test because it needs a running controller, a browser, and
real media processes. Run it with the controller already running:

    python3 tests/live_flow.py --root . --duration 20

It prints JSON and exits non-zero if either player never shows a frame.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    print("playwright is required: python3 -m pip install playwright", file=sys.stderr)
    raise SystemExit(2)


PUBLISH = r"""
async (pin) => {
  const log = (m) => { window.__log = (window.__log || "") + m + "\n"; console.log(m); };
  const res = await fetch('/api/login', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({pin}),
  });
  log('login ' + res.status);
  if (!res.ok) return {ok: false, log: window.__log};
  const canvas = document.createElement('canvas');
  canvas.width = 1280; canvas.height = 720;
  const ctx = canvas.getContext('2d');
  let n = 0;
  setInterval(() => {
    ctx.fillStyle = `hsl(${n % 360}, 55%, 38%)`;
    ctx.fillRect(0, 0, 1280, 720);
    ctx.fillStyle = '#fff';
    ctx.font = '64px sans-serif';
    ctx.fillText('ClassroomCast test ' + n, 60, 180);
    ctx.font = '32px monospace';
    ctx.fillText(new Date().toLocaleTimeString(), 60, 240);
    n++;
  }, 33);
  const stream = canvas.captureStream(30);
  try {
    const ac = new AudioContext();
    const osc = ac.createOscillator();
    const dest = ac.createMediaStreamDestination();
    osc.frequency.value = 440;
    osc.connect(dest);
    osc.start();
    stream.addTrack(dest.stream.getAudioTracks()[0]);
    log('audio track added');
  } catch (err) { log('audio unavailable: ' + err); }
  const pc = new RTCPeerConnection({iceServers: []});
  for (const track of stream.getTracks()) pc.addTrack(track, stream);
  try {
    const caps = RTCRtpSender.getCapabilities('video');
    const h264 = caps.codecs.filter(c => c.mimeType.toLowerCase() === 'video/h264');
    const rest = caps.codecs.filter(c => c.mimeType.toLowerCase() !== 'video/h264');
    for (const t of pc.getTransceivers()) {
      if (t.sender.track && t.sender.track.kind === 'video') t.setCodecPreferences([...h264, ...rest]);
    }
  } catch (err) { log('codec preference: ' + err); }
  pc.onconnectionstatechange = () => log('publisher ' + pc.connectionState);
  const offer = await pc.createOffer();
  await pc.setLocalDescription(offer);
  await new Promise((resolve) => {
    if (pc.iceGatheringState === 'complete') return resolve();
    const timer = setTimeout(resolve, 2500);
    pc.addEventListener('icegatheringstatechange', () => {
      if (pc.iceGatheringState === 'complete') { clearTimeout(timer); resolve(); }
    });
  });
  const whip = await fetch('/whip', {
    method: 'POST', headers: {'Content-Type': 'application/sdp'},
    body: pc.localDescription.sdp,
  });
  log('whip ' + whip.status);
  if (!whip.ok) { log(await whip.text()); return {ok: false, log: window.__log}; }
  window.__whipSession = whip.headers.get('Location');
  await pc.setRemoteDescription({type: 'answer', sdp: await whip.text()});
  window.__pc = pc;
  return {ok: true, log: window.__log};
}
"""

PLAYER_STATE = """(() => {
  const v = document.getElementById('tv-video');
  const p = window.__ccPlayer;
  return {
    time: +(v.currentTime || 0).toFixed(2),
    width: v.videoWidth,
    height: v.videoHeight,
    badge: document.getElementById('tv-badge').textContent,
    overlay: !document.getElementById('tv-overlay').classList.contains('hidden'),
    error: v.error && v.error.message,
    mode: p && p.mode,
  };
})()"""


def lan_base(root: Path) -> str:
    sys.path.insert(0, str(root))
    from app.util import primary_lan_ip

    return f"http://{primary_lan_ip()}:8090"


def wait_for_frame(page, timeout: float) -> dict | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = page.evaluate(PLAYER_STATE)
        if state["time"] > 1.0 and state["width"]:
            return state
        time.sleep(0.5)
    return None


def run(
    root: Path,
    *,
    duration: float = 20.0,
    profile: str = "balanced",
    base: str | None = None,
    headless: bool = True,
    screenshots: bool = True,
) -> dict:
    root = root.resolve()
    pin = (root / "var" / "pin.txt").read_text().strip()
    base = base or lan_base(root)
    out: dict = {"base": base, "profile": profile, "ok": False}

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path="/usr/bin/google-chrome",
            headless=headless,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--autoplay-policy=no-user-gesture-required",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows",
            ],
        )
        ctx = browser.new_context(ignore_https_errors=True)
        teacher = ctx.new_page()
        teacher.goto(base + "/")
        published = teacher.evaluate(PUBLISH, pin)
        out["publish"] = published
        if not published.get("ok"):
            browser.close()
            return out
        for _ in range(20):
            time.sleep(0.5)
            if teacher.evaluate("window.__pc && window.__pc.connectionState") == "connected":
                break

        teacher.evaluate("fetch('/api/profile',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({profile:'%s'})})" % profile)
        start = time.time()
        teacher.evaluate("fetch('/api/session/start',{method:'POST'}).then(r=>r.json())")

        tv_webrtc = ctx.new_page()
        tv_webrtc.goto(base + "/tv")
        tv_hls = ctx.new_page()
        tv_hls.goto(base + "/tv?mode=hls")

        webrtc_state = wait_for_frame(tv_webrtc, 25)
        out["webrtc_ready_seconds"] = round(time.time() - start, 2) if webrtc_state else None
        out["webrtc_state"] = webrtc_state
        hls_state = wait_for_frame(tv_hls, 40)
        out["hls_ready_seconds"] = round(time.time() - start, 2) if hls_state else None
        out["hls_state"] = hls_state

        if screenshots:
            shot_dir = root / "var" / "bench"
            shot_dir.mkdir(parents=True, exist_ok=True)
            if webrtc_state:
                tv_webrtc.screenshot(path=str(shot_dir / f"tv-webrtc-{profile}.png"))
            if hls_state:
                tv_hls.screenshot(path=str(shot_dir / f"tv-hls-{profile}.png"))

        samples = []
        if webrtc_state and hls_state:
            deadline = time.monotonic() + duration
            while time.monotonic() < deadline:
                time.sleep(1.0)
                status = teacher.evaluate("fetch('/api/status').then(r=>r.json())")
                wr = tv_webrtc.evaluate("window.__ccPlayer ? window.__ccPlayer.stats() : Promise.resolve({})")
                try:
                    hr = tv_hls.evaluate("window.__ccPlayer ? window.__ccPlayer.stats() : {}")
                except Exception:
                    hr = {}
                samples.append(
                    {
                        "state": status["state"],
                        "cpu": status["system"]["cpu_percent"],
                        "mem": status["system"]["memory_percent"],
                        "program_kbps": status["sources"]["live"].get("bitrate_kbps"),
                        "fps": status["compositor"].get("fps"),
                        "webrtc": {k: wr.get(k) for k in ("fps", "bytes", "loss", "rtt", "width", "height")},
                        "hls": {k: hr.get(k) for k in ("fps", "bytes", "loss", "latency")},
                        "processes": status["system"]["processes"],
                    }
                )

        out["samples"] = samples
        if samples:
            def avg(key):
                values = [s[key] for s in samples if s.get(key) is not None]
                return round(sum(values) / len(values), 2) if values else None

            out["avg_cpu"] = avg("cpu")
            out["avg_program_kbps"] = avg("program_kbps")
            out["max_program_kbps"] = max((s["program_kbps"] or 0) for s in samples)
            out["avg_fps"] = avg("fps")
            out["peak_rss_mb"] = max(
                (p["rss_mb"] for s in samples for p in s["processes"]), default=None
            )

        out["ok"] = bool(webrtc_state and hls_state)
        teacher.evaluate("fetch('/api/session/stop',{method:'POST'}).catch(()=>{})")
        if teacher.evaluate("window.__whipSession || ''"):
            teacher.evaluate("fetch(window.__whipSession,{method:'DELETE'}).catch(()=>{})")
        browser.close()
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--duration", type=float, default=20.0)
    parser.add_argument("--profile", default="balanced")
    parser.add_argument("--base", default=None)
    parser.add_argument("--json-out", default=None)
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()
    result = run(
        Path(args.root),
        duration=args.duration,
        profile=args.profile,
        base=args.base,
        headless=not args.headed,
    )
    text = json.dumps(result, indent=2)
    print(text)
    if args.json_out:
        Path(args.json_out).write_text(text + "\n")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
