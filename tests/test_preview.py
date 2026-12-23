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
    assert cmd[cmd.index("-i") + 1] == "rtsps://127.0.0.1:8322/camera"
    assert cmd[-1] == preview_publish_url(Config(stream_encryption=True)) == "rtsps://127.0.0.1:8322/preview"


def test_preview_never_publishes_to_the_camera_path():
    for cfg in (Config(), Config(stream_password="Pw-123456789", stream_encryption=True)):
        assert not build_preview_command(cfg)[-1].endswith("/camera")


# ---------- the picture right on the page, behind the page's own login (v0.2.7) ----------

import base64  # noqa: E402
import io  # noqa: E402
import urllib.error  # noqa: E402

import pytest  # noqa: E402
from test_web import FakeSystem, auth  # noqa: E402

from ezcam.config import save_atomic, to_text  # noqa: E402
from ezcam.preview import PreviewError, webrtc_answer  # noqa: E402
from ezcam.web import create_app  # noqa: E402

OFFER = "v=0\r\no=- 1 1 IN IP4 0.0.0.0\r\ns=-\r\n"
ANSWER = "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 101\r\na=rtpmap:101 H264/90000\r\nm=audio 9 UDP/TLS/RTP/SAVPF 96\r\n"


def _server(body=ANSWER, error=None):
    """The stream server's side: remembers what it was asked."""
    asked = []

    def opener(req, timeout):
        asked.append(req)
        if isinstance(error, urllib.error.HTTPError) or isinstance(error, OSError):
            raise error
        return io.BytesIO(body.encode())
    return opener, asked


def _http_error(code, text):
    return urllib.error.HTTPError("http://x", code, "x", {}, io.BytesIO(('{"status":"error","error":"%s"}' % text).encode()))


def test_the_box_logs_in_to_the_stream_for_the_page():
    opener, asked = _server()
    cfg = Config(stream_password="Pw-1234567&", stream_encryption=True)
    assert webrtc_answer(cfg, OFFER, opener) == ANSWER
    req = asked[0]
    assert req.full_url == "http://127.0.0.1:8889/preview/whep" and req.data == OFFER.encode()
    assert req.get_header("Content-type") == "application/sdp"
    assert base64.b64decode(req.get_header("Authorization").split()[1]).decode() == "ezcam:Pw-1234567&"
    opener, asked = _server()
    webrtc_answer(Config(), OFFER, opener)
    assert asked[0].get_header("Authorization") is None


@pytest.mark.parametrize("body, error, words", [
    (ANSWER.replace("m=video 9", "m=video 0"), None, "can't show H.264 video.*another browser"),
    (ANSWER, _http_error(400, "source of path 'preview' has timed out"), "The stream didn't start"),
    (ANSWER, _http_error(401, "authentication error"), "isn't ready"),
    (ANSWER, ConnectionRefusedError(), "isn't ready"),
    (ANSWER, TimeoutError(), "isn't ready"),
    ("<html>", None, "isn't ready"),
])
def test_failures_are_said_in_plain_words(body, error, words):
    opener, _ = _server(body, error)
    with pytest.raises(PreviewError, match=words) as e:
        webrtc_answer(Config(stream_password="Secret-pw-1"), OFFER, opener)
    assert "Secret-pw-1" not in str(e.value) and "ezcam:" not in str(e.value)


def test_a_browser_without_hevc_is_told_about_h264():
    opener, _ = _server(ANSWER.replace("m=video 9", "m=video 0"))
    with pytest.raises(PreviewError, match="can't show HEVC.*choose H.264") as e:
        webrtc_answer(Config(video_codec="hevc"), OFFER, opener)
    assert e.value.final                                 # the page waits a minute instead of retrying at once


def test_the_page_login_is_the_only_one_the_preview_needs(tmp_path, monkeypatch):
    import ezcam.web as web
    fake = FakeSystem(tmp_path)
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", web_password="pagepw", stream_password="Stream-pw-1",
                                           stream_encryption=True)))
    seen = []
    monkeypatch.setattr(web, "webrtc_answer", lambda cfg, offer: seen.append((cfg.stream_password, offer)) or ANSWER)
    c = create_app(fake).test_client()
    host = {"Host": "192.168.1.50"}
    page = c.get("/", headers={**host, **auth("pagepw")}).get_data(as_text=True)
    assert 'id="preview_video"' in page and "<iframe" not in page and ":8889" not in page
    assert "Stream-pw-1" not in page and "Open preview" not in page
    assert c.post("/api/preview", json={"sdp": OFFER}, headers=host).status_code == 401 and seen == []
    r = c.post("/api/preview", json={"sdp": OFFER}, headers={**host, **auth("pagepw")})
    assert r.status_code == 200 and r.get_json() == {"ok": True, "sdp": ANSWER}
    assert r.headers["Cache-Control"] == "no-store" and seen == [("Stream-pw-1", OFFER)]


def test_bad_preview_requests_never_reach_the_stream_server(tmp_path, monkeypatch):
    import ezcam.web as web
    monkeypatch.setattr(web, "webrtc_answer", lambda cfg, offer: pytest.fail("asked the stream server"))
    c = create_app(FakeSystem(tmp_path)).test_client()
    for body in ({}, {"sdp": ""}, {"sdp": 5}, {"sdp": "hello"}, {"sdp": "v=0" + "x" * 70000}, ["v=0"]):
        assert c.post("/api/preview", json=body, headers={"Host": "192.168.1.50"}).status_code == 400, str(body)[:40]
    assert c.post("/api/preview", json={"sdp": OFFER}, headers={"Host": "evil.example.com"}).status_code == 403


def test_a_failed_preview_is_an_answer_the_page_can_show(tmp_path, monkeypatch):
    import ezcam.web as web

    def fail(cfg, offer):
        raise PreviewError("The stream server isn't ready. Trying again.")
    monkeypatch.setattr(web, "webrtc_answer", fail)
    r = create_app(FakeSystem(tmp_path)).test_client().post("/api/preview", json={"sdp": OFFER}, headers={"Host": "192.168.1.50"})
    assert r.status_code == 503 and r.get_json() == {"ok": False, "error": "The stream server isn't ready. Trying again."}


def test_the_helper_reads_from_the_running_server_not_the_next_settings(monkeypatch):
    """Two saves in a row on a real box: the helper asked at the new settings' port while the server
    still ran with the old ones, and the server waited for it instead of stopping."""
    import re
    from ezcam import preview
    from ezcam.mediamtx import render_config
    ran = []
    monkeypatch.setattr(preview.os, "execvp", lambda name, cmd: ran.append(cmd))
    for cfg in (Config(stream_password="Pw-123456789"), Config(stream_password="Pw-123456789", stream_encryption=True)):
        line = re.search(r"runOnDemand: (.+)", render_config(cfg, "k", "c")).group(1)
        assert "Pw-123456789" not in line
        preview.main(line.split("ezcam.preview")[1].split())
        assert ran[-1] == build_preview_command(cfg)
