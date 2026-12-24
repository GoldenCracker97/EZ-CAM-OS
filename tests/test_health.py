import socket
import time

import pytest

from ezcam.health import (
    HealthMonitor,
    ProgressListener,
    cpu_percent,
    max_temp_c,
    mem_used_mb,
    parse_progress,
    read_cpu_times,
    wifi_level_dbm,
)

BLOCK = """frame=76
fps=37.99
stream_0_0_q=-0.0
bitrate=N/A
total_size=N/A
out_time_us=2533333
dup_frames=3
drop_frames=1
speed=1.27x
progress=continue
"""


def test_parse_progress_reads_a_report():
    assert parse_progress(BLOCK).items() >= {"frame": 76, "dup": 3, "drop": 1}.items()


def test_parse_progress_ignores_rubbish():
    assert parse_progress("hello\n") is None
    assert parse_progress("frame=abc\ndup_frames=1\ndrop_frames=0\n") is None


def test_cpu_percent_between_two_readings():
    a = read_cpu_times("cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 1 2 3\n")
    b = read_cpu_times("cpu  160 0 80 810 50 0 0 0 0 0\ncpu0 1 2 3\n")
    assert a == (150, 1000) and b == (240, 1100)
    assert cpu_percent(a, b) == 90.0
    assert cpu_percent(a, a) is None
    assert read_cpu_times("nonsense") is None


def test_wifi_level_from_proc():
    text = ("Inter-| sta-|   Quality        |   Discarded packets               | Missed | WE\n"
            " face | tus | link level noise |  nwid  crypt   frag  retry   misc | beacon | 22\n"
            "wlp0s12f0: 0000   58.  -52.  -256        0      0      0      0      0        0\n")
    assert wifi_level_dbm(text) == -52
    assert wifi_level_dbm(text.splitlines()[0] + "\n") is None


def test_max_temp_from_thermal_zones(tmp_path):
    for i, milli in enumerate(["47000", "61500", "junk"]):
        z = tmp_path / f"thermal_zone{i}"
        z.mkdir()
        (z / "temp").write_text(milli + "\n")
    assert max_temp_c(tmp_path) == 61.5
    assert max_temp_c(tmp_path / "missing") is None


# ---------- the monitor ----------

def sample(frame, dup=0, drop=0):
    return {"frame": frame, "dup": dup, "drop": drop}


def feed(mon, t, s, **kw):
    kw.setdefault("expected_fps", 30)
    kw.setdefault("cpu", 60.0)
    kw.setdefault("temp", 55.0)
    kw.setdefault("wifi", -52)
    return mon.feed(t, s, **kw)


def run_steady(mon, start, end, frame0=0, dup0=0, step=5):
    """Feed perfect 30 fps reports; returns (messages, last frame)."""
    out, frame = [], frame0
    for t in range(start, end + 1, step):
        frame = frame0 + (t - start) * 30
        out += feed(mon, t, sample(frame, dup0))
    return out, frame


def test_a_smooth_stream_says_nothing():
    mon = HealthMonitor()
    out, _ = run_steady(mon, 0, 120)
    assert out == []


def test_repeated_frames_are_reported_as_a_stutter():
    mon = HealthMonitor()
    _, frame = run_steady(mon, 0, 60)
    out = feed(mon, 65, sample(frame + 150, dup=40), cpu=97.0, temp=71.0, wifi=-58)
    assert len(out) == 1
    line = out[0]
    assert line.startswith("Stutter: 40 frames repeated, 0 dropped in 5s")
    assert "camera delivered 22.0 of 30 fps" in line
    assert "CPU 97%" in line and "71°C" in line and "WiFi -58 dBm" in line


def test_a_couple_of_repeats_is_not_a_stutter():
    mon = HealthMonitor()
    _, frame = run_steady(mon, 0, 60)
    assert feed(mon, 65, sample(frame + 150, dup=2)) == []


def test_startup_is_not_reported():
    mon = HealthMonitor()
    assert feed(mon, 0, sample(0)) == []
    assert feed(mon, 5, sample(150, dup=30)) == []          # FFmpeg always repeats a few frames while starting


def test_encoder_falling_behind_is_reported():
    mon = HealthMonitor()
    _, frame = run_steady(mon, 0, 60)
    out = feed(mon, 65, sample(frame + 110), cpu=99.0)
    assert len(out) == 1 and out[0].startswith("Stutter:")
    assert "the box encoded 22.0 of 30 fps" in out[0]


def test_a_long_stutter_logs_once_a_minute_with_totals():
    mon = HealthMonitor()
    _, frame = run_steady(mon, 0, 60)
    out, dup = [], 0
    for t in range(65, 65 + 125, 5):                       # 25 bad reports in a row
        frame += 150
        dup += 20
        out += feed(mon, t, sample(frame, dup=dup))
    assert len(out) == 3                                   # at 65, 125 and 185
    assert out[0].startswith("Stutter: 20 frames repeated, 0 dropped in 5s")
    assert out[1].startswith("Stutter continues: 240 frames repeated, 0 dropped in the last 60s")


def test_recovery_is_logged_with_totals():
    mon = HealthMonitor()
    _, frame = run_steady(mon, 0, 60)
    dup = 0
    for t in (65, 70, 75):
        frame += 150
        dup += 20
        feed(mon, t, sample(frame, dup=dup))
    out = []
    for t in (80, 85, 90, 95):
        frame += 150
        out += feed(mon, t, sample(frame, dup=dup))
    assert out == ["Stream is smooth again: the stutter lasted about 15s (60 frames repeated, 0 dropped)"]


def test_a_restarted_stream_starts_counting_again():
    mon = HealthMonitor()
    _, frame = run_steady(mon, 0, 60)
    assert feed(mon, 65, sample(0)) == []                  # counters went back to zero: new FFmpeg
    assert feed(mon, 70, sample(150, dup=25)) == []        # start-up repeats again
    assert feed(mon, 75, sample(300, dup=25)) == []


def test_reset_forgets_the_previous_stream():
    mon = HealthMonitor()
    _, frame = run_steady(mon, 0, 60)
    mon.reset()
    assert feed(mon, 200, sample(frame + 99999, dup=5000)) == []


def test_summary_every_five_minutes():
    mon = HealthMonitor()
    out, frame = run_steady(mon, 0, 295)
    assert out == []
    out = feed(mon, 300, sample(frame + 150, dup=2), cpu=88.0, temp=58.0, wifi=-50)
    assert len(out) == 1
    line = out[0]
    assert line.startswith("Stream health, last 5 min: camera 30.0 fps, 2 frames repeated, 0 dropped")
    assert "CPU 60% (peak 88%)" in line and "58°C" in line and "WiFi -50 dBm" in line


def test_missing_readings_are_left_out():
    mon = HealthMonitor()
    _, frame = run_steady(mon, 0, 60)
    out = mon.feed(65, sample(frame + 150, dup=40), expected_fps=None, cpu=None, temp=None, wifi=None)
    assert out == ["Stutter: 40 frames repeated, 0 dropped in 5s"]


# ---------- receiving FFmpeg's reports ----------

def test_listener_returns_the_newest_report_with_its_arrival_time():
    listener = ProgressListener(port=0, every=0)
    try:
        assert listener.wait(0.05) is None
        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        tx.sendto(BLOCK.encode(), ("127.0.0.1", listener.port))
        tx.sendto(BLOCK.replace("frame=76", "frame=226").encode(), ("127.0.0.1", listener.port))
        tx.sendto(b"rubbish", ("127.0.0.1", listener.port))
        tx.close()
        got = None
        for _ in range(50):
            got = listener.wait(0.1) or got
            if got and got[1]["frame"] == 226:
                break
        at, report = got
        assert report == {"frame": 226, "dup": 3, "drop": 1, "out_s": 2.533333}
        assert isinstance(at, float)
        assert listener.wait(0.05) is None                 # nothing new since
    finally:
        listener.close()


# ---------- numbers for the status page ----------

MEMINFO = "MemTotal:        7985432 kB\nMemFree:          512000 kB\nMemAvailable:    6961432 kB\nBuffers: 1 kB\n"


def test_mem_used_mb_counts_what_is_not_available():
    assert mem_used_mb(MEMINFO) == (1000, 7798)
    assert mem_used_mb("") is None
    assert mem_used_mb("MemTotal: x kB\nMemAvailable: 5 kB\n") is None


def test_monitor_keeps_the_latest_interval_for_the_status_page():
    m = HealthMonitor()
    assert m.latest is None
    m.feed(0.0, {"frame": 0, "dup": 0, "drop": 0}, 30)
    assert m.latest is None                               # one report is not an interval yet
    m.feed(5.0, {"frame": 150, "dup": 0, "drop": 0}, 30)
    assert m.latest == {"camera_fps": 30.0, "encode_fps": 30.0, "repeated": 0, "dropped": 0,
                        "seconds": 5, "stutter": False}
    for t in (10.0, 15.0):
        m.feed(t, {"frame": int(t * 30), "dup": int((t - 5) * 6), "drop": 0}, 30)
    assert m.latest == {"camera_fps": 24.0, "encode_fps": 30.0, "repeated": 30, "dropped": 0,
                        "seconds": 5, "stutter": True}
    m.reset()
    assert m.latest is None


def test_latest_ignores_a_report_that_follows_too_closely():
    # FFmpeg sends one last report right after the previous one when it stops: too short to measure a rate.
    m = HealthMonitor()
    m.feed(0.0, {"frame": 0, "dup": 0, "drop": 0}, 30)
    m.feed(5.0, {"frame": 150, "dup": 0, "drop": 0}, 30)
    before = dict(m.latest)
    m.feed(5.3, {"frame": 163, "dup": 2, "drop": 0}, 30)
    assert m.latest == before


def test_equal_repeats_and_drops_at_full_rate_are_called_uneven_arrival():
    # Seen on a NUC with a C920: the camera delivered 30 fps, but about 5 frames a second came late.
    mon = HealthMonitor()
    _, frame = run_steady(mon, 0, 60)
    out = feed(mon, 65, {"frame": frame + 150, "dup": 24, "drop": 25})
    assert len(out) == 1
    assert out[0].startswith("Stutter: 24 frames repeated, 25 dropped in 5s "
                             "(frames arrived unevenly; the camera delivered 30.2 of 30 fps)")


def test_listener_passes_on_one_report_per_period_and_a_restart_at_once():
    """FFmpeg reports twice a second so that it stops at once; stutter is still judged over the period."""
    listener = ProgressListener(port=0, every=1.5)
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    send = lambda n: tx.sendto(BLOCK.replace("frame=76", f"frame={n}").encode(), ("127.0.0.1", listener.port))
    try:
        send(100)
        assert listener.wait(1)[1]["frame"] == 100
        send(130)
        started = time.monotonic()
        assert listener.wait(0.4) is None and time.monotonic() - started >= 0.4      # and it keeps its pace
        send(20)
        assert listener.wait(1)[1]["frame"] == 20                                    # a new FFmpeg
        time.sleep(1.4)
        send(110)
        assert listener.wait(1)[1]["frame"] == 110
    finally:
        tx.close()
        listener.close()


def test_a_webcam_warming_up_is_no_stutter_but_a_slow_one_is():
    """A BRIO after hours off: 57.4 to 58.6 of 60 fps for its first minutes. Hardly to be seen."""
    for repeated, alert in ((13, False), (9, False), (18, True)):
        mon = HealthMonitor()
        out = []
        for i in range(9):
            out += mon.feed(5.0 * i, {"frame": 300 * i, "dup": repeated * i, "drop": 0}, 60)
        assert bool(out) is alert, repeated
        assert not alert or "camera delivered 56.4 of 60 fps" in out[0]


def test_the_count_of_frames_is_known_only_while_ffmpeg_reports():
    listener = ProgressListener(port=0)
    try:
        assert listener.frames() is None
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
            tx.sendto(BLOCK.encode(), ("127.0.0.1", listener.port))
            listener.wait(0.2)
            assert listener.frames() == 76
            tx.sendto(BLOCK.replace("frame=76", "frame=90").encode(), ("127.0.0.1", listener.port))
            assert listener.wait(0.2) is None and listener.frames() == 90      # too soon for the stutter report, not for this
        import time
        assert listener.frames(now=time.monotonic() + 6) is None
    finally:
        listener.close()


def test_no_picture_at_all_is_no_stutter():
    mon = HealthMonitor()
    mon.feed(0, sample(0))
    mon.feed(20, sample(1200), expected_fps=60)
    assert mon.feed(25, sample(1200), expected_fps=60) == [] and mon.latest["stutter"] is False


# ---------- a stream that falls behind real time (v0.3.0) ----------

def test_progress_says_how_much_video_there_is():
    from ezcam.health import parse_progress
    text = "frame=10\ndup_frames=0\ndrop_frames=0\nout_time_us=1500000\nprogress=continue\n"
    assert parse_progress(text)["out_s"] == 1.5
    assert parse_progress(text.replace("1500000", "N/A"))["out_s"] is None                   # nothing yet
    assert parse_progress("frame=10\ndup_frames=0\ndrop_frames=0\n")["out_s"] is None


def test_how_far_the_stream_is_behind():
    from ezcam.health import Behind
    b = Behind()

    def at(now, frame, out_s):
        return b.feed(now, {"frame": frame, "out_s": out_s})
    assert at(100, 10, None) is None
    assert at(101, 30, 0.5) == 0 and at(106, 180, 5.6) == 0                    # settled: this is "in step"
    assert at(111, 330, 10.5) == pytest.approx(0.1)
    assert at(116, 400, 13.0) == pytest.approx(2.6) and at(121, 450, 15.0) == pytest.approx(5.6)       # too slow
    assert at(126, 900, 25.5) == pytest.approx(0.1)                            # it caught up by itself
    # A dark camera is not a slow box: no new picture, no news. Then its time stamps jump ahead.
    assert at(131, 900, 25.5) == at(151, 900, 25.5) == pytest.approx(0.1)
    assert at(156, 930, 55.4) == pytest.approx(0.2)
    assert at(160, 5, 0.1) == 0                                                # a new stream begins anew


def test_the_reporter_hands_it_on():
    from ezcam.watchdog import HealthReporter
    r = HealthReporter(read_text=lambda _p: "", temp=lambda: None)
    for now, out_s in ((0, 0.0), (5, 5.0), (10, 8.0)):
        r.step(now, (now, {"frame": int(now * 30) + 1, "dup": 0, "drop": 0, "out_s": out_s}), 30.0)
    assert r.snapshot(0)["behind_s"] == 2.0
    r.step(60, None, 30.0)                                                     # the stream stopped
    assert r.snapshot(0)["behind_s"] is None
