from ezcam.config import Config
from ezcam.status import bitrate_mbps, summarize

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
                     kw.get("wifi", {"ssid": "Home", "signal": 70}), 12.0, kw.get("bitrate", 11.94))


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
    assert s["stream_url"] == "rtsp://cam.local:8554/camera" and s["preview_embedded"] is True
    s = summary(cfg=Config(hostname="cam", stream_password="My-Stream_Pass.1", stream_encryption=True))
    assert s["stream_url"] == "rtsps://ezcam:PASSWORD@cam.local:8322/camera"
    assert s["preview_embedded"] is False and "My-Stream_Pass.1" not in str(s)


def test_security_notes():
    from ezcam.status import security_notes

    open_notes = security_notes(Config())
    assert len(open_notes) == 4
    assert any("stream password" in n for n in open_notes) and any("encrypt" in n for n in open_notes)
    assert any("page password" in n for n in open_notes) and any("hotspot" in n for n in open_notes)
    locked = Config(stream_password="My-Stream_Pass.1", stream_encryption=True, web_password="pagepass",
                    setup_hotspot_password="not-the-default")
    assert security_notes(locked) == []
    assert summary(cfg=locked)["security_notes"] == []


def test_security_notes_point_at_the_settings_on_the_page():
    from ezcam.status import security_notes

    notes = security_notes(Config())
    assert len(notes) == 4
    assert all("Settings" in n and "_" not in n for n in notes)
