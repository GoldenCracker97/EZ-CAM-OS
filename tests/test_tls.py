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
    assert cert.read_bytes() == before and oct(key.stat().st_mode)[-3:] == "640"


def test_certificate_remade_after_rename(tmp_path):
    _, cert = ensure_certificate(tmp_path, "studio", [])
    before = cert.read_bytes()
    _, cert = ensure_certificate(tmp_path, "kitchen", [])
    assert cert.read_bytes() != before and "DNS:kitchen.local" in _san(cert)


def test_page_uses_a_stale_certificate_it_cannot_remake(tmp_path, monkeypatch):
    import ezcam.web.__main__ as main
    ensure_certificate(tmp_path / "tls", "studio", [])
    monkeypatch.setattr(main, "tls_dir", lambda: tmp_path / "tls")
    monkeypatch.setattr(main, "cert_paths", lambda: (tmp_path / "tls" / "server.key", tmp_path / "tls" / "server.crt"))
    def no_write(*a, **k):
        raise RuntimeError("could not create the box's certificate")
    real = main.ensure_certificate
    monkeypatch.setattr(main, "ensure_certificate", lambda d, *a, **k: no_write() if d == tmp_path / "tls" else real(d, *a, **k))
    assert main.certificate("kitchen") == (tmp_path / "tls" / "server.key", tmp_path / "tls" / "server.crt")
    (tmp_path / "tls" / "server.key").unlink()
    monkeypatch.setattr(main, "RUN_DIR", tmp_path / "run")
    key, cert = main.certificate("kitchen")
    assert key == tmp_path / "run" / "tls-web" / "server.key" and cert.exists()
