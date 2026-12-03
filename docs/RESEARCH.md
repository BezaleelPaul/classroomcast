# Research notes and version pinning

These notes record what was checked against upstream documentation and what was
verified by experiment on the development laptop. They explain the choices that
are easy to get wrong.

## MediaMTX: pin v1.21.4, never v1.22.0

- Upstream project: <https://github.com/bluenviron/mediamtx>
- v1.21.4 release: <https://github.com/bluenviron/mediamtx/releases/tag/v1.21.4>
- v1.22.0 was released with a regression that **panics when WebRTC audio RTP
  packets are reordered or lost** (tracked as issue #6607). The fix landed after
  the release.

Observed here: v1.22.0 crashed the process during a WHIP publish with audio;
v1.21.4 completed the same publish (HTTP 201), served WHEP and HLS, and stayed
up. The binary in `bin/mediamtx` is v1.21.4. Do not "helpfully" upgrade it
without re-running the live flow and a soak.

Configuration choices:

- `apiAddress: 127.0.0.1:9997` and `webrtcAddress: 127.0.0.1:8889` keep control
  and signalling off the LAN; FastAPI proxies WHIP/WHEP so browsers only talk to
  one origin.
- `playback: no`, `pprof: no`, `moq: no`, `record: no` remove features the
  classroom does not need.
- MediaMTX's internal auth creates a `camera` user that can only publish to the
  `camera` path; `any` from localhost/LAN can read.
- HLS uses `mpegts` for the widest old-TV compatibility. HLS segments are
  transient (`hlsMuxerCloseAfter: 30s`) and nothing is recorded.

### ICE candidate pitfall

MediaMTX v1.21.4 advertised Docker, Tailscale and loopback host candidates in
addition to the Wi-Fi address. When the selected pair was a Docker bridge
address (`172.17/172.18`), the browser connected but **received no RTP** — a
black TV with a "connected" peer. The exclude-list key tried first did not take
effect in this build. The generated config now sets:

```yaml
webrtcIPsFromInterfaces: no
webrtcAdditionalHosts: ["192.168.1.7", "127.0.0.1"]
```

This is regenerated whenever the LAN IP changes. It fixed reproducible black
video for same-host and LAN clients.

## WebRTC codecs: H.264 + Opus, and a second AAC path

- Browsers publishing with WHIP send H.264 (preferred via
  `RTCRtpSender.setCodecPreferences`) and Opus.
- MediaMTX passes Opus to WebRTC viewers.
- Old HLS players do not support Opus, so a second FFmpeg process copies the
  H.264 and transcodes Opus → AAC-LC for `live_hls`.
- The HLS master playlist advertises `avc1.4d4c1f,mp4a.40.2`, which was
  confirmed with `ffprobe` and a successful FFmpeg decode of a downloaded
  segment.

FFmpeg needs `-x264-params repeat-headers=1` (and no B-frames) for the WebRTC
publisher path; without in-band SPS/PPS the browser connected but decoded zero
frames. This was the cause of an early "connected, black screen" bug.

## HLS playback in Chrome vs TV browsers

- MediaMTX serves HLS at `:8888/<path>/index.m3u8`, with a 302 cookie check on
  first request and a `?session=` fallback for plain HTTP.
- Chrome reports a non-empty `canPlayType("application/vnd.apple.mpegurl")` but
  **cannot demux MPEG-TS natively**; using native playback produced
  `DEMUXER_ERROR_COULD_NOT_PARSE`.
- The viewer therefore prefers **hls.js** when Media Source Extensions are
  available, and uses native HLS only where MSE is absent (Safari/iOS-like TV
  engines). hls.js v1.7.4 is vendored at `web/static/hls.min.js`; the classroom
  never loads it from a CDN.
- hls.js `liveSyncDurationCount` is 2 and buffering is 20 s, which started
  playback ~4 s after the WebRTC page in the final benchmark while keeping a
  stable buffer for a TV.

## VA-API on Intel HD 620

Probe commands and result:

```bash
vainfo  # VAProfileH264High: VAEntrypointEncSliceLP
ffmpeg -vaapi_device /dev/dri/renderD128 -f lavfi -i testsrc2=... \
  -vf format=nv12,hwupload -c:v h264_vaapi -rc_mode CBR ...
# Driver does not support CBR RC mode (supported modes: CQP)
```

Only **CQP** works. Consequently `-maxrate`/`-bufsize` are ignored, which is why
the default `auto` encoder is x264 `veryfast`: it honours the profile's network
ceiling. Measurements and the VAAPI comparison are in
[BENCHMARKS.md](BENCHMARKS.md). A future Intel GPU with VBR/CBR support could
change this; do not assume it.

`-vaapi_device /dev/dri/renderD128 -vf format=nv12,hwupload` is the working
upload chain. `scale_vaapi` and hardware overlay were not used because the
software compose path is simpler and fast enough at 720p.

## Browser screen capture and WHIP

- `getDisplayMedia()` requires a secure context. The teacher page is served over
  HTTPS (8443); the TV page is HTTP (8090) because old TVs reject self-signed
  certificates.
- Chrome's WHIP publisher sends a keyframe only after capture starts; the first
  WebRTC viewer may therefore wait a few seconds. The TV page shows "starting"
  and retries rather than falling back to HLS during this window.
- WHEP returns 404 until the compositor has published `live`; the viewer treats
  404/503 as transient and retries WebRTC.
- The FastAPI proxy rewrites MediaMTX's `Location` header to a same-origin path
  so `DELETE` (session teardown) also goes through the controller.

## Phone ingest: Larix Broadcaster

Larix (Softvelum) supports RTSP, RTMP and SRT without an account:
<https://softvelum.com/larix/>. SRT is preferred on weak Wi-Fi because it
retransmits lost packets; RTSP/TCP is the simplest fallback. MediaMTX's SRT
stream ID form is `publish:<path>:<user>:<password>`. See
[ANDROID.md](ANDROID.md).

## Ports

8080 was already occupied by an unrelated Docker/uvicorn service on the
development machine and is never used. The chosen ports avoid common web/dev
ports: 8090/8443 for the controller, 8888/8889/8554/1935/8890/9997 for MediaMTX,
8189/udp for WebRTC media. The config loader rejects collisions.

## Local TLS and mDNS

- A local CA and a leaf certificate with SANs for `classroomcast.local`,
  `localhost`, `127.0.0.1` and the current LAN IPs are generated with OpenSSL.
  The CA key stays in `var/certs/`.
- Avahi publishes `classroomcast.local` via `avahi-publish-address`, restarted
  when the IP changes. mDNS is convenience only; the docs always give the IP
  fallback.
- The TV page is plain HTTP by design. Do not try to force HTTPS on old TVs.

## OBS

OBS 32.1.0 is installed on the development machine and can be used manually as
an alternative compositor, but **it was not tested or automated** by this build.
The supported engine is FFmpeg. See [OBS.md](OBS.md) for the intended manual
setup and its caveats.

## What remains unverified

- Real Sansui TV browsers (HLS, WebRTC, autoplay, remote control).
- Real OPPO/Larix ingest and phone thermal behaviour.
- A real Windows/macOS teacher laptop and its screen-capture permissions.
- Hotspot client isolation, 2.4 GHz interference and multi-TV radio capacity.
- A 60-minute lesson. A 10-minute soak was run on loopback; see
  [BENCHMARKS.md](BENCHMARKS.md).
- OBS compositing.
