from ezcam.config import Config
from ezcam.discovery import publish, render_service


def test_discovery_follows_settings():
    plain = render_service(Config())
    assert "<name replace-wildcards=\"yes\">EZCam (%h)</name>" in plain
    assert "<type>_https._tcp</type>\n    <port>443</port>" in plain
    assert "<type>_rtsp._tcp</type>\n    <port>8554</port>" in plain and "encryption=no" in plain
    assert "<type>_srt._udp</type>" in plain
    enc = render_service(Config(stream_password="Pw-1234567890", stream_encryption=True))
    assert "<port>8322</port>" in enc and "encryption=yes" in enc
    assert "_srt._udp" not in render_service(Config(protocol="rtsp"))
    assert "_rtsp._tcp" not in render_service(Config(protocol="srt"))
    assert "Pw-1234567890" not in enc                     # nothing secret in the records


def test_publish_writes_only_on_change(tmp_path):
    f = tmp_path / "services" / "ezcam.service"
    assert publish(Config(), f) is True and f.exists()
    assert publish(Config(), f) is False                  # same text: avahi isn't poked again
