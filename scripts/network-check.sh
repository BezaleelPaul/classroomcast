#!/usr/bin/env bash
# Classroom network doctor. Run on the classroom laptop before the first class
# and whenever a TV or phone cannot connect.
#
#   ./scripts/network-check.sh              basic checks
#   ./scripts/network-check.sh 192.168.43.22  also test a phone/TV address
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-python3}"
TARGET="${1:-}"
FAIL=0
WARN=0

ok()   { printf '  \033[32m[ok]\033[0m   %s\n' "$*"; }
warn() { printf '  \033[33m[warn]\033[0m %s\n' "$*"; WARN=$((WARN+1)); }
bad()  { printf '  \033[31m[fail]\033[0m %s\n' "$*"; FAIL=$((FAIL+1)); }
hdr()  { printf '\n%s\n' "$*"; }

port_open() {
  ss -ltnH 2>/dev/null | awk '{print $4}' | grep -Eq "[:.]$1$"
}

port_open_udp() {
  ss -lunH 2>/dev/null | awk '{print $4}' | grep -Eq "[:.]$1$"
}

hdr "Host and address"
HOST="$(hostname)"
IP="$("$PYTHON" - <<'PY' 2>/dev/null || true
import sys
sys.path.insert(0, ".")
try:
    from app.util import primary_lan_ip
    print(primary_lan_ip())
except Exception:
    print("")
PY
)"
[[ -n "$IP" ]] || IP="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}' | head -1)"
DNS_NAME="$("$PYTHON" - <<'PY' 2>/dev/null || true
import sys
sys.path.insert(0, ".")
try:
    from app.config import load_config
    print(load_config().server.hostname)
except Exception:
    print("classroomcast.local")
PY
)"
ok "hostname: $HOST"
if [[ -n "$IP" && "$IP" != "127.0.0.1" ]]; then
  ok "LAN address: $IP"
else
  bad "no private LAN address; connect to the classroom Wi-Fi/hotspot"
fi
GW="$(ip -4 route show default 2>/dev/null | awk '{print $3; exit}')"
[[ -n "$GW" ]] && ok "default gateway: $GW" || warn "no default route (fine on an isolated hotspot, bad on a router LAN)"

hdr "Wi-Fi link"
if command -v iw >/dev/null; then
  IW="$(iw dev 2>/dev/null | awk '/Interface/{iface=$2} /ssid/{ssid=$0} /signal/{print iface" | "ssid" | "$0}')"
  if [[ -n "$IW" ]]; then
    ok "$(echo "$IW" | head -1 | sed 's/^[[:space:]]*//')"
    SIG="$(echo "$IW" | head -1 | grep -oE 'signal: -?[0-9]+' | awk '{print $2}')"
    if [[ -n "$SIG" ]]; then
      if (( SIG <= -75 )); then
        warn "signal ${SIG} dBm is weak; move the laptop or hotspot closer"
      else
        ok "signal ${SIG} dBm"
      fi
    fi
  else
    warn "not on Wi-Fi (Ethernet is fine; the phones/TVs still need the same LAN)"
  fi
else
  warn "iw not installed; skipping signal check"
fi

hdr "Reachability"
if [[ -n "$GW" ]] && ping -c 2 -W 2 "$GW" >/dev/null 2>&1; then
  ok "gateway replies to ping"
elif [[ -n "$GW" ]]; then
  warn "gateway does not reply to ping (may still route traffic)"
fi
if [[ -n "$TARGET" ]]; then
  if ping -c 3 -W 2 "$TARGET" >/dev/null 2>&1; then
    ok "$TARGET replies to ping"
  else
    bad "$TARGET does not reply; check AP/client isolation and that the device is awake"
  fi
fi
if getent hosts "$DNS_NAME" >/dev/null 2>&1; then
  ok "$DNS_NAME resolves: $(getent hosts "$DNS_NAME" | awk '{print $1}' | head -1)"
else
  warn "$DNS_NAME does not resolve; use the IP address, or start the mDNS unit"
fi

hdr "Ports"
eval "$("$PYTHON" - <<'PY'
import shlex, tomllib
from pathlib import Path
try:
    data = tomllib.loads(Path("config/classroomcast.toml").read_text())
except Exception:
    data = {}
def get(section, key, default):
    return int(data.get(section, {}).get(key, default))
print("HTTP_PORT=%d" % get("server", "http_port", 8090))
print("HTTPS_PORT=%d" % get("server", "https_port", 8443))
print("RTSP_PORT=%d" % get("mediamtx", "rtsp_port", 8554))
print("RTMP_PORT=%d" % get("mediamtx", "rtmp_port", 1935))
print("HLS_PORT=%d" % get("mediamtx", "hls_port", 8888))
print("SRT_PORT=%d" % get("mediamtx", "srt_port", 8890))
print("WEBRTC_PORT=%d" % get("mediamtx", "webrtc_port", 8889))
print("API_PORT=%d" % get("mediamtx", "api_port", 9997))
print("WEBRTC_UDP=%d" % get("mediamtx", "webrtc_udp_port", 8189))
PY
)"

declare -A PORTS=(
  ["controller HTTP (TV)"]="$HTTP_PORT"
  ["controller HTTPS (teacher)"]="$HTTPS_PORT"
  ["RTSP ingest/compose"]="$RTSP_PORT"
  ["RTMP ingest"]="$RTMP_PORT"
  ["HLS for TVs"]="$HLS_PORT"
)
for label in "${!PORTS[@]}"; do
  p="${PORTS[$label]}"
  if port_open "$p"; then ok "$label :$p listening"; else bad "$label :$p not listening (is ClassroomCast running?)"; fi
done
if port_open_udp "$SRT_PORT"; then ok "SRT ingest :$SRT_PORT/udp listening"; else bad "SRT ingest :$SRT_PORT/udp not listening"; fi
if port_open_udp "$WEBRTC_UDP"; then ok "WebRTC media :$WEBRTC_UDP/udp listening"; else warn "WebRTC media :$WEBRTC_UDP/udp not listening"; fi
port_open "$WEBRTC_PORT" && ok "WebRTC signaling :$WEBRTC_PORT localhost only" || warn "WebRTC signaling :$WEBRTC_PORT not listening"
port_open "$API_PORT" && ok "MediaMTX API :$API_PORT localhost only" || warn "MediaMTX API :$API_PORT not listening"
port_open 8080 && warn "something else is using :8080 (ClassroomCast does not need it)"

hdr "Services"
if pgrep -x mediamtx >/dev/null || pgrep -f 'bin/mediamtx' >/dev/null; then
  ok "MediaMTX process running"
else
  bad "MediaMTX is not running"
fi
if pgrep -f 'app.server' >/dev/null; then
  ok "ClassroomCast controller running"
else
  bad "ClassroomCast controller is not running (./scripts/launch.sh)"
fi
if systemctl is-active --quiet avahi-daemon 2>/dev/null; then
  ok "Avahi/mDNS active"
else
  warn "Avahi not active; TV/teacher must use the IP address"
fi
if command -v ufw >/dev/null; then
  STATE="$(sudo -n ufw status 2>/dev/null | head -1 || true)"
  if [[ "$STATE" == *active* ]]; then
    ok "ufw active (allowed ports are limited to private LAN ranges)"
  else
    warn "ufw inactive or status needs sudo; no firewall blocking expected"
  fi
fi

hdr "Media pipeline"
if curl -fsS --max-time 3 http://127.0.0.1:9997/v3/paths/list >/tmp/cc-paths.json 2>/dev/null; then
  "$PYTHON" - <<'PY'
import json
try:
    data = json.load(open("/tmp/cc-paths.json"))
except Exception:
    raise SystemExit(0)
ready = [p["name"] for p in data.get("items", []) if p.get("ready")]
if ready:
    print("  [ok]   ready MediaMTX paths: " + ", ".join(sorted(ready)))
else:
    print("  [warn] no media paths yet (start a class first)")
PY
else
  warn "MediaMTX API not reachable on 127.0.0.1:9997"
fi
rm -f /tmp/cc-paths.json

hdr "Internet isolation (informational)"
if ping -c 1 -W 2 1.1.1.1 >/dev/null 2>&1; then
  warn "this laptop currently has internet; ClassroomCast does not need it"
else
  ok "no internet route detected (expected for a private hotspot)"
fi

echo
if (( FAIL > 0 )); then
  echo "Result: $FAIL failure(s), $WARN warning(s). Fix failures before class."
  exit 1
fi
echo "Result: ready ($WARN warning(s))."
exit 0
