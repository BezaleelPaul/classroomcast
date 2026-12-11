# ClassroomCast

An offline, wireless classroom broadcast system for one teacher laptop, one
Android phone and any number of smart TVs on the same private Wi-Fi or hotspot.

- The teacher shares a screen from a Windows/macOS/Linux browser.
- An Android phone (OPPO) publishes its camera and microphone over the LAN.
- The classroom laptop composes both into one programme with FFmpeg and
  hardware or software H.264, then serves it to the TVs.
- TVs try WebRTC first and fall back to HLS automatically.
- No internet, no mobile data, no cloud account, no Docker, no database server.
  Nothing is uploaded or recorded by default.

```mermaid
flowchart LR
    T["Teacher browser<br/>screen share"] --> C["Classroom laptop<br/>FFmpeg compositor"]
    P["Android phone<br/>camera + mic"] --> C
    C -->|"WebRTC first"| TV["Smart TVs"]
    C -->|"HLS fallback"| TV
```

> **Validation status.** The full media pipeline, browser publishing, WebRTC
> playback and HLS playback were run and measured on the development laptop
> (Ubuntu 26.04, i5-7300U, 8 GB). A real OPPO phone, real Sansui TVs, a
> Windows/macOS teacher laptop, hotspot client isolation and a full 60-minute
> lesson were **not available**, so those parts are documented but not claimed
> as tested. See [docs/BENCHMARKS.md](docs/BENCHMARKS.md) and the
> [classroom checklist](docs/CLASSROOM-CHECKLIST.md).

## Quick start

```bash
cd classroomcast
./scripts/install.sh          # checks FFmpeg, MediaMTX, Python packages; creates certs + PIN
./scripts/launch.sh           # foreground; leave this terminal open during class
```

The launcher prints addresses such as:

```
Teacher   : https://classroomcast.local:8443/teacher
Dashboard : https://classroomcast.local:8443/dashboard
TV        : http://192.168.1.7:8090/tv
Admin PIN : 149835
Viewer PIN: 604172   (only asked when "Require PIN for TV viewers" is on)
```

1. On the teacher laptop, install the local CA once (`https://<laptop-ip>:8443/ca.crt`)
   so HTTPS is trusted. Then open the teacher page and press **Go live**.
2. On the OPPO phone, install **Larix Broadcaster** (free), paste the RTSP or SRT
   URL shown on the teacher/dashboard page, and start publishing. See
   [docs/ANDROID.md](docs/ANDROID.md).
3. On each TV, open the plain-HTTP viewer URL `http://<laptop-ip>:8090/tv`.
   No certificate is needed on the TV.

`./scripts/install.sh --systemd` installs a service, `--firewall` adds UFW rules
for private LAN ranges. `./scripts/launch.sh --background|--status|--stop`
manages a background instance.

For the room setup — which Wi-Fi, how to connect the TVs, phone and teacher
laptop — follow [docs/SETUP.md](docs/SETUP.md).

## How it works

```
teacher browser ──WHIP/WebRTC──► MediaMTX path teacher_screen ─┐
                                                               ├─ FFmpeg compose ─► path live ─► WebRTC (WHEP) ─► TVs
phone (Larix) ──RTSP/RTMP/SRT──► MediaMTX path camera ────────┘        │
                                                                       └─ FFmpeg AAC bridge ─► path live_hls ─► HLS ─► TVs
```

- One H.264 encode in the compositor; the HLS bridge only copies the video and
  transcodes Opus to AAC, so the laptop does not encode twice.
- FastAPI serves the pages, keeps the PIN, proxies WHIP/WHEP on the same origin
  (no mixed-content problems) and orchestrates MediaMTX/FFmpeg.
- MediaMTX v1.21.4 is pinned: v1.22.0 panics on reordered/lost WebRTC audio
  packets. See [docs/RESEARCH.md](docs/RESEARCH.md).

Ports: **8090** TV HTTP, **8443** teacher/dashboard HTTPS, **8888** HLS,
**8554** RTSP, **1935** RTMP, **8890** SRT, **8889** WebRTC signalling
(localhost only), **9997** MediaMTX API (localhost only), **8189/udp** WebRTC
media. Port 8080 is never touched.

## Quality profiles

Profiles are ceilings, not guarantees: H.264 cannot spend bits a scene does not
need. The default `auto` encoder is x264 `veryfast` because it honours
`maxrate`/`bufsize`; VA-API on this Intel generation only supports CQP, which
ignores the bitrate cap. Measured on this laptop with a synthetic 720p screen
and two local viewers:

| Profile | Resolution | FPS | Target | Measured (low-motion synthetic) | Compositor CPU |
|---|---|---:|---:|---:|---:|
| low | 960x540 | 25 | 1.2 Mbps (max 1.38) | 1.33 Mbps avg / 1.85 max | 41% of one core |
| balanced | 1280x720 | 30 | 2.8 Mbps (max 3.22) | 2.05 Mbps avg / 3.27 max | 61% of one core |
| high | 1920x1080 | 30 | 5.0 Mbps (max 5.75) | 2.13 Mbps avg / 3.96 max | 84% of one core |

High-motion content will sit closer to the maxrate. VA-API (opt-in,
`encoder = "vaapi"`) used 66% whole-machine CPU versus 79% for x264 in the same
balanced test, but produced only ~0.64 Mbps on the easy scene and ~4.8 Mbps on
a moving test pattern, proving the cap is not enforced. Full method and limits:
[docs/BENCHMARKS.md](docs/BENCHMARKS.md).

Scaling uses Lanczos by default and the teacher browser is allowed up to
`stream.source_max_kbps` (6 Mbps) for the LAN source so text is not blurred
before the final encode. A 1080p→540p slide test improved SSIM from 0.99713
(bilinear) to 0.99968 (Lanczos); see [docs/QUALITY.md](docs/QUALITY.md).

## Repository layout

```
app/            FastAPI controller, supervisor, MediaMTX + FFmpeg control
web/            teacher, dashboard, TV pages and vendored hls.js
config/         classroomcast.toml (deployment settings)
scripts/        install, launch, firewall, network-check, benchmark, mDNS
packaging/      systemd units
tests/          pytest unit/API tests + live_flow.py browser E2E harness
docs/           architecture, network, security, Android, troubleshooting, research
benchmarks/     raw JSON and generated Markdown reports (not secrets)
bin/            pinned MediaMTX binary and upstream reference config
var/            generated at runtime: PIN, secret, certs, SQLite, logs
```

## Tests

```bash
python3 -m pytest -q                  # 47 unit/API tests, no media processes
python3 tests/live_flow.py            # needs a running controller + camera source
python3 tests/source_quality.py       # browser WHIP source bitrate, needs controller
python3 scripts/benchmark.py          # profile/CPU benchmark, needs controller
./scripts/quality-test.sh             # offline scaler/SSIM test, FFmpeg only
./scripts/network-check.sh            # ports, Wi-Fi, mDNS, firewall
```

The live flow publishes a synthetic teacher screen with WHIP exactly like the
browser does, composes it with a synthetic camera, and requires both a WebRTC TV
page and an HLS TV page to show moving frames. `benchmarks/` contains the raw
results from the run in this repository.

## Security model

- Two independent six-digit PINs: an **admin PIN** for the teacher/dashboard and
  a separate **viewer PIN** for TVs. Tokens carry a scope, so a viewer token
  cannot call control endpoints.
- Signed HttpOnly cookies, 12-hour session, per-scope rate limit with lockout.
  PINs live in `var/pin.txt` and `var/viewer_pin.txt` (0600).
- Access is restricted to RFC1918 networks plus the current LAN subnet.
- Local CA + certificate for `classroomcast.local`, `localhost` and the LAN IPs;
  the CA key never leaves the laptop.
- Phone publishing uses MediaMTX internal auth limited to the `camera` path.
- MediaMTX API and WebRTC signalling listen on localhost only.

This protects a classroom from casual access, not from someone with the PIN or
control of the laptop. See [docs/SECURITY.md](docs/SECURITY.md).

## Documentation

- [First-time setup: network, TVs, phone](docs/SETUP.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Network and hotspot setup](docs/NETWORK.md)
- [Android / OPPO camera](docs/ANDROID.md)
- [Security](docs/SECURITY.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Benchmarks](docs/BENCHMARKS.md)
- [Quality tuning test](docs/QUALITY.md)
- [Research and version pinning](docs/RESEARCH.md)
- [Classroom acceptance checklist](docs/CLASSROOM-CHECKLIST.md)
- [Optional OBS notes](docs/OBS.md)
