"""Local CA and TLS certificate management using the system OpenSSL binary.

Browsers only allow screen capture in a secure context. A locally trusted CA
lets the teacher use ``https://classroomcast.local:8443`` without cloud DNS.
The CA private key never leaves this laptop.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .util import run


class CertError(RuntimeError):
    pass


@dataclass(frozen=True)
class CertInfo:
    ca_cert: Path
    server_cert: Path
    server_key: Path
    chain_cert: Path
    sans: tuple[str, ...]
    ca_fingerprint: str
    not_after: str


def _openssl() -> str:
    binary = shutil.which("openssl")
    if not binary:
        raise CertError("openssl is required but was not found")
    return binary


def _san_entries(ips: list[str], hostnames: list[str]) -> list[str]:
    entries: list[str] = []
    seen: set[str] = set()
    for host in hostnames:
        host = host.strip().rstrip(".")
        if not host or host in seen:
            continue
        if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", host):
            entries.append(f"IP:{host}")
        else:
            entries.append(f"DNS:{host}")
        seen.add(host)
    for ip in ips:
        if ip in seen:
            continue
        entries.append(f"IP:{ip}")
        seen.add(ip)
    return entries


def _existing_sans(cert: Path) -> set[str]:
    if not cert.exists():
        return set()
    proc = run([_openssl(), "x509", "-in", str(cert), "-noout", "-ext", "subjectAltName"], timeout=10)
    if proc.returncode != 0:
        return set()
    out: set[str] = set()
    for part in re.split(r"[,\n]", proc.stdout):
        part = part.strip()
        if not part or ":" not in part:
            continue
        part = part.replace("IP Address:", "IP:").replace("IPAddress:", "IP:")
        if not part.startswith(("DNS:", "IP:")):
            continue
        out.add(part)
    return out


def _fingerprint(cert: Path) -> str:
    proc = run(
        [_openssl(), "x509", "-in", str(cert), "-noout", "-fingerprint", "-sha256"], timeout=10
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip().split("=", 1)[-1]


def _not_after(cert: Path) -> str:
    proc = run([_openssl(), "x509", "-in", str(cert), "-noout", "-enddate"], timeout=10)
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip().split("=", 1)[-1]


def _write_extfile(path: Path, sans: list[str]) -> None:
    lines = [
        "basicConstraints=CA:FALSE",
        "keyUsage=digitalSignature,keyEncipherment",
        "extendedKeyUsage=serverAuth",
        f"subjectAltName={','.join(sans)}",
    ]
    path.write_text("\n".join(lines) + "\n")
    path.chmod(0o600)


def ensure_certs(cert_dir: Path, ips: list[str], hostnames: list[str], *, force: bool = False) -> CertInfo:
    """Create or refresh the CA and server certificate.

    The CA is created once and kept stable so teacher laptops only trust it
    once. The server certificate is regenerated when the SAN list changes
    (for example after the hotspot hands out a new IP).
    """
    cert_dir.mkdir(parents=True, exist_ok=True)
    openssl = _openssl()
    ca_key = cert_dir / "ca.key"
    ca_cert = cert_dir / "ca.crt"
    server_key = cert_dir / "server.key"
    server_csr = cert_dir / "server.csr"
    server_cert = cert_dir / "server.crt"
    chain_cert = cert_dir / "server-chain.crt"
    extfile = cert_dir / "server.ext"

    if force:
        for path in (server_cert, server_csr, chain_cert):
            path.unlink(missing_ok=True)

    if not ca_key.exists() or not ca_cert.exists():
        for path in (ca_key, ca_cert):
            path.unlink(missing_ok=True)
        proc = run(
            [
                openssl,
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(ca_key),
                "-out",
                str(ca_cert),
                "-days",
                "3650",
                "-sha256",
                "-subj",
                "/CN=ClassroomCast Local CA/O=ClassroomCast",
                "-addext",
                "basicConstraints=critical,CA:TRUE",
                "-addext",
                "keyUsage=critical,keyCertSign,cRLSign",
            ],
            timeout=60,
        )
        if proc.returncode != 0:
            raise CertError(f"CA generation failed: {proc.stderr.strip()}")
        ca_key.chmod(0o600)

    required = _san_entries(ips, hostnames)
    current = _existing_sans(server_cert)
    if force or not server_cert.exists() or not set(required).issubset(current):
        if not server_key.exists():
            proc = run([openssl, "genrsa", "-out", str(server_key), "2048"], timeout=30)
            if proc.returncode != 0:
                raise CertError(f"server key generation failed: {proc.stderr.strip()}")
            server_key.chmod(0o600)
        proc = run(
            [
                openssl,
                "req",
                "-new",
                "-key",
                str(server_key),
                "-out",
                str(server_csr),
                "-subj",
                "/CN=classroomcast.local/O=ClassroomCast",
            ],
            timeout=30,
        )
        if proc.returncode != 0:
            raise CertError(f"server CSR generation failed: {proc.stderr.strip()}")
        _write_extfile(extfile, required)
        proc = run(
            [
                openssl,
                "x509",
                "-req",
                "-in",
                str(server_csr),
                "-CA",
                str(ca_cert),
                "-CAkey",
                str(ca_key),
                "-CAcreateserial",
                "-out",
                str(server_cert),
                "-days",
                "825",
                "-sha256",
                "-extfile",
                str(extfile),
            ],
            timeout=30,
        )
        if proc.returncode != 0:
            raise CertError(f"server certificate signing failed: {proc.stderr.strip()}")
        chain_cert.write_text(server_cert.read_text() + ca_cert.read_text())
        chain_cert.chmod(0o644)
        server_csr.unlink(missing_ok=True)
        extfile.unlink(missing_ok=True)

    if not chain_cert.exists():
        chain_cert.write_text(server_cert.read_text() + ca_cert.read_text())
        chain_cert.chmod(0o644)

    sans = tuple(sorted(_existing_sans(server_cert)))
    return CertInfo(
        ca_cert=ca_cert,
        server_cert=server_cert,
        server_key=server_key,
        chain_cert=chain_cert,
        sans=sans,
        ca_fingerprint=_fingerprint(ca_cert),
        not_after=_not_after(server_cert),
    )


def cert_paths(cert_dir: Path) -> dict[str, Path]:
    return {
        "ca": cert_dir / "ca.crt",
        "cert": cert_dir / "server.crt",
        "key": cert_dir / "server.key",
        "chain": cert_dir / "server-chain.crt",
    }
