# Classroom acceptance checklist

Use this in the real room before relying on ClassroomCast for a lesson. The
development laptop passed the automated parts; the boxes marked **(hardware)**
need the actual TV, phone and teacher device.

## One-time setup

- [ ] `./scripts/install.sh` completes without errors.
- [ ] `./scripts/network-check.sh` reports ready.
- [ ] `bin/mediamtx --version` prints v1.21.4.
- [ ] Teacher laptop can open `https://<laptop-ip>:8443/teacher`.
- [ ] CA installed on the teacher laptop (warning gone).
- [ ] Phone has Larix and the RTSP/SRT URL saved.
- [ ] Each TV can open `http://<laptop-ip>:8090/tv`.
- [ ] Dashboard shows the correct LAN address and certificate expiry.
- [ ] Firewall allows the private LAN only (`sudo ufw status`).
- [ ] `var/` is writable and not world-readable.

## Before each class (5 minutes)

- [ ] Hotspot/router on; **client isolation off**; no internet needed.
- [ ] Classroom laptop, teacher laptop, phone and all TVs on the same SSID.
- [ ] `./scripts/launch.sh` running (or `systemctl status classroomcast`).
- [ ] Doctor ready; note any warnings.
- [ ] Dashboard → **Run diagnostics**: ports open, Wi-Fi signal, Avahi.
- [ ] TV pages load and show "Waiting for the class to start".
- [ ] Phone Larix ready, camera preview visible, battery > 40%.
- [ ] Teacher laptop display sleep disabled for the lesson.
- [ ] TV volume/mute and eco/auto-off settings checked.

## Start of class

- [ ] Press **Go live** on the teacher page; allow screen sharing.
- [ ] Dashboard: `Teacher screen` = ready, `WebRTC program` = ready.
- [ ] Start Larix; dashboard: `Phone camera` = ready.
- [ ] Programme preview shows screen + camera PiP.
- [ ] At least one TV shows video within ~15 s (WebRTC) or ~20 s (HLS).
- [ ] Audio is audible on a TV; **Mix both**/phone mic chosen if needed.
- [ ] Each additional TV checked individually.
- [ ] Note the profile: Balanced recommended; High only if the room/radio
      proves it.

## During class

- [ ] Keep the launcher terminal or systemd service alive.
- [ ] Watch dashboard CPU: sustained > 90% → drop a profile.
- [ ] Watch viewer RTT/loss: sustained loss → move router/phone, drop profile.
- [ ] If a TV freezes: press **Reconnect** on that TV; it retries anyway.
- [ ] If the phone drops: Larix reconnects; composition falls back to screen.
- [ ] If the teacher stops sharing: composition falls back to camera; share
      again when ready.
- [ ] Do not open the dashboard on a device that cannot reach the LAN.

## Recovery drills (do once, before relying on it)

- [ ] Press **Restart pipeline**; video returns within ~15 s.
- [ ] Stop and restart the phone broadcast; camera returns without restarting
      the class.
- [ ] Stop sharing in the browser's own bar; portal notices; share again.
- [ ] Unplug/replug the TV network cable or toggle Wi-Fi; TV reconnects.
- [ ] Restart the controller (`./scripts/launch.sh --stop` then launch) and
      confirm the PIN/settings/certificates survive.
- [ ] (Optional) Change the hotspot subnet; confirm the dashboard address
      updates and the TVs are pointed at the new IP.

## End of class

- [ ] Press **Stop class**; dashboard returns to idle.
- [ ] Stop Larix.
- [ ] Close/stop the TV pages if the TVs are shared with other classes.
- [ ] `./scripts/launch.sh --stop` or leave systemd running, as preferred.
- [ ] No recording exists (`var/` contains no media files).

## Acceptance criteria

A classroom is accepted when all of these hold for **two TVs simultaneously**
for **at least 10 minutes**:

- [ ] Both TVs play the composed programme with acceptable audio/video sync.
- [ ] No manual intervention is needed after the first connection.
- [ ] Dashboard CPU stays below ~90% at the chosen profile.
- [ ] No viewer reports sustained loss > 3% or repeated stalls.
- [ ] Screen share stop/start and phone stop/start recover without a controller
      restart.
- [ ] Stopping the class closes the stream on both TVs (they show "waiting").
- [ ] The laptop has no internet and the lesson still works.

Record the room, TV models, phone model, profile, CPU, and any warnings in
`benchmarks/` or the school's log. If a criterion fails, do not claim the setup
is validated; fix it or document the workaround.

## Known limits to state honestly

- High (1080p) was near the CPU limit of this i5-7300U when tested with two
  local decoders; the teacher's browser adds load. Prefer Balanced.
- HLS is ~2–3 s behind live; WebRTC is near-live. This is expected.
- The HLS URL is readable by other LAN devices; the viewer PIN is a UI gate, not
  encryption.
- Real TV/phone/hotspot behaviour was not available during development. The
  automated tests and benchmarks cover the laptop side only.
