# Architecture

ClassroomCast is deliberately small: one Python controller, one MediaMTX binary,
one or two FFmpeg processes, and static browser pages. There is no container,
no message broker, no external database and no cloud dependency.

## Components

| Component | Role | Process |
|---|---|---|
| FastAPI controller (`app/`) | Pages, PIN auth, control API, WHIP/WHEP proxy, orchestration | `python3 -m app.server` |
| Supervisor (`app/supervisor.py`) | 1 Hz state machine: MediaMTX health, source detection, compositor lifecycle, viewers, adaptive quality, network changes | inside controller |
| MediaMTX v1.21.4 (`bin/mediamtx`) | RTSP/RTMP/SRT ingest, RTP routing, WebRTC (WHIP/WHEP), HLS muxing, internal auth | child process |
| Compositor FFmpeg (`app/compositor.py`) | Decode screen + camera, scale/pad/overlay, one H.264 encode + Opus, publish to `live` | child process |
| AAC bridge FFmpeg | Copy H.264 from `live`, transcode Opus→AAC, publish to `live_hls` for old TVs | child process |
| Browser pages (`web/`) | Teacher capture/publish, dashboard, TV playback | Chrome/Edge/Firefox, TV browser |
| SQLite (`var/classroomcast.db`) | Settings, sessions, events. No media. | inside controller |

## Data flow

```
┌─────────────┐   WHIP (H.264+Opus over WebRTC)   ┌──────────────────────┐
│ teacher     │ ────────────────────────────────► │ MediaMTX             │
│ browser     │   proxied same-origin via :8443   │ path teacher_screen  │
└─────────────┘                                   │                      │
┌─────────────┐   RTSP / RTMP / SRT               │ path camera          │
│ OPPO phone  │ ────────────────────────────────► │                      │
│ (Larix)     │   authenticated publish           └──────────┬───────────┘
└─────────────┘                                              │ RTSP/TCP
                                                             ▼
                                                   ┌──────────────────────┐
                                                   │ FFmpeg compositor    │
                                                   │ scale/pad/overlay    │
                                                   │ one H.264 encode     │
                                                   │ Opus 48 kHz          │
                                                   └───────┬──────────────┘
                                            RTSP publish   │
                                                           ▼
                                                   ┌──────────────────────┐
                                                   │ MediaMTX path live   │
                                                   └───┬──────────────┬───┘
                                                       │              │
                                     WHEP/WebRTC       │              │ RTSP/TCP
                                                       ▼              ▼
                                            ┌──────────────┐  ┌──────────────────┐
                                            │ TVs, browser │  │ AAC bridge FFmpeg│
                                            │ low latency  │  │ copy video + AAC │
                                            └──────────────┘  └────────┬─────────┘
                                                                       │ RTSP
                                                                       ▼
                                                              ┌──────────────────┐
                                                              │ path live_hls    │
                                                              │ HLS (MPEG-TS)    │
                                                              └────────┬─────────┘
                                                                       │ HTTP :8888
                                                                       ▼
                                                              ┌──────────────────┐
                                                              │ TVs without      │
                                                              │ WebRTC           │
                                                              └──────────────────┘
```

### Why one encode

The compositor is the only H.264 encoder. The HLS path copies those encoded
frames and only re-encodes audio (Opus → AAC), because old HLS players do not
support Opus. This keeps the i5-7300U at roughly one encode plus one audio
transcode instead of two video encodes.

### Why WebRTC first, HLS second

WebRTC gives sub-second latency and is supported by current TV browsers and
Android TV. HLS is the compatibility net: MediaMTX muxes H.264 in MPEG-TS, which
is the variant old TV browsers accept. The viewer prefers hls.js whenever Media
Source Extensions exist (Chrome/Firefox cannot natively demux MPEG-TS even
though `canPlayType()` is optimistic) and uses native HLS only where MSE is
absent (Safari/iOS-like engines).

## Ports

| Port | Protocol | Bind | Purpose |
|---:|---|---|---|
| 8090 | HTTP | LAN | TV viewer, public API, same-origin WHEP |
| 8443 | HTTPS | LAN | Teacher portal, dashboard, CA download, WHIP |
| 8554 | RTSP/TCP | LAN | Phone publish, compositor/bridge transport |
| 1935 | RTMP | LAN | Phone fallback publish |
| 8890 | SRT | LAN | Preferred phone publish on lossy Wi-Fi |
| 8888 | HTTP | LAN | HLS playlist/segments |
| 8889 | HTTP | 127.0.0.1 | MediaMTX WebRTC signalling (proxied by FastAPI) |
| 9997 | HTTP | 127.0.0.1 | MediaMTX control API |
| 8189 | UDP | LAN | WebRTC media |
| 8080 | — | — | Never used; often occupied by unrelated services |

Ports are configurable in `config/classroomcast.toml`; the controller refuses to
start if controller and MediaMTX ports collide.

## Controller lifecycle

1. `app.server` loads config, creates `var/`, generates the PIN, CA and
   server certificate if missing, then starts MediaMTX and the supervisor.
2. Two uvicorn servers share one event loop and one app: HTTP for TVs, HTTPS for
   the teacher. Both share the supervisor and SQLite.
3. Every second the supervisor:
   - restarts MediaMTX if it died (exponential backoff, max 15 s),
   - reads `/v3/paths/list` for readiness/tracks/readers/byte counters,
   - in a live session, computes the desired source set and calls
     `Compositor.ensure()`,
   - expires viewer heartbeats older than 15 s,
   - evaluates adaptive quality,
   - every 10 s re-checks the LAN address and regenerates certificates if it
     changed.
4. The compositor is restarted only when the source signature, profile,
   encoder or composition actually changes. A 1.5 s debounce absorbs the
   transient "video ready, audio track not yet" state when a browser starts
   publishing, preventing an encoder restart and HLS stall.
5. An AAC bridge is supervised independently. If it dies, it is restarted after
   2 s; if the compositor restarts, the bridge is restarted with it.
6. A 12 s stall detector (`frame` progress) restarts a wedged FFmpeg.

## State and recovery

| Failure | Behaviour |
|---|---|
| MediaMTX exits | Supervisor restarts it with backoff; pages keep polling and reconnect |
| Screen publisher disappears | Composition falls back to camera (or stops if none); TVs show "waiting" |
| Camera disappears | Composition falls back to screen; audio falls back to screen/silent |
| Browser publisher connection drops | Teacher page republishes up to 3 times |
| Compositor exits | Restarted on the next tick; HLS bridge follows |
| TV network drops | Player reconnects with backoff; HLS retries manifests |
| LAN IP changes (hotspot restart) | Certs re-issued with the new IP, MediaMTX config regenerated, compositor stopped so it republishes on the new address |
| Controller exits | `launch.sh`/systemd restarts it; PIN and settings survive in `var/` |

## Adaptive quality

The preferred profile is the ceiling. Without viewer heartbeats, adaptation only
uses CPU. With heartbeats it uses average loss, average RTT and CPU:

- downshift after 8 s of loss ≥ 3 %, RTT ≥ 700 ms or CPU ≥ 92 %, with a 22 s
  cooldown;
- upshift after 40 s of loss < 1 %, RTT < 250 ms and CPU < 60 %, never above the
  preferred profile.

Switching profiles restarts the compositor once and keeps audio flowing during
the restart. The defaults are deliberately conservative because the target
machine is a dual-core ultrabook.

## Storage

- `var/pin.txt` — 6-digit admin PIN, mode 0600.
- `var/viewer_pin.txt` — separate 6-digit TV PIN, mode 0600.
- `var/secret.key` — HMAC key for cookies, mode 0600.
- `var/certs/` — local CA and server certificate.
- `var/classroomcast.db` — settings, sessions, events, never media.
- `var/mediamtx.yml` — generated, mode 0600; do not edit by hand.
- `var/logs/` — rotated at 8 MB per file: controller, MediaMTX, compositor,
  bridge.
- Media is never recorded: MediaMTX `record: no`, `playback: no`.

## Extension points

- `stream.encoder = "vaapi" | "x264" | "auto"` for CPU/bandwidth trade-offs.
- `stream.engine = "obs"` is stored but OBS is not launched automatically; the
  FFmpeg compositor is the supported engine. See `docs/OBS.md`.
- Camera pull mode can ingest any RTSP/RTMP/SRT/HTTP URL instead of a phone
  publish.
- Composition, audio source and viewer PIN are runtime settings exposed by the
  dashboard and persisted in SQLite.
