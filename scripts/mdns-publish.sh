#!/usr/bin/env bash
# Publish classroomcast.local on the local network with Avahi.
# The address is re-read on every restart, so it follows DHCP changes.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ip="$("${PYTHON:-python3}" -c 'from app.util import primary_lan_ip; print(primary_lan_ip())')"
if [[ -z "$ip" || "$ip" == "127.0.0.1" ]]; then
  echo "No LAN address found; mDNS alias not published." >&2
  exit 1
fi
exec avahi-publish-address -R classroomcast.local "$ip"
