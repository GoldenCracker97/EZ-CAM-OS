from ezcam.config import Config
from ezcam.preview import build_preview_command, preview_publish_url


def test_preview_copies_the_picture_and_makes_opus_sound():
    cmd = build_preview_command(Config())
    assert cmd[cmd.index("-c:v") + 1] == "copy"
    assert cmd[cmd.index("-c:a") + 1] == "libopus" and cmd[cmd.index("-ar") + 1] == "48000"
    assert cmd[cmd.index("-i") + 1] == "rtsp://127.0.0.1:8554/camera"
    assert cmd[-1] == "rtsp://127.0.0.1:8554/preview"
    assert "0:a:0?" in cmd                            # a stream without sound still previews


def test_preview_reads_and_publishes_over_tls_when_encrypted():
    cmd = build_preview_command(Config(stream_password="Pw-123456789", stream_encryption=True))
    assert cmd[cmd.index("-i") + 1] == "rtsps://ezcam:Pw-123456789@127.0.0.1:8322/camera"
    assert cmd[-1] == preview_publish_url(Config(stream_encryption=True)) == "rtsps://127.0.0.1:8322/preview"


def test_preview_never_publishes_to_the_camera_path():
    for cfg in (Config(), Config(stream_password="Pw-123456789", stream_encryption=True)):
        assert not build_preview_command(cfg)[-1].endswith("/camera")
