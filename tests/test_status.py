import pytest

from ezcam.config import Config
from ezcam.status import bitrate_mbps, health_summary, summarize

PIPE_CAMLINK = {
    "camera": {"id": "x", "name": "Cam Link 4K", "kind": "camlink", "width": 1920, "height": 1080,
               "fps": 59.94, "pixfmt": "NV12", "interlaced": False},
    "camera_fallback": False,
    "camera_setting": "auto",
    "audio": {"kind": "usb-mic", "name": "Yeti"},
    "encoder": "vaapi",
    "status": "starting",
}
CFG_STATE = {"source": "usb", "stick_label": "STICK", "warnings": ["w1"]}


def summary(pipeline=PIPE_CAMLINK, path_info=None, cfg=Config(hostname="cam"), **kw):
    return summarize(cfg, pipeline, kw.get("config_state", CFG_STATE), path_info,
                     kw.get("wifi", {"ssid": "Home", "signal": 70}), 12.0, kw.get("bitrate", 11.94),
                     health=kw.get("health"))


def test_streaming_summary():
    s = summary(path_info={"ready": True, "readers": [{"type": "rtspSession"}, {"type": "webRTCSession"}]})
    assert s["stream_url"] == "rtsp://cam.local:8554/camera" and s["camera_status"] == "streaming"
    assert s["camera_label"] == "Streaming" and s["camera_name"] == "Cam Link 4K"
    assert s["resolution"] == "1920x1080 @ 59.94 fps"
    assert s["streamlabs_connected"] is True and s["bitrate_mbps"] == 11.9
    assert s["encoder_label"] == "Hardware (Intel)" and s["audio_label"] == "USB mic: Yeti"
    assert s["config_source"] == {"source": "usb", "stick_label": "STICK"}
    assert s["warnings"] == ["w1"] and s["wifi"] == {"ssid": "Home", "signal": 70} and s["uptime_s"] == 12.0
    assert s["camera_fallback_note"] is None


def test_no_signal():
    s = summary(path_info={"ready": False, "readers": []})
    assert s["camera_status"] == "no_signal" and s["camera_label"] == "No camera signal"


def test_no_camera():
    s = summary(pipeline={**PIPE_CAMLINK, "camera": None, "audio": {"kind": "silent", "name": None},
                          "encoder": "software"}, path_info=None, bitrate=None)
    assert s["camera_status"] == "no_camera" and s["camera_label"] == "No camera connected"
    assert s["resolution"] is None and s["audio_label"] == "No mic (silent audio)"
    assert s["encoder_label"] == "Software" and s["bitrate_mbps"] is None and s["streamlabs_connected"] is False


def test_empty_pipeline_state():
    s = summarize(Config(), {}, {}, None, None, 1.0, None)
    assert s["camera_status"] == "no_camera" and s["config_source"]["source"] == "default"


def test_preview_only_is_not_streamlabs():
    assert summary(path_info={"ready": True, "readers": [{"type": "webRTCSession"}]})["streamlabs_connected"] is False


def test_webcam_mic_label():
    s = summary(pipeline={**PIPE_CAMLINK, "audio": {"kind": "webcam-mic", "name": "C920"}})
    assert s["audio_label"] == "Webcam mic: C920"


def test_fallback_note():
    s = summary(pipeline={**PIPE_CAMLINK, "camera_fallback": True})
    assert s["camera_fallback_note"] == "Chosen camera not found, using automatic choice"


def test_bitrate():
    assert bitrate_mbps((0.0, 0), (2.0, 3_000_000)) == 12.0
    assert bitrate_mbps(None, (1.0, 5)) is None
    assert bitrate_mbps((1.0, 5), (1.0, 10)) is None


def test_camera_audio_label():
    s = summary(pipeline={**PIPE_CAMLINK, "audio": {"kind": "camera-audio", "name": "Cam Link 4K"}})
    assert s["audio_label"] == "Camera audio: Cam Link 4K"


def test_mic_off_label():
    s = summary(pipeline={**PIPE_CAMLINK, "audio": {"kind": "silent", "name": None}, "audio_setting": "none"})
    assert s["audio_label"] == "Microphone off (silent audio)"


def test_audio_fallback_note():
    assert summary()["audio_fallback_note"] is None
    s = summary(pipeline={**PIPE_CAMLINK, "audio_fallback": True})
    assert s["audio_fallback_note"] == "Chosen microphone not found, using automatic choice"


def test_stream_address_and_preview_follow_security_settings():
    s = summary(cfg=Config(hostname="cam"))
    assert s["stream_url"] == "rtsp://cam.local:8554/camera"
    s = summary(cfg=Config(hostname="cam", stream_password="My-Stream_Pass.1", stream_encryption=True))
    assert s["stream_url"] == "rtsps://ezcam:PASSWORD@cam.local:8322/camera"
    assert "My-Stream_Pass.1" not in str(s)


def test_security_notes():
    from ezcam.status import security_notes

    open_notes = security_notes(Config(setup_hotspot_password="ezcamsetup"))   # an older box, still on the shared one
    assert len(open_notes) == 4
    assert any("stream password" in n for n in open_notes) and any("encrypt" in n for n in open_notes)
    assert any("page password" in n for n in open_notes) and any("hotspot" in n for n in open_notes)
    locked = Config(stream_password="My-Stream_Pass.1", stream_encryption=True, web_password="pagepass",
                    setup_hotspot_password="not-the-default")
    assert security_notes(locked) == []
    assert summary(cfg=locked)["security_notes"] == []


def test_security_notes_say_where_the_setting_is():
    from ezcam.status import security_notes

    notes = security_notes(Config(setup_hotspot_password="ezcamsetup"))
    assert len(notes) == 4
    assert all((n.endswith(" below.") or n.endswith(" under Settings, Stream.")) and "_" not in n for n in notes)


# ---------- box health ----------

SNAP = {"at": 1000.0, "cpu_percent": 55.2, "temp_c": 44.4, "mem_used_mb": 2000, "mem_total_mb": 8000, "wifi_dbm": -40,
        "stream": {"camera_fps": 24.04, "encode_fps": 30.0, "repeated": 30, "dropped": 0, "seconds": 5,
                   "stutter": True, "expected_fps": 30}}


def test_health_summary_rounds_for_the_page():
    assert health_summary(SNAP, now=1004.0) == {
        "cpu_percent": 55, "temp_c": 44, "mem_used_mb": 2000, "mem_total_mb": 8000,
        "camera_fps": 24.0, "encode_fps": 30.0, "expected_fps": 30, "repeated": 30, "dropped": 0, "seconds": 5,
        "stutter": True, "restarts_last_hour": 0, "srt": None, "mic_silent_s": 0, "twitch": None,
        "behind_s": 0, "pip_fps": None}


def test_a_stream_far_behind_is_a_warning():
    for behind, said in ((None, False), (2.4, False), (12.3, True)):
        s = summary(health=health_summary(dict(SNAP, behind_s=behind), now=1004.0))
        assert any("12 seconds behind" in w for w in s["warnings"]) is said


def test_health_summary_ignores_old_or_missing_numbers():
    assert health_summary(SNAP, now=1020.0) is None        # the watchdog stopped writing
    assert health_summary({}, now=1000.0) is None
    assert health_summary({"at": "soon"}, now=1000.0) is None


def test_health_summary_without_a_stream():
    h = health_summary({**SNAP, "stream": None}, now=1000.0)
    assert h["cpu_percent"] == 55 and h["camera_fps"] is None and h["stutter"] is False


def test_stutter_is_a_warning_that_names_the_cause():
    slow_camera = summary(health=health_summary(SNAP, now=1000.0))
    assert slow_camera["warnings"] == ["w1", "The picture is stuttering: the camera is delivering 24 of 30 "
                                             "frames per second."]
    slow_box = dict(SNAP, stream={**SNAP["stream"], "camera_fps": 30.0, "encode_fps": 21.2, "repeated": 0})
    assert summary(health=health_summary(slow_box, now=1000.0))["warnings"][-1] == (
        "The picture is stuttering: the box is encoding 21 of 30 frames per second.")
    other = dict(SNAP, stream={**SNAP["stream"], "camera_fps": 30.0, "dropped": 12, "repeated": 0})
    assert summary(health=health_summary(other, now=1000.0))["warnings"][-1] == (
        "The picture is stuttering: frames are arriving unevenly (0 repeated, 12 dropped in the last 5 seconds).")


def test_no_stutter_warning_when_smooth_or_unknown():
    smooth = dict(SNAP, stream={**SNAP["stream"], "stutter": False})
    assert summary(health=health_summary(smooth, now=1000.0))["warnings"] == ["w1"]
    assert summary()["warnings"] == ["w1"] and summary()["health"] is None


# ---------- how the camera's video is decoded ----------

def test_decode_label():
    assert summary()["decode_label"] is None                                   # NV12: nothing to decode
    mjpg = dict(PIPE_CAMLINK, camera=dict(PIPE_CAMLINK["camera"], pixfmt="MJPG"))
    assert summary(dict(mjpg, decoder="hardware"))["decode_label"] == "Hardware (Intel)"
    assert summary(dict(mjpg, decoder="processor"))["decode_label"] == "Processor"
    assert summary({"status": "no_camera", "camera": None})["decode_label"] is None


# ---------- which graphics chip, and the network ----------

def test_encoder_label_names_the_graphics_chip():
    assert summary(dict(PIPE_CAMLINK, encoder_driver="iHD"))["encoder_label"] == "Hardware (Intel)"
    assert summary(dict(PIPE_CAMLINK, encoder_driver="radeonsi"))["encoder_label"] == "Hardware (AMD)"
    assert summary(dict(PIPE_CAMLINK, encoder="software"))["encoder_label"] == "Software"
    mjpg = dict(PIPE_CAMLINK, camera=dict(PIPE_CAMLINK["camera"], pixfmt="MJPG"), decoder="hardware",
                encoder_driver="radeonsi")
    assert summary(mjpg)["decode_label"] == "Hardware (AMD)"


def test_network_label():
    assert summary(wifi={"ssid": "Home", "signal": 70})["network_label"] == "WiFi: Home (70%)"
    assert summary(wifi=None)["network_label"] == "Not connected"
    s = summarize(Config(), PIPE_CAMLINK, CFG_STATE, None, {"ssid": "Home", "signal": 70}, 1.0, None,
                  wired={"name": "Wired connection 1"})
    assert s["network_label"] == "Wired (Ethernet)"


def test_lowered_frame_rate_and_restarts_are_warned_about():
    s = summary(dict(PIPE_CAMLINK, fps_limit={"limit": 30, "from": 60}))
    assert "Frame rate lowered to 30 fps because the box could not keep up at 60 fps." in " ".join(s["warnings"])
    s = summary(health={"camera_fps": 30.0, "encode_fps": 30.0, "repeated": 0, "dropped": 0, "seconds": 5,
                        "stutter": False, "expected_fps": 30.0, "restarts_last_hour": 5})
    assert any("restarted 5 times in the last hour" in w for w in s["warnings"])


def test_software_encoding_is_flagged_as_emergency_mode():
    s = summary(dict(PIPE_CAMLINK, encoder="software", emergency=True))
    assert s["encoder_label"] == "Software (emergency mode)"
    assert any(w.startswith("No hardware video encoder") for w in s["warnings"])


def test_decode_cap_is_explained():
    s = summary(dict(PIPE_CAMLINK, decode_cap={"limit": 30, "from": 60.0}))
    assert any(w.startswith("Using 30 fps: 60 fps from this camera needs the graphics chip to decode") for w in s["warnings"])


# ---------- SRT and HEVC on the page (v0.1.8) ----------

def test_srt_address_and_codec_are_shown():
    s = summary(dict(PIPE_CAMLINK, codec="hevc"))
    assert s["srt_url"] == "srt://cam.local:8890?streamid=read:camera"
    assert s["encoder_label"] == "Hardware (Intel), HEVC"
    s = summary(dict(PIPE_CAMLINK, codec="h264", codec_fallback=True))
    assert any(w.startswith("HEVC is not supported by this graphics chip") for w in s["warnings"])
    s = summary(cfg=Config(hostname="cam", stream_encryption=True))
    assert s["srt_url"] is None and "10 or more characters" in s["srt_note"]


def test_srt_viewers_count_as_streaming_software():
    s = summary(path_info={"ready": True, "readers": [{"type": "srtConn"}]})
    assert s["streamlabs_connected"] is True


def test_health_summary_carries_the_srt_link():
    snap = dict(SNAP, srt={"viewers": 1, "resent": 12, "lost": 12, "dropped": 0, "rtt_ms": 4})
    assert health_summary(snap, now=1004.0)["srt"] == {"viewers": 1, "resent": 12, "lost": 12, "dropped": 0, "rtt_ms": 4}
    assert health_summary(SNAP, now=1004.0)["srt"] is None


# ---------- a silent microphone (v0.1.9) ----------

def test_silent_mic_is_warned_about():
    h = {"camera_fps": 30.0, "encode_fps": 30.0, "repeated": 0, "dropped": 0, "seconds": 5, "stutter": False,
         "expected_fps": 30.0, "restarts_last_hour": 0, "mic_silent_s": 75}
    s = summary(health=h)
    assert any(w.startswith("The microphone has been silent for over a minute") for w in s["warnings"])
    assert not any("silent for over" in w for w in summary(health=dict(h, mic_silent_s=20))["warnings"])
    assert not any("silent for over" in w for w in summary(cfg=Config(hostname="cam", mic_muted=True), health=h)["warnings"])
    silent_audio = dict(PIPE_CAMLINK, audio={"kind": "silent", "name": None})
    assert not any("silent for over" in w for w in summary(silent_audio, health=h)["warnings"])


def test_muted_mic_shows_in_the_audio_row():
    assert summary(cfg=Config(hostname="cam", mic_muted=True))["audio_label"] == "USB mic: Yeti (muted)"


# ---------- the box's own readers are not streaming software (v0.2.0) ----------

def test_outside_readers_leave_out_the_box_itself():
    from ezcam.status import outside_readers

    lists = {
        "rtspsessions": {"items": [
            {"remoteAddr": "127.0.0.1:46862", "state": "publish", "path": "camera"},     # the box's own FFmpeg
            {"remoteAddr": "127.0.0.1:42850", "state": "read", "path": "camera"},       # Twitch output, lip-sync test
            {"remoteAddr": "192.168.1.20:38480", "state": "read", "path": "camera"}]},
        "rtspssessions": None,                                                          # off: the API answers 404
        "srtconns": {"items": [{"remoteAddr": "[::1]:4000", "state": "read", "path": "camera"},
                               {"remoteAddr": "[fd00::5]:45021", "state": "read", "path": "camera"}]},
    }
    found = outside_readers(fetch=lambda name: lists[name])
    assert found == [{"kind": "rtsp", "address": "192.168.1.20"}, {"kind": "srt", "address": "fd00::5"}]
    assert outside_readers(fetch=lambda name: None) is None              # the stream server isn't answering


def test_connected_comes_from_outside_readers_when_known():
    s = summarize(Config(), PIPE_CAMLINK, CFG_STATE, {"ready": True, "readers": [{"type": "rtspSession"}]},
                  None, 1.0, None, outside=[])
    assert s["streamlabs_connected"] is False                            # only the box itself was reading
    s = summarize(Config(), PIPE_CAMLINK, CFG_STATE, {"ready": True, "readers": []}, None, 1.0, None,
                  outside=[{"kind": "srt", "address": "192.168.1.20"}])
    assert s["streamlabs_connected"] is True


def test_hevc_slow_fallback_is_explained():
    s = summary(dict(PIPE_CAMLINK, codec="h264", codec_slow=True))
    assert any("HEVC could not keep up" in w for w in s["warnings"])


# ---------- second camera on the Live tab (v0.2.0) ----------

PIP = {"name": "HD Pro Webcam C920", "width": 1280, "height": 720, "fps": 30.0}


def test_second_camera_is_listed_with_its_frames():
    snap = dict(SNAP, pip_fps=29.8)
    s = summary(dict(PIPE_CAMLINK, pip=PIP), health=health_summary(snap, now=1004.0))
    assert s["pip_label"] == "HD Pro Webcam C920, 1280x720 @ 30 fps"
    assert s["health"]["pip_fps"] == 29.8 and s["health"]["pip_expected_fps"] == 30.0
    assert summary()["pip_label"] is None


def test_a_slow_second_camera_is_a_warning_naming_it():
    snap = dict(SNAP, pip_fps=12.0)
    s = summary(dict(PIPE_CAMLINK, pip=PIP), health=health_summary(snap, now=1004.0))
    assert any("HD Pro Webcam C920" in w and "12 of 30" in w for w in s["warnings"])


def test_own_hotspot_password_needs_no_note():
    from ezcam.status import security_notes
    assert not any("hotspot" in n for n in security_notes(Config()))     # empty: the box's own password


def test_a_stream_stopped_on_purpose_is_not_a_missing_camera():
    for status, label in (("off", "Stream stopped"), ("workspace", "Stream off: the workspace is shrinking videos")):
        s = summary(pipeline={"status": status, "camera": None}, path_info={"ready": False}, bitrate=None)
        assert s["camera_status"] == status and s["camera_label"] == label


@pytest.mark.parametrize("status", ["off", "workspace"])
def test_a_stopped_stream_does_not_claim_a_software_encoder_or_no_mic(status):
    """Seen on a real box: after Stop stream the page said "Software" and "No mic", with both in place."""
    s = summary({"status": status, "camera": None})
    assert s["encoder_label"] == s["audio_label"] == "Stopped with the stream"
    assert summary(PIPE_CAMLINK)["encoder_label"] == "Hardware (Intel)"          # back as soon as it streams


def test_a_camera_a_little_short_is_not_called_uneven():
    """The page switched from "delivering 57 of 60" to "arriving unevenly" while it was getting better."""
    snap = dict(SNAP, stream={"camera_fps": 58.4, "encode_fps": 60.0, "repeated": 8, "dropped": 0, "seconds": 5,
                              "stutter": True, "expected_fps": 60})
    assert summary(health=health_summary(snap, now=1000.0))["warnings"][-1] == (
        "The picture is stuttering: the camera is delivering 58 of 60 frames per second.")


def test_bitrate_is_unknown_after_the_counter_started_again():
    from ezcam.status import bitrate_mbps
    assert bitrate_mbps((10.0, 50_000_000), (12.0, 1000)) is None        # was -200 Mbit/s for a moment


def test_a_stream_twitch_refuses_is_a_warning_on_every_page():
    def shown(refused):
        snap = {**SNAP, "stream": None, "twitch": {"live": True, "reason": "manual", "refused": refused}}
        return summary(health=health_summary(snap, now=1000.0))["warnings"]
    assert any("not live on Twitch" in w for w in shown(True))
    assert not any("Twitch" in w for w in shown(False))


def test_an_empty_corner_is_explained():
    cfg, name = Config(pip_camera="HD Pro Webcam C920"), "HD Pro Webcam C920"
    running = dict(PIPE_CAMLINK, status="starting", extras_off=False, pip_seen=None)

    def said(**state):
        return [w for w in summary(dict(running, **state), cfg=cfg)["warnings"] if "corner" in w or "Be right back" in w]
    assert said() == [f"The second camera ({name}) isn't connected, so the corner is empty."]
    main = dict(running["camera"], name=name)
    assert len(said(camera=main)) == 1 and "is the main picture right now" in said(camera=main)[0]
    assert "sends no picture the box can use" in said(pip_seen=["x", "3"])[0]
    assert "Restart the box to try them again" in said(extras_off=True, pip_seen=["x", "3"])[0]
    assert said(pip=PIP, pip_seen=["x", "3"]) == []
    assert said(status="no_camera", camera=None) == []                    # nothing streams: that is said elsewhere
    assert said(status="off") == []


# ---------- a stream that was stopped on purpose (v0.3.0) ----------

@pytest.mark.parametrize("off, busy, label", [(True, False, "off"), (False, True, "workspace")])
def test_a_stream_stopped_on_purpose_leaves_no_old_notices(off, busy, label):
    # Found by a simulated life: while the Workspace shrank videos, the page went on warning about the last stream.
    from ezcam.status import pipeline_now
    last = {**PIPE_CAMLINK, "status": "starting", "codec": "hevc", "codec_slow": True, "fps_limit": {"limit": 30, "from": 60.0},
            "decode_cap": {"limit": 30, "from": 60.0}, "extras_off": True, "camera_fallback": True, "audio_fallback": True,
            "pip": {"name": "C920", "width": 640, "height": 360, "fps": 30.0, "dev": "/dev/video4"}, "decoder": "processor"}
    health = {"stutter": True, "camera_fps": 20.0, "encode_fps": 20.0, "expected_fps": 60.0, "behind_s": 12, "mic_silent_s": 90, "pip_fps": 5.0}
    quiet = {"config_state": {"source": "usb", "warnings": []}, "bitrate": None}
    s = summary(pipeline=pipeline_now(last, off, busy, ready=False), path_info=None, health=health, **quiet)
    assert s["camera_status"] == label and s["warnings"] == []
    assert s["camera_fallback_note"] is None and s["audio_fallback_note"] is None and s["pip_label"] is None
    # What is true of the box stays: this one has no hardware encoder.
    s = summary(pipeline=pipeline_now({**last, "encoder": "software", "emergency": True}, off, busy, ready=False), path_info=None, **quiet)
    assert len(s["warnings"]) == 1 and "No hardware video encoder" in s["warnings"][0]
    # While the last pictures still arrive, the stream is there.
    assert pipeline_now(last, off, busy, ready=True) == last
