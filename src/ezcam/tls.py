"""The box's own certificate, for the status page (HTTPS), the preview and the encrypted stream.

Self-signed, kept on the data partition so browsers see the same one across restarts and
updates. It names the box (<hostname>.local) and the addresses it had when made; renaming the
box makes a new one.
"""
from __future__ import annotations

import os
import ssl
import subprocess
from pathlib import Path

from .paths import RUN_DIR, SAVED_CONFIG


def tls_dir() -> Path:
    data = SAVED_CONFIG.parent
    return (data if os.path.ismount(data) else RUN_DIR) / "tls"


def cert_paths(directory: Path | None = None) -> tuple[Path, Path]:
    d = Path(directory) if directory else tls_dir()
    return d / "server.key", d / "server.crt"


def usable(key: Path, cert: Path) -> bool:
    """Both are there, readable, whole, and belong together."""
    try:
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cert, key, password=lambda: b"")
        return True
    except (OSError, ValueError):                 # ssl.SSLError is an OSError
        return False


def ensure_certificate(directory: Path, hostname: str, addresses=(), run=subprocess.run) -> tuple[Path, Path]:
    """Make the certificate once; again only after a rename, or when a power cut damaged it (neither
    the stream server nor the page starts with a damaged one). Later calls reuse it."""
    directory = Path(directory)
    key, cert = cert_paths(directory)
    name_file = directory / "server.name"
    made_for = name_file.read_text(errors="replace").strip() if name_file.exists() else hostname
    if made_for == hostname and usable(key, cert):
        return key, cert
    # The folder's mode comes from systemd-tmpfiles (2750 root:ezcam-data, so new files take the
    # group the status page reads). Never change it here: the services' sandbox
    # (RestrictSUIDSGID) refuses the set-group-ID bit, and a plain chmod would drop it.
    if not directory.exists():
        directory.mkdir(parents=True, mode=0o750)
    names = [f"DNS:{hostname}.local"] + [f"IP:{a}" for a in addresses if a]
    result = run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650",
                  "-keyout", str(key), "-out", str(cert), "-subj", f"/CN={hostname}.local",
                  "-addext", "subjectAltName=" + ",".join(names)],
                 capture_output=True, timeout=120)
    if result.returncode != 0 or not key.exists() or not cert.exists():
        raise RuntimeError("could not create the box's certificate")
    os.chmod(key, 0o640)
    name_file.write_text(hostname + "\n")
    return key, cert


def box_addresses(run=subprocess.run) -> list[str]:
    """The box's current IPv4 addresses (for the certificate's names), best effort."""
    try:
        out = run(["hostname", "-I"], capture_output=True, text=True, errors="replace", timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [a for a in out.split() if a.count(".") == 3]
