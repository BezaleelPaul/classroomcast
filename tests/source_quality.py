#!/usr/bin/env python3
"""Compare the browser's default WHIP sender with ClassroomCast's quality settings.

Run with the controller running (no session is needed — this only publishes to
`teacher_screen` and measures the browser/MediaMTX ingress):

    python3 tests/source_quality.py

Measured on this laptop: default ~0.6 Mbps, quality settings ~4.0 Mbps for the
same high-motion 720p canvas, with target 6 Mbps and no quality limitation.
That is the source quality FFmpeg receives before it downscales to the profile.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]

PUBLISH = r"""
async ({pin, quality}) => {
  const r = await fetch('/api/login', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({pin})});
  if (!r.ok) return {ok:false, stage:'login', status:r.status};
  const c = document.createElement('canvas'); c.width=1280; c.height=720;
  const x = c.getContext('2d'); let n=0;
  setInterval(() => {
    x.fillStyle = '#101820'; x.fillRect(0,0,1280,720);
    for (let i=0;i<90;i++) {
      x.fillStyle = `hsl(${(n*7+i*37)%360},80%,${30+(i%50)}%)`;
      x.fillRect((n*13+i*97)%1280, (n*7+i*53)%720, 40+(i%70), 30+(i%50));
    }
    x.fillStyle='#fff'; x.font='48px monospace';
    x.fillText('Source quality test ' + n + ' 0123456789', 60, 120);
    x.font='24px monospace';
    x.fillText('The quick brown fox jumps over the lazy dog', 60, 180);
    n++;
  }, 33);
  const stream = c.captureStream(30);
  const track = stream.getVideoTracks()[0];
  if (quality) track.contentHint = 'text';
  try {
    const ac = new AudioContext(); const o = ac.createOscillator(); const d = ac.createMediaStreamDestination();
    o.frequency.value = 440; o.connect(d); o.start(); stream.addTrack(d.stream.getAudioTracks()[0]);
  } catch (e) {}
  const pc = new RTCPeerConnection({iceServers: []});
  for (const t of stream.getTracks()) pc.addTrack(t, stream);
  if (quality) {
    for (const sender of pc.getSenders()) {
      if (!sender.track || sender.track.kind !== 'video') continue;
      try {
        const p = sender.getParameters();
        if (!p.encodings || !p.encodings.length) p.encodings = [{}];
        p.encodings[0].maxBitrate = 6000000;
        if ('degradationPreference' in p) p.degradationPreference = 'maintain-resolution';
        await sender.setParameters(p);
      } catch (e) { window.__paramError = String(e); }
    }
  }
  const offer = await pc.createOffer(); await pc.setLocalDescription(offer);
  await new Promise(res => { if (pc.iceGatheringState==='complete') return res(); const t=setTimeout(res,2500); pc.addEventListener('icegatheringstatechange',()=>{if(pc.iceGatheringState==='complete'){clearTimeout(t);res()}}); });
  const res = await fetch('/whip', {method:'POST', headers:{'Content-Type':'application/sdp'}, body: pc.localDescription.sdp});
  if (!res.ok) return {ok:false, stage:'whip', status:res.status, body:await res.text()};
  window.__whipSession = res.headers.get('Location');
  await pc.setRemoteDescription({type:'answer', sdp: await res.text()});
  window.__pc = pc; window.__stream = stream;
  return {ok:true, paramError: window.__paramError || null};
}
"""

STATS = """async () => {
  const out = {sender: null, track: null};
  if (!window.__pc) return out;
  const stats = await window.__pc.getStats();
  stats.forEach(r => {
    if (r.type === 'outbound-rtp' && r.kind === 'video') {
      out.sender = {bytes: r.bytesSent, frames: r.framesEncoded, target: r.targetBitrate, reason: r.qualityLimitationReason};
    }
  });
  const t = window.__stream && window.__stream.getVideoTracks()[0];
  if (t) out.track = {contentHint: t.contentHint, settings: t.getSettings()};
  return out;
}"""


def mt_bytes() -> int | None:
    try:
        with urllib.request.urlopen("http://127.0.0.1:9997/v3/paths/list", timeout=2) as r:
            data = json.load(r)
        for item in data.get("items", []):
            if item.get("name") == "teacher_screen" and item.get("ready"):
                return int(item.get("bytesReceived") or 0)
    except Exception:
        pass
    return None


def run_once(browser, base: str, pin: str, quality: bool) -> dict:
    ctx = browser.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    page.goto(base + "/")
    result = page.evaluate(PUBLISH, {"pin": pin, "quality": quality})
    if not result.get("ok"):
        ctx.close()
        return {"quality": quality, "error": result}
    for _ in range(20):
        time.sleep(0.5)
        if mt_bytes() is not None and page.evaluate("window.__pc.connectionState") == "connected":
            break
    start_stats = page.evaluate(STATS)
    start_bytes = mt_bytes() or 0
    time.sleep(8)
    end_stats = page.evaluate(STATS)
    end_bytes = mt_bytes() or 0
    elapsed = 8.0
    sender = end_stats.get("sender") or {}
    start_sender = start_stats.get("sender") or {}
    out = {
        "quality": quality,
        "track": end_stats.get("track"),
        "param_error": result.get("paramError"),
        "browser_kbps": round((sender.get("bytes", 0) - start_sender.get("bytes", 0)) * 8 / 1000 / elapsed, 1),
        "mediamtx_kbps": round((end_bytes - start_bytes) * 8 / 1000 / elapsed, 1),
        "frames": sender.get("frames"),
        "target_bitrate": sender.get("target"),
        "limitation": sender.get("reason"),
    }
    page.evaluate("window.__whipSession && fetch(window.__whipSession,{method:'DELETE'}).catch(()=>{})")
    page.evaluate("window.__stream && window.__stream.getTracks().forEach(t=>t.stop())")
    page.evaluate("window.__pc && window.__pc.close()")
    ctx.close()
    time.sleep(2)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8090")
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args()
    pin = (ROOT / "var" / "pin.txt").read_text().strip()
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path="/usr/bin/google-chrome",
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--autoplay-policy=no-user-gesture-required"],
        )
        results = [run_once(browser, args.base, pin, False), run_once(browser, args.base, pin, True)]
        browser.close()
    text = json.dumps(results, indent=2)
    print(text)
    if args.json_out:
        Path(args.json_out).write_text(text + "\n")
    return 0 if all(not r.get("error") for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
