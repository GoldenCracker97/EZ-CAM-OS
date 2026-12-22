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
    monkeypatch.setattr(main, "PAGE_RUN_DIR", tmp_path / "run")
    key, cert = main.certificate("kitchen")
    assert key == tmp_path / "run" / "tls" / "server.key" and cert.exists()


def test_certificate_works_under_the_services_sandbox(tmp_path, monkeypatch):
    """RestrictSUIDSGID=yes refuses any chmod that sets the set-group-ID bit (it broke v0.2.6's
    first VM run: the stream server and the page both failed). The folder's own mode, made by
    systemd-tmpfiles, must be left alone."""
    import ezcam.tls as tls
    real = tls.os.chmod
    def sandboxed(path, mode, *a, **k):
        if mode & 0o6000:
            raise PermissionError(1, "Operation not permitted", str(path))
        return real(path, mode, *a, **k)
    monkeypatch.setattr(tls.os, "chmod", sandboxed)
    d = tmp_path / "tls"
    d.mkdir()
    real(d, 0o2750)                                   # as systemd-tmpfiles leaves it
    key, cert = ensure_certificate(d, "studio", [])
    assert cert.exists() and oct(d.stat().st_mode)[-4:] == "2750"
    key2, _ = ensure_certificate(tmp_path / "new", "studio", [])     # a folder it makes itself
    assert key2.exists()
