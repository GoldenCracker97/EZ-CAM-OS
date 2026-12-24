from ezcam.devices import (
    AudioSource,
    Camera,
    choose_audio,
    list_cameras,
    list_mics,
    mic_kind,
    select_audio,
    select_camera,
)
from fakesys import add_onboard_sound, add_sound, add_usb_device, add_video


def cams(tmp_path):
    return list_cameras(tmp_path / "sys", tmp_path / "dev")


def mics(tmp_path):
    return list_mics(tmp_path / "sys", tmp_path / "proc")


def setup_camlink(tmp_path, usb="1-1", n=0):
    dev = add_usb_device(tmp_path, usb, "0fd9", "0066")
    (dev / "product").write_text("Cam Link 4K\n")
    add_video(tmp_path, n, usb, "Cam Link 4K")
    add_video(tmp_path, n + 1, usb, "Cam Link 4K", index=1)


def setup_webcam(tmp_path, usb="1-2", n=2):
    dev = add_usb_device(tmp_path, usb, "046d", "085e")
    (dev / "product").write_text("HD Pro Webcam C920\n")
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
    # the Cam Link's HDMI audio is listed (it can be chosen by name) but never picked automatically
    assert [m.name for m in found if m.usb_path == "1-1"] == ["Cam Link 4K"]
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


def full_setup(tmp_path):
    """Cam Link (with HDMI audio), a webcam (with mic) and a dedicated USB mic."""
    setup_camlink(tmp_path)
    add_sound(tmp_path, 0, "1-1", "Link")
    setup_webcam(tmp_path)
    add_sound(tmp_path, 1, "1-2", "C920")
    add_usb_device(tmp_path, "1-3", "0909", "001c")
    add_sound(tmp_path, 2, "1-3", "AT2020USB", name="AT2020USB+")
    all_cams = cams(tmp_path)
    return all_cams, mics(tmp_path)


def test_mic_kinds(tmp_path):
    all_cams, found = full_setup(tmp_path)
    assert {m.name: mic_kind(m, all_cams) for m in found} == {
        "Cam Link 4K": "camera-audio", "HD Pro Webcam C920": "webcam-mic", "AT2020USB+": "usb-mic"}


def test_auto_never_picks_camlink_audio(tmp_path):
    all_cams, found = full_setup(tmp_path)
    camlink = all_cams[0]
    only_camlink_audio = [m for m in found if m.usb_path == "1-1"]
    assert select_audio(only_camlink_audio, camlink, all_cams).kind == "silent"
    assert choose_audio(only_camlink_audio, camlink, all_cams, "auto") == (AudioSource("silent", None), False)


def test_choose_auto_matches_automatic_behaviour(tmp_path):
    all_cams, found = full_setup(tmp_path)
    src, fallback = choose_audio(found, all_cams[0], all_cams, "auto")
    assert (src.kind, src.mic.name, fallback) == ("usb-mic", "AT2020USB+", False)


def test_choose_named_webcam_mic_over_usb_mic(tmp_path):
    all_cams, found = full_setup(tmp_path)
    src, fallback = choose_audio(found, all_cams[0], all_cams, "hd pro webcam c920")
    assert (src.kind, src.mic.name, fallback) == ("webcam-mic", "HD Pro Webcam C920", False)


def test_choose_camlink_audio_by_name(tmp_path):
    all_cams, found = full_setup(tmp_path)
    src, fallback = choose_audio(found, all_cams[0], all_cams, "Cam Link 4K")
    assert (src.kind, src.mic.alsa_device, fallback) == ("camera-audio", "plughw:CARD=Link,DEV=0", False)


def test_choose_none_is_silent_even_with_mics(tmp_path):
    all_cams, found = full_setup(tmp_path)
    assert choose_audio(found, all_cams[0], all_cams, "none") == (AudioSource("silent", None), False)


def test_choose_missing_mic_falls_back_to_automatic(tmp_path):
    all_cams, found = full_setup(tmp_path)
    src, fallback = choose_audio(found, all_cams[0], all_cams, "Yeti")
    assert (src.kind, src.mic.name, fallback) == ("usb-mic", "AT2020USB+", True)


# ---------- HDMI capture sticks and the virtual test camera ----------

def setup_capture_stick(tmp_path, vid, pid, product, video_name, usb="1-4", n=4, card=None):
    dev = add_usb_device(tmp_path, usb, vid, pid)
    (dev / "product").write_text(product + "\n")
    add_video(tmp_path, n, usb, video_name)
    return dev


def test_cheap_hdmi_capture_sticks_count_as_capture_devices(tmp_path):
    setup_webcam(tmp_path)
    setup_capture_stick(tmp_path, "534d", "2109", "USB Video", "USB Video: USB Video")
    found = {c.name: c.kind for c in cams(tmp_path)}
    assert found == {"HD Pro Webcam C920": "webcam", "USB Video: USB Video": "camlink"}
    assert select_camera(cams(tmp_path), "auto")[0].name == "USB Video: USB Video"     # like the Cam Link


def test_capture_device_recognised_by_its_name(tmp_path):
    setup_capture_stick(tmp_path, "1234", "5678", "USB3. 0 capture", "USB3. 0 capture: USB3. 0 capture")
    assert cams(tmp_path)[0].kind == "camlink"


def test_capture_stick_sound_is_camera_audio(tmp_path):
    from ezcam.devices import mic_kind

    setup_capture_stick(tmp_path, "534d", "2109", "USB Video", "USB Video: USB Video")
    add_sound(tmp_path, 3, "1-4", "MS2109")
    m = mics(tmp_path)[0]
    assert mic_kind(m, cams(tmp_path)) == "camera-audio"


def test_virtual_test_camera_is_listed(tmp_path):
    from fakesys import add_platform_video

    add_platform_video(tmp_path, 0, "vivid-000-vid-cap")
    c = cams(tmp_path)
    assert [(x.name, x.kind, x.dev) for x in c] == [("vivid-000-vid-cap", "webcam", str(tmp_path / "dev/video0"))]


def test_a_camera_name_cut_in_the_middle_of_a_letter(tmp_path):
    # The kernel cuts camera names at 31 bytes, which can split a Chinese character. Reading such a
    # name used to stop the stream service at every start.
    node = tmp_path / "class" / "video4linux" / "video0"
    usb = tmp_path / "devices" / "usb1" / "1-1"
    node.mkdir(parents=True)
    usb.mkdir(parents=True)
    (usb / "idVendor").write_text("1234\n")
    (usb / "idProduct").write_text("5678\n")
    (usb / "product").write_text("高清摄像头")
    (node / "index").write_text("0\n")
    (node / "name").write_bytes("高清摄像头高清摄像".encode()[:26] + b"\n")
    (node / "device").symlink_to(usb)
    cam, = list_cameras(sys_root=tmp_path)
    assert cam.name == "高清摄像头高清摄"


def test_control_characters_in_a_device_name_are_left_out(tmp_path):
    # The page refuses values with such characters, so the camera could not be chosen.
    from ezcam.devices import _read
    (tmp_path / "name").write_bytes(b"USB\x07 Camera\x00\n")
    assert _read(tmp_path / "name") == "USB Camera"


# ---------- the camera chosen for the corner is not the main one ----------

def test_automatic_leaves_the_corner_camera_for_the_corner():
    brio = Camera("046d:085e@2-4", "Logitech BRIO", "/dev/video0", "webcam", "2-4", "046d", "085e")
    c920 = Camera("046d:082d@1-1", "HD Pro Webcam C920", "/dev/video4", "webcam", "1-1", "046d", "082d")
    twin = Camera("046d:082d@1-2", "HD Pro Webcam C920", "/dev/video6", "webcam", "1-2", "046d", "082d")
    link = Camera("0fd9:0066@2-1", "Cam Link 4K", "/dev/video8", "camlink", "2-1", "0fd9", "0066")

    def pick(cameras, setting="auto", in_use=None, corner=""):
        return select_camera(cameras, setting, in_use, corner)[0]
    assert pick([brio, c920]) is brio
    assert pick([brio, c920], corner="logitech brio") is c920
    assert pick([brio, c920], in_use=brio.id, corner=brio.name) is c920          # chosen while it was the main one
    assert pick([brio, c920], in_use=c920.id, corner=c920.name) is brio          # it only stood in for the main one
    assert pick([c920], corner=c920.name) is c920                                # the only one: better than no picture
    assert pick([c920, twin], corner=c920.name) is c920                          # two of a kind: one for each
    assert pick([link, c920], corner=link.name) is c920
    assert pick([brio, c920], "Logitech BRIO", corner=brio.name) is brio         # chosen by name: that is what counts
    assert pick([brio, c920], "Gone", corner=brio.name) is c920
