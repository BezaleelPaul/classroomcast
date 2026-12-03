# Troubleshooting

Start with the doctor; it checks the same things in the same order:

```bash
./scripts/network-check.sh
./scripts/network-check.sh 192.168.43.22   # also test a TV/phone address
./scripts/launch.sh --status
```

Logs live in `var/logs/` (controller, MediaMTX, compositor, AAC bridge) and are
also visible in the dashboard.

## Nothing loads on the TV

1. Is the controller running? `./scripts/launch.sh --status` or
   `systemctl status classroomcast`.
2. Are the TV and laptop on the **same SSID**, not a guest network?
3. Is client/AP isolation off? See [NETWORK.md](NETWORK.md).
4. Try the laptop's IP, not `classroomcast.local`:
   `http://192.168.1.7:8090/tv`.
5. From another LAN device:
   `curl -m 3 http://192.168.1.7:8090/healthz` → should print `{"ok":true}`.
6. If it works locally but not from the TV, it is a firewall or isolation
   problem (`sudo ufw status`; `./scripts/firewall.sh`).

## TV page loads but never shows video

Check the dashboard **Sources** table:

- `Teacher screen` waiting → the teacher has not shared, or WHIP failed. Check
  the teacher page badge and the browser console.
- `Phone camera` waiting → Larix is not publishing; see [ANDROID.md](ANDROID.md).
- `WebRTC program` waiting → the compositor has no video source or failed to
  start. Read the compositor log; the dashboard preview shows the same failure.
- `TV / HLS` waiting → the AAC bridge is not publishing. It restarts every 2 s;
  if it keeps failing, look for AAC/RTSP errors in `aac_bridge.log`.

Quick probes:

```bash
curl -sS http://127.0.0.1:9997/v3/paths/list | jq -r '.items[]|[.name,.ready,(.tracks|join(","))]|@tsv'
ffmpeg -hide_banner -v error -rtsp_transport tcp -i rtsp://127.0.0.1:8554/live -t 3 -f null -
```

On the TV, append `?mode=hls` to force HLS (`/tv?mode=hls`) or `?mode=webrtc`
to force WebRTC. If HLS works but WebRTC does not, the TV's WebRTC stack or UDP
is blocked; HLS is the fallback and is sufficient for a lesson.

## "This TV needs the classroom PIN"

The teacher enabled **Require PIN for TV viewers**. Enter the viewer PIN shown on the
dashboard, or turn the option off. Remember that this gates the page, not the
underlying HLS segments (see [SECURITY.md](SECURITY.md)).

## "Cannot reach the classroom laptop"

The TV loaded the page but `/api/viewer/config` failed. The controller may have
restarted, or the TV lost the Wi-Fi. The page retries automatically; press
**Reconnect**. If it persists, the laptop IP changed (hotspot restart) — open the
new IP.

## Teacher page cannot capture the screen

- Screen capture requires a **secure context**: `https://…` or `localhost`.
  `http://192.168.1.7:8443` is the correct HTTPS address; do not use the HTTP
  port for the teacher page.
- Use Chrome, Edge or Firefox. Safari on macOS supports `getDisplayMedia` in
  recent versions; older browsers do not.
- On Linux Wayland, Chrome may require the pipewire/xdg-desktop-portal screen
  picker. OBS or another capturer holding the portal can interfere.
- If the picker opens but the preview is black, choose the entire screen rather
  than a single window, and avoid hardware-overlay windows.
- Clicking **Stop sharing** in the browser's own bar ends the track; the portal
  notices and returns to "not sharing". Press **Share screen only** to restart.

## Certificate warning

The local CA is not trusted on that device yet. Install `ca.crt` from
`https://<laptop>:8443/ca.crt` once. Clicking through the warning also works for
screen capture, but the warning returns after every browser restart. If the LAN
IP changed, re-download the CA or use the hostname; the leaf certificate is
re-issued automatically.

## Camera does not appear

- The dashboard shows the exact RTSP/SRT URL and password. Re-copy the whole
  URL; a truncated password is the usual cause.
- Larix must be in **broadcast** mode, not just configured.
- Same SSID and no AP isolation.
- Try SRT (`srt://…:8890?streamid=publish:camera:camera:<pw>`) if RTSP stalls on
  weak Wi-Fi.
- The phone's camera must not be in use by another app.
- Test a pull source with the dashboard **Test** button. A failing test returns
  the FFmpeg error verbatim.

## Video but no audio, or audio but no video

- Dashboard **Audio source** = `auto` prefers the phone microphone; if the phone
  is not publishing, it falls back to screen audio, then silence.
- Choose **Silent** to confirm the rest of the pipeline is healthy.
- If audio is present but video is frozen, the compositor may be stalled; press
  **Restart pipeline**. A 12 s no-frame detector also restarts it.
- If only one TV has no audio, that TV is muted or its browser blocks autoplay;
  press the speaker button / tap the video (the page starts muted by design).

## Stutter or pixelation

1. Lower the profile in the dashboard (High → Balanced → Low).
2. Prefer 2.4 GHz for range if TVs are far; 5 GHz only when close and clean.
3. Move the router/hotspot up and central; keep the laptop on Ethernet if
   possible.
4. Check CPU in the dashboard. On this i5-7300U, High is near the limit,
   especially while the teacher's browser is also capturing.
5. If only HLS TVs stutter, they are more sensitive to segment fetch stalls;
   check the Wi-Fi, not the encoder.
6. Turn off TV energy-saving/auto-off modes.

## Port conflicts

ClassroomCast never uses 8080. If startup fails with "address already in use",
find the process:

```bash
ss -ltnp | grep -E ':(8090|8443|8554|1935|8888|8889|8890|9997)\b'
```

Change the port in `config/classroomcast.toml` (controller) or the MediaMTX
section, then restart. Controller and MediaMTX ports must not collide; the config
loader enforces this.

## MediaMTX will not start

```bash
ls -l bin/mediamtx          # must be executable
bin/mediamtx --version      # expect v1.21.4
tail -50 var/logs/mediamtx.log
```

Common causes: missing binary, `var/mediamtx.yml` unreadable, port conflict, or a
hand-edited generated config. Delete `var/mediamtx.yml` and restart; the
controller regenerates it. **Do not upgrade to v1.22.0** — it crashes on
reordered WebRTC audio packets (see [RESEARCH.md](RESEARCH.md)).

## Controller returns 500 on `/whip`

This was a real bug during development (missing shared HTTP client). Check
`var/logs/server.out` for a traceback. Restart the controller; if it recurs,
capture the traceback and the browser console. The teacher page retries three
times, then asks you to share again.

## HLS returns 302 on the first request

Expected. MediaMTX sets a `cookieCheck` cookie; browsers follow it. On plain HTTP
the cookie is rejected, but MediaMTX appends `?session=<uuid>` and hls.js
follows that. `curl -L` also works. This is not an error.

## Reset without losing settings

```bash
./scripts/launch.sh --stop
rm -f var/mediamtx.yml              # regenerated
rm -f var/certs/server-*.crt var/certs/server.key   # regenerated on start
# full reset (also rotates PIN and loses settings/sessions):
rm -rf var
./scripts/install.sh
```

Keep `var/` to preserve the PIN, camera password, certificates and settings.
Back it up before a full reset if the classroom is already configured.
