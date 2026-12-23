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
BRIO_MIC = Mic("BRIO", "Logitech BRIO", "plughw:CARD=BRIO,DEV=0", "2-4", "046d", "085e")


def running(camera=BRIO, kind="usb-mic", mic=AT, **more):
    return {"status": "starting", "updated_at": 100.0, "camera": {"id": camera.id, "dev": camera.dev},
            "audio": {"kind": kind, "name": mic and mic.name, "id": mic_id(mic)}, **more}


@pytest.mark.parametrize("why, state, cfg, cameras, mics, made", [
    # Seen on a real box: a spare webcam unplugged and plugged back in while the BRIO streams.
    (None, running(), {}, [BRIO], [AT, BRIO_MIC], 50),
    (None, running(), {}, [BRIO, C920], [AT, BRIO_MIC, C920_MIC], 50),
    ("camera is gone", running(), {}, [], [AT], 50),
    ("another camera", running(), {}, [C920], [AT], 50),
    ("another camera", running(), {}, [LINK, BRIO], [AT], 50),                            # the Cam Link comes first
    (None, running(), {"camera": "Logitech BRIO"}, [LINK, BRIO], [AT], 50),               # unless the BRIO was chosen
    ("plugged in again", running(), {}, [BRIO], [AT], 150),
    ("another microphone", running(kind="webcam-mic", mic=BRIO_MIC), {}, [BRIO], [BRIO_MIC, AT], 50),
    ("microphone is gone", running(), {}, [BRIO], [], 50),
    (None, running(kind="silent", mic=None), {"mic": "none"}, [BRIO], [AT], 50),
    ("second camera", running(extras={"pip": False}), {"pip_camera": C920.name}, [BRIO, C920], [AT], 50),
    ("second camera", running(extras={"pip": True}), {"pip_camera": C920.name}, [BRIO], [AT], 50),
    (None, {"status": "no_camera"}, {}, [BRIO], [AT], 150),                               # the stream service is looking itself
    (None, {"status": "off"}, {}, [BRIO], [AT], 150),                                     # the kill switch
    (None, {}, {}, [BRIO], [AT], 150),
])
def test_only_what_concerns_the_stream_restarts_it(why, state, cfg, cameras, mics, made):
    got = reason(state, Config(**cfg), cameras, mics, made_at=lambda path: made)
    assert (got is None) if why is None else (got and why in got), got
