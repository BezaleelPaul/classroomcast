# Optional OBS notes (not tested by this build)

The supported compositor is FFmpeg. OBS 32.1.0 was present on the development
laptop, but OBS compositing, automation and headless operation were **not
tested**, so ClassroomCast never launches it. The dashboard's
`stream.engine = "obs"` setting is stored for future/manual use and does not
start OBS.

If you want to try OBS manually:

1. Start the normal controller and MediaMTX (`./scripts/launch.sh`).
2. In OBS, add a **Media Source** for the teacher screen:
   `rtsp://127.0.0.1:8554/teacher_screen` (transport TCP).
3. Add a **Media Source** for the phone:
   `rtsp://127.0.0.1:8554/camera` (transport TCP).
4. Compose the scene (screen full-frame, camera as a corner source).
5. Set OBS Output → Recording is not needed; use **Settings → Stream**:
   - Service: Custom
   - Server: `rtsp://127.0.0.1:8554`
   - Stream key/path: `live` (OBS's custom RTSP output support varies by build;
     if unavailable, use the FFmpeg output or an RTMP path).
6. Disable ClassroomCast's FFmpeg compositor first (stop the class or set the
   engine), otherwise both processes publish to `live` and fight.
7. Keep OBS's encoder at H.264 Main, 2 s keyframes, no B-frames, Opus audio.

Caveats:

- OBS adds a GUI, GPU compositing and its own encoder; RAM/CPU are higher and
  headless recovery is harder.
- OBS's RTSP output is not a first-class feature in every build. RTMP to
  `rtmp://127.0.0.1:1935/live` is more portable, but MediaMTX's `live` path then
  needs an RTMP publisher and the AAC bridge still reads it fine.
- ClassroomCast's adaptive quality restarts *its* FFmpeg compositor; it cannot
  reconfigure a running OBS scene. You would manage quality manually.
- The dashboard preview/status will show `live`/`live_hls` from OBS, but
  compositor statistics come from the FFmpeg process and will be empty.

For a reliable classroom, stay with the default FFmpeg compositor.
