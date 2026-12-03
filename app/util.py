"""Small, dependency-free helpers shared by the controller."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterable

import psutil


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso_now() -> str:
    return utc_now().isoformat(timespec="seconds")


def atomic_write(path: Path, content: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(content)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def run(cmd: list[str], *, timeout: float = 10.0, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=str(cwd) if cwd else None,
        check=False,
    )


def which(name: str) -> str | None:
    from shutil import which as _which

    return _which(name)


def is_loopback(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False


def is_private_or_loopback(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.is_loopback:
        return True
    # Reject carrier-grade NAT / Tailscale (100.64.0.0/10) and public addresses.
    return bool(addr.is_private)


_VIRTUAL_PREFIXES = (
    "lo",
    "docker",
    "br-",
    "veth",
    "virbr",
    "tailscale",
    "tun",
    "tap",
    "zt",
    "wg",
    "p2p",
    "awdl",
    "llw",
)


def _is_virtual(name: str) -> bool:
    return name.startswith(_VIRTUAL_PREFIXES)


def default_route_interface() -> str | None:
    try:
        lines = Path("/proc/net/route").read_text().splitlines()[1:]
    except OSError:
        return None
    for line in lines:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "00000000":
            return parts[0]
    return None


def lan_addresses(include_virtual: bool = False) -> list[dict[str, str]]:
    """Return IPv4 LAN addresses, primary first, excluding VPN/docker/loopback."""
    primary_if = default_route_interface()
    found: list[dict[str, str]] = []
    for name, addrs in psutil.net_if_addrs().items():
        if not include_virtual and _is_virtual(name):
            continue
        if not psutil.net_if_stats().get(name, None) or not psutil.net_if_stats()[name].isup:
            continue
        for addr in addrs:
            if addr.family != socket.AF_INET:
                continue
            if addr.address.startswith("127."):
                continue
            found.append({"interface": name, "ip": addr.address, "netmask": addr.netmask or ""})
    found.sort(key=lambda item: (item["interface"] != primary_if, item["interface"], item["ip"]))
    return found


def primary_lan_ip() -> str:
    addrs = lan_addresses()
    if addrs:
        return addrs[0]["ip"]
    # Offline fallback: no default route, but Wi-Fi may still be connected.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))  # RFC 5737, no packets are sent for UDP connect
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def lan_cidr() -> str:
    addrs = lan_addresses()
    if not addrs:
        return "0.0.0.0/0"
    ip = addrs[0]["ip"]
    mask = addrs[0].get("netmask") or "255.255.255.0"
    try:
        net = ipaddress.ip_network(f"{ip}/{mask}", strict=False)
        return str(net)
    except ValueError:
        return "192.168.0.0/16"


def ip_in_networks(ip: str, networks: Iterable[str]) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for net in networks:
        try:
            if addr in ipaddress.ip_network(net, strict=False):
                return True
        except ValueError:
            continue
    return False


def wifi_info(interface: str | None = None) -> dict[str, object]:
    """Read Wi-Fi signal/rate from /proc/net/wireless without root."""
    iface = interface or default_route_interface()
    result: dict[str, object] = {"interface": iface, "signal_dbm": None, "link_quality": None, "bitrate_mbps": None}
    if not iface:
        return result
    try:
        for line in Path("/proc/net/wireless").read_text().splitlines():
            if not line.strip().startswith(iface + ":"):
                continue
            fields = line.replace(":", " ").split()
            # iface status link quality level noise ...
            if len(fields) >= 4:
                try:
                    result["link_quality"] = float(fields[2].rstrip("."))
                    result["signal_dbm"] = float(fields[3].rstrip("."))
                except ValueError:
                    pass
            break
    except OSError:
        pass
    try:
        proc = run(["iw", "dev", iface, "link"], timeout=3)
        if proc.returncode == 0:
            m = re.search(r"bitrate:\s*([\d.]+)\s*MB/s", proc.stdout)
            if m:
                result["bitrate_mbps"] = float(m.group(1))
            m = re.search(r"signal:\s*(-?\d+)\s*dBm", proc.stdout)
            if m:
                result["signal_dbm"] = float(m.group(1))
    except (OSError, subprocess.SubprocessError):
        pass
    return result


def human_bytes(num: float | int | None) -> str:
    if num is None:
        return "—"
    value = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def parse_ffmpeg_progress(text: str) -> dict[str, object]:
    """Parse a single ``-progress`` key/value line."""
    if "=" not in text:
        return {}
    key, raw = text.split("=", 1)
    key = key.strip()
    raw = raw.strip()
    if key in {"frame", "drop_frames", "dup_frames", "total_size", "out_time_ms", "out_time_us", "fps", "speed"}:
        try:
            if key == "fps":
                return {key: float(raw)}
            if key == "speed":
                return {key: float(raw.rstrip("x"))}
            return {key: int(raw)}
        except ValueError:
            return {}
    if key == "bitrate":
        m = re.match(r"([\d.]+)\s*kbits/s", raw)
        if m:
            return {"bitrate_kbps": float(m.group(1))}
        if raw.strip() in {"N/A", "0"}:
            return {"bitrate_kbps": 0.0}
    return {}


def tail_file(path: Path, lines: int = 200) -> list[str]:
    if not path.exists():
        return []
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            block = min(size, max(8192, lines * 300))
            fh.seek(max(0, size - block))
            data = fh.read().decode("utf-8", "replace")
        return data.splitlines()[-lines:]
    except OSError:
        return []


def sleep_until(deadline: float) -> None:
    while (remaining := deadline - time.monotonic()) > 0:
        time.sleep(min(remaining, 0.5))
