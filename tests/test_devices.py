from ezcam.devices import (
    AudioSource,
    Camera,
    Mic,
    list_cameras,
    list_mics,
    select_audio,
    select_camera,
)
from fakesys import add_onboard_sound, add_sound, add_usb_device, add_video


def cams(tmp_path):
    return list_cameras(tmp_path / "sys", tmp_path / "dev")


def mics(tmp_path):
    return list_mics(tmp_path / "sys", tmp_path / "proc")


def setup_camlink(tmp_path, usb="1-1", n=0):
    add_usb_device(tmp_path, usb, "0fd9", "0066")
    add_video(tmp_path, n, usb, "Cam Link 4K")
    add_video(tmp_path, n + 1, usb, "Cam Link 4K", index=1)


def setup_webcam(tmp_path, usb="1-2", n=2):
    add_usb_device(tmp_path, usb, "046d", "085e")
    add_video(tmp_path, n, usb, "HD Pro Webcam C920")


def test_camlink_and_webcam_detected(tmp_path):
    setup_camlink(tmp_path)
    setup_webcam(tmp_path)
    found = cams(tmp_path)
    assert [(c.kind, c.name, c.dev) for c in found] == [
        ("camlink", "Cam Link 4K", str(tmp_path / "dev" / "video0")),
        ("webcam", "HD Pro Webcam C920", str(tmp_path / "dev" / "video2")),
    ]
    assert found[0].id == "0fd9:0066@1-1" and found[0].usb_path == "1-1"


def test_no_video_class_dir(tmp_path):
    assert cams(tmp_path) == []
    assert mics(tmp_path) == []


def test_auto_prefers_camlink(tmp_path):
    setup_webcam(tmp_path, usb="1-1", n=0)
    setup_camlink(tmp_path, usb="1-2", n=2)
    chosen, fallback = select_camera(cams(tmp_path), "auto")
    assert chosen.kind == "camlink" and fallback is False


def test_auto_uses_webcam_without_camlink(tmp_path):
    setup_webcam(tmp_path)
    chosen, fallback = select_camera(cams(tmp_path), "auto")
    assert chosen.kind == "webcam" and fallback is False


def test_named_camera_case_insensitive(tmp_path):
    setup_camlink(tmp_path)
    setup_webcam(tmp_path)
    chosen, fallback = select_camera(cams(tmp_path), "hd pro webcam c920")
    assert chosen.kind == "webcam" and fallback is False


def test_missing_named_camera_falls_back(tmp_path):
    setup_camlink(tmp_path)
    setup_webcam(tmp_path)
    chosen, fallback = select_camera(cams(tmp_path), "Nope")
    assert chosen.kind == "camlink" and fallback is True


def test_no_cameras():
    assert select_camera([], "auto") == (None, False)
    assert select_camera([], "Cam Link 4K") == (None, True)


def test_audio_priority(tmp_path):
    setup_camlink(tmp_path)
    add_sound(tmp_path, 0, "1-1", "Link")  # Cam Link HDMI audio
    setup_webcam(tmp_path)
    add_sound(tmp_path, 1, "1-2", "C920")
    add_usb_device(tmp_path, "1-3", "17a0", "0310")
    add_sound(tmp_path, 2, "1-3", "Mic", name="Yeti")
    all_cams = cams(tmp_path)
    camlink, webcam = all_cams
    found = mics(tmp_path)
    assert all(m.usb_path != "1-1" for m in found)
    usbmic = [m for m in found if m.usb_path == "1-3"][0]
    assert usbmic.alsa_device == "plughw:CARD=Mic,DEV=0"
    assert select_audio(found, camlink, all_cams) == AudioSource("usb-mic", usbmic)
    no_usb = [m for m in found if m.usb_path != "1-3"]
    assert select_audio(no_usb, webcam, all_cams).kind == "webcam-mic"
    assert select_audio(no_usb, camlink, all_cams).kind == "silent"
    assert select_audio([], None, []) == AudioSource("silent", None)


def test_playback_only_card_ignored(tmp_path):
    add_usb_device(tmp_path, "1-3", "17a0", "0310")
    add_sound(tmp_path, 0, "1-3", "Speaker", capture=False)
    assert mics(tmp_path) == []


def test_onboard_sound_ignored(tmp_path):
    add_onboard_sound(tmp_path, 0, "PCH")
    assert mics(tmp_path) == []
