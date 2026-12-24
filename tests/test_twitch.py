from dataclasses import replace

from ezcam.config import Config, parse, to_text
from ezcam.encoder import EncoderChoice
from ezcam.twitch import TwitchControl, build_twitch_command, mask, source_url

VAAPI = EncoderChoice("vaapi", "iHD", True, True)
SW = EncoderChoice("software", None, False)
KEY = "live_123456789_AbCdEfGhIjKlMnOp"


def test_settings():
    c = parse("").config
    assert (c.twitch_mode, c.twitch_stream_key, c.twitch_server, c.twitch_bitrate_mbps, c.twitch_backup_minutes) == \
        ("off", "", "rtmps://live.twitch.tv/app", 6, 10)
    c = parse(f"twitch_mode = backup\ntwitch_stream_key = {KEY}\ntwitch_bitrate_mbps = 8\ntwitch_backup_minutes = 30").config
    assert (c.twitch_mode, c.twitch_stream_key, c.twitch_bitrate_mbps, c.twitch_backup_minutes) == ("backup", KEY, 8, 30)
    for bad in ("twitch_mode = sometimes", "twitch_stream_key = has space", "twitch_stream_key = a;b",
                "twitch_server = ftp://x", "twitch_bitrate_mbps = 50", "twitch_backup_minutes = 0"):
        assert parse(bad).warnings, bad
    assert "twitch_mode = off" in to_text(Config())
    from ezcam.apply import actions_for
    assert actions_for({"twitch_mode"}) == ["twitch"] and actions_for({"twitch_stream_key"}) == ["twitch"]


def test_reads_the_boxs_own_stream():
    assert source_url(Config()) == "rtsp://127.0.0.1:8554/camera"
    assert source_url(Config(stream_password="Stream-Pass_1", stream_encryption=True)) == \
        "rtsps://127.0.0.1:8322/camera"


def test_command_re_encodes_on_the_graphics_chip_at_twitchs_bitrate():
    cmd = build_twitch_command(Config(twitch_stream_key=KEY, twitch_bitrate_mbps=6), VAAPI, fps=60)
    s = " ".join(cmd)
    assert "-hwaccel vaapi" in s and "-hwaccel_output_format vaapi" in s and "-c:v h264_vaapi" in s
    assert cmd[cmd.index("-b:v") + 1] == "6M" and cmd[cmd.index("-g") + 1] == "120"     # a keyframe every 2 s
    assert cmd[cmd.index("-c:a") + 1] == "copy"
    assert cmd[-3:] == ["-f", "flv", f"rtmps://live.twitch.tv/app/{KEY}"]


def test_command_without_hardware_encoding_uses_the_processor():
    cmd = build_twitch_command(Config(twitch_stream_key=KEY), SW, fps=30)
    assert "-hwaccel" not in cmd and cmd[cmd.index("-c:v") + 1] == "libx264" and cmd[cmd.index("-g") + 1] == "60"


def test_the_key_never_reaches_the_logs():
    line = f"[flv @ 0x55] rtmps://live.twitch.tv/app/{KEY}: Input/output error"
    assert mask(line, KEY) == "[flv @ 0x55] rtmps://live.twitch.tv/app/****: Input/output error"
    assert mask("nothing secret", "") == "nothing secret"


# ---------- when the box goes live on Twitch ----------

def control():
    return TwitchControl(armed_after_s=300)


def test_off_and_without_a_key_never():
    c = control()
    assert c.decide(0, Config(), viewer=False, streaming=True) is False
    assert c.decide(0, Config(twitch_mode="always"), viewer=False, streaming=True) is False     # no key


def test_always_while_the_camera_streams():
    c = control()
    cfg = Config(twitch_mode="always", twitch_stream_key=KEY)
    assert c.decide(0, cfg, viewer=True, streaming=True) is True
    assert c.decide(5, cfg, viewer=True, streaming=False) is False


def test_manual_follows_the_button():
    c = control()
    cfg = Config(twitch_mode="manual", twitch_stream_key=KEY)
    assert c.decide(0, cfg, viewer=False, streaming=True) is False
    c.manual = True
    assert c.decide(1, cfg, viewer=False, streaming=True) is True


def test_backup_only_after_a_real_session_and_only_for_a_while():
    c = control()
    cfg = Config(twitch_mode="backup", twitch_stream_key=KEY, twitch_backup_minutes=10)
    # Streamlabs never connected: closing it is not a crash.
    assert c.decide(0, cfg, viewer=False, streaming=True) is False
    # Connected for 2 minutes then gone: too short to count as a session.
    c.decide(10, cfg, viewer=True, streaming=True)
    assert c.decide(130, cfg, viewer=False, streaming=True) is False
    # A real session (over 5 minutes), then it drops: the box takes over...
    c.decide(200, cfg, viewer=True, streaming=True)
    c.decide(600, cfg, viewer=True, streaming=True)
    assert c.decide(605, cfg, viewer=False, streaming=True) is False           # (it may only be reconnecting)
    assert c.decide(626, cfg, viewer=False, streaming=True) is True
    assert c.decide(605 + 9 * 60, cfg, viewer=False, streaming=True) is True
    # ...for 10 minutes at most,
    assert c.decide(605 + 10 * 60 + 1, cfg, viewer=False, streaming=True) is False
    assert c.decide(605 + 20 * 60, cfg, viewer=False, streaming=True) is False


def test_backup_hands_back_when_the_streaming_software_returns():
    c = control()
    cfg = Config(twitch_mode="backup", twitch_stream_key=KEY)
    c.decide(0, cfg, viewer=True, streaming=True)
    c.decide(400, cfg, viewer=True, streaming=True)
    c.decide(402, cfg, viewer=False, streaming=True)
    assert c.decide(430, cfg, viewer=False, streaming=True) is True
    assert c.decide(470, cfg, viewer=True, streaming=True) is False


def test_stop_button_cancels_a_backup():
    c = control()
    cfg = Config(twitch_mode="backup", twitch_stream_key=KEY)
    c.decide(0, cfg, viewer=True, streaming=True)
    c.decide(400, cfg, viewer=True, streaming=True)
    c.decide(402, cfg, viewer=False, streaming=True)
    assert c.decide(430, cfg, viewer=False, streaming=True) is True
    c.stop_backup()
    assert c.decide(440, cfg, viewer=False, streaming=True) is False


# ---------- the backup only takes over if you were live (v0.2.5) ----------

def _backup_cfg(**over):
    return replace(Config(twitch_mode="backup", twitch_stream_key="k", live_detection="streamlabs",
                          streamlabs_token="t"), **over)


def test_backup_needs_live_when_streamlabs_left():
    c = TwitchControl()
    cfg = _backup_cfg()
    c.decide(0, cfg, True, True, live=True)
    c.decide(400, cfg, True, True, live=False)              # the stream ended, Streamlabs still open
    c.decide(402, cfg, False, True, live=False)                   # then closed it: no backup
    assert c.decide(430, cfg, False, True, live=False) is False
    c2 = TwitchControl()
    c2.decide(0, cfg, True, True, live=True)
    c2.decide(400, cfg, True, True, live=True)
    c2.decide(402, cfg, False, True, live=True)                   # dropped out mid-stream: backup
    assert c2.decide(430, cfg, False, True, live=True) is True


def test_backup_unchanged_with_detection_off():
    c = TwitchControl()
    cfg = _backup_cfg(live_detection="off")
    c.decide(0, cfg, True, True, live=None)
    c.decide(400, cfg, True, True, live=None)
    c.decide(402, cfg, False, True, live=None)
    assert c.decide(430, cfg, False, True, live=None) is True
    c2 = TwitchControl()
    guard_off = _backup_cfg(live_backup_guard=False)
    c2.decide(0, guard_off, True, True, live=False)
    c2.decide(400, guard_off, True, True, live=False)
    c2.decide(402, guard_off, False, True, live=False)
    assert c2.decide(430, guard_off, False, True, live=False) is True     # the switch is off: today's rule


def test_a_stalled_connection_to_twitch_is_given_up_after_seconds():
    cmd = build_twitch_command(Config(twitch_stream_key="live_1_x"), EncoderChoice("vaapi", "iHD", True), 60.0)
    assert int(cmd[cmd.index("-rw_timeout") + 1]) == 5_000_000
    assert cmd.index("-rw_timeout") > cmd.index("-i")                  # the way out, not the box's own stream


# ---------- the backup waits: OBS may only be reconnecting (v0.3.0) ----------

def _play(c, cfg, *steps, every=2):
    """steps: (seconds, viewer, streaming); returns the seconds at which the box was live."""
    now, live = 0, []
    for seconds, viewer, streaming in steps:
        for _ in range(0, seconds, every):
            if c.decide(now, cfg, viewer, streaming):
                live.append(now)
            now += every
    return live


BACKUP = Config(twitch_mode="backup", twitch_stream_key="k", twitch_backup_minutes=10)


def test_a_restart_of_the_boxs_own_stream_is_no_drop_out():
    # Found with tests/life.py: a changed setting put the box live with the same key while OBS was live.
    # OBS tries again after 10 seconds, and needs a moment to connect.
    assert _play(control(), BACKUP, (400, True, True), (6, False, False), (14, False, True), (60, True, True)) == []


def test_a_short_wifi_dip_is_no_drop_out_and_the_session_goes_on():
    c = control()
    live = _play(c, BACKUP, (400, True, True), (16, False, True), (60, True, True), (60, False, True))
    assert live and live[0] == 400 + 16 + 60 + 20                # crashed for good a minute later: the backup still comes


def test_a_long_absence_starts_a_new_session():
    assert _play(control(), replace(BACKUP, twitch_backup_minutes=1), (400, True, True), (120, False, True), (100, True, True),
                 (100, False, True))[-1] < 520


def test_a_backup_goes_on_at_once_after_a_restart_of_the_stream():
    live = _play(control(), BACKUP, (400, True, True), (40, False, True), (4, False, False), (10, False, True))
    assert 442 not in live and 444 in live


def test_a_backup_waits_again_when_the_stream_was_gone_for_long():
    # Found by a simulated life: while the backup ran, the camera was unplugged for 6 minutes, and OBS was opened
    # meanwhile. With the camera back, the backup went live at once, 5 seconds before OBS could connect.
    cfg = Config(twitch_mode="backup", twitch_stream_key="k", twitch_backup_minutes=30)
    c = TwitchControl()
    for t in range(0, 400, 2):
        c.decide(t, cfg, viewer=True, streaming=True)
    assert [c.decide(t, cfg, viewer=False, streaming=True) for t in range(400, 424, 2)][-1] is True     # it stepped in
    assert not any(c.decide(t, cfg, viewer=False, streaming=False) for t in range(424, 784, 2))
    after = [c.decide(t, cfg, viewer=False, streaming=True) for t in range(784, 820, 2)]
    assert after[:10] == [False] * 10 and after[-1] is True         # 20 seconds for OBS, then it goes on
    # A restart of the box's own stream is no such break.
    assert not c.decide(820, cfg, viewer=False, streaming=False)
    assert c.decide(830, cfg, viewer=False, streaming=True) is True


def test_no_backup_after_the_stop_button():
    c = control()
    _play(c, BACKUP, (400, True, True))
    c.stop_backup()                                              # the stream was switched off on the page
    now = [400 + 2 * n for n in range(200)]
    assert not any(c.decide(t, BACKUP, False, t > 500) for t in now)       # switched on again later: still not live


def test_shorter_backup_minutes_count_for_the_backup_that_is_running():
    c = control()
    assert _play(c, BACKUP, (400, True, True), (100, False, True))[-1] == 498
    assert c.decide(500, replace(BACKUP, twitch_backup_minutes=1), False, True) is False


def test_silence_of_the_stream_server_is_no_absence_of_obs():
    # tests/life.py: OBS was about to reconnect when the stream server stopped answering. Nothing was known
    # for 30 seconds, and the box went live.
    c = control()
    assert _play(c, BACKUP, (400, True, True), (8, False, True), (30, False, None), (18, False, True), (60, True, True)) == []
    # A backup that is running goes on, though.
    live = _play(control(), BACKUP, (400, True, True), (40, False, True), (10, False, None), (10, False, True))
    assert live == list(range(420, 460, 2))
