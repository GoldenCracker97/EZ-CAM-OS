"""scripts/read-log.py: the short story of a downloaded log."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("read_log", Path(__file__).resolve().parents[1] / "scripts/read-log.py")
read_log = importlib.util.module_from_spec(spec)
spec.loader.exec_module(read_log)

HEAD = """EZ-CAM-OS logs
Version: v0.2.8
Saved at: 2026-12-24 00:12:00 UTC

== Status ==
{"camera_label": "Streaming", "camera_name": "Logitech BRIO", "uptime_s": 7200, "health": {"cpu_percent": 40, "temp_c": 50}}

== Timeline ==
2026-12-24 00:02:10    Settings changed on the status page: video_bitrate_mbps
2026-12-24 00:02:15    Stream stopped
2026-12-24 00:02:16    Stream starting: Logitech BRIO, 1920x1080 at 60 fps
"""
UNPLUGGED = """2026-12-24 00:11:42    Camera disconnected: HD Pro Webcam C920
2026-12-24 00:11:42    Microphone disconnected: HD Pro Webcam C920
2026-12-24 00:11:47    Stream stopped
2026-12-24 00:11:47    Stream starting: Logitech BRIO, 1920x1080 at 60 fps
"""
LOGS = "\n== Logs: the last 24 hours ==\n"


def health(minute, fps, of=60, dropped=0):
    return (f"2026-12-24T01:{minute:02}:00+00:00 ezcam python3[629]: Health: camera {fps} of {of} fps, 5 repeated and {dropped} dropped "
            "in 5 s; CPU 40.0%, 50°C, memory 900 of 7091 MB, WiFi -42 dBm\n")


def test_a_change_somebody_made_is_fine_but_a_cut_out_of_nowhere_stands_out():
    out, look = read_log.story(HEAD + LOGS + health(0, 59.4))
    assert not look and "video_bitrate_mbps" in "\n".join(out)
    out, look = read_log.story(HEAD + UNPLUGGED + LOGS)
    line = next(l for l in out if "00:11:47" in l)
    assert look and "nobody asked for this" in line and "Microphone disconnected: HD Pro Webcam C920" in line
    assert not read_log.story(HEAD + UNPLUGGED + LOGS, since="2026-12-24 00:12")[1]


def test_a_frame_rate_chosen_on_the_page_was_asked_for():
    text = HEAD + ("2026-12-24 02:53:11    Frame rate for this camera: automatic\n2026-12-24 02:53:11    Stream stopped\n"
                   "2026-12-24 02:53:12    Stream starting: Logitech BRIO, 1920x1080 at 60 fps\n") + LOGS
    assert not read_log.story(text)[1]


def test_a_slow_camera_or_dropped_frames_stand_out_but_not_a_short_warm_up():
    assert not read_log.story(HEAD + LOGS + "".join(health(m, 57.5 if m < 10 else 59.3) for m in range(60)))[1]
    assert read_log.story(HEAD + LOGS + "".join(health(m, 48.0) for m in range(60)))[1]
    assert read_log.story(HEAD + LOGS + health(1, 59.4, dropped=9))[1]


def test_srt_packets_lost_to_a_viewer_who_left_are_fine():
    # A computer that is shut down or put to sleep doesn't answer the last packets.
    lost = health(5, 59.4).replace("\n", "; SRT: 1 viewer, 0 packets resent, 53 too late, 5 ms round trip\n")
    left = "2026-12-24 01:05:09    Streaming software disconnected\n"
    assert not read_log.story(HEAD + left + LOGS + lost)[1]
    assert read_log.story(HEAD + LOGS + lost)[1]
    assert read_log.story(HEAD + left.replace("01:05:09", "01:09:00") + LOGS + lost)[1]


def test_a_readable_password_is_counted_and_never_printed():
    text = HEAD + LOGS + ("2026-12-24T01:00:00+00:00 ezcam mediamtx[1]: Error opening input file rtsps://ezcam:Secret-pw-77@127.0.0.1:8322/camera.\n"
                          "2026-12-24T01:00:01+00:00 ezcam mediamtx[1]: see rtsps://ezcam:***@127.0.0.1 and passphrase=PASSWORD\n")
    out, look = read_log.story(text)
    assert look and "Passwords readable in this file: 1" in out and "Secret-pw-77" not in "\n".join(out)


def test_an_incomplete_or_foreign_file_does_not_crash_it():
    for text in ("", "nonsense\n== Status ==\n{broken", HEAD[:200]):
        read_log.story(text)
