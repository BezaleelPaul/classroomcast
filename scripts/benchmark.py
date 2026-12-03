#!/usr/bin/env python3
"""Benchmark the real pipeline on this laptop.

Requirements: controller running, a synthetic camera publishing to the `camera`
path (see tests/live_flow.py), Playwright + Chrome installed.

    python3 scripts/benchmark.py --profiles low,balanced,high --duration 20

For each profile it publishes a synthetic 1280x720 teacher screen over WHIP,
starts a session, waits until both a WebRTC TV and an HLS TV show frames, then
samples CPU, memory and the measured program bitrate. Results are written to
benchmarks/ as JSON and Markdown. This measures this machine; it cannot measure
a real phone camera, a real TV decoder, or radio conditions.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from live_flow import run as live_run  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profiles", default="low,balanced,high")
    parser.add_argument("--duration", type=float, default=20.0)
    parser.add_argument("--out", default=str(ROOT / "benchmarks"))
    args = parser.parse_args()

    profiles = [p.strip() for p in args.profiles.split(",") if p.strip()]
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    results = {"started": datetime.now().isoformat(timespec="seconds"), "profiles": []}

    for profile in profiles:
        print(f"== {profile} ==", flush=True)
        result = live_run(ROOT, duration=args.duration, profile=profile, screenshots=True)
        results["profiles"].append(result)
        print(
            f"   webrtc={result.get('webrtc_ready_seconds')}s "
            f"hls={result.get('hls_ready_seconds')}s "
            f"kbps={result.get('avg_program_kbps')} "
            f"cpu={result.get('avg_cpu')}% "
            f"rss={result.get('peak_rss_mb')}MB",
            flush=True,
        )
        time.sleep(3)

    path = out_dir / f"benchmark-{stamp}.json"
    path.write_text(json.dumps(results, indent=2) + "\n")

    lines = [
        "# ClassroomCast benchmark",
        "",
        f"Run: {results['started']} on this laptop (i5-7300U, HD 620, 8 GB).",
        "Synthetic 1280x720 teacher screen over WHIP + synthetic camera; two headless",
        "Chrome viewers (one WebRTC, one HLS) on the same machine. CPU is whole-machine",
        "and therefore includes both Chrome decoders and the synthetic camera encoder.",
        "",
        "| Profile | WebRTC ready | HLS ready | Program bitrate | CPU | Peak RSS |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for r in results["profiles"]:
        if not r.get("ok"):
            lines.append(f"| {r.get('profile')} | failed | failed | — | — | — |")
            continue
        lines.append(
            f"| {r.get('profile')} | {r.get('webrtc_ready_seconds')} s | "
            f"{r.get('hls_ready_seconds')} s | {r.get('avg_program_kbps')} kbps "
            f"(max {r.get('max_program_kbps')}) | {r.get('avg_cpu')}% | "
            f"{r.get('peak_rss_mb')} MB |"
        )
    lines += [
        "",
        "Startup includes waiting for the first keyframe from the browser publisher;",
        "HLS adds about three segments of buffer by design.",
        "",
        f"Raw data: `{path.name}`",
    ]
    report = out_dir / f"report-{stamp}.md"
    report.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if all(r.get("ok") for r in results["profiles"]) else 1


if __name__ == "__main__":
    sys.exit(main())
