#!/usr/bin/env bash
# One-command launcher. Run this in a terminal and leave it open during class.
#
#   ./scripts/launch.sh            run in the foreground (recommended)
#   ./scripts/launch.sh --background
#   ./scripts/launch.sh --stop     stop a background instance
#   ./scripts/launch.sh --status
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-python3}"
PIDFILE="$ROOT/var/run/controller.pid"
LOG="$ROOT/var/logs/controller.out"

mkdir -p var/run var/logs

is_running() {
  [[ -f "$PIDFILE" ]] || return 1
  local pid
  pid="$(cat "$PIDFILE" 2>/dev/null || true)"
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null
}

running_pid() {
  if is_running; then cat "$PIDFILE"; return 0; fi
  pgrep -f "python3 -m app.server" | head -1
}

case "${1:-}" in
  --stop)
    if is_running; then
      kill "$(cat "$PIDFILE")"
      for _ in $(seq 1 40); do is_running || break; sleep 0.25; done
      rm -f "$PIDFILE"
      echo "ClassroomCast stopped."
    else
      echo "ClassroomCast is not running."
    fi
    exit 0
    ;;
  --status)
    if pid="$(running_pid)"; then
      echo "ClassroomCast is running (pid $pid)."
      "$PYTHON" -m app.cli urls
    else
      echo "ClassroomCast is not running."
      exit 1
    fi
    exit 0
    ;;
  --background)
    if is_running; then
      echo "Already running (pid $(cat "$PIDFILE"))."
      exit 0
    fi
    nohup "$PYTHON" -m app.server >>"$LOG" 2>&1 &
    echo $! > "$PIDFILE"
    sleep 2
    if is_running; then
      echo "ClassroomCast started in the background. Logs: $LOG"
      "$PYTHON" -m app.cli urls
    else
      echo "Failed to start. Last lines:" >&2
      tail -20 "$LOG" >&2
      exit 1
    fi
    exit 0
    ;;
  -h|--help)
    sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
esac

# Foreground mode: prepare anything missing, then run.
if ! "$PYTHON" -c "import fastapi, uvicorn, httpx, psutil" 2>/dev/null; then
  echo "Dependencies are missing. Run ./scripts/install.sh first." >&2
  exit 1
fi
if [[ ! -f var/certs/server-chain.crt || ! -f var/certs/server.key ]]; then
  echo "Preparing certificates and PIN…"
  "$PYTHON" -m app.cli init >/dev/null
fi

echo "Starting ClassroomCast. Press Ctrl+C to stop."
echo
exec "$PYTHON" -m app.server
