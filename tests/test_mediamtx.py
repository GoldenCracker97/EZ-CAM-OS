import stat
import subprocess

import pytest

from ezcam import mediamtx
from ezcam.config import Config
from ezcam.mediamtx import ensure_certificate, publish_url, render_config, stream_address

KEY, CERT = "/data/tls/server.key", "/data/tls/server.crt"


def test_default_config_is_open_plain_rtsp():
    y = render_config(Config(), KEY, CERT)
    assert 'rtspEncryption: "no"' in y and "rtspAddress: :8554" in y and "webrtcEncryption: false" in y   # on the box only: the page asks for browsers
    assert "rtmp: false" in y and "hls: false" in y and "moq: false" in y
    assert "\nsrt: true\n" in y                        # SRT for viewers (v0.1.8)
    assert "apiAddress: 127.0.0.1:9997" in y and "webrtcAddress: 127.0.0.1:8889" in y
    assert "paths:\n  camera:\n    source: publisher" in y
    # anyone may read, but only the box itself may publish or use the API
    box, viewers = y.split("  - user:")[1:3]
    assert '"127.0.0.1"' in box and "action: publish" in box and "action: api" in box
    assert viewers.startswith(" any") and "action: read" in viewers and "action: publish" not in viewers


def test_password_requires_ezcam_user_for_reading():
    y = render_config(Config(stream_password="My-Stream_Pass.1"), KEY, CERT)
    viewers = y.split("  - user:")[2]
    assert viewers.startswith(" ezcam") and 'pass: "My-Stream_Pass.1"' in viewers and "action: read" in viewers
    assert y.count("user: any") == 1     # only the localhost entry stays open


def test_encryption_is_strict_tls_on_8322():
    y = render_config(Config(stream_encryption=True), KEY, CERT)
    assert 'rtspEncryption: "strict"' in y and "rtspsAddress: :8322" in y
    assert f"rtspServerKey: {KEY}" in y and f"rtspServerCert: {CERT}" in y
    # The preview's address stays on the box: the status page (HTTPS) asks there for browsers.
    assert "webrtcAddress: 127.0.0.1:8889" in y and "webrtcServerKey" not in y


def test_publish_url():
    assert publish_url(Config()) == "rtsp://127.0.0.1:8554/camera"
    assert publish_url(Config(stream_encryption=True)) == "rtsps://127.0.0.1:8322/camera"


def test_stream_address_never_contains_the_real_password():
    assert stream_address(Config(hostname="cam")) == "rtsp://cam.local:8554/camera"
    assert stream_address(Config(stream_password="My-Stream_Pass.1")) == "rtsp://ezcam:PASSWORD@ezcam.local:8554/camera"
    assert stream_address(Config(stream_encryption=True)) == "rtsps://ezcam.local:8322/camera"
    both = stream_address(Config(stream_password="My-Stream_Pass.1", stream_encryption=True))
    assert both == "rtsps://ezcam:PASSWORD@ezcam.local:8322/camera"


def test_certificate_is_created_once(tmp_path):
    calls = []

    def run(args, **kw):
        calls.append(args)
        (tmp_path / "tls" / "server.key").write_text("KEY")
        (tmp_path / "tls" / "server.crt").write_text("CERT")
        return subprocess.CompletedProcess(args, 0)

    key, cert = ensure_certificate(tmp_path / "tls", "cam", run=run)
    assert key.read_text() == "KEY" and cert.read_text() == "CERT"
    assert calls[0][0] == "openssl" and "/CN=cam.local" in calls[0]
    assert stat.S_IMODE(key.stat().st_mode) == 0o640   # root and the status page (group ezcam-data)
    ensure_certificate(tmp_path / "tls", "cam", run=run)
    assert len(calls) == 1     # existing certificate is kept


def test_certificate_failure_raises(tmp_path):
    def run(args, **kw):
        return subprocess.CompletedProcess(args, 1)

    with pytest.raises(RuntimeError):
        ensure_certificate(tmp_path / "tls", "cam", run=run)


def test_real_openssl_makes_a_usable_certificate(tmp_path):
    key, cert = ensure_certificate(tmp_path / "tls", "cam")
    out = subprocess.run(["openssl", "x509", "-in", str(cert), "-noout", "-subject"], capture_output=True, text=True)
    assert "cam.local" in out.stdout and key.stat().st_size > 0


def _main_paths(monkeypatch, tmp_path, text):
    saved = tmp_path / "ezcam.conf"
    saved.write_text(text)
    monkeypatch.setattr(mediamtx, "SAVED_CONFIG", saved)
    monkeypatch.setattr(mediamtx, "MEDIAMTX_CONFIG", tmp_path / "run" / "mediamtx.yml")
    monkeypatch.setattr(mediamtx, "tls_dir", lambda: tmp_path / "tls")
    return tmp_path / "run" / "mediamtx.yml"


def test_main_writes_private_config(monkeypatch, tmp_path):
    out = _main_paths(monkeypatch, tmp_path, "wifi_ssid=x\nstream_password = My-Stream_Pass.1\n")
    assert mediamtx.main() == 0
    assert 'pass: "My-Stream_Pass.1"' in out.read_text()
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert (tmp_path / "tls" / "server.crt").exists()      # always: the page uses HTTPS


def test_main_with_encryption_makes_certificate(monkeypatch, tmp_path):
    out = _main_paths(monkeypatch, tmp_path, "wifi_ssid=x\nstream_encryption = true\n")
    assert mediamtx.main() == 0
    assert (tmp_path / "tls" / "server.key").exists()
    assert f"rtspServerKey: {tmp_path / 'tls' / 'server.key'}" in out.read_text()


def test_main_fails_closed_when_certificate_cannot_be_made(monkeypatch, tmp_path):
    out = _main_paths(monkeypatch, tmp_path, "wifi_ssid=x\nstream_encryption = true\n")

    def boom(*a, **kw):
        raise RuntimeError("no openssl")

    monkeypatch.setattr(mediamtx, "ensure_certificate", boom)
    assert mediamtx.main() == 1
    assert not out.exists()      # never fall back to an unencrypted config


def test_viewers_on_weak_wifi_get_a_bigger_queue():
    # "reader is too slow, discarding 1256 frames": the default 512 packets is half a second at 12 Mbps.
    from ezcam.mediamtx import render_config

    assert "\nwriteQueueSize: 8192\n" in render_config(Config(), "k", "c")


# ---------- SRT for viewers (v0.1.8) ----------

from ezcam.mediamtx import srt_address, srt_off_reason  # noqa: E402


def test_srt_is_on_for_viewers_by_default():
    t = mediamtx.render_config(Config(), "k", "c")
    assert "\nsrt: true\nsrtAddress: :8890\nsrtMinLatency: 300ms\n" in t
    assert srt_address(Config(hostname="cam")) == "srt://cam.local:8890?streamid=read:camera"


def test_srt_with_a_password_asks_for_it_in_the_stream_id():
    assert srt_address(Config(stream_password="Stream-Pass_1")) == \
        "srt://ezcam.local:8890?streamid=read:camera:ezcam:PASSWORD"


def test_srt_with_encryption_uses_the_stream_password_as_passphrase():
    cfg = Config(stream_password="Smoke-Test_1.pw", stream_encryption=True)
    t = mediamtx.render_config(cfg, "k", "c")
    assert '    srtReadPassphrase: "Smoke-Test_1.pw"\n' in t
    assert srt_address(cfg) == "srt://ezcam.local:8890?streamid=read:camera:ezcam:PASSWORD&passphrase=PASSWORD"
    assert srt_off_reason(cfg) is None


def test_srt_is_off_when_it_could_not_be_encrypted():
    # Encryption on: SRT needs a passphrase of 10-79 characters, the stream password.
    for cfg in (Config(stream_encryption=True), Config(stream_password="Short-1a", stream_encryption=True)):
        assert "\nsrt: false\n" in mediamtx.render_config(cfg, "k", "c")
        assert srt_address(cfg) is None
        assert "10 or more characters" in srt_off_reason(cfg)


def test_srt_delay_comes_from_the_setting():
    assert "\nsrtMinLatency: 800ms\n" in mediamtx.render_config(Config(srt_latency_ms=800), "k", "c")


# ---------- protocol choice (v0.1.8) ----------

from ezcam.mediamtx import stream_protocols  # noqa: E402


def test_both_protocols_by_default():
    cfg = Config()
    assert stream_protocols(cfg) == {"rtsp", "srt"}
    t = mediamtx.render_config(cfg, "k", "c")
    assert "\nrtspAddress: :8554\n" in t and "\nsrt: true\n" in t


def test_rtsp_only_turns_srt_off():
    cfg = Config(protocol="rtsp")
    assert stream_protocols(cfg) == {"rtsp"}
    assert "\nsrt: false\n" in mediamtx.render_config(cfg, "k", "c")
    assert srt_address(cfg) is None and srt_off_reason(cfg) is None        # chosen: nothing to explain
    assert stream_address(cfg).startswith("rtsp://")


def test_srt_only_keeps_rtsp_for_the_box_itself():
    # The box's own FFmpeg publishes over RTSP, so the RTSP server stays, listening only on the box.
    cfg = Config(protocol="srt")
    assert stream_protocols(cfg) == {"srt"}
    t = mediamtx.render_config(cfg, "k", "c")
    assert "\nrtspAddress: 127.0.0.1:8554\n" in t and "\nrtspsAddress: 127.0.0.1:8322\n" in t and "\nsrt: true\n" in t
    assert "\nrtspTransports: [tcp]\n" in t                       # no UDP ports open either
    assert stream_address(cfg) is None and srt_address(cfg).startswith("srt://")


def test_srt_only_that_cannot_be_encrypted_keeps_rtsp_open():
    cfg = Config(protocol="srt", stream_encryption=True, stream_password="Short-1a")
    assert stream_protocols(cfg) == {"rtsp"}
    assert "\nrtspsAddress: :8322\n" in mediamtx.render_config(cfg, "k", "c")
    assert "RTSP stays on" in srt_off_reason(cfg)


def test_stream_server_keeps_the_senders_timing_for_lip_sync():
    # Measured through MediaMTX: with arrival times, readers got the sound about 220 ms later than it
    # was captured relative to the picture; with the sender's own timing, the true -120 ms came through.
    t = mediamtx.render_config(Config(), "k", "c")
    assert "\n    source: publisher\n    useAbsoluteTimestamp: true\n" in t


# ---------- the status page's preview, with sound ----------

def test_preview_path_is_made_on_demand_by_the_box():
    t = render_config(Config(), "/k", "/c")
    preview = t[t.index("  preview:\n"):]
    assert "    runOnDemand: /usr/bin/python3 -m ezcam.preview plain\n" in preview
    assert "    runOnDemandCloseAfter: 15s\n" in preview
    assert "record" not in preview                   # recordings stay the stream's own


def test_preview_never_offers_srt_without_the_passphrase():
    t = render_config(Config(stream_password="Smoke-Test_1.pw", stream_encryption=True), "/k", "/c")
    assert t.count('    srtReadPassphrase: "Smoke-Test_1.pw"\n') == 2   # camera and preview
    t = render_config(Config(stream_password="Smoke-Test_1.pw", stream_encryption=True, protocol="rtsp"), "/k", "/c")
    assert "srtReadPassphrase" not in t and "srt: false" in t


def test_camera_path_is_unchanged_by_the_preview():
    t = render_config(Config(), "/k", "/c")
    camera = t[t.index("  camera:\n"):t.index("  preview:\n")]
    assert "runOnDemand" not in camera and "    source: publisher\n" in camera


def test_playback_only_on_the_box():
    from ezcam.config import Config
    y = render_config(Config(), "k", "c", data_ok=True)
    assert "playback: true\n" in y and "playbackAddress: 127.0.0.1:9996\n" in y
    own = y.split("# Who may watch.")[0]                 # the box's own user (127.0.0.1 only)
    assert "- action: playback" in own and "- action: playback" not in y.split("# Who may watch.")[1]
