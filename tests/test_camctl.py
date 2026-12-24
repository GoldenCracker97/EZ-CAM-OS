from types import SimpleNamespace

from ezcam.camctl import hold_frame_rate

C920_CTRLS = """
User Controls

                     brightness 0x00980900 (int)    : min=0 max=255 step=1 default=128 value=128
                       contrast 0x00980901 (int)    : min=0 max=255 step=1 default=128 value=128

Camera Controls

                  auto_exposure 0x009a0901 (menu)   : min=0 max=3 default=3 value=3 (Aperture Priority Mode)
         exposure_time_absolute 0x009a0902 (int)    : min=3 max=2047 step=1 default=250 value=250 flags=inactive
     exposure_dynamic_framerate 0x009a0903 (bool)   : default=0 value=1
"""


def fake(ctrls, set_ok=True):
    ran = []

    def run(args, **kw):
        ran.append(args)
        if "--list-ctrls" in args:
            return SimpleNamespace(returncode=0, stdout=ctrls, stderr="")
        return SimpleNamespace(returncode=0 if set_ok else 1, stdout="", stderr="busy")

    run.ran = ran
    return run


def test_webcam_is_told_to_keep_its_frame_rate_in_dim_light():
    # A C920 slowed itself to 24 and then 15 fps in a dim room: that is this setting.
    run = fake(C920_CTRLS)
    assert hold_frame_rate("/dev/video0", run=run) == "exposure_dynamic_framerate"
    assert run.ran[-1] == ["v4l2-ctl", "-d", "/dev/video0", "-c", "exposure_dynamic_framerate=0"]


def test_older_name_of_the_same_setting():
    run = fake(C920_CTRLS.replace("exposure_dynamic_framerate", "exposure_auto_priority"))
    assert hold_frame_rate("/dev/video0", run=run) == "exposure_auto_priority"
    assert run.ran[-1][-1] == "exposure_auto_priority=0"


def test_already_off_is_left_alone():
    run = fake(C920_CTRLS.replace("default=0 value=1", "default=0 value=0"))
    assert hold_frame_rate("/dev/video0", run=run) is None
    assert len(run.ran) == 1


def test_cameras_without_the_setting_and_failures_change_nothing():
    assert hold_frame_rate("/dev/video0", run=fake("brightness 0x00980900 (int) : value=1\n")) is None
    assert hold_frame_rate("/dev/video0", run=fake(C920_CTRLS, set_ok=False)) is None

    def broken(args, **kw):
        raise OSError("no v4l2-ctl")

    assert hold_frame_rate("/dev/video0", run=broken) is None


# ---------- camera controls from the page (v0.1.9) ----------

from ezcam.camctl import (apply_saved, list_controls, preset_values, reset_controls, save_control,  # noqa: E402
                          set_control)

BRIO = """
User Controls

                     brightness 0x00980900 (int)    : min=0 max=255 step=1 default=128 value=140
                       contrast 0x00980901 (int)    : min=0 max=255 step=1 default=128 value=128
                           gain 0x00980913 (int)    : min=0 max=255 step=1 default=0 value=0
      white_balance_automatic 0x0098090c (bool)   : default=1 value=1
      white_balance_temperature 0x0098091a (int)    : min=2000 max=7500 step=10 default=4000 value=4000 flags=inactive
           power_line_frequency 0x00980918 (menu)   : min=0 max=2 default=2 value=2 (60 Hz)
\t\t\t\t0: Disabled
\t\t\t\t1: 50 Hz
\t\t\t\t2: 60 Hz
                   led1_mode 0x0a046d05 (menu)   : min=0 max=3 default=0 value=3 (Auto)

Camera Controls

                  auto_exposure 0x009a0901 (menu)   : min=0 max=3 default=3 value=3 (Aperture Priority Mode)
\t\t\t\t1: Manual Mode
\t\t\t\t3: Aperture Priority Mode
         exposure_time_absolute 0x009a0902 (int)    : min=3 max=2047 step=1 default=250 value=250 flags=inactive
     exposure_dynamic_framerate 0x009a0903 (bool)   : default=0 value=0
                 zoom_absolute 0x009a090d (int)    : min=100 max=500 step=1 default=100 value=100
"""


def lister(text=BRIO, ok=True):
    ran = []

    def run(args, **kw):
        ran.append(args)
        if "--list-ctrls-menus" in args:
            return SimpleNamespace(returncode=0, stdout=text, stderr="")
        return SimpleNamespace(returncode=0 if ok else 1, stdout="", stderr="bad")

    run.ran = ran
    return run


def test_controls_are_listed_with_friendly_names_in_a_useful_order():
    c = list_controls("/dev/video0", run=lister())
    names = [x["name"] for x in c]
    # Only the picture controls a streamer would touch; the frame-rate hold and LED stay hidden.
    assert names == ["brightness", "contrast", "gain", "white_balance_automatic", "white_balance_temperature",
                     "auto_exposure", "exposure_time_absolute", "zoom_absolute", "power_line_frequency"]
    b = c[0]
    assert b == {"name": "brightness", "label": "Brightness", "type": "int", "min": 0, "max": 255, "step": 1,
                 "default": 128, "value": 140, "inactive": False, "menu": {}}
    ae = next(x for x in c if x["name"] == "auto_exposure")
    assert ae["menu"] == {"1": "Manual Mode", "3": "Aperture Priority Mode"} and ae["value"] == 3
    assert next(x for x in c if x["name"] == "exposure_time_absolute")["inactive"] is True
    assert next(x for x in c if x["name"] == "white_balance_automatic")["type"] == "bool"


def test_set_control_checks_the_name_and_value():
    run = lister()
    assert set_control("/dev/video0", "brightness", 150, run=run) is True
    assert run.ran[-1] == ["v4l2-ctl", "-d", "/dev/video0", "-c", "brightness=150"]
    assert set_control("/dev/video0", "led1_mode", 0, run=run) is False          # not one we offer
    assert set_control("/dev/video0", "brightness", "150; reboot", run=run) is False
    assert set_control("/dev/video0", "brightness", 150, run=lister(ok=False)) is False


def test_saved_controls_per_camera_are_applied_autos_first(tmp_path):
    store = tmp_path / "camera-controls.json"
    save_control("046d:085e", "exposure_time_absolute", 400, path=store)
    save_control("046d:085e", "auto_exposure", 1, path=store)
    save_control("046d:082d", "brightness", 100, path=store)
    run = lister()
    assert apply_saved("/dev/video0", "046d:085e", run=run, path=store) == 2
    sets = [a[-1] for a in run.ran if "-c" in a]
    assert sets == ["auto_exposure=1", "exposure_time_absolute=400"]   # manual mode first, then the time


def test_reset_puts_back_the_cameras_own_defaults(tmp_path):
    store = tmp_path / "camera-controls.json"
    save_control("046d:085e", "brightness", 200, path=store)
    run = lister()
    reset_controls("/dev/video0", "046d:085e", run=run, path=store)
    sets = [a[-1] for a in run.ran if "-c" in a]
    assert "brightness=128" in sets and "auto_exposure=3" in sets
    assert apply_saved("/dev/video0", "046d:085e", run=lister(), path=store) == 0


def test_lighting_presets_scale_to_each_cameras_range():
    c = list_controls("/dev/video0", run=lister())
    bright = preset_values("bright", c)
    assert bright == {"auto_exposure": 3, "white_balance_automatic": 1, "gain": 0, "brightness": 128,
                      "contrast": 128}
    dim = preset_values("dim", c)
    assert dim["gain"] == 128 and dim["brightness"] == 154 and dim["auto_exposure"] == 3
    night = preset_values("night", c)
    assert night["gain"] == 255 and night["brightness"] == 179
    assert preset_values("nonsense", c) == {}


def test_a_damaged_saved_entry_never_stops_the_stream(tmp_path):
    from ezcam.camctl import apply_saved
    store = tmp_path / "controls.json"
    store.write_text('{"cam": ["not", "a", "dict"], "other": {"brightness": "x"}}')
    assert apply_saved("/dev/video0", "cam", run=lambda *a, **k: None, path=store) == 0


def test_frame_rate_is_kept_per_camera_beside_its_picture_settings(tmp_path):
    from ezcam.camctl import apply_saved, save_control, save_framerate, saved_framerate
    store = tmp_path / "controls.json"
    save_control("046d:085e", "brightness", 150, path=store)
    save_framerate("046d:085e", 30, path=store)
    assert saved_framerate("046d:085e", path=store) == 30 and saved_framerate("046d:082d", path=store) is None
    calls = []
    apply_saved("/dev/video0", "046d:085e", run=lambda cmd, **k: calls.append(cmd) or type("R", (), {"returncode": 0})(),
                path=store)
    assert calls == [["v4l2-ctl", "-d", "/dev/video0", "-c", "brightness=150"]]   # the frame rate is not a control
    save_framerate("046d:085e", None, path=store)
    assert saved_framerate("046d:085e", path=store) is None


def test_sound_delay_is_kept_per_camera(tmp_path):
    from ezcam.camctl import save_audio_delay, saved_audio_delay
    store = tmp_path / "controls.json"
    save_audio_delay("046d:085e", 160, path=store)
    assert saved_audio_delay("046d:085e", path=store) == 160 and saved_audio_delay("0fd9:0066", path=store) is None
    save_audio_delay("046d:085e", None, path=store)
    assert saved_audio_delay("046d:085e", path=store) is None


def test_quick_changes_at_the_same_moment_are_all_kept(tmp_path):
    import threading

    from ezcam.camctl import saved_framerate, update_saved
    path = tmp_path / "controls.json"
    threads = [threading.Thread(target=update_saved, args=("cam", {f"control_{i}": i}, path)) for i in range(12)]
    threads.append(threading.Thread(target=update_saved, args=("cam", {"framerate": 30}, path)))
    [t.start() for t in threads]
    [t.join() for t in threads]
    import json
    assert len(json.loads(path.read_text())["cam"]) == 13 and saved_framerate("cam", path) == 30
