from pathlib import Path

import ezcam
from ezcam.config import (
    Config,
    blank_text,
    changed_keys,
    load_saved,
    parse,
    read_text_file,
    save_atomic,
    to_text,
)


def test_defaults_when_empty():
    r = parse("")
    assert r.config == Config()
    assert any("wifi_ssid" in w for w in r.warnings)


def test_basic_values():
    r = parse(
        "wifi_ssid = Home\nwifi_password = hunter22\nvideo_bitrate_mbps = 20\n"
        "framerate = 30\ncamera = Cam Link 4K\n"
    )
    assert (r.config.wifi_ssid, r.config.wifi_password) == ("Home", "hunter22")
    assert r.config.video_bitrate_mbps == 20 and r.config.framerate == 30
    assert r.config.camera == "Cam Link 4K" and r.warnings == []


def test_bom_and_crlf(tmp_path):
    p = tmp_path / "ezcam.conf"
    p.write_bytes(b"\xef\xbb\xbfwifi_ssid = Home\r\nwifi_password = hunter22\r\n")
    r = parse(read_text_file(p))
    assert r.config.wifi_ssid == "Home" and r.config.wifi_password == "hunter22"


def test_cp1252_fallback(tmp_path):
    p = tmp_path / "ezcam.conf"
    p.write_bytes("wifi_ssid = Caf\xe9\n".encode("cp1252"))
    assert parse(read_text_file(p)).config.wifi_ssid == "Café"


def test_password_kept_verbatim():
    r = parse("wifi_ssid = My Net # 2\nwifi_password = pa#ss = w0rd  \n")
    assert r.config.wifi_ssid == "My Net # 2"
    assert r.config.wifi_password == "pa#ss = w0rd"
    assert parse('wifi_password = "  spaced  "\n').config.wifi_password == "  spaced  "


def test_inline_comment_stripped_for_normal_keys():
    assert parse("camera = auto   # comment\n").config.camera == "auto"


def test_invalid_values_fall_back_with_warning():
    r = parse(
        "wifi_ssid=x\nvideo_bitrate_mbps = lots\nhostname = Bad_Name\nframerate = 500\n"
        "setup_hotspot_password = short\nssh_enabled = maybe\n"
    )
    c = r.config
    assert (
        c.video_bitrate_mbps,
        c.hostname,
        c.framerate,
        c.setup_hotspot_password,
        c.ssh_enabled,
    ) == (12, "ezcam", None, "", False)            # empty hotspot password: the box's own
    for key in (
        "video_bitrate_mbps",
        "hostname",
        "framerate",
        "setup_hotspot_password",
        "ssh_enabled",
    ):
        assert any(key in w for w in r.warnings), key


def test_hostname_lowercased_and_country_uppercased():
    c = parse("wifi_ssid=x\nhostname = MyCam\nwifi_country = gb\n").config
    assert c.hostname == "mycam" and c.wifi_country == "GB"


def test_bitrate_decimal_rounded():
    assert parse("wifi_ssid=x\nvideo_bitrate_mbps = 15.6\n").config.video_bitrate_mbps == 16


def test_odd_wifi_password_kept_with_warning():
    r = parse("wifi_ssid=x\nwifi_password = short\n")
    assert r.config.wifi_password == "short"
    assert any("wifi_password" in w for w in r.warnings)


def test_unknown_key_and_garbage_line_warn():
    r = parse("wifi_ssid=x\ncolour = blue\njust some words\n")
    assert any("colour" in w for w in r.warnings)
    assert any("line 3" in w for w in r.warnings)


def test_duplicate_key_last_wins():
    r = parse("wifi_ssid=a\nwifi_ssid=b\n")
    assert r.config.wifi_ssid == "b" and any("wifi_ssid" in w for w in r.warnings)


def test_ssh_needs_password():
    r = parse("wifi_ssid=x\nssh_enabled = yes\nssh_password = abc\n")
    assert r.config.ssh_enabled is False
    assert any("ssh_password" in w for w in r.warnings)


def test_round_trip():
    c = Config(
        wifi_ssid="Home",
        wifi_password=" pad ",
        framerate=30,
        ssh_enabled=True,
        ssh_password="longenough",
    )
    assert parse(to_text(c)).config == c


def test_round_trip_password_with_quote_and_hash():
    c = Config(wifi_ssid='"quoted" # net', wifi_password='p"w#rd = 1')
    assert parse(to_text(c)).config == c


def test_example_file_is_the_blank_template():
    from ezcam.config import blank_text
    example = (Path(ezcam.__file__).parent / "ezcam.conf.example").read_text()
    assert example == blank_text()


def test_the_blank_template_sets_nothing():
    from ezcam.config import blank_text
    r = parse(blank_text())
    assert r.present == set()
    assert all(w.startswith("wifi_ssid is not set") for w in r.warnings)   # true of the file, not the box
    assert "wifi_ssid =" in blank_text() and "# hostname = ezcam" in blank_text()


def test_only_filled_in_settings_are_present():
    r = parse("wifi_ssid = Home\nwifi_password =\n# hostname = cam2\nvideo_bitrate_mbps = 20\n")
    assert r.present == {"wifi_ssid", "video_bitrate_mbps"}
    assert "video_bitrate_mbps" not in parse("video_bitrate_mbps = lots\n").present     # refused: not present


def test_changed_keys():
    assert changed_keys(Config(), Config(hostname="cam2", camera="x")) == {"hostname", "camera"}


def test_save_atomic_and_load_saved(tmp_path):
    p = tmp_path / "ezcam.conf"
    save_atomic(p, to_text(Config(wifi_ssid="Home")))
    assert load_saved(p).config.wifi_ssid == "Home"
    assert not list(tmp_path.glob("*.tmp"))
    assert load_saved(tmp_path / "missing.conf").config == Config()


def test_garbage_line_warning_does_not_echo_the_line():
    r = parse("wifi_ssid=x\nwifi_password: hunter22secret\n")
    assert any("line 2" in w for w in r.warnings)
    assert not any("hunter22secret" in w for w in r.warnings)


def test_framerate_with_non_ascii_digit_falls_back():
    r = parse("wifi_ssid=x\nframerate = 3\u00b2\n")
    assert r.config.framerate is None and any("framerate" in w for w in r.warnings)


def test_utf16_file_is_read(tmp_path):
    for enc in ("utf-16", "utf-16-le", "utf-16-be"):
        p = tmp_path / f"{enc}.conf"
        bom = {"utf-16-le": b"\xff\xfe", "utf-16-be": b"\xfe\xff"}.get(enc, b"")
        p.write_bytes(bom + "wifi_ssid = Home\r\nwifi_password = hunter22\r\n".encode(enc))
        assert parse(read_text_file(p)).config.wifi_ssid == "Home", enc


def test_camera_name_with_hash_round_trips():
    c = Config(wifi_ssid="x", camera="USB Camera #2")
    assert parse(to_text(c)).config == c
    c = Config(wifi_ssid="x", camera='27" Cam #1')
    assert parse(to_text(c)).config == c


def test_quoted_value_keeps_hash_and_allows_trailing_comment():
    assert parse('wifi_ssid=x\ncamera = "Cam #1"   # the good one\n').config.camera == "Cam #1"


def test_mic_setting_defaults_and_normalises():
    assert parse("wifi_ssid=x\n").config.mic == "auto"
    assert parse("wifi_ssid=x\nmic = AUTO\n").config.mic == "auto"
    assert parse("wifi_ssid=x\nmic = None\n").config.mic == "none"
    r = parse("wifi_ssid=x\nmic = AT2020USB+\n")
    assert r.config.mic == "AT2020USB+" and not any("mic" in w.split(":")[0] for w in r.warnings)


def test_mic_setting_round_trips_and_is_in_the_file():
    c = Config(wifi_ssid="x", mic="HD Pro Webcam C920")
    assert parse(to_text(c)).config == c
    assert "\nmic = auto\n" in to_text(Config())
    assert changed_keys(Config(), Config(mic="none")) == {"mic"}


def test_empty_mic_falls_back_with_warning():
    r = parse("wifi_ssid=x\nmic =\n")
    assert r.config.mic == "auto" and any(w.startswith("mic:") for w in r.warnings)


def test_stream_security_defaults_off():
    c = parse("wifi_ssid=x\n").config
    assert c.stream_password == "" and c.stream_encryption is False


def test_stream_password_and_encryption_parse_and_round_trip():
    r = parse("wifi_ssid=x\nstream_password = My-Stream_Pass.1\nstream_encryption = yes\n")
    assert r.config.stream_password == "My-Stream_Pass.1" and r.config.stream_encryption is True
    assert not [w for w in r.warnings if "stream" in w]
    assert parse(to_text(r.config)).config == r.config
    assert "\nstream_password =\n" in to_text(Config()) and "\nstream_encryption = false\n" in to_text(Config())


def test_invalid_stream_password_is_ignored_with_clear_warning():
    for bad_pw in ("short", "has space in it", "bad:chars:here", "x" * 65):
        r = parse(f"wifi_ssid=x\nstream_password = {bad_pw}\n")
        assert r.config.stream_password == "", bad_pw
        assert any("stream password" in w and "NO password" in w for w in r.warnings), bad_pw


def test_bad_stream_encryption_value_falls_back():
    r = parse("wifi_ssid=x\nstream_encryption = maybe\n")
    assert r.config.stream_encryption is False and any("stream_encryption" in w for w in r.warnings)


def test_update_url_is_optional_and_hidden_unless_set():
    assert parse("wifi_ssid=x\n").config.update_url == ""
    assert "update_url" not in to_text(Config())
    c = Config(wifi_ssid="x", update_url="http://10.0.2.2:18999/current")
    assert "update_url = http://10.0.2.2:18999/current" in to_text(c)
    assert parse(to_text(c)).config == c


def test_bad_update_url_is_ignored():
    r = parse("wifi_ssid=x\nupdate_url = ftp://nope\n")
    assert r.config.update_url == "" and any("update_url" in w for w in r.warnings)


# ---------- page theme ----------

def test_theme_defaults_and_is_read_forgivingly():
    from ezcam.config import THEMES

    assert list(THEMES) == ["default", "christmas", "purple-green", "orange-black"]
    assert parse("wifi_ssid=x\n").config.theme == "default"
    assert parse("theme = Christmas\n").config.theme == "christmas"
    assert parse("theme = Purple Green\n").config.theme == "purple-green"
    assert parse("theme = orange_black\n").config.theme == "orange-black"


def test_unknown_theme_falls_back_with_a_warning():
    r = parse("theme = neon\n")
    assert r.config.theme == "default"
    assert any("theme" in w and "christmas" in w for w in r.warnings)


def test_theme_is_written_with_its_choices():
    text = to_text(Config(theme="orange-black"))
    assert "theme = orange-black\n" in text
    assert "# look of the status page: default, christmas, purple-green or orange-black\n" in text
    assert parse(text).config.theme == "orange-black"


# ---------- sound delay ----------

def test_sound_delay_defaults_to_none_and_accepts_milliseconds():
    assert parse("").config.audio_delay_ms == 0
    assert parse("audio_delay_ms = 150").config.audio_delay_ms == 150
    assert parse("audio_delay_ms = 2000").config.audio_delay_ms == 2000


def test_sound_delay_out_of_range_is_refused():
    for bad in ("-50", "2001", "lots"):
        r = parse(f"audio_delay_ms = {bad}")
        assert r.config.audio_delay_ms == 0 and any("audio_delay_ms" in w for w in r.warnings), bad


def test_sound_delay_is_written_and_restarts_the_stream():
    from ezcam.apply import actions_for

    assert "audio_delay_ms = 150" in to_text(Config(audio_delay_ms=150))
    assert actions_for({"audio_delay_ms"}) == ["pipeline"]


# ---------- test camera (only for the VM test) ----------

def test_test_camera_setting_is_hidden_unless_on():
    assert parse("").config.test_camera is False
    assert parse("test_camera = true").config.test_camera is True
    assert "test_camera" not in to_text(Config())
    assert "test_camera = true" in to_text(Config(test_camera=True))


# ---------- video codec (v0.1.8) ----------

def test_video_codec_setting():
    assert parse("").config.video_codec == "h264"
    assert parse("video_codec = HEVC").config.video_codec == "hevc"
    assert parse("video_codec = h265").config.video_codec == "hevc"
    r = parse("video_codec = vp9")
    assert r.config.video_codec == "h264" and any("video_codec" in w for w in r.warnings)
    assert "video_codec = h264" in to_text(Config())
    from ezcam.apply import actions_for
    assert actions_for({"video_codec"}) == ["pipeline"]


def test_srt_delay_setting():
    assert parse("").config.srt_latency_ms == 300
    assert parse("srt_latency_ms = 800").config.srt_latency_ms == 800
    for bad in ("50", "5000", "slow"):
        r = parse(f"srt_latency_ms = {bad}")
        assert r.config.srt_latency_ms == 300 and any("srt_latency_ms" in w for w in r.warnings), bad
    from ezcam.apply import actions_for
    assert actions_for({"srt_latency_ms"}) == ["stream", "pipeline"]   # like the other stream server settings


def test_protocol_setting():
    assert parse("").config.protocol == "both"
    for raw, want in (("RTSP", "rtsp"), ("srt", "srt"), ("both", "both"), ("rtsp and srt", "both")):
        assert parse(f"protocol = {raw}").config.protocol == want, raw
    r = parse("protocol = rtmp")
    assert r.config.protocol == "both" and any("protocol" in w for w in r.warnings)
    from ezcam.apply import actions_for
    assert actions_for({"protocol"}) == ["stream", "pipeline"]


def test_extras_settings():
    c = parse("").config
    assert (c.pip_camera, c.pip_corner, c.pip_size_pct, c.logo_enabled, c.logo_corner, c.logo_size_pct, c.brb_enabled) == \
        ("", "bottom-right", 25, False, "top-right", 12, False)
    c = parse("pip_camera = HD Pro Webcam C920\npip_corner = top-left\npip_size_pct = 30\nlogo_enabled = yes\n"
              "logo_corner = bottom-left\nlogo_size_pct = 20\nbrb_enabled = true").config
    assert (c.pip_camera, c.pip_corner, c.pip_size_pct, c.logo_enabled, c.logo_corner, c.logo_size_pct, c.brb_enabled) == \
        ("HD Pro Webcam C920", "top-left", 30, True, "bottom-left", 20, True)
    for bad in ("pip_corner = middle", "pip_size_pct = 80", "logo_size_pct = 1", "brb_enabled = maybe"):
        assert parse(bad).warnings, bad
    from ezcam.apply import actions_for
    assert actions_for({"pip_camera"}) == ["pipeline"] and actions_for({"brb_enabled"}) == ["pipeline"]


def test_wifi_band_setting():
    from ezcam.config import parse
    assert parse("wifi_band = 5").config.wifi_band == "5"
    assert parse("wifi_band = 5GHz").config.wifi_band == "5"
    assert parse("wifi_band = 2.4 GHz").config.wifi_band == "2.4"
    assert parse("wifi_band = Auto").config.wifi_band == "auto"
    assert parse("").config.wifi_band == "auto"
    bad = parse("wifi_band = 6")
    assert bad.config.wifi_band == "auto" and any("wifi_band" in w for w in bad.warnings)


def test_recording_pieces_default_to_four_hours_and_allow_up_to_240():
    assert Config().recording_file_minutes == 240
    assert parse("recording_file_minutes = 240\n").config.recording_file_minutes == 240
    r = parse("recording_file_minutes = 241\n")
    assert r.config.recording_file_minutes == 240 and any("1 to 240" in w for w in r.warnings)


# ---------- live detection settings (v0.2.5) ----------

def test_live_settings_defaults_and_validation():
    c = Config()
    assert c.live_detection == "off" and c.live_keep_days == 7
    assert c.live_record_only and c.live_badge and c.live_confirm and c.live_backup_guard
    assert c.twitch_channel == c.twitch_client_id == c.twitch_client_secret == c.streamlabs_token == c.streamlabs_address == ""
    r = parse("live_detection = obs\n")
    assert r.config.live_detection == "off" and any("must be off, twitch or streamlabs" in w for w in r.warnings)
    r = parse("live_keep_days = 91\n")
    assert r.config.live_keep_days == 7 and r.warnings
    r = parse("twitch_channel = bad name!\n")
    assert r.config.twitch_channel == "" and r.warnings
    c = parse("live_detection = Streamlabs\nstreamlabs_address = 192.168.1.20\nstreamlabs_token = abc.DEF-123_x\n"
              "twitch_channel = Some_Streamer\nlive_record_only = no\nlive_keep_days = 30\n").config
    assert (c.live_detection, c.streamlabs_address, c.streamlabs_token, c.twitch_channel, c.live_record_only,
            c.live_keep_days) == ("streamlabs", "192.168.1.20", "abc.DEF-123_x", "Some_Streamer", False, 30)
    back = parse(to_text(c)).config
    assert back == c


def test_settings_left_out_of_the_blank_file_still_work_when_typed_in():
    r = parse("live_detection = twitch\nlive_keep_days = 30\n")         # the short file lists few settings
    assert r.config.live_detection == "twitch" and r.config.live_keep_days == 30
    assert {"live_detection", "live_keep_days"} <= r.present


# ---------- friendlier stream password rules (v0.2.5) ----------

def test_stream_password_takes_the_stream_servers_symbols():
    for ok in ("cat@home#1", "Bright(Sun)+42!", "a;b<c>=d[e]^f_g-h,i&j*k$l"):
        assert parse(f"stream_password = {ok}\n").config.stream_password == ok, ok


def test_stream_password_problems_are_said_plainly():
    def why(pw):
        return " ".join(parse(f'stream_password = "{pw}"\n').warnings)
    assert "Spaces can't be used in the stream password" in why("my cat rocks")
    assert "The character “:” can't be used in the stream password" in why("cat:dog:mouse")
    assert "The character “é” can't be used in the stream password" in why("caféteria1")
    assert "at least 8 characters" in why("short1")


# ---------- a simpler blank settings file; removing the page password from a stick (v0.2.6) ----------

def test_the_blank_file_is_short_and_plain():
    text = blank_text()
    lines = text.splitlines()
    assert len(lines) <= 14
    assert "wifi_ssid =" in lines and "wifi_password =" in lines
    assert "# hostname = ezcam" in lines and "# remove_web_password = yes" in lines
    assert "https://ezcam.local" in text
    assert parse(text).present == set()


def test_remove_web_password_clears_it():
    r = parse("remove_web_password = yes\n")
    assert r.config.web_password == "" and "web_password" in r.present
    assert not any("Unknown setting" in w for w in r.warnings)
    assert parse("remove_web_password = no\n").present == set()
    r = parse("remove_web_password = maybe\n")
    assert r.present == set() and any("remove_web_password" in w for w in r.warnings)


def test_remove_web_password_on_a_stick(tmp_path):
    from ezcam.configsource import apply_stick_text
    p = tmp_path / "ezcam.conf"
    save_atomic(p, to_text(Config(wifi_ssid="Home", web_password="forgotten-one")))
    r = apply_stick_text("remove_web_password = yes\n", p)
    assert load_saved(p).config.web_password == "" and "web_password" in r.changed
    assert load_saved(p).config.wifi_ssid == "Home"
