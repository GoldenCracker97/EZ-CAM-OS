"""No password in anything the page shows or saves from the logs."""
from ezcam.config import Config, save_atomic, to_text
from ezcam.redact import redact_chunks, redactor
from ezcam.web import create_app
from test_web import FakeSystem, auth

CFG = Config(wifi_ssid="Home", wifi_password="hunter2hunter", stream_password="S&cret-pw 1", web_password="abc",
             twitch_stream_key="live_123_abcDEF")


def test_todays_secrets_and_old_ones_are_hidden():
    hide = redactor(CFG, "HotSpot234")
    line = ("Error opening input file rtsps://ezcam:AnOldPassword9@127.0.0.1:8322/camera. srt://x:8890?passphrase=older-one&a=1 "
            "psk hunter2hunter S&cret-pw 1 S%26cret-pw%201 HotSpot234 rtmps://live.twitch.tv/app/live_9_oldkey")
    out = hide(line)
    for secret in ("AnOldPassword9", "older-one", "hunter2hunter", "cret-pw", "HotSpot234", "oldkey"):
        assert secret not in out, secret
    assert "rtsps://ezcam:***@127.0.0.1:8322/camera" in out and "passphrase=***&a=1" in out


def test_ordinary_lines_stay_as_they_are():
    hide = redactor(CFG)
    for line in ("2026-12-23T05:58:54 ezcam mediamtx[1]: INF [RTSP] started with listeners on :8554 (TCP/RTSP), :8000 (UDP/RTP)",
                 "GET https://ezcam.local/api/status at 10:22", "abc is too short to hide everywhere", "mail user@example.com"):
        assert hide(line) == line


def test_a_secret_across_two_pieces_is_hidden():
    whole = b"first line\nwifi hunter2hunter end\nlast without a line break hunter2hunter"
    for cut in range(1, len(whole)):
        out = b"".join(redact_chunks([whole[:cut], whole[cut:]], redactor(CFG)))
        assert b"hunter2" not in out and out.startswith(b"first line\n") and out.count(b"\n") == 2, cut


def test_log_view_and_download_are_covered(tmp_path):
    fake = FakeSystem(tmp_path)
    save_atomic(fake.saved, to_text(CFG))
    leak = "Error opening rtsps://ezcam:Leaked-pw-77@127.0.0.1 and hunter2hunter\n"
    fake.logs = lambda n: leak
    fake.timeline = lambda n: leak
    fake.log_chunks = lambda span: [leak.encode()[:30], leak.encode()[30:]]
    c = create_app(fake).test_client()
    for path in ("/api/logs", "/api/logs?view=timeline", "/api/logs/download"):
        text = c.get(path, headers={"Host": "192.168.1.50", **auth("abc")}).get_data(as_text=True)
        assert "Error opening" in text and "Leaked-pw" not in text and "hunter2" not in text, path


def test_the_boxs_own_readers_carry_no_password():
    from ezcam.mediamtx import render_config
    from ezcam.preview import build_preview_command
    from ezcam.twitch import source_url
    for cfg in (CFG, Config(stream_password="Another-pw-1", stream_encryption=True)):
        assert "@" not in source_url(cfg) and cfg.stream_password not in " ".join(build_preview_command(cfg))
        y = render_config(cfg, "k", "c")
        local, viewers = y[y.index("  # Only the box itself"):y.index("  # Who may watch")], y[y.index("  # Who may watch"):y.index("api: true")]
        assert '"127.0.0.1", "::1"' in local and "action: read" in local
        assert "pass: " in viewers and "user: ezcam" in viewers and "publish" not in viewers     # everyone else needs it
