import subprocess

from ezcam.tls import ensure_certificate


def _san(cert):
    return subprocess.run(["openssl", "x509", "-in", str(cert), "-noout", "-ext", "subjectAltName"],
                          capture_output=True, text=True).stdout


def test_certificate_made_once_with_names(tmp_path):
    key, cert = ensure_certificate(tmp_path, "studio", ["192.168.1.50"])
    san = _san(cert)
    assert "DNS:studio.local" in san and "IP Address:192.168.1.50" in san
    before = cert.read_bytes()
    ensure_certificate(tmp_path, "studio", ["192.168.1.77"])      # a new address alone doesn't remake it
    assert cert.read_bytes() == before and oct(key.stat().st_mode)[-3:] == "600"


def test_certificate_remade_after_rename(tmp_path):
    _, cert = ensure_certificate(tmp_path, "studio", [])
    before = cert.read_bytes()
    _, cert = ensure_certificate(tmp_path, "kitchen", [])
    assert cert.read_bytes() != before and "DNS:kitchen.local" in _san(cert)
