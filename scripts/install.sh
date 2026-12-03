#!/usr/bin/env bash
# ClassroomCast installer for Ubuntu/Debian laptops.
#
# It never downloads anything unless it has to, and the classroom itself runs
# completely offline afterwards. Safe to re-run: it only adds missing pieces and
# never overwrites config/classroomcast.toml or var/ settings.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

MTX_VERSION="1.21.4"
WITH_SYSTEMD=0
WITH_FIREWALL=0
PYTHON="${PYTHON:-python3}"

usage() {
  sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'
  cat <<'EOF'

Options:
  --systemd     install and enable a system service (uses sudo)
  --firewall    open the classroom ports in ufw (uses sudo)
  --no-systemd  only prepare files (default)
  -h, --help    show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --systemd) WITH_SYSTEMD=1 ;;
    --firewall) WITH_FIREWALL=1 ;;
    --no-systemd) WITH_SYSTEMD=0 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage; exit 2 ;;
  esac
  shift
done

say()  { printf '  %s\n' "$*"; }
ok()   { printf '  [ok] %s\n' "$*"; }
warn() { printf '  [warn] %s\n' "$*"; }
die()  { printf '  [fail] %s\n' "$*" >&2; exit 1; }

echo "ClassroomCast installer"
echo "project: $ROOT"
echo

# --------------------------------------------------------------- Python
command -v "$PYTHON" >/dev/null || die "python3 is required"
PY_STATUS=$("$PYTHON" - <<'PY' 2>/dev/null || echo FAILED
import sys
mods = []
for name in ("fastapi", "uvicorn", "httpx", "psutil"):
    try:
        __import__(name)
    except Exception:
        mods.append(name)
print("READY" if not mods else "MISSING " + " ".join(mods))
PY
)
if [[ "$PY_STATUS" == "READY" ]]; then
  ok "Python $("$PYTHON" -c 'import platform;print(platform.python_version())') with fastapi, uvicorn, httpx, psutil"
else
  warn "Python dependencies are not ready (${PY_STATUS#MISSING })"
  echo "     Install them once with:"
  echo "       $PYTHON -m pip install --user -r requirements.txt"
  echo "     (or use your distribution packages). Re-run this installer afterwards."
fi
"$PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' \
  || die "Python 3.11+ is required"

# --------------------------------------------------------------- FFmpeg
if command -v ffmpeg >/dev/null; then
  ok "FFmpeg: $(ffmpeg -version | head -1 | cut -d' ' -f1-3)"
else
  die "FFmpeg is required: sudo apt install ffmpeg"
fi
ENCODERS="$(ffmpeg -hide_banner -encoders 2>/dev/null || true)"
if grep -q libx264 <<<"$ENCODERS"; then
  ok "H.264 software encoder (libx264)"
else
  warn "libx264 not found; hardware VA-API may still work"
fi

# --------------------------------------------------------------- MediaMTX
mkdir -p bin
if [[ -x bin/mediamtx ]]; then
  MTX_FOUND="$(bin/mediamtx --version 2>&1 | head -1 || true)"
  if [[ "$MTX_FOUND" == *"$MTX_VERSION"* ]]; then
    ok "MediaMTX binary present (v$MTX_VERSION)"
  else
    warn "bin/mediamtx is not v$MTX_VERSION (found: ${MTX_FOUND:-unknown}); v1.22.0 has a WebRTC crash"
  fi
else
  warn "bin/mediamtx is missing"
  if command -v curl >/dev/null && curl -fsSL --max-time 60 \
      -o /tmp/mediamtx.tar.gz \
      "https://github.com/bluenviron/mediamtx/releases/download/v${MTX_VERSION}/mediamtx_v${MTX_VERSION}_linux_amd64.tar.gz"; then
    tar -xzf /tmp/mediamtx.tar.gz -C bin mediamtx
    chmod +x bin/mediamtx
    rm -f /tmp/mediamtx.tar.gz
    ok "downloaded MediaMTX v$MTX_VERSION"
  else
    die "download MediaMTX v$MTX_VERSION manually into bin/mediamtx (see docs/RESEARCH.md)"
  fi
fi

# --------------------------------------------------------------- OpenSSL
command -v openssl >/dev/null && ok "OpenSSL present" || die "openssl is required"

# --------------------------------------------------------------- dirs + keys
mkdir -p var/logs var/run var/certs config
chmod 700 var var/certs 2>/dev/null || true
if [[ ! -f config/classroomcast.toml ]]; then
  die "config/classroomcast.toml is missing from the repository"
fi

echo
echo "Preparing certificates, PIN and directories"
"$PYTHON" -m app.cli init
echo

# --------------------------------------------------------------- services
if [[ $WITH_SYSTEMD -eq 1 ]]; then
  command -v systemctl >/dev/null || die "systemd is not available"
  TMP_UNIT="$(mktemp)"
  sed -e "s|__ROOT__|$ROOT|g" \
      -e "s|__USER__|$(id -un)|g" \
      -e "s|__PYTHON__|$(command -v "$PYTHON")|g" \
      packaging/classroomcast.service > "$TMP_UNIT"
  echo "Installing system service (sudo required)"
  sudo install -m 0644 "$TMP_UNIT" /etc/systemd/system/classroomcast.service
  rm -f "$TMP_UNIT"
  sudo systemctl daemon-reload

  if [[ -x bin/mediamtx && -f scripts/mdns-publish.sh ]]; then
    TMP_MDNS="$(mktemp)"
    sed -e "s|__ROOT__|$ROOT|g" \
        -e "s|__USER__|$(id -un)|g" \
        packaging/classroomcast-mdns.service > "$TMP_MDNS"
    sudo install -m 0644 "$TMP_MDNS" /etc/systemd/system/classroomcast-mdns.service
    rm -f "$TMP_MDNS"
    sudo systemctl daemon-reload
    sudo systemctl enable --now classroomcast-mdns.service || warn "mDNS alias did not start; use the IP address"
  fi

  sudo systemctl enable --now classroomcast.service
  ok "classroomcast.service started"
  echo "     Logs: journalctl -u classroomcast -f"
fi

if [[ $WITH_FIREWALL -eq 1 ]]; then
  if command -v ufw >/dev/null; then
    bash scripts/firewall.sh || warn "firewall rules were not fully applied"
  else
    warn "ufw not installed; open the ports in your firewall manually"
  fi
fi

echo
echo "Done. Start a class with:"
echo "  ./scripts/launch.sh"
echo
echo "Then open the teacher page shown above. TVs use the plain HTTP viewer URL."
