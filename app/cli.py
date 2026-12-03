"""Small administration CLI for ClassroomCast.

Usage:
    python3 -m app.cli init        # create dirs, certificates, PIN, print URLs
    python3 -m app.cli urls        # print the addresses to open
    python3 -m app.cli pin         # print the current session PIN
    python3 -m app.cli rotate-pin  # issue a new PIN
    python3 -m app.cli serve       # run the controller (same as app.server)
"""

from __future__ import annotations

import argparse
import sys

from .config import load_config
from .certs import ensure_certs
from .mediamtx import ensure_publish_password
from .security import PinStore
from .util import primary_lan_ip


def _load():
    cfg = load_config()
    cfg.ensure_dirs()
    return cfg


def _prepare(cfg):
    ip = primary_lan_ip()
    info = ensure_certs(
        cfg.paths.certs,
        ips=sorted({ip, "127.0.0.1"}),
        hostnames=[cfg.server.hostname, "localhost"],
    )
    PinStore(cfg.paths.pin_file)
    PinStore(cfg.paths.var / "viewer_pin.txt")
    ensure_publish_password(cfg)
    return ip, info


def cmd_init(args) -> int:
    cfg = _load()
    ip, info = _prepare(cfg)
    pin = PinStore(cfg.paths.pin_file).pin
    viewer_pin = PinStore(cfg.paths.var / "viewer_pin.txt").pin
    print("ClassroomCast is prepared.")
    print(f"  LAN address     : {ip}")
    print(f"  Teacher/dashboard: https://{cfg.server.hostname}:{cfg.server.https_port}/teacher")
    print(f"                     https://{ip}:{cfg.server.https_port}/teacher")
    print(f"  TV viewer        : http://{ip}:{cfg.server.http_port}/tv")
    print(f"  Admin PIN       : {pin}")
    print(f"  Viewer PIN      : {viewer_pin}  (only asked when viewer PIN is enabled)")
    print(f"  CA certificate   : {cfg.paths.certs / 'ca.crt'}")
    print(f"  CA fingerprint   : {info.ca_fingerprint}")
    print()
    print("Install the CA on the teacher laptop once, then open the teacher URL.")
    print("Smart TVs use the plain HTTP viewer address above.")
    return 0


def cmd_urls(args) -> int:
    cfg = _load()
    ip = primary_lan_ip()
    print(f"Teacher   : https://{cfg.server.hostname}:{cfg.server.https_port}/teacher")
    print(f"Dashboard : https://{cfg.server.hostname}:{cfg.server.https_port}/dashboard")
    print(f"TV        : http://{ip}:{cfg.server.http_port}/tv")
    print(f"HLS       : http://{ip}:{cfg.mediamtx.hls_port}/{cfg.mediamtx.hls_path}/index.m3u8")
    print(f"RTSP live : rtsp://{ip}:{cfg.mediamtx.rtsp_port}/{cfg.mediamtx.live_path}")
    return 0


def cmd_pin(args) -> int:
    cfg = _load()
    print(PinStore(cfg.paths.pin_file).pin)
    return 0


def cmd_rotate_pin(args) -> int:
    cfg = _load()
    print(PinStore(cfg.paths.pin_file).rotate())
    return 0


def cmd_viewer_pin(args) -> int:
    cfg = _load()
    print(PinStore(cfg.paths.var / "viewer_pin.txt").pin)
    return 0


def cmd_rotate_viewer_pin(args) -> int:
    cfg = _load()
    print(PinStore(cfg.paths.var / "viewer_pin.txt").rotate())
    return 0


def cmd_serve(args) -> int:
    from .server import main

    return main()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="classroomcast", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="create directories, certificates and PIN").set_defaults(func=cmd_init)
    sub.add_parser("urls", help="print the classroom URLs").set_defaults(func=cmd_urls)
    sub.add_parser("pin", help="print the current admin PIN").set_defaults(func=cmd_pin)
    sub.add_parser("rotate-pin", help="generate a new admin PIN").set_defaults(func=cmd_rotate_pin)
    sub.add_parser("viewer-pin", help="print the current viewer PIN").set_defaults(func=cmd_viewer_pin)
    sub.add_parser("rotate-viewer-pin", help="generate a new viewer PIN").set_defaults(
        func=cmd_rotate_viewer_pin
    )
    sub.add_parser("serve", help="run the controller").set_defaults(func=cmd_serve)
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # keep the message short for classroom use
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
