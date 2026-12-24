"""Plugging a device in or out restarts the stream only when the stream uses it, or is to use it now."""
import pytest

from ezcam.config import Config
from ezcam.devices import Camera, Mic, mic_id
from ezcam.replug import reason

BRIO = Camera("046d:085e@2-4", "Logitech BRIO", "/dev/video0", "webcam", "2-4", "046d", "085e")
C920 = Camera("046d:082d@1-1", "HD Pro Webcam C920", "/dev/video4", "webcam", "1-1", "046d", "082d")
LINK = Camera("0fd9:0066@2-1", "Cam Link 4K", "/dev/video8", "camlink", "2-1", "0fd9", "0066")
AT = Mic("AT2020USB", "AT2020USB+", "plughw:CARD=AT2020USB,DEV=0", "1-2", "0909", "001c")
C920_MIC = Mic("C920", "HD Pro Webcam C920", "plughw:CARD=C920,DEV=0", "1-1", "046d", "082d")
PIP = {"name": C920.name, "width": 1280, "height": 720, "fps": 30.0}
BRIO_MIC = Mic("BRIO", "Logitech BRIO", "plughw:CARD=BRIO,DEV=0", "2-4", "046d", "085e")


def running(camera=BRIO, kind="usb-mic", mic=AT, **more):
    return {"status": "starting", "updated_at": 100.0, "camera": {"id": camera.id, "dev": camera.dev, "plug": "2"},
            "audio": {"kind": kind, "name": mic and mic.name, "id": mic_id(mic), "plug": mic and "3"}, **more}


@pytest.mark.parametrize("why, state, cfg, cameras, mics, again", [
    # Seen on a real box: a spare webcam unplugged and plugged back in while the BRIO streams.
    (None, running(), {}, [BRIO], [AT, BRIO_MIC], None),
    (None, running(), {}, [BRIO, C920], [AT, BRIO_MIC, C920_MIC], None),
    ("camera is gone", running(), {}, [], [AT], None),
    ("another camera", running(), {}, [C920], [AT], None),
    ("another camera", running(), {}, [LINK, BRIO], [AT], None),                            # the Cam Link comes first
    (None, running(), {"camera": "Logitech BRIO"}, [LINK, BRIO], [AT], None),               # unless the BRIO was chosen
    ("camera was plugged in again", running(), {}, [BRIO], [AT], "2-4"),
    ("microphone was plugged in again", running(), {}, [BRIO], [AT], "1-2"),
    (None, running(), {}, [BRIO, C920], [AT, C920_MIC], "1-1"),                           # the spare one
    ("another microphone", running(kind="webcam-mic", mic=BRIO_MIC), {}, [BRIO], [BRIO_MIC, AT], None),
    ("microphone is gone", running(), {}, [BRIO], [], None),
    (None, running(kind="silent", mic=None), {"mic": "none"}, [BRIO], [AT], None),
    ("second camera", running(), {"pip_camera": C920.name}, [BRIO, C920], [AT], None),        # plugged in now
    ("second camera", running(pip=PIP, pip_seen=[C920.id, "7"]), {"pip_camera": C920.name}, [BRIO], [AT], None),
    ("second camera", running(pip=PIP, pip_seen=[C920.id, "7"]), {"pip_camera": C920.name}, [BRIO, C920], [AT], "1-1"),
    (None, running(pip=PIP, pip_seen=[C920.id, "7"]), {"pip_camera": C920.name}, [BRIO, C920], [AT], None),
    # The corner camera stood in while the main one was unplugged: the main one takes over again.
    ("another camera", running(camera=C920), {"pip_camera": C920.name}, [BRIO, C920], [AT], None),
    # Left out of the stream (switched off after failures, or no picture the box can use): plugging
    # anything restarted the stream each time, to no avail.
    (None, running(pip_seen=[C920.id, "7"]), {"pip_camera": C920.name}, [BRIO, C920], [AT], None),
    (None, running(pip_seen=[C920.id, "7"]), {"pip_camera": C920.name}, [BRIO], [AT], None),
    (None, {"status": "no_camera"}, {}, [BRIO], [AT], "2-4"),                               # the stream service is looking itself
    (None, {"status": "off"}, {}, [BRIO], [AT], "2-4"),                                     # the kill switch
    (None, {}, {}, [BRIO], [AT], "2-4"),
])
def test_only_what_concerns_the_stream_restarts_it(why, state, cfg, cameras, mics, again):
    numbers = {"2-4": "2", "1-2": "3", "1-1": "7"}
    if again:
        numbers[again] = "9"
    got = reason(state, Config(**cfg), cameras, mics, plugged=numbers.get)
    assert (got is None) if why is None else (got and why in got), got


def test_a_real_box_a_spare_webcam_leaves_and_the_stream_stays(tmp_path):
    """v0.2.8 restarted the stream here: the microphone's device file had a newer time, untouched."""
    import os, shutil, time
    from fakesys import BUS, add_sound, add_usb_device, add_video
    from ezcam import devices, runner
    from ezcam.encoder import EncoderChoice
    from ezcam.modes import Mode
    usb = tmp_path / "sys/bus/usb/devices"
    usb.mkdir(parents=True)
    for path, vid, pid, number in (("2-4", "046d", "085e", 2), ("1-2", "0909", "001c", 3), ("1-1", "046d", "082d", 2)):
        (add_usb_device(tmp_path, path, vid, pid) / "devnum").write_text(f"{number}\n")
        os.symlink(tmp_path / BUS / path, usb / path)
    add_video(tmp_path, 0, "2-4", "Logitech BRIO")
    add_video(tmp_path, 4, "1-1", "HD Pro Webcam C920")
    add_sound(tmp_path, 0, "1-1", "C920", name="HD Pro Webcam C920")
    add_sound(tmp_path, 1, "1-2", "AT2020USB", name="AT2020USB+")
    sys_root = tmp_path / "sys"
    number = lambda path: devices.plug_number(path, sys_root)
    look = lambda: (devices.list_cameras(sys_root, tmp_path / "dev"), devices.list_mics(sys_root, tmp_path / "proc"))
    cfg, was = Config(camera="Logitech BRIO"), runner.plug_number
    runner.plug_number = number
    try:
        state = runner.plan_pipeline(cfg, *look(), lambda dev: ([Mode("MJPG", 1920, 1080, 60.0)], False),
                                     EncoderChoice("vaapi", "iHD", mjpeg_hw_decode=True)).state
    finally:
        runner.plug_number = was
    assert state["camera"]["plug"] == "2" and state["audio"]["plug"] == "3"
    for gone in ("sys/class/video4linux/video4", "sys/class/sound/card0"):
        (tmp_path / gone).unlink()
    shutil.rmtree(tmp_path / BUS / "1-1")
    os.utime(tmp_path / "dev/video0", (time.time() + 99, time.time() + 99))
    assert reason(state, cfg, *look(), plugged=number) is None
    (tmp_path / BUS / "1-2/devnum").write_text("6\n")                   # the microphone in use, out and in again
    assert "microphone was plugged in again" in reason(state, cfg, *look(), plugged=number)


def test_a_second_webcam_or_mic_never_takes_over_a_live_stream():
    """Both sort before the ones in use (by USB port), and the settings are on automatic."""
    numbers = {"2-4": "2", "1-2": "3", "1-1": "7"}.get
    yeti = Mic("Yeti", "Yeti", "plughw:CARD=Yeti,DEV=0", "1-1", "b58e", "9e84")
    assert reason(running(), Config(), [C920, BRIO], [C920_MIC, AT], plugged=numbers) is None
    assert reason(running(), Config(), [BRIO], [yeti, AT], plugged=numbers) is None
    assert "another camera" in reason(running(), Config(), [C920, LINK, BRIO], [AT], plugged=numbers)   # a capture device does


def test_the_next_start_keeps_the_devices_in_use():
    from ezcam.encoder import EncoderChoice
    from ezcam.modes import Mode
    from ezcam.runner import plan_pipeline
    plan = lambda in_use, cfg=Config(): plan_pipeline(cfg, [C920, BRIO], [AT], lambda dev: ([Mode("MJPG", 1920, 1080, 60.0)], False),
                                                      EncoderChoice("vaapi", "iHD", True), in_use=in_use).state["camera"]["name"]
    assert plan({}) == plan({"camera": "gone@9-9", "mic": None}) == C920.name          # nothing in use: the first one
    assert plan({"camera": BRIO.id, "mic": None}) == BRIO.name
    assert plan({"camera": BRIO.id}, Config(camera=C920.name)) == C920.name            # a chosen camera always wins


def test_a_replug_restart_is_not_counted_as_a_failed_start(monkeypatch, tmp_path):
    from ezcam import apply, replug
    ran = []
    monkeypatch.setattr(replug, "reason", lambda *a: "the camera was plugged in again")
    monkeypatch.setattr(replug, "load_saved", lambda p: type("R", (), {"config": Config()}))
    monkeypatch.setattr(replug.subprocess, "run", lambda cmd, **k: ran.append((cmd, apply.RESTART_ASKED.exists())))
    assert replug.main() == 0 and ran == [(["systemctl", "--no-block", "try-restart", "ezcam-pipeline.service"], True)]
