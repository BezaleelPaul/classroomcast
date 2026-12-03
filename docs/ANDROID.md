# Android / OPPO camera with Larix Broadcaster

The phone is a camera and microphone, not a viewer. **Larix Broadcaster** is
free, has no account requirement and supports RTSP, RTMP and SRT. Install it
from Google Play on the OPPO phone. If Play Store is unavailable, use the
official Larix APK from Softvelum; avoid random APK mirrors.

## 1. Get the ingest URL

Open the teacher or dashboard page on the classroom laptop and copy the camera
URL. It looks like:

```
rtsp://camera:<password>@192.168.1.7:8554/camera
rtmp://camera:<password>@192.168.1.7:1935/camera
srt://192.168.1.7:8890?streamid=publish:camera:camera:<password>
```

The password is generated once and stored in `var/camera_password.txt`. The
`camera` user can only publish to the `camera` path; it cannot read the
programme or control MediaMTX.

## 2. Add the connection in Larix

1. Open Larix → **Settings (gear) → Connections → New connection**.
2. Choose **RTSP** (simplest) or **SRT** (better on weak Wi-Fi).
3. Enter the URL exactly, or split it into the fields Larix shows:
   - RTSP: host `192.168.1.7`, port `8554`, path `camera`, username `camera`,
     password from the dashboard.
   - SRT: host `192.168.1.7`, port `8890`, stream ID
     `publish:camera:camera:<password>`, mode **Caller**.
4. Save and return to the main screen. The connection appears in the list.
5. Press the red record/broadcast button and allow camera + microphone access.

Within a couple of seconds the dashboard's **Phone camera** source changes from
`waiting` to `ready`, and the programme switches to picture-in-picture if the
teacher's screen is also live.

## 3. Recommended Larix video settings

| Setting | Value | Why |
|---|---|---|
| Resolution | 1280x720 | matches Balanced; 1080p phone video is wasted after PiP |
| Frame rate | 30 | enough for a classroom; use 25 to save battery |
| Video bitrate | 1500–2500 kbps | smooth on 2.4 GHz; the compositor re-encodes anyway |
| Keyframe interval | 2 s | faster recovery and HLS segment alignment |
| Encoder | hardware | lower phone heat and battery drain |
| Orientation | lock landscape or portrait as needed | avoid mid-lesson rotation |
| Audio | 48 kHz, mono or stereo, AAC/Opus | 64–96 kbps is plenty for speech |
| Auto focus / exposure | lock if the camera hunts | avoids brightness pumping |

Do not use 4K: the compositor scales the camera to a 200 px-high PiP, and the
phone will heat up for no visible benefit.

## 4. Keep the phone usable

- Turn on **Stay awake while charging** or set screen timeout to 30 minutes.
  Larix usually keeps the camera alive with the screen off, but some OPPO builds
  aggressively kill background apps.
- Disable battery optimisation for Larix: **Settings → Battery → App battery
  management → Larix → Don't optimise / Allow background activity**.
- Remove the case if the phone gets hot; sustained camera + Wi-Fi at 720p is
  light, but direct sun is not.
- Use a simple tripod or stand. Handheld camera work is distracting on a TV.
- Position the phone to see the board/teacher, not the projector screen; the
  teacher's screen is already shared digitally.

## 5. Audio

The phone microphone is the default programme audio when it is publishing
(`auto` prefers camera audio). If the teacher's shared screen also carries
system audio, choose **Mix both** or **Phone microphone** in the dashboard.
For a large room, a wired lavalier into the phone gives a much better result
than the built-in mic.

Echo: if the phone is near the TV speakers, you will create a feedback loop.
Keep the phone away from the TVs, or mute the TV and rely on the room's sound
system.

## 6. Troubleshooting the phone

| Symptom | Check |
|---|---|
| Larix says connection refused | Same SSID? AP isolation off? Use the laptop's LAN IP, not `classroomcast.local` |
| Authentication failed | Re-copy the full URL; the password contains URL-safe characters |
| Camera `ready` but no picture | Another app is using the camera; close it, then restart the broadcast |
| Stutters on 2.4 GHz | Lower Larix bitrate to 1200–1500 kbps, move closer, use SRT |
| Phone sleeps mid-lesson | Battery optimisation and screen timeout settings above |
| Audio missing | Allow microphone permission; check the dashboard audio source |

## 7. Alternative: pull from another camera

Instead of a phone publish, put an RTSP URL in **Camera source** on the
dashboard (for example an IP camera or another app's RTSP server). MediaMTX
pulls it. Test with the **Test** button first. Pull mode is also useful for a
USB webcam exposed by a small RTSP server, but a direct USB camera cannot be
read by the laptop unless it is exposed this way.
