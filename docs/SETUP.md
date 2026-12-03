# First-time setup: network, TVs, phone and laptops

This is the practical order that avoids most classroom failures. Do it once in
the room, then use the shorter [classroom checklist](CLASSROOM-CHECKLIST.md)
before each lesson.

## What you need

- The classroom laptop (Ubuntu, runs ClassroomCast).
- The teacher laptop (Windows/macOS/Linux, shares the screen).
- The OPPO phone (camera + microphone with Larix Broadcaster).
- Two Sansui smart TVs.
- A private Wi-Fi network: a small router with no internet, the OPPO hotspot, or
  the classroom laptop's hotspot. A dedicated router is the most reliable.
- Optional but strongly recommended: one Ethernet cable from the classroom
  laptop to the router.

No internet, mobile data, accounts or HDMI cables between computers are needed.

## 1. Choose the Wi-Fi

| Option | Best for | Notes |
|---|---|---|
| **Dedicated router, WAN unplugged** | two TVs + phone in a real room | Most stable. Disable AP/client isolation and guest network. |
| **OPPO phone hotspot** | quickest setup, no router | Turn mobile data off; plug the phone into power; disable hotspot sleep/battery saver. |
| **Classroom laptop hotspot** | no router and phone hotspot is weak | Check `iw list` for AP mode. The laptop does AP + encoding, so expect more CPU. |

Recommended router/AP settings:

| Setting | Value |
|---|---|
| SSID | `ClassroomCast` (or any name; avoid a guest SSID) |
| Security | WPA2-PSK / AES (WPA2/WPA3 mixed only if every TV connects) |
| 2.4 GHz | Channel 1, 6 or 11; 20 MHz width |
| 5 GHz | Channel 36–48 or 149–161; 40 or 80 MHz |
| Client / AP isolation | **Off** (this is the most common failure) |
| Guest network | Off, or do not use it for the class |
| Internet | Not required; unplug WAN to guarantee offline operation |
| DHCP | Normal pool, long lease; reserve the classroom laptop's address |
| Band steering | Disable if TVs drop; use separate 2.4/5 SSIDs |
| WPA3-only | Avoid on old TVs |

Use **5 GHz** if every TV and laptop supports it and the room is small. Use
**2.4 GHz** for range and old TVs. A good compromise is separate SSIDs:
`ClassroomCast-5G` for the laptops/phone and `ClassroomCast-2G` for the TVs.

### Reserve the classroom laptop's IP

The TV bookmarks point at the laptop's address. Give the classroom laptop a DHCP
reservation (by MAC address) in the router, for example `192.168.1.50`. If you
cannot reserve it, expect to update the TV URL when the hotspot restarts.

### Phone hotspot

1. Turn **mobile data off**.
2. Enable **Personal hotspot**; set a password.
3. Prefer 2.4 GHz if the TVs are old/far; 5 GHz if all support it.
4. Turn off **AP isolation** if the hotspot exposes it.
5. Keep the phone on the charger. Disable battery optimisation for the hotspot
   and for Larix.
6. Connect the classroom laptop, teacher laptop and both TVs to it.

### Classroom laptop hotspot (fallback)

```bash
nmcli device wifi hotspot ifname wlp2s0 ssid ClassroomCast password 'choose-a-password'
iw list | grep -A3 "Supported interface modes"   # must include AP
```

Do **not** enable Internet connection sharing. The laptop becomes the AP; the
teacher laptop, phone and TVs connect to it. This costs CPU and can reduce Wi-Fi
range compared with a router.

## 2. Classroom laptop

```bash
cd classroomcast
./scripts/install.sh              # once
./scripts/launch.sh               # leave this terminal open
```

The launcher prints the teacher URL, TV URL and PIN. In another terminal:

```bash
./scripts/network-check.sh
sudo ./scripts/firewall.sh        # private LAN ports only
```

Keep the laptop on power, disable suspend/lid sleep, and turn off Wi-Fi power
saving if it is on Wi-Fi:

```bash
iw dev wlp2s0 set power_save off
```

If the laptop is wired to the router and the router provides Wi-Fi to the TVs,
that is the best topology: the compositor does not compete for Wi-Fi airtime.

## 3. Teacher laptop

1. Connect to the same SSID.
2. Open `https://<classroom-laptop-ip>:8443/teacher` (or
   `https://classroomcast.local:8443/teacher` if mDNS works).
3. Install the CA once from `https://<classroom-laptop-ip>:8443/ca.crt` so the
   certificate warning disappears.
4. Press **Go live**, allow screen sharing, and choose **Entire Screen**.
5. On macOS, allow Screen Recording for the browser in System Settings.
6. Disable VPNs; they can route LAN traffic away.
7. Disable sleep, keep the charger connected, and use 100–125% display scaling.
8. If the browser offers **Share system audio**, enable it only if you need
   computer sound; otherwise the phone microphone is the programme audio.

## 4. OPPO phone camera

Full detail: [ANDROID.md](ANDROID.md).

1. Install **Larix Broadcaster** (free) before going offline.
2. Connect the phone to the same SSID; mobile data can stay off.
3. Open the dashboard/teacher page and copy the RTSP or SRT camera URL.
4. In Larix: new connection → paste URL (or host/port/path/username/password) →
   start broadcast.
5. Use 1280x720, 30 fps, 1500–2500 kbps, 2 s keyframes, hardware encoder.
6. Disable battery optimisation for Larix; keep the phone on a stand and on
   power; lock exposure/focus if it hunts.
7. Dashboard **Phone camera** should turn `ready` within a few seconds.

SRT is more resilient on weak Wi-Fi; RTSP/TCP is the simplest fallback.

## 5. The two TVs

### If the TV has a browser (most common)

1. Settings → Network → connect to the classroom SSID.
2. Note the TV's IP (useful for `network-check.sh <tv-ip>`), though the viewer
   URL uses the laptop's IP.
3. Open the TV browser and go to:

   ```
   http://<classroom-laptop-ip>:8090/tv
   ```

4. Bookmark it or set it as the browser homepage/start page.
5. Start the class on the laptop. The TV shows “Waiting for the class to start”
   and starts automatically. If the teacher enabled a viewer PIN, enter the
   **viewer PIN** shown on the dashboard.
6. The page starts muted. Press **Sound on** (or tap the video) with the remote.
7. Use the page's **Fullscreen** button or the TV browser's fullscreen control.
8. Disable the TV's screensaver, eco mode, auto power-off and “shop mode”.
9. Repeat on the second TV with the same URL. There is no pairing and no limit;
   each TV pulls its own stream.

If playback fails:

- Try `http://<laptop-ip>:8090/tv?mode=hls` to force HLS.
- Try `?mode=webrtc` to force WebRTC.
- If the browser loads the page but cannot decode, use VLC (below).

### If the TV has no usable browser

Options, in order:

1. **Install a TV browser** from the TV's app store if available (TV Bro,
   Puffin TV Browser, or the built-in “Internet” app). Then use the URL above.
2. **Use VLC for Android TV** (or another network media player) and open the
   direct HLS stream:

   ```
   http://<classroom-laptop-ip>:8888/live_hls/index.m3u8
   ```

   This bypasses the viewer page, so there is no PIN gate and no dashboard
   heartbeat, but it plays on many old TVs. Use it only when the browser path
   fails.
3. **Android TV box / Fire TV** if one is already available. Install a browser
   or VLC and use the same URLs. This is extra hardware, so it is not part of the
   zero-budget baseline.
4. If the TV has neither a browser nor a media-player app and cannot install
   one, it cannot run ClassroomCast without an external player. Be honest about
   this rather than promising it will work.

### TV browser tips

- Old TV browsers often lack WebRTC. The page automatically falls back to HLS;
  forcing `?mode=hls` avoids the WebRTC wait.
- Some TV browsers have no MSE and no native HLS; VLC is then the answer.
- TV remote focus can be awkward. The page's buttons are reachable with the
  D-pad; pressing OK on the video toggles sound.
- Keep the TV browser tab in the foreground; background tabs may be throttled.
- Do not use the TV's “Cast”/“Screen Mirroring” for this; it adds latency and
  usually bypasses the composed programme.

## 6. First test order

Do this before a real lesson:

1. **Network only**: `network-check.sh` ready; both TVs load the page and show
   “waiting”.
2. **Camera only**: start Larix, start the class from the dashboard, confirm both
   TVs show the camera (no screen share yet).
3. **Screen + camera**: share the teacher screen, confirm PiP and audio.
4. **Two TVs together** for 10 minutes; watch dashboard CPU/loss.
5. **Stop/start** the class and the phone broadcast; confirm both recover.
6. **Disconnect the internet/WAN** and repeat step 3 to prove offline operation.
7. If a TV stutters, drop to Balanced/Low, move the router, or switch that TV to
   HLS/VLC before blaming the laptop.

## Bandwidth rule of thumb

```
total ≈ teacher source (0.5–4 Mbps) + phone (1.5–2.5 Mbps)
       + TVs × programme bitrate (1.2–3.5 Mbps each)
```

Two TVs at Balanced plus phone and source is roughly 10–17 Mbps of Wi-Fi
traffic. That is fine on 5 GHz and usually fine on a clean 2.4 GHz channel, but
not on a congested channel or a guest network with isolation.

## Common mistakes

| Mistake | Result |
|---|---|
| TVs on a guest SSID | Clients isolated; TV cannot reach the laptop |
| AP/client isolation on | Same symptom: page times out |
| Phone on mobile data only | Camera never reaches the laptop |
| Classroom laptop on a different SSID | TVs cannot reach it |
| VPN on the teacher laptop | Screen publish fails or stalls |
| TV browser backgrounded | Playback throttled/frozen |
| High profile on weak 2.4 GHz | Stutter; use Balanced/Low |
| Screen share at 4K | Wasted CPU/bandwidth; cap at 1080p |
| No DHCP reservation | TV bookmark breaks after hotspot restart |
| Larix battery optimisation | Android kills the camera mid-lesson |

## After setup

- [Classroom checklist](CLASSROOM-CHECKLIST.md)
- [Network details](NETWORK.md)
- [Android/Larix details](ANDROID.md)
- [Troubleshooting](TROUBLESHOOTING.md)
