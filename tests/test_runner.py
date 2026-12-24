import json
import os

import pytest

from ezcam import runner
from ezcam.config import Config
from ezcam.devices import Camera, Mic
from ezcam.encoder import EncoderChoice
from ezcam.modes import Mode
from ezcam.runner import plan_pipeline
from ezcam.state import read_json

CAMLINK = Camera("0fd9:0066@1-1", "Cam Link 4K", "/dev/video0", "camlink", "1-1", "0fd9", "0066")
WEBCAM = Camera("046d:085e@1-2", "HD Pro Webcam C920", "/dev/video2", "webcam", "1-2", "046d", "085e")
USBMIC = Mic("Mic", "Yeti", "plughw:CARD=Mic,DEV=0", "1-3", "17a0", "0310")
SW = EncoderChoice("software", None, False)
VAAPI = EncoderChoice("vaapi", "iHD", False)
HWDEC = EncoderChoice("vaapi", "iHD", True)


def qm_camlink(dev):
    return [Mode("NV12", 1920, 1080, 59.94)], True


def qm_webcam(dev):
    return [Mode("MJPG", 1920, 1080, 30.0)], False


def qm_empty(dev):
    return [], False


def test_no_camera_plan():
    p = plan_pipeline(Config(), [], [], qm_empty, SW)
    assert p.command is None and p.state["status"] == "no_camera" and p.state["camera"] is None


def test_no_mode_plan():
    p = plan_pipeline(Config(), [CAMLINK], [], qm_empty, SW)
    assert p.command is None and p.state["status"] == "no_mode"
    assert p.state["camera"]["name"] == "Cam Link 4K"


def test_full_plan():
    p = plan_pipeline(Config(video_bitrate_mbps=20), [CAMLINK, WEBCAM], [USBMIC], qm_camlink, VAAPI)
    assert p.command[0] == "ffmpeg" and "20M" in p.command and "yadif=mode=0,format=nv12,hwupload" in p.command
    cam = p.state["camera"]
    assert cam["kind"] == "camlink" and (cam["width"], cam["height"], cam["fps"]) == (1920, 1080, 59.94)
    assert cam["interlaced"] is True and cam["pixfmt"] == "NV12"
    assert p.state["audio"].items() >= {"kind": "usb-mic", "name": "Yeti"}.items()
    assert p.state["encoder"] == "vaapi" and p.state["status"] == "starting"
    assert p.state["camera_fallback"] is False and p.state["camera_setting"] == "auto"


def test_fallback_flag():
    p = plan_pipeline(Config(camera="Gone"), [WEBCAM], [], qm_webcam, SW)
    assert p.state["camera_fallback"] is True and p.state["audio"]["kind"] == "silent"


def test_framerate_setting_passed_to_mode_choice():
    def qm(dev):
        return [Mode("YUYV", 1280, 720, 60), Mode("YUYV", 1280, 720, 30)], False

    p = plan_pipeline(Config(framerate=30), [WEBCAM], [], qm, SW)
    assert p.state["camera"]["fps"] == 30


class StopLoop(Exception):
    pass


def test_main_waits_without_exiting_when_no_camera(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "PIPELINE_STATE", tmp_path / "pipeline.json")
    monkeypatch.setattr(runner, "ENCODER_CACHE", tmp_path / "encoder.json")
    monkeypatch.setattr(runner, "SAVED_CONFIG", tmp_path / "ezcam.conf")
    monkeypatch.setattr(runner, "list_cameras", lambda: [])
    monkeypatch.setattr(runner, "list_mics", lambda: [])
    monkeypatch.setattr(runner, "probe", lambda: SW)
    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) >= 2:
            raise StopLoop

    monkeypatch.setattr(runner.time, "sleep", fake_sleep)
    monkeypatch.setattr(runner.os, "execvp", lambda *a: pytest.fail("must not exec"))
    with pytest.raises(StopLoop):
        runner.main()
    assert read_json(tmp_path / "pipeline.json", {})["status"] == "no_camera"
    assert read_json(tmp_path / "encoder.json", {})["kind"] == "software"


def test_main_execs_ffmpeg_with_camera(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "PIPELINE_STATE", tmp_path / "pipeline.json")
    monkeypatch.setattr(runner, "ENCODER_CACHE", tmp_path / "encoder.json")
    monkeypatch.setattr(runner, "SAVED_CONFIG", tmp_path / "ezcam.conf")
    monkeypatch.setattr(runner, "list_cameras", lambda: [CAMLINK])
    monkeypatch.setattr(runner, "list_mics", lambda: [])
    monkeypatch.setattr(runner, "query_modes", qm_camlink)
    monkeypatch.setattr(runner, "probe", lambda: pytest.fail("cached encoder must be used"))
    (tmp_path / "encoder.json").write_text('{"kind": "software", "driver": null, "mjpeg_hw_decode": false}')

    class Exec(Exception):
        pass

    def fake_exec(prog, args):
        raise Exec(prog, args)

    monkeypatch.setattr(runner.os, "execvp", fake_exec)
    with pytest.raises(Exec) as e:
        runner.main()
    assert e.value.args[0] == "ffmpeg" and "libx264" in e.value.args[1]
    assert read_json(tmp_path / "pipeline.json", {})["status"] == "starting"


def _enc_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "ENCODER_CACHE", tmp_path / "encoder.json")


def test_encoder_waits_for_gpu_early_in_boot(monkeypatch, tmp_path):
    _enc_paths(monkeypatch, tmp_path)
    clock = {"t": 5.0}
    present = {"at": 8.0}
    monkeypatch.setattr(runner, "probe", lambda: VAAPI if clock["t"] >= present["at"] else SW)

    def sleep(s):
        clock["t"] += s

    choice = runner._encoder(exists=lambda p: clock["t"] >= present["at"], now=lambda: clock["t"], sleep=sleep)
    assert choice.kind == "vaapi" and clock["t"] >= 8.0
    assert read_json(tmp_path / "encoder.json", {})["kind"] == "vaapi"


def test_encoder_gives_up_waiting_after_boot_window(monkeypatch, tmp_path):
    _enc_paths(monkeypatch, tmp_path)
    clock = {"t": 5.0}
    monkeypatch.setattr(runner, "probe", lambda: SW)

    def sleep(s):
        clock["t"] += s

    choice = runner._encoder(exists=lambda p: False, now=lambda: clock["t"], sleep=sleep)
    assert choice.kind == "software" and 30 <= clock["t"] < 40
    assert read_json(tmp_path / "encoder.json", {})["kind"] == "software"


def test_encoder_does_not_wait_long_after_boot(monkeypatch, tmp_path):
    _enc_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(runner, "probe", lambda: SW)
    runner._encoder(exists=lambda p: False, now=lambda: 500.0, sleep=lambda s: pytest.fail("must not wait"))


WEBCAM_MIC = Mic("C920", "HD Pro Webcam C920", "plughw:CARD=C920,DEV=0", "1-2", "046d", "085e")


def test_plan_uses_chosen_mic_over_automatic():
    p = plan_pipeline(Config(mic="HD Pro Webcam C920"), [WEBCAM], [USBMIC, WEBCAM_MIC], qm_webcam, SW)
    assert p.state["audio"].items() >= {"kind": "webcam-mic", "name": "HD Pro Webcam C920"}.items()
    assert "plughw:CARD=C920,DEV=0" in p.command
    assert p.state["audio_fallback"] is False and p.state["audio_setting"] == "HD Pro Webcam C920"


def test_plan_mic_none_is_silent():
    p = plan_pipeline(Config(mic="none"), [WEBCAM], [USBMIC], qm_webcam, SW)
    assert p.state["audio"]["kind"] == "silent" and "anullsrc=channel_layout=stereo:sample_rate=48000" in p.command
    assert p.state["audio_setting"] == "none"


def test_plan_missing_mic_falls_back_and_says_so():
    p = plan_pipeline(Config(mic="Gone Mic"), [WEBCAM], [USBMIC], qm_webcam, SW)
    assert p.state["audio"]["kind"] == "usb-mic" and p.state["audio_fallback"] is True


def test_plan_default_state_has_audio_fields():
    p = plan_pipeline(Config(), [], [], qm_empty, SW)
    assert p.state["audio_fallback"] is False and p.state["audio_setting"] == "auto"


def test_plan_publishes_over_tls_when_encryption_is_on():
    p = plan_pipeline(Config(stream_encryption=True), [WEBCAM], [], qm_webcam, SW)
    assert p.command[-1] == "rtsps://127.0.0.1:8322/camera"
    assert plan_pipeline(Config(), [WEBCAM], [], qm_webcam, SW).command[-1] == "rtsp://127.0.0.1:8554/camera"


# ---------- timeline lines ----------

def test_start_line_names_camera_picture_sound_and_encoder():
    state = {"status": "starting", "audio_setting": "auto",
             "camera": {"name": "Logitech BRIO", "width": 1920, "height": 1080, "fps": 60.0, "pixfmt": "MJPG"},
             "audio": {"kind": "usb-mic", "name": "AT2020USB+"}}
    assert runner.start_line(state, VAAPI) == (
        "Stream starting: Logitech BRIO, 1920x1080 at 60 fps (MJPG); sound: USB mic AT2020USB+; "
        "encoder: hardware; JPEG decoding: processor")
    assert runner.start_line(state, HWDEC).endswith("encoder: hardware; JPEG decoding: hardware")
    state["camera"]["fps"] = 29.97
    state["audio"] = {"kind": "silent", "name": None}
    assert runner.start_line(state, SW) == (
        "Stream starting: Logitech BRIO, 1920x1080 at 29.97 fps (MJPG); sound: none; encoder: software; "
        "JPEG decoding: processor")
    state["camera"]["pixfmt"] = "NV12"                        # nothing to decode: not mentioned
    assert runner.start_line(state, VAAPI).endswith("(NV12); sound: none; encoder: hardware")


def test_waiting_line_says_what_is_missing():
    assert runner.waiting_line({"status": "no_camera", "camera": None}) == "No camera connected; waiting for one"
    assert runner.waiting_line({"status": "no_mode", "camera": {"name": "Cam Link 4K"}}) == (
        "Cam Link 4K is connected but sends no picture the box can use; waiting")


def test_main_puts_the_stream_start_on_the_timeline(monkeypatch, tmp_path, caplog):
    import logging

    monkeypatch.setattr(runner, "PIPELINE_STATE", tmp_path / "pipeline.json")
    monkeypatch.setattr(runner, "ENCODER_CACHE", tmp_path / "encoder.json")
    monkeypatch.setattr(runner, "SAVED_CONFIG", tmp_path / "ezcam.conf")
    monkeypatch.setattr(runner, "list_cameras", lambda: [CAMLINK])
    monkeypatch.setattr(runner, "list_mics", lambda: [])
    monkeypatch.setattr(runner, "query_modes", qm_camlink)
    (tmp_path / "encoder.json").write_text('{"kind": "software", "driver": null, "mjpeg_hw_decode": false}')

    class Exec(Exception):
        pass

    def fake_exec(prog, args):
        raise Exec

    monkeypatch.setattr(runner.os, "execvp", fake_exec)
    with caplog.at_level(logging.INFO), pytest.raises(Exec):
        runner.main()
    lines = [r.message for r in caplog.records]
    assert any(m.startswith("Stream starting: Cam Link 4K, ") for m in lines)
    assert any(m.startswith("Starting stream: ffmpeg ") for m in lines)      # the full command stays in the details


# ---------- hardware JPEG decoding falls back to the processor if it keeps failing ----------


def test_hw_decode_stays_on_after_a_normal_run(tmp_path):
    state, cache = tmp_path / "hwdecode.json", tmp_path / "encoder.json"
    runner.note_stream_start(True, now=100.0, path=state)
    assert runner.guard_hw_decode(HWDEC, now=500.0, path=state, cache=cache) == HWDEC     # ran for minutes


def test_hw_decode_is_turned_off_after_three_quick_failures(tmp_path, caplog):
    import logging

    state, cache = tmp_path / "hwdecode.json", tmp_path / "encoder.json"
    t = 100.0
    enc = HWDEC
    with caplog.at_level(logging.INFO):
        for _ in range(3):
            enc = runner.guard_hw_decode(enc, now=t, path=state, cache=cache)
            assert enc.mjpeg_hw_decode is True
            runner.note_stream_start(enc.mjpeg_hw_decode, now=t, path=state)
            t += 8                                   # FFmpeg stopped a few seconds after starting
        enc = runner.guard_hw_decode(enc, now=t, path=state, cache=cache)
    assert enc == EncoderChoice("vaapi", "iHD", False)
    assert read_json(cache, {})["mjpeg_hw_decode"] is False          # for the rest of this start
    assert any("Hardware JPEG decoding kept failing" in r.message for r in caplog.records)


def test_a_good_run_resets_the_count(tmp_path):
    state, cache = tmp_path / "hwdecode.json", tmp_path / "encoder.json"
    enc = HWDEC
    for t in (100.0, 108.0):
        enc = runner.guard_hw_decode(enc, now=t, path=state, cache=cache)
        runner.note_stream_start(True, now=t, path=state)
    enc = runner.guard_hw_decode(enc, now=900.0, path=state, cache=cache)      # a long, good run
    runner.note_stream_start(True, now=900.0, path=state)
    for t in (908.0, 916.0):
        enc = runner.guard_hw_decode(enc, now=t, path=state, cache=cache)
        runner.note_stream_start(True, now=t, path=state)
    assert enc.mjpeg_hw_decode is True


def test_quick_restarts_without_hw_decode_do_not_count(tmp_path):
    state, cache = tmp_path / "hwdecode.json", tmp_path / "encoder.json"
    enc = HWDEC
    for t in (100.0, 105.0, 110.0, 115.0):
        enc = runner.guard_hw_decode(enc, now=t, path=state, cache=cache)
        runner.note_stream_start(False, now=t, path=state)                # e.g. the Cam Link: no JPEG
    assert runner.guard_hw_decode(enc, now=120.0, path=state, cache=cache).mjpeg_hw_decode is True


def test_plan_says_how_the_video_is_decoded():
    from ezcam.devices import Camera

    brio = Camera("046d:085e@2-1", "Logitech BRIO", "/dev/video0", "webcam", "2-1", "046d", "085e")

    def qm(dev):
        return [Mode("MJPG", 1920, 1080, 60.0)], False

    assert plan_pipeline(Config(), [brio], [], qm, HWDEC).state["decoder"] == "hardware"
    assert plan_pipeline(Config(), [brio], [], qm, VAAPI).state["decoder"] == "processor"
    assert plan_pipeline(Config(), [CAMLINK], [], qm_camlink, HWDEC).state["decoder"] is None


def test_webcams_are_told_to_hold_their_frame_rate_before_the_stream(monkeypatch, tmp_path, caplog):
    import logging

    from ezcam.devices import Camera

    brio = Camera("046d:085e@2-1", "Logitech BRIO", "/dev/video0", "webcam", "2-1", "046d", "085e")
    monkeypatch.setattr(runner, "PIPELINE_STATE", tmp_path / "pipeline.json")
    monkeypatch.setattr(runner, "ENCODER_CACHE", tmp_path / "encoder.json")
    monkeypatch.setattr(runner, "SAVED_CONFIG", tmp_path / "ezcam.conf")
    monkeypatch.setattr(runner, "list_cameras", lambda: [brio])
    monkeypatch.setattr(runner, "list_mics", lambda: [])
    monkeypatch.setattr(runner, "query_modes", lambda dev: ([Mode("MJPG", 1920, 1080, 30.0)], False))
    held = []
    monkeypatch.setattr(runner, "hold_frame_rate", lambda dev: held.append(dev) or "exposure_dynamic_framerate")
    (tmp_path / "encoder.json").write_text('{"kind": "software", "driver": null, "mjpeg_hw_decode": false}')

    class Exec(Exception):
        pass

    def fake_exec(prog, args):
        raise Exec

    monkeypatch.setattr(runner.os, "execvp", fake_exec)
    with caplog.at_level(logging.INFO), pytest.raises(Exec):
        runner.main()
    assert held == ["/dev/video0"]
    assert "Logitech BRIO set to keep its frame rate in dim light" in [r.message for r in caplog.records]


# ---------- frame rate lowered by the watchdog ----------

def test_lowered_frame_rate_applies_only_on_automatic(tmp_path):
    from ezcam.devices import Camera

    brio = Camera("046d:085e@2-1", "Logitech BRIO", "/dev/video0", "webcam", "2-1", "046d", "085e")

    def qm(dev):
        return [Mode("MJPG", 1920, 1080, 60.0), Mode("MJPG", 1920, 1080, 30.0)], False

    limit = {"limit": 30, "from": 60}
    p = plan_pipeline(Config(), [brio], [], qm, VAAPI, fps_limit=limit)
    assert p.state["camera"]["fps"] == 30.0 and p.state["fps_limit"] == limit
    p = plan_pipeline(Config(framerate=60), [brio], [], qm, VAAPI, fps_limit=limit)
    assert p.state["camera"]["fps"] == 60.0 and p.state["fps_limit"] is None


# ---------- hardware encoding is required; software is an emergency mode ----------

def test_software_encoding_is_an_emergency_mode_capped_at_30_fps():
    from ezcam.devices import Camera

    brio = Camera("046d:085e@2-1", "Logitech BRIO", "/dev/video0", "webcam", "2-1", "046d", "085e")

    def qm(dev):
        return [Mode("MJPG", 1920, 1080, 60.0), Mode("MJPG", 1920, 1080, 30.0)], False

    p = plan_pipeline(Config(), [brio], [], qm, SW)
    assert p.state["camera"]["fps"] == 30.0 and p.state["emergency"] is True
    assert plan_pipeline(Config(), [brio], [], qm, VAAPI).state["emergency"] is False
    # chosen or not: the processor can't encode 1080p60 smoothly, and the page promises 30 at most
    assert plan_pipeline(Config(framerate=60), [brio], [], qm, SW).state["camera"]["fps"] == 30.0


def test_missing_hardware_encoder_is_put_on_the_timeline(monkeypatch, tmp_path, caplog):
    import logging

    monkeypatch.setattr(runner, "ENCODER_CACHE", tmp_path / "encoder.json")
    monkeypatch.setattr(runner, "probe", lambda: SW)
    monkeypatch.setattr(runner, "GPU_BOOT_WINDOW_S", 0)
    with caplog.at_level(logging.INFO):
        runner._encoder(exists=lambda p: True)
    assert any(r.levelname == "WARNING" and "No hardware video encoder" in r.message for r in caplog.records)


# ---------- 60 fps JPEG video needs the graphics chip ----------

def test_jpeg_video_above_30_fps_needs_hardware_decoding():
    from ezcam.devices import Camera

    brio = Camera("046d:085e@2-1", "Logitech BRIO", "/dev/video0", "webcam", "2-1", "046d", "085e")

    def qm(dev):   # like the BRIO: 60 fps only as JPEG, 30 fps also uncompressed
        return [Mode("MJPG", 1920, 1080, 60.0), Mode("MJPG", 1920, 1080, 30.0), Mode("NV12", 1920, 1080, 30.0)], False

    p = plan_pipeline(Config(), [brio], [], qm, VAAPI)            # graphics chip can't decode JPEG
    assert (p.state["camera"]["fps"], p.state["camera"]["pixfmt"]) == (30.0, "NV12")
    assert p.state["decode_cap"] == {"limit": 30, "from": 60.0}
    p = plan_pipeline(Config(), [brio], [], qm, HWDEC)            # it can: 60 fps
    assert (p.state["camera"]["fps"], p.state["camera"]["pixfmt"], p.state["decode_cap"]) == (60.0, "MJPG", None)
    p = plan_pipeline(Config(framerate=60), [brio], [], qm, VAAPI)   # chosen by the user: kept, but noted
    assert p.state["camera"]["fps"] == 60.0 and p.state["decode_cap"] is None


# ---------- HEVC (v0.1.8) ----------

def test_hevc_is_used_only_when_the_graphics_chip_can():
    hevc_chip = EncoderChoice("vaapi", "iHD", True, True)
    p = plan_pipeline(Config(video_codec="hevc"), [CAMLINK], [], qm_camlink, hevc_chip)
    assert p.state["codec"] == "hevc" and p.state["codec_fallback"] is False
    assert "hevc_vaapi" in p.command
    p = plan_pipeline(Config(video_codec="hevc"), [CAMLINK], [], qm_camlink, VAAPI)       # can't
    assert p.state["codec"] == "h264" and p.state["codec_fallback"] is True
    p = plan_pipeline(Config(video_codec="hevc"), [CAMLINK], [], qm_camlink, SW)          # emergency mode
    assert p.state["codec"] == "h264"


def test_encoder_line_says_whether_hevc_is_available(monkeypatch, tmp_path, caplog):
    import logging

    monkeypatch.setattr(runner, "ENCODER_CACHE", tmp_path / "encoder.json")
    monkeypatch.setattr(runner, "probe", lambda: EncoderChoice("vaapi", "iHD", True, True))
    with caplog.at_level(logging.INFO):
        runner._encoder(exists=lambda p: True)
    assert "Encoder: vaapi (driver iHD), JPEG decoding: yes, HEVC: yes" in [r.message for r in caplog.records]


# ---------- extras from the settings (v0.1.9) ----------

def test_extras_from_settings(tmp_path):
    from ezcam.devices import Camera

    brio = Camera("046d:085e@2-1", "Logitech BRIO", "/dev/video0", "webcam", "2-1", "046d", "085e")
    c920 = Camera("046d:082d@1-1", "HD Pro Webcam C920", "/dev/video2", "webcam", "1-1", "046d", "082d")
    over = tmp_path / "overlays"
    over.mkdir()
    import struct
    (over / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + struct.pack(">II", 400, 200) + b"\0" * 20)

    def qm(dev):
        return [Mode("MJPG", 1920, 1080, 30.0), Mode("MJPG", 1280, 720, 30.0), Mode("MJPG", 1280, 720, 60.0)], False

    cfg = Config(pip_camera="HD Pro Webcam C920", logo_enabled=True, brb_enabled=True)
    ex = runner.extras_for(cfg, brio, [brio, c920], qm, HWDEC, overlays=over, brb_on=True)
    assert ex.pip_dev == "/dev/video2" and ex.pip_mode == Mode("MJPG", 1280, 720, 30.0) and ex.pip_hw_decode
    assert ex.pip_name == "HD Pro Webcam C920"
    assert ex.logo_path == str(over / "logo.png") and ex.logo_size == (400, 200)
    assert ex.brb_on and ex.brb_path.endswith("brb-default.png")              # no card uploaded: the built-in one
    # The main camera can't also be the corner camera; a missing logo file means no logo.
    none = runner.extras_for(Config(pip_camera="Logitech BRIO", logo_enabled=True), brio, [brio], qm, HWDEC,
                             overlays=tmp_path / "empty", brb_on=False)
    assert not none.any()


def test_extras_are_switched_off_after_three_quick_failures(tmp_path):
    state = tmp_path / "extras.json"
    allowed = True
    t = 100.0
    for _ in range(3):
        allowed = runner.guard_extras(True, now=t, path=state)
        runner.note_extras_start(True, now=t, path=state)
        t += 8
    assert allowed is True
    assert runner.guard_extras(True, now=t, path=state) is False
    assert runner.guard_extras(True, now=t + 1000, path=state) is False      # off until the box restarts


def test_hevc_that_could_not_keep_up_runs_as_h264():
    hevc_chip = EncoderChoice("vaapi", "iHD", True, True)
    p = plan_pipeline(Config(video_codec="hevc"), [CAMLINK], [], qm_camlink, hevc_chip, hevc_slow=True)
    assert p.state["codec"] == "h264" and p.state["codec_slow"] is True
    assert "h264_vaapi" in p.command
    p = plan_pipeline(Config(video_codec="hevc"), [CAMLINK], [], qm_camlink, hevc_chip)
    assert p.state["codec"] == "hevc" and p.state["codec_slow"] is False


def test_a_camera_with_its_own_frame_rate_uses_it():
    def qm(dev):
        return [Mode("MJPG", 1920, 1080, 60.0), Mode("MJPG", 1920, 1080, 30.0)], False
    p = plan_pipeline(Config(), [CAMLINK], [], qm, HWDEC, camera_framerate=lambda key: 30)
    assert p.state["camera"]["fps"] == 30.0 and p.state["framerate_auto"] is False
    p = plan_pipeline(Config(), [CAMLINK], [], qm, HWDEC, camera_framerate=lambda key: None)
    assert p.state["camera"]["fps"] == 60.0 and p.state["framerate_auto"] is True
    p = plan_pipeline(Config(framerate=30), [CAMLINK], [], qm, HWDEC)       # the general setting otherwise
    assert p.state["camera"]["fps"] == 30.0 and p.state["framerate_auto"] is False


def test_a_camera_with_its_own_sound_delay_uses_it():
    p = plan_pipeline(Config(audio_delay_ms=100), [CAMLINK], [USBMIC], qm_camlink, HWDEC, camera_audio_delay=lambda key: 160)
    assert p.command[p.command.index("-itsoffset") + 1] == "0.160"
    p = plan_pipeline(Config(audio_delay_ms=100), [CAMLINK], [USBMIC], qm_camlink, HWDEC)
    assert p.command[p.command.index("-itsoffset") + 1] == "0.100"


# ---------- the graphics-chip check is kept between starts (v0.2.3) ----------

def test_a_hardware_encoder_result_is_reused_at_the_next_start(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ENCODER_CACHE", tmp_path / "run.json")
    monkeypatch.setattr(runner, "ENCODER_KEPT", tmp_path / "kept.json")
    monkeypatch.setattr(runner, "encoder_key", lambda: "v0.2.3|6.12|8086:3185")
    probes = []
    monkeypatch.setattr(runner, "probe", lambda: probes.append(1) or HWDEC)
    assert runner._encoder(exists=lambda p: True) == HWDEC and probes == [1]      # first start: probed, kept
    (tmp_path / "run.json").unlink()                                              # a new start: /run is empty
    assert runner._encoder(exists=lambda p: True) == HWDEC and probes == [1]      # reused, no probe
    monkeypatch.setattr(runner, "encoder_key", lambda: "v0.2.4|6.12|8086:3185")    # another version: probe again
    (tmp_path / "run.json").unlink()
    runner._encoder(exists=lambda p: True)
    assert probes == [1, 1]


def test_a_software_result_is_never_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ENCODER_CACHE", tmp_path / "run.json")
    monkeypatch.setattr(runner, "ENCODER_KEPT", tmp_path / "kept.json")
    monkeypatch.setattr(runner, "encoder_key", lambda: "v0.2.3|6.12|8086:3185")
    monkeypatch.setattr(runner, "probe", lambda: SW)
    monkeypatch.setattr(runner, "event", lambda *a, **k: None)
    runner._encoder(exists=lambda p: True, now=lambda: 99)
    assert not (tmp_path / "kept.json").exists()                   # the driver may only have been late


# ---------- restarts on purpose are not failures (v0.2.4) ----------

def test_restarts_asked_for_never_count_as_quick_failures(tmp_path):
    # Three quick Saves on the page restarted the stream three times within 30 s; that turned the
    # extras (and hardware JPEG decoding) off until the box restarted.
    state = tmp_path / "extras.json"
    t = 100.0
    for _ in range(5):
        assert runner.guard_extras(True, now=t, path=state, deliberate=True) is True
        runner.note_extras_start(True, now=t, path=state)
        t += 8


def test_hardware_decoding_survives_quick_saves(tmp_path):
    state, cache = tmp_path / "hw.json", tmp_path / "enc.json"
    t = 100.0
    for _ in range(5):
        enc = runner.guard_hw_decode(HWDEC, now=t, path=state, cache=cache, deliberate=True)
        assert enc.mjpeg_hw_decode is True
        runner.note_stream_start(True, now=t, path=state)
        t += 8


def test_a_restart_asked_for_is_read_once(tmp_path, monkeypatch):
    marker = tmp_path / "asked.json"
    monkeypatch.setattr(runner, "RESTART_ASKED", marker)
    marker.write_text('{"at": 1}')
    assert runner.restart_was_asked() is True
    assert runner.restart_was_asked() is False and not marker.exists()


def test_emergency_mode_stays_at_30_fps_even_when_60_is_chosen():
    def qm(dev):
        return [Mode("MJPG", 1920, 1080, 60.0), Mode("MJPG", 1920, 1080, 30.0)], False
    p = plan_pipeline(Config(framerate=60), [CAMLINK], [], qm, SW)
    assert p.state["camera"]["fps"] == 30.0                       # the processor can't encode 1080p60


# ---------- the Workspace stops the stream: the runner waits (v0.2.5) ----------

def test_runner_waits_while_workspace_busy(monkeypatch, tmp_path):
    from ezcam import workspace
    workspace.set_busy({"job": "j1"})
    monkeypatch.setattr(runner, "PIPELINE_STATE", tmp_path / "pipeline.json")
    monkeypatch.setattr(runner, "SAVED_CONFIG", tmp_path / "ezcam.conf")
    monkeypatch.setattr(runner, "_encoder", lambda: pytest.fail("must not touch the graphics chip"))
    monkeypatch.setattr(runner, "plan_pipeline", lambda *a, **k: pytest.fail("must not plan a stream"))
    monkeypatch.setattr(runner.os, "execvp", lambda *a: pytest.fail("must not exec"))

    def stop(s):
        raise StopLoop

    monkeypatch.setattr(runner.time, "sleep", stop)
    with pytest.raises(StopLoop):
        runner.main()
    assert read_json(tmp_path / "pipeline.json", {})["status"] == "workspace"


# ---------- v0.3.0 bug hunt ----------

def qm_both_sizes(dev):
    return [Mode("MJPG", 1920, 1080, 30.0), Mode("MJPG", 1280, 720, 30.0)], False


def _pip_plan(extras=True, modes=qm_both_sizes):
    return plan_pipeline(Config(pip_camera=WEBCAM.name), [CAMLINK, WEBCAM], [], modes, VAAPI, want_extras=extras)


def test_plan_notes_which_second_camera_it_saw():
    p = _pip_plan()
    assert p.state["pip"]["name"] == WEBCAM.name and p.state["pip_seen"][0] == WEBCAM.id
    assert p.state["pip"].items() >= {"id": WEBCAM.id, "dev": WEBCAM.dev, "kind": "webcam"}.items()
    off = _pip_plan(extras=False)                        # switched off after failures: seen, but not in the stream
    assert "pip" not in off.state and off.state["pip_seen"][0] == WEBCAM.id
    gone = plan_pipeline(Config(pip_camera=WEBCAM.name), [CAMLINK], [], qm_camlink, VAAPI, want_extras=True)
    assert gone.state["pip_seen"] is None


def test_the_second_camera_keeps_its_frame_rate_in_dim_light_too(monkeypatch, tmp_path):
    # From a real box: a C920 in the corner ran at 24 of 30 fps in the evening, and without its saved picture settings.
    held, applied = [], []
    monkeypatch.setattr(runner, "PIPELINE_STATE", tmp_path / "pipeline.json")
    monkeypatch.setattr(runner, "SAVED_CONFIG", tmp_path / "ezcam.conf")
    (tmp_path / "ezcam.conf").write_text(f"wifi_ssid = Home\npip_camera = {WEBCAM.name}\n")
    monkeypatch.setattr(runner, "list_cameras", lambda: [CAMLINK, WEBCAM])
    monkeypatch.setattr(runner, "list_mics", lambda: [])
    monkeypatch.setattr(runner, "query_modes", qm_both_sizes)
    monkeypatch.setattr(runner, "_encoder", lambda: VAAPI)
    monkeypatch.setattr(runner, "hold_frame_rate", lambda dev: held.append(dev))
    monkeypatch.setattr(runner, "apply_saved", lambda dev, key: applied.append((dev, key)) or 0)

    def stop(*a):
        raise StopLoop
    monkeypatch.setattr(runner.os, "execvp", stop)
    with pytest.raises(StopLoop):
        runner.main()
    assert held == ["/dev/video2"]                      # the Cam Link has no such control
    assert applied == [("/dev/video0", "0fd9:0066"), ("/dev/video2", "046d:085e")]


def test_a_clock_set_right_after_power_on_is_no_quick_failure(monkeypatch, tmp_path):
    # The network time arrives after the stream started: with the wall clock, hours of streaming looked like seconds.
    wall, up = [1_000_000.0], [100.0]
    monkeypatch.setattr(runner.time, "time", lambda: wall[0])
    monkeypatch.setattr(runner.time, "monotonic", lambda: up[0])
    state, cache = tmp_path / "hw.json", tmp_path / "enc.json"
    for _ in range(4):
        runner.note_stream_start(True, path=state)
        wall[0] -= 3600
        up[0] += 3600
        assert runner.guard_hw_decode(HWDEC, path=state, cache=cache).mjpeg_hw_decode is True


def test_a_dark_camera_is_not_blamed_on_the_decoder_or_the_extras(tmp_path, monkeypatch):
    # Hung or switched off for a minute: afterwards the processor decoded its video, at 30 fps at most,
    # and the second camera, logo and card were gone, all until the box restarted.
    from ezcam.encoder import from_dict
    state, cache, extras, dark = (tmp_path / n for n in ("hw", "encoder", "extras", "no-video"))
    monkeypatch.setattr(runner, "NO_VIDEO", dark)
    enc, t = HWDEC, 100.0
    for _ in range(4):
        enc = runner.guard_hw_decode(enc, now=t, path=state, cache=cache)
        allowed = runner.guard_extras(True, now=t, path=extras)
        runner.note_stream_start(enc.mjpeg_hw_decode, now=t, path=state)
        runner.note_extras_start(allowed, now=t, path=extras)
        t += 20
    assert enc.mjpeg_hw_decode is False and allowed is False                  # the fourth start went without them ...
    dark.touch()                                                              # ... and had no picture either
    said = []
    monkeypatch.setattr(runner, "event", lambda text, level="info": said.append(text))
    for _ in range(3):
        enc = runner.guard_hw_decode(from_dict(read_json(cache, {})), now=t, path=state, cache=cache)
        assert enc == HWDEC == from_dict(read_json(cache, {}))
        assert runner.guard_extras(True, now=t, path=extras) is True
        runner.note_stream_start(True, now=t, path=state)
        runner.note_extras_start(True, now=t, path=extras)
        t += 60
    assert len(said) == 2 and all(line.startswith("It was the camera") for line in said)
    cannot = EncoderChoice("vaapi", "iHD", False)                             # a chip that never could stays as it is
    assert runner.guard_hw_decode(cannot, now=t, path=tmp_path / "other", cache=cache) == cannot


def test_the_main_camera_is_never_the_one_chosen_for_the_corner():
    brio = Camera("046d:085e@2-4", "Logitech BRIO", "/dev/video0", "webcam", "2-4", "046d", "085e")
    p = plan_pipeline(Config(pip_camera=brio.name), [brio, WEBCAM], [], qm_both_sizes, VAAPI, want_extras=True)
    assert p.state["camera"]["name"] == WEBCAM.name and p.state["pip"]["name"] == brio.name


def test_plan_says_when_the_extras_are_switched_off():
    assert _pip_plan(extras=False).state["extras_off"] is True
    assert _pip_plan().state["extras_off"] is False
    assert plan_pipeline(Config(), [CAMLINK], [], qm_camlink, VAAPI).state["extras_off"] is False


# ---------- a pulled plug or a restarted stream server is no failure of the graphics chip (found by tests/life.py) ----------

def test_a_long_good_run_clears_the_count_however_it_ended(tmp_path):
    path = tmp_path / "extras.json"
    for deliberate in (True, False):
        path.write_text(json.dumps({"quick_fails": 2, "last_start": 100.0}))
        assert runner.guard_extras(True, now=5000.0, path=path, deliberate=deliberate)
        assert read_json(path, {})["quick_fails"] == 0
    path.write_text(json.dumps({"quick_fails": 2, "last_start": 100.0}))
    assert runner.guard_extras(True, now=110.0, path=path, deliberate=True)                # stopped on purpose soon after:
    assert read_json(path, {})["quick_fails"] == 2                                          # says nothing either way


def test_the_end_of_a_stream_whose_device_was_pulled_out_is_excused(monkeypatch, tmp_path):
    YETI = Mic("Yeti", "Yeti", "plughw:CARD=Yeti,DEV=0", "1-5", "b58e", "9e84")
    numbers = {CAMLINK.usb_path: "3", WEBCAM.usb_path: "4", YETI.usb_path: "5"}
    plugged = numbers.get
    monkeypatch.setattr(runner, "plug_number", lambda path: numbers.get(path))
    monkeypatch.setattr(runner, "MEDIAMTX_CONFIG", tmp_path / "mediamtx.yml")
    p = plan_pipeline(Config(pip_camera=WEBCAM.name), [CAMLINK, WEBCAM], [YETI], qm_both_sizes, VAAPI, want_extras=True)
    last, all_there = p.state, ([CAMLINK, WEBCAM], [YETI])
    assert last["pip"] and last["audio"]["id"] and not runner.outside_cause(last, *all_there, plugged=plugged)
    assert runner.outside_cause(last, [WEBCAM], [YETI], plugged=plugged)                    # the camera is gone
    assert runner.outside_cause(last, [CAMLINK], [YETI], plugged=plugged)                   # the one in the corner
    assert not runner.outside_cause({**last, "pip": None}, [CAMLINK], [YETI], plugged=plugged)       # which was not in the stream
    assert runner.outside_cause(last, [CAMLINK, WEBCAM], [], plugged=plugged)               # the microphone
    numbers[CAMLINK.usb_path] = "9"
    assert runner.outside_cause(last, *all_there, plugged=plugged)                          # pulled out and plugged in again
    numbers[CAMLINK.usb_path] = "3"
    assert not runner.outside_cause({}, *all_there, plugged=plugged)
    (tmp_path / "mediamtx.yml").write_text("x")                                             # written at each start of the server
    os.utime(tmp_path / "mediamtx.yml", (last["updated_at"] - 60,) * 2)
    assert not runner.outside_cause(last, *all_there, plugged=plugged)
    os.utime(tmp_path / "mediamtx.yml", (last["updated_at"] + 5,) * 2)
    assert runner.outside_cause(last, *all_there, plugged=plugged)


def test_the_stream_waits_for_the_stream_server():
    slept, answers = [], iter([False, False, True])
    assert runner.wait_for_server(answers=lambda: next(answers), sleep=slept.append) is True and len(slept) == 2
    assert runner.wait_for_server(answers=lambda: False, sleep=slept.append, now=lambda: float(len(slept))) is False      # not for ever


def test_an_excused_end_is_not_counted(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(runner, "PIPELINE_STATE", tmp_path / "pipeline.json")
    monkeypatch.setattr(runner, "SAVED_CONFIG", tmp_path / "ezcam.conf")
    monkeypatch.setattr(runner, "list_cameras", lambda: [])
    monkeypatch.setattr(runner, "list_mics", lambda: [])
    monkeypatch.setattr(runner, "_encoder", lambda: VAAPI)
    monkeypatch.setattr(runner, "guard_hw_decode", lambda enc, deliberate: seen.update(hw=deliberate) or enc)
    monkeypatch.setattr(runner, "guard_extras", lambda wanted, deliberate: seen.update(extras=deliberate) or True)

    def stop(_s):
        raise StopLoop
    monkeypatch.setattr(runner.time, "sleep", stop)
    for gone in (True, False):
        (tmp_path / "pipeline.json").write_text(json.dumps({"camera": {"id": "x", "plug": "1"} if gone else None, "updated_at": 1.0}))
        with pytest.raises(StopLoop):
            runner.main()
        assert seen == {"hw": gone, "extras": gone}


# ---------- switched off by mistake: one more try, and back on when it was the camera ----------

def test_what_was_switched_off_gets_one_more_try_at_the_next_ordinary_start(tmp_path):
    path = tmp_path / "extras.json"

    def start(now, deliberate=False):
        used = runner.guard_extras(True, now=now, path=path, deliberate=deliberate)
        runner.note_extras_start(used, now=now, path=path)
        return used
    assert [start(t) for t in (0, 20, 40)] == [True, True, True] and start(60) is False        # three quick failures
    assert start(75) is False                                      # it goes on failing without them too: not now
    assert start(1000) is True                                     # it ran well since: one more try,
    assert start(1010) is False                                    # which fails at once: off,
    assert start(5000) is False and start(9000, deliberate=True) is False                       # and now for good
    path.unlink()
    [start(t) for t in (0, 20, 40, 60)]
    assert start(70, deliberate=True) is True                      # a changed setting is an ordinary start as well
    assert start(500) is True and [start(t) for t in (900, 910, 920)] == [True, True, True]      # it works: all is forgotten


def test_hardware_decoding_gets_one_more_try_too(tmp_path):
    path, cache = tmp_path / "hw.json", tmp_path / "encoder.json"
    enc = [EncoderChoice("vaapi", "iHD", True)]

    def start(now, deliberate=False):
        enc[0] = runner.guard_hw_decode(enc[0], now=now, path=path, cache=cache, deliberate=deliberate)
        runner.note_stream_start(enc[0].mjpeg_hw_decode, now=now, path=path)
        return enc[0].mjpeg_hw_decode
    assert [start(t) for t in (0, 20, 40, 60, 75)] == [True, True, True, False, False]
    assert start(1000) is True and read_json(cache, {})["mjpeg_hw_decode"] is True
    assert start(1010) is False and start(5000) is False and start(9000, deliberate=True) is False


def test_it_was_the_camera(tmp_path, monkeypatch):
    for name in ("HWDECODE_STATE", "EXTRAS_STATE", "ENCODER_CACHE"):
        monkeypatch.setattr(runner, name, tmp_path / name)
    assert runner.clear_guards() is False                                                        # nothing is off
    (tmp_path / "HWDECODE_STATE").write_text(json.dumps({"off": True, "final": True}))
    (tmp_path / "ENCODER_CACHE").write_text(json.dumps({"kind": "vaapi", "driver": "iHD", "mjpeg_hw_decode": False, "hevc": True}))
    assert runner.clear_guards() is True and runner.clear_guards() is False
    assert read_json(tmp_path / "ENCODER_CACHE", {})["mjpeg_hw_decode"] is True
    (tmp_path / "ENCODER_CACHE").write_text(json.dumps({"kind": "vaapi", "driver": "x", "mjpeg_hw_decode": False}))
    (tmp_path / "EXTRAS_STATE").write_text(json.dumps({"off": True}))
    assert runner.clear_guards() is True
    assert read_json(tmp_path / "ENCODER_CACHE", {})["mjpeg_hw_decode"] is False                 # a chip that can't: stays


def test_the_stream_server_is_waited_for_before_its_restart_is_judged(monkeypatch, tmp_path):
    """Both come back 2 seconds after a crash. Looked at too early, the end counted as a failure of the stream."""
    monkeypatch.setattr(runner, "PIPELINE_STATE", tmp_path / "pipeline.json")
    monkeypatch.setattr(runner, "SAVED_CONFIG", tmp_path / "ezcam.conf")
    monkeypatch.setattr(runner, "list_cameras", lambda: [WEBCAM])
    monkeypatch.setattr(runner, "list_mics", lambda: [])
    monkeypatch.setattr(runner, "_encoder", lambda: VAAPI)
    numbers = runner.plug_number(WEBCAM.usb_path)
    (tmp_path / "pipeline.json").write_text(json.dumps({"camera": {"id": WEBCAM.id, "plug": numbers}, "updated_at": 1000.0}))
    monkeypatch.setattr(runner, "wait_for_server", lambda: (tmp_path / "mediamtx.yml").write_text("started again"))
    seen = []

    def judged(enc, deliberate):
        seen.append(deliberate)
        raise StopLoop
    monkeypatch.setattr(runner, "guard_hw_decode", judged)
    with pytest.raises(StopLoop):
        runner.main()
    assert seen == [True]
