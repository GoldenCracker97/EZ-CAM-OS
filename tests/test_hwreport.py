from pathlib import Path

from ezcam.hwreport import devices_report, format_timeline, journal_args, usb_report


def usb(root: Path, name: str, vid: str, pid: str, product: str | None, speed: str, parts: dict, says: int | None = None):
    """parts: {number: (class hex, driver or None)}"""
    base = root / "bus" / "usb" / "devices"
    dev = base / name
    dev.mkdir(parents=True)
    (dev / "idVendor").write_text(vid + "\n")
    (dev / "idProduct").write_text(pid + "\n")
    (dev / "speed").write_text(speed + "\n")
    (dev / "bNumInterfaces").write_text(f" {says if says is not None else len(parts)}\n")
    if product:
        (dev / "product").write_text(product + "\n")
    for n, (cls, driver) in parts.items():
        part = base / f"{name}:1.{n}"
        part.mkdir()
        (part / "bInterfaceClass").write_text(cls + "\n")
        if driver:
            (root / "drivers" / driver).mkdir(parents=True, exist_ok=True)
            (part / "driver").symlink_to(root / "drivers" / driver, target_is_directory=True)
    (base / "usb2").mkdir(exist_ok=True)              # root hubs are not listed


def test_usb_report_lists_each_device_with_its_parts_and_drivers(tmp_path):
    usb(tmp_path, "1-2", "0909", "001c", "AT2020USB+", "12", {0: ("01", "snd-usb-audio"), 1: ("01", "snd-usb-audio"),
                                                              2: ("03", "usbhid")})
    usb(tmp_path, "2-1", "046d", "085e", "Logitech BRIO", "5000", {0: ("0e", "uvcvideo"), 1: ("0e", "uvcvideo"),
                                                                   2: ("01", None), 5: ("03", "usbhid")}, says=4)
    assert usb_report(tmp_path) == [
        "1-2  0909:001c  AT2020USB+  (12 Mbit/s)",
        "    part 0: audio, driver snd-usb-audio",
        "    part 1: audio, driver snd-usb-audio",
        "    part 2: human interface, driver usbhid",
        "2-1  046d:085e  Logitech BRIO  (5000 Mbit/s)",
        "    part 0: video, driver uvcvideo",
        "    part 1: video, driver uvcvideo",
        "    part 2: audio, NO DRIVER",
        "    part 5: human interface, driver usbhid",
    ]


def test_usb_report_flags_a_device_whose_parts_do_not_add_up(tmp_path):
    usb(tmp_path, "2-1", "046d", "085e", None, "5000", {0: ("0e", "uvcvideo"), 5: ("ff", None)}, says=4)
    assert usb_report(tmp_path) == [
        "2-1  046d:085e  (no name)  (5000 Mbit/s)",
        "    part 0: video, driver uvcvideo",
        "    part 5: class ff, NO DRIVER",
        "    The device says it has 4 parts but the box found 2.",
    ]


def test_usb_report_without_usb(tmp_path):
    assert usb_report(tmp_path) == ["(none found)"]


def test_devices_report_has_usb_sound_and_camera_sections(tmp_path):
    usb(tmp_path / "sys", "1-2", "0909", "001c", "AT2020USB+", "12", {0: ("01", "snd-usb-audio")})
    (tmp_path / "proc" / "asound").mkdir(parents=True)
    (tmp_path / "proc" / "asound" / "cards").write_text(" 1 [AT2020USB     ]: USB-Audio - AT2020USB+\n")
    asked = []

    def run(args, **kw):
        asked.append(args)
        return type("R", (), {"stdout": "\t[0]: 'MJPG' (Motion-JPEG, compressed)\n\t\tSize: Discrete 1920x1080\n",
                              "returncode": 0})()

    text = devices_report(tmp_path / "sys", tmp_path / "proc", cameras=[("Logitech BRIO", "/dev/video0")], run=run)
    assert "USB devices:\n  1-2  0909:001c  AT2020USB+  (12 Mbit/s)\n      part 0: audio, driver snd-usb-audio\n" in text
    assert "Sound cards:\n   1 [AT2020USB     ]: USB-Audio - AT2020USB+\n" in text
    assert "Picture formats of Logitech BRIO (/dev/video0):\n  \t[0]: 'MJPG'" in text
    assert asked == [["v4l2-ctl", "-d", "/dev/video0", "--list-formats-ext"]]


def test_devices_report_survives_missing_tools_and_files(tmp_path):
    def run(args, **kw):
        raise OSError("no such tool")

    text = devices_report(tmp_path / "sys", tmp_path / "proc", cameras=[("Cam", "/dev/video0")], run=run)
    assert "USB devices:\n  (none found)\n" in text and "Sound cards:\n  (none found)\n" in text
    assert "Picture formats of Cam (/dev/video0):\n  (could not be read)\n" in text


def test_timeline_is_one_readable_line_per_event():
    raw = ('{"__REALTIME_TIMESTAMP":"1797752094000000","MESSAGE":"Box started: version v0.1.5","PRIORITY":"6"}\n'
           '{"__REALTIME_TIMESTAMP":"1797752101500000","MESSAGE":"No camera connected; waiting for one","PRIORITY":"6"}\n'
           'not json\n'
           '{"__REALTIME_TIMESTAMP":"1797752160000000","MESSAGE":"Network connection lost","PRIORITY":"4"}\n')
    import time
    def stamp(s):
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(s))
    assert format_timeline(raw) == (
        f"\n{stamp(1797752094)}    Box started: version v0.1.5\n"
        f"{stamp(1797752101)}    No camera connected; waiting for one\n"
        f"{stamp(1797752160)}  ! Network connection lost\n")


def test_empty_timeline():
    assert format_timeline("") == "Nothing on the timeline yet.\n"


def test_journal_args_for_each_span():
    # "Since the box started" is a time, not -b: journalctl refuses -b together with --merge.
    assert journal_args("boot", boot_at=1797752094.7) == ["--since", "@1797752094"]
    assert journal_args("day") == ["--since", "-24h"]
    assert journal_args("week") == ["--since", "-7d"]
    assert journal_args("all") == []
    assert journal_args("nonsense") == ["--since", "-24h"]        # anything else: the default
    assert "-b" not in journal_args("boot", boot_at=1.0)


# ---------- the processor (v0.2.0) ----------

from ezcam.hwreport import processor_report  # noqa: E402

CPUINFO = """processor\t: 0
vendor_id\t: GenuineIntel
model name\t: Intel(R) Celeron(R) J4005 CPU @ 2.00GHz
flags\t\t: fpu vme sse sse2 ssse3 sse4_1 sse4_2 aes rdrand sha_ni rdseed

processor\t: 1
model name\t: Intel(R) Celeron(R) J4005 CPU @ 2.00GHz
flags\t\t: fpu vme sse sse2 ssse3 sse4_1 sse4_2 aes rdrand sha_ni rdseed
"""


def test_processor_report_names_the_encryption_features(tmp_path):
    (tmp_path / "cpuinfo").write_text(CPUINFO)
    assert processor_report(tmp_path) == [
        "Intel(R) Celeron(R) J4005 CPU @ 2.00GHz, 2 cores",
        "Encryption in hardware: AES-NI yes (used for RTSPS, SRT and the preview), SHA yes, random numbers yes"]


def test_processor_without_aes(tmp_path):
    (tmp_path / "cpuinfo").write_text("processor\t: 0\nmodel name\t: Old CPU\nflags\t\t: fpu sse\n")
    assert processor_report(tmp_path)[1] == ("Encryption in hardware: AES-NI no (encryption runs in software, "
                                             "slower), SHA no, random numbers no")


def test_processor_report_in_the_device_report(tmp_path):
    (tmp_path / "proc").mkdir()
    (tmp_path / "proc" / "cpuinfo").write_text(CPUINFO)
    text = devices_report(tmp_path / "sys", tmp_path / "proc", cameras=[], run=lambda *a, **k: None)
    assert text.startswith("Processor:\n  Intel(R) Celeron(R) J4005 CPU @ 2.00GHz, 2 cores\n  Encryption in hardware: AES-NI yes")


def test_timeline_reads_lines_the_journal_stored_as_bytes():
    # journalctl gives a line with unprintable characters as a list of numbers.
    import json
    from ezcam.hwreport import format_timeline
    line = json.dumps({"__REALTIME_TIMESTAMP": "1766500000000000", "PRIORITY": "6",
                       "MESSAGE": list("Camera connected: Ü\x07".encode())})
    text = format_timeline(line)
    assert "Camera connected: Ü" in text and "[67" not in text
