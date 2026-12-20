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
