#!/usr/bin/env bash
# Open only the ports a classroom needs, only to private LAN ranges.
# MediaMTX's API (9997) and WebRTC signaling (8889) stay bound to localhost.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="$ROOT/config/classroomcast.toml"

read_cfg() {
  "${PYTHON:-python3}" - "$CONFIG" "$1" <<'PY'
import sys, tomllib
from pathlib import Path
path, key = Path(sys.argv[1]), sys.argv[2]
data = tomllib.loads(path.read_text())
section, name = key.split(".", 1)
print(data.get(section, {}).get(name))
PY
}

HTTP_PORT="$(read_cfg server.http_port 2>/dev/null || echo 8090)"
HTTPS_PORT="$(read_cfg server.https_port 2>/dev/null || echo 8443)"
RTSP_PORT="$(read_cfg mediamtx.rtsp_port 2>/dev/null || echo 8554)"
RTMP_PORT="$(read_cfg mediamtx.rtmp_port 2>/dev/null || echo 1935)"
HLS_PORT="$(read_cfg mediamtx.hls_port 2>/dev/null || echo 8888)"
SRT_PORT="$(read_cfg mediamtx.srt_port 2>/dev/null || echo 8890)"
WEBRTC_UDP="$(read_cfg mediamtx.webrtc_udp_port 2>/dev/null || echo 8189)"

command -v ufw >/dev/null || { echo "ufw is not installed" >&2; exit 1; }

for net in 192.168.0.0/16 10.0.0.0/8 172.16.0.0/12; do
  for port in "$HTTP_PORT" "$HTTPS_PORT" "$RTSP_PORT" "$RTMP_PORT" "$HLS_PORT"; do
    sudo ufw allow from "$net" to any port "$port" proto tcp comment "ClassroomCast $port" >/dev/null
  done
  sudo ufw allow from "$net" to any port "$SRT_PORT" proto udp comment "ClassroomCast SRT" >/dev/null
  sudo ufw allow from "$net" to any port "$WEBRTC_UDP" proto udp comment "ClassroomCast WebRTC" >/dev/null
done
sudo ufw reload >/dev/null || true
echo "ClassroomCast ports allowed on private networks only."
sudo ufw status numbered | sed -n '1,40p'
