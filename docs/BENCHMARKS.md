# Benchmarks and verified behaviour

All numbers below were produced on the development laptop, not on the target
classroom hardware. They are honest measurements of this machine and this code
at the time of the run, with the limitations listed at the end.

## Environment

| Item | Value |
|---|---|
| CPU | Intel Core i5-7300U (2 cores / 4 threads) |
| GPU | Intel HD Graphics 620, VA-API H.264 encode (`VAProfileH264High: VAEntrypointEncSliceLP`) |
| RAM | 7.6 GiB usable |
| OS | Ubuntu 26.04 |
| Kernel / desktop | Linux, Wayland session available |
| FFmpeg | 8.0.1-3ubuntu2 |
| MediaMTX | v1.21.4 (pinned; v1.22.0 rejected) |
| Python | 3.14.4, FastAPI 0.138, uvicorn 0.40, httpx 0.28, psutil 7.2 |
| Browser | Google Chrome (headless) for automated publisher/viewers |

## Method

`scripts/benchmark.py` drives `tests/live_flow.py` for each profile:

1. Headless Chrome logs in with the PIN and publishes a synthetic **1280x720**
   teacher screen over WHIP, exactly like the teacher page (canvas + oscillator).
2. A separate synthetic camera publishes H.264 + AAC to the `camera` path. This
   stands in for Larix on the phone.
3. The controller starts a session. Both a WebRTC TV page and an HLS TV page are
   opened in the same headless Chrome. **WebRTC ready** is the time from session
   start until the WebRTC page has decoded >1 s of video; **HLS ready** is the
   same for the HLS page.
4. For 20 s the harness samples whole-machine CPU, per-process CPU/RSS, the
   measured programme bitrate (MediaMTX `bytesReceived` deltas) and the
   browsers' own reception stats.

The bitrate figure is the actual composed programme, measured on the laptop, not
the configured target. The synthetic scene is deliberately easy (flat colour,
large text, low motion); a camera pointed at a moving classroom or a video will
consume more of the maxrate. Two decoders and the synthetic camera encoder run
on the same CPU, so **whole-machine CPU overstates what the classroom laptop
itself will spend** when only the compositor, bridge and MediaMTX run.

## Results — default encoder (x264 veryfast, `auto`)

Run `benchmarks/benchmark-20261203-115528.json`.

| Profile | WebRTC ready | HLS ready | Programme bitrate | Whole-machine CPU | Peak child RSS |
|---|---:|---:|---:|---:|---:|
| low (540p25) | 6.59 s | 10.68 s | 1.33 Mbps avg / 1.85 max | 71.3% | 132 MB |
| balanced (720p30) | 6.63 s | 10.71 s | 2.05 Mbps avg / 3.27 max | 79.4% | 152 MB |
| high (1080p30) | 9.15 s | 11.23 s | 2.13 Mbps avg / 3.96 max | 92.9% | 216 MB |

Per-process CPU (100% = one core) from the same run:

| Profile | compositor | MediaMTX | AAC bridge |
|---|---:|---:|---:|
| low | 41.1% avg (61 max) | 8.9% | 5.3% |
| balanced | 61.1% avg (82 max) | 10.2% | 5.8% |
| high | 84.0% avg (137 max) | 8.7% | 5.3% |

Reception quality in the same run:

| Profile | WebRTC decoded FPS | WebRTC packet loss | HLS glass-to-glass latency |
|---|---:|---:|---:|
| low | 25.2 | 0.00% | ~2.27 s |
| balanced | 30.2 | 0.00% | ~2.30 s |
| high | 24.9 (decoder saturated on this test machine) | 0.00% | ~2.50 s |

Interpretation:

- Low and balanced hold their frame rate with plenty of headroom. Balanced is
  the default for good reason.
- High encodes, but the additional 1080p decode in the test browser drops the
  observer to ~25 FPS and whole-machine CPU reaches ~93%. On the target laptop
  the teacher's own browser also captures/encodes the screen, so **treat High as
  "try it, and let adaptive quality downshift"**, not a guarantee.
- HLS startup is ~4 s slower than WebRTC because MediaMTX must publish a few
  one-second segments before hls.js starts. The TV only pays this once.
- HLS runs ~2.3 s behind live by design (three-segment buffer); this is normal
  and is the price of compatibility with old TV browsers.

## Results — VA-API comparison (balanced, `encoder = "vaapi"`)

Run `benchmarks/benchmark-20261203-115750.json` (balanced only).

| Metric | VA-API | x264 |
|---|---:|---:|
| Programme bitrate on the easy synthetic scene | 0.64 Mbps avg / 0.88 max | 2.05 Mbps avg / 3.27 max |
| Whole-machine CPU | 66.6% | 79.4% |
| Peak child RSS | 117 MB | 152 MB |
| WebRTC ready | 4.6 s | 4.6–6.6 s |
| HLS ready | 20.8 s (bridge restarted during warm-up in this run) | 10.7 s |

Separate 10-second encoder probes with moving `testsrc2` content:

| Encoder | Setting | Result |
|---|---|---:|
| VA-API | CQP 23, 720p30 | 4.82 Mbps |
| VA-API | CQP 23 + `-maxrate 2800k` | 4.82 Mbps (**maxrate ignored**) |
| VA-API | CQP 27, 720p30 | 3.47 Mbps |
| x264 | veryfast, `-b:v 2800k -maxrate 3219k` | 2.82 Mbps |

This is why `auto` chooses x264: the Intel driver exposes **only CQP**
(`Driver does not support CBR/VBR/ICQ RC mode (supported modes: CQP)`), so it
cannot honour the profile's network ceiling. VA-API is still useful on a weaker
CPU; set `encoder = "vaapi"` in `config/classroomcast.toml` and accept
content-dependent bandwidth.

## Other verified behaviour

These were exercised during development, not inferred:

- MediaMTX v1.21.4 accepted WHIP publishing from Chrome (HTTP 201) and did not
  crash; v1.22.0 panicked on reordered audio RTP in the same test and was
  replaced.
- MediaMTX paths observed with real tracks: `teacher_screen` H264+Opus,
  `camera` H264+MPEG-4 Audio, `live` H264+Opus, `live_hls` H264+MPEG-4 Audio.
- HLS playlist and segments downloaded over plain HTTP from the LAN address;
  `ffprobe` showed H.264 Main 1280x720 + AAC-LC and `ffmpeg` decoded a segment
  without errors.
- Chrome could not demux MediaMTX's MPEG-TS HLS natively even though
  `canPlayType()` returned a value; the viewer now prefers hls.js whenever MSE
  is available and only uses native HLS on Safari-like browsers.
- The first WebRTC attempt after a session starts correctly retries (HTTP 404
  from WHEP while the programme path is warming up) instead of falling back to
  HLS and waiting 20 s.
- The composer correctly switched between screen+camera, screen-only,
  camera-only, mixed audio and silent audio plans; the filter graph uses the
  real FFmpeg input indices.
- 47 pytest unit/API tests pass. They cover config validation, PIN/cookie
  security, rate limiting, filter graphs, encoder arguments, the generated
  MediaMTX config, the LAN guard and the control API.

## Ten-minute soak (balanced, two viewers)

Command: `python3 tests/live_flow.py --duration 600 --profile balanced`.
Raw data: `benchmarks/soak-20261203-1200.json` (559 one-second samples, all
reported `state = live`).

| Metric | Result |
|---|---|
| WebRTC / HLS first frame | 7.1 s / 17.3 s (this run) |
| Programme bitrate | 1.73 Mbps avg, 2.94 max, 2.66 p95 |
| Compositor fps | 28.3 avg (25.0 min, 30.7 max) |
| WebRTC decoded fps | 30.0 avg (17.3 min) |
| WebRTC packet loss | 0.00% maximum |
| HLS latency | 4.26 s avg, 4.52 s max |
| Whole-machine CPU | 78.4% avg, 94.5% p95 (includes the test harness) |
| Compositor CPU | 56.9% avg, 82.9% max (one core = 100%) |
| Peak child RSS | 166 MB (compositor) |

No player disconnect, no compositor restart and no frame stall was recorded.
The teacher, phone and TVs were simulated on one machine; this is a stability
test of the software, not a radio test.

## What these benchmarks do not prove

- Real Sansui TV decoding, browser HLS behaviour, remote-control usability or
  autoplay policy.
- Real OPPO/Larix camera ingest, phone thermal throttling or Wi-Fi upload.
- Real Windows/macOS screen capture, display scaling or system audio.
- Radio behaviour, packet loss, jitter, client isolation, or 2+ TVs over the
  air. All viewers here were loopback on one machine.
- A 60-minute lesson. The 10-minute loopback soak above passed; a full lesson
  with real clients still needs the classroom checklist.
- OBS compositing. OBS is optional and was not started by this build.

Do not present the numbers above as a promise for a specific classroom. Run
`scripts/network-check.sh`, then repeat `tests/live_flow.py` and a 10-minute
soak in the actual room before relying on it.

Scaler/source-encode quality tests are in [QUALITY.md](QUALITY.md) and
`benchmarks/quality/`.
