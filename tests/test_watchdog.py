import pytest

from ezcam.watchdog import StallDetector


def test_no_restart_during_grace():
    d = StallDetector()
    assert not d.update(0, True, 0)
    assert not d.update(14, True, 0)


def test_restart_after_stall():
    d = StallDetector()
    d.update(0, True, 0)
    d.update(5, True, 100)
    assert not d.update(15, True, 100)
    assert d.update(16, True, 100)


def test_none_bytes_counts_as_stalled():
    d = StallDetector()
    d.update(0, True, None)
    assert d.update(16, True, None)


def test_flowing_never_restarts():
    d = StallDetector()
    assert not any(d.update(t, True, t * 1000) for t in range(0, 100, 2))


def test_no_camera_never_restarts():
    d = StallDetector()
    assert not any(d.update(t, False, 0) for t in range(0, 100, 2))


def test_camera_appearing_starts_grace():
    d = StallDetector()
    d.update(0, False, 0)
    d.update(50, True, 0)
    assert not d.update(64, True, 0)
    assert d.update(66, True, 0)


def test_resets_after_restart():
    d = StallDetector()
    d.update(0, True, 0)
    assert d.update(16, True, 0)
    assert not d.update(18, True, 0)
    assert not d.update(30, True, 0)
    assert d.update(32, True, 0)


def test_counter_reset_after_pipeline_restart_counts_as_progress():
    d = StallDetector()
    for t in range(0, 62, 2):
        d.update(t, True, t * 100_000)          # healthy, counter reaches 6,000,000
    for i, t in enumerate(range(62, 120, 2)):   # new publisher: counter restarts from 0 and grows
        assert not d.update(t, True, i * 100_000), t


# ---------- stream health reports ----------

from ezcam.watchdog import HealthReporter  # noqa: E402

STAT = "cpu  {busy} 0 0 {idle} 0 0 0 0 0 0\n"
WIRELESS = "h1\nh2\nwlan0: 0000   58.  -61.  -256        0      0      0      0      0        0\n"


class FakeFiles:
    def __init__(self):
        self.busy, self.idle = 0, 0

    def tick(self, busy, idle):
        self.busy += busy
        self.idle += idle

    def read(self, path):
        if path == "/proc/stat":
            return STAT.format(busy=self.busy, idle=self.idle)
        if path == "/proc/net/wireless":
            return WIRELESS
        if path == "/proc/meminfo":
            return "MemTotal: 8192000 kB\nMemAvailable: 6144000 kB\n"
        raise OSError(path)


def report(frame, dup=0):
    return {"frame": frame, "dup": dup, "drop": 0}


def test_health_reporter_adds_cpu_temperature_and_wifi():
    files = FakeFiles()
    rep = HealthReporter(read_text=files.read, temp=lambda: 66.0)
    frame = 0
    for t in range(0, 61, 5):
        files.tick(100, 100)
        frame = t * 30
        assert rep.step(float(t), (float(t), report(frame)), 30) == []
    files.tick(190, 10)
    out = rep.step(65.0, (65.0, report(frame + 150, dup=40)), 30)
    assert len(out) == 1
    assert out[0].startswith("Stutter: 40 frames repeated")
    assert out[0].endswith("CPU 95%, 66°C, WiFi -61 dBm")


def test_health_reporter_forgets_a_stream_that_went_quiet():
    files = FakeFiles()
    rep = HealthReporter(read_text=files.read, temp=lambda: None)
    for t in range(0, 61, 5):
        rep.step(float(t), (float(t), report(t * 30)), 30)
    assert rep.step(70.0, None, 30) == []                  # a short gap is fine
    assert rep.step(80.0, None, 30) == []                  # over 15 s without a report: the stream stopped
    assert rep.step(200.0, (200.0, report(99999, dup=5000)), 30) == []
    assert rep.step(205.0, (205.0, report(99999 + 150, dup=5000)), 30) == []


def test_health_reporter_survives_unreadable_files():
    def broken(path):
        raise OSError(path)

    rep = HealthReporter(read_text=broken, temp=lambda: None)
    for t in range(0, 61, 5):
        rep.step(float(t), (float(t), report(t * 30)), None)
    assert rep.step(65.0, (65.0, report(1800 + 150, dup=40)), None) == ["Stutter: 40 frames repeated, 0 dropped in 5s"]


def test_snapshot_for_the_status_page_has_box_and_stream_numbers():
    files = FakeFiles()
    rep = HealthReporter(read_text=files.read, temp=lambda: 44.4)
    first = rep.snapshot(1000.0)
    assert first["cpu_percent"] is None and first["stream"] is None      # nothing to compare with yet
    files.tick(55, 45)
    rep.step(0.0, (0.0, report(0)), 30)
    rep.step(5.0, (5.0, report(150)), 30)
    snap = rep.snapshot(1002.0)
    assert snap == {"at": 1002.0, "cpu_percent": 55.0, "temp_c": 44.4, "mem_used_mb": 2000, "mem_total_mb": 8000,
                    "wifi_dbm": -61, "behind_s": None,
                    "stream": {"camera_fps": 30.0, "encode_fps": 30.0, "repeated": 0, "dropped": 0, "seconds": 5,
                               "stutter": False, "expected_fps": 30}}


def test_snapshot_has_no_stream_numbers_once_the_stream_stopped():
    files = FakeFiles()
    rep = HealthReporter(read_text=files.read, temp=lambda: None)
    rep.step(0.0, (0.0, report(0)), 30)
    rep.step(5.0, (5.0, report(150)), 30)
    assert rep.snapshot(1.0)["stream"] is not None
    rep.step(30.0, None, 30)
    assert rep.snapshot(2.0)["stream"] is None


def test_snapshot_survives_unreadable_files():
    def broken(path):
        raise OSError(path)

    snap = HealthReporter(read_text=broken, temp=lambda: None).snapshot(5.0)
    assert snap == {"at": 5.0, "cpu_percent": None, "temp_c": None, "mem_used_mb": None, "mem_total_mb": None,
                    "wifi_dbm": None, "behind_s": None, "stream": None}


# ---------- timeline and the regular health line ----------

from ezcam.watchdog import ViewerWatch, health_line  # noqa: E402


def test_viewer_watch_reports_streaming_software_coming_and_going():
    w = ViewerWatch()
    one = [{"kind": "rtsp", "address": "192.168.1.20"}]
    assert w.update([]) is None
    assert w.update(one) == "Streaming software connected"
    assert w.update(one) is None
    assert w.update(one + [{"kind": "srt", "address": "192.168.1.21"}]) is None      # still connected
    assert w.update([]) == "Streaming software disconnected"
    assert w.update(None) is None                    # the stream server is restarting: says nothing by itself


def test_viewer_watch_says_connected_when_it_starts_mid_stream():
    assert ViewerWatch().update([{"kind": "rtsp", "address": "192.168.1.20"}]) == "Streaming software connected"


def test_health_line_with_a_stream():
    snap = {"cpu_percent": 98, "temp_c": 65.2, "mem_used_mb": 735, "mem_total_mb": 7091, "wifi_dbm": -48,
            "stream": {"camera_fps": 49.4, "encode_fps": 60.6, "repeated": 56, "dropped": 0, "seconds": 5,
                       "stutter": True, "expected_fps": 60.0}}
    assert health_line(snap) == ("Health: camera 49.4 of 60 fps, 56 repeated and 0 dropped in 5 s; "
                                 "CPU 98%, 65°C, memory 735 of 7091 MB, WiFi -48 dBm")


def test_health_line_without_a_stream_or_some_readings():
    snap = {"cpu_percent": None, "temp_c": None, "mem_used_mb": 300, "mem_total_mb": 7091, "wifi_dbm": None,
            "stream": None}
    assert health_line(snap) == "Health: no stream; memory 300 of 7091 MB"


# ---------- cameras and microphones coming and going ----------

from ezcam.watchdog import DeviceWatch  # noqa: E402


def test_device_watch_reports_plugging_in_and_out():
    w = DeviceWatch()
    assert w.update(["Cam Link 4K"], ["AT2020USB+"]) == []                 # what is there at start: no news
    assert w.update(["Cam Link 4K", "Logitech BRIO"], ["AT2020USB+"]) == ["Camera connected: Logitech BRIO"]
    assert w.update(["Logitech BRIO"], []) == ["Camera disconnected: Cam Link 4K",
                                               "Microphone disconnected: AT2020USB+"]
    assert w.update(["Logitech BRIO"], ["Logitech BRIO"]) == ["Microphone connected: Logitech BRIO"]
    assert w.update(["Logitech BRIO"], ["Logitech BRIO"]) == []


def test_device_watch_counts_two_of_the_same_camera():
    w = DeviceWatch()
    w.update(["HD Pro Webcam C920"], [])
    assert w.update(["HD Pro Webcam C920", "HD Pro Webcam C920"], []) == ["Camera connected: HD Pro Webcam C920"]


# ---------- v0.1.7: hang protection, frame-rate step-down, restart count ----------

from ezcam.watchdog import FpsGuard, RestartWatch, hang_protection_line  # noqa: E402


def test_hang_protection_line(tmp_path):
    wd = tmp_path / "class/watchdog/watchdog0"
    wd.mkdir(parents=True)
    (wd / "identity").write_text("iTCO_wdt\n")
    assert hang_protection_line(tmp_path) == ("Hang protection: on (iTCO_wdt)", "info")
    assert hang_protection_line(tmp_path / "nothing") == (
        "Hang protection: this hardware has no watchdog the box can use", "info")


def busy(fps=60.0, cam=50.0, stutter=True):
    return {"camera_fps": cam, "encode_fps": fps, "repeated": 50, "dropped": 0, "seconds": 5, "stutter": stutter}


def test_fps_guard_steps_down_after_a_minute_of_overload():
    g = FpsGuard()
    for t in range(0, 60, 5):
        assert g.feed(float(t), busy(), cpu=97, expected_fps=60.0, auto=True) is None
    assert g.feed(60.0, busy(), cpu=97, expected_fps=60.0, auto=True) == 30
    assert g.feed(65.0, busy(), cpu=97, expected_fps=60.0, auto=True) is None          # once


def test_fps_guard_needs_the_whole_minute_and_a_busy_processor():
    g = FpsGuard()
    for t in range(0, 50, 5):
        g.feed(float(t), busy(), cpu=97, expected_fps=60.0, auto=True)
    assert g.feed(50.0, busy(stutter=False), cpu=97, expected_fps=60.0, auto=True) is None    # recovered: start over
    for t in range(55, 200, 5):
        assert g.feed(float(t), busy(), cpu=60, expected_fps=60.0, auto=True) is None        # stutter, but not the box's fault


def test_fps_guard_respects_a_chosen_frame_rate_and_low_rates():
    g = FpsGuard()
    for t in range(0, 200, 5):
        assert g.feed(float(t), busy(), cpu=99, expected_fps=60.0, auto=False) is None
        assert g.feed(float(t), busy(fps=30.0, cam=25.0), cpu=99, expected_fps=30.0, auto=True) is None


def test_restart_watch_counts_automatic_restarts_in_the_last_hour():
    w = RestartWatch()
    assert w.update(0.0, 0) is None
    for i, t in enumerate((60.0, 120.0, 180.0), start=1):
        assert w.update(t, i) is None
    assert w.update(240.0, 4) == "The stream has restarted 4 times in the last hour; the timeline shows why"
    assert w.count(240.0) == 4
    assert w.update(300.0, 5) is None                         # warned once per hour
    assert w.count(240.0 + 3600 + 1) == 1                       # older restarts drop out
    assert w.update(7200.0, 5) is None


def test_restart_watch_ignores_a_counter_reset():
    w = RestartWatch()
    w.update(0.0, 7)
    assert w.update(60.0, 0) is None and w.count(60.0) == 0


# ---------- viewers whose network falls behind ----------

from ezcam.watchdog import ViewerDropWatch  # noqa: E402

LINES = [
    "2026/12/20 03:15:23 WAR [RTSP] [session 8068e269] reader is too slow, discarding 324 frames",
    "2026/12/20 03:15:24 WAR [RTSP] [session 8068e269] reader is too slow, discarding 1256 frames",
    "2026/12/20 03:15:24 INF [path camera] stream is available and online, 2 tracks (H264, MPEG-4 Audio)",
    "2026/12/20 03:15:25 WAR [RTSP] [session 8068e269] reader is too slow, discarding 862 frames",
]


def test_viewer_drops_are_summed_over_a_minute():
    w = ViewerDropWatch()
    for i, line in enumerate(LINES):
        w.feed(line, now=100.0 + i)
    assert w.flush(130.0) is None
    assert w.flush(160.0) == ("A viewer's network fell behind: 2442 frames were dropped for that viewer in the last "
                              "minute. The stream itself was fine")
    assert w.flush(220.0) is None


def test_other_stream_server_lines_are_ignored():
    w = ViewerDropWatch()
    w.feed(LINES[2], now=1.0)
    assert w.flush(100.0) is None


# ---------- what goes on the timeline ----------

def test_regular_summaries_stay_in_the_details():
    from ezcam.watchdog import timeline_level

    assert timeline_level("Stutter: 63 frames repeated, 0 dropped in 5s (camera delivered 47.0 of 60 fps)") == "warning"
    assert timeline_level("Stream is smooth again: the stutter lasted about 5s (5 frames repeated, 0 dropped)") == "info"
    assert timeline_level("Stutter continues: 537 frames repeated, 9 dropped in the last 60s") is None
    # Every 5 minutes: it filled the timeline (12 lines an hour) and the Health line already has the numbers.
    assert timeline_level("Stream health, last 5 min: camera 47.8 fps, 3657 frames repeated, 0 dropped") is None


# ---------- SRT link quality (v0.1.8) ----------

from ezcam.watchdog import SrtWatch, srt_drop_line  # noqa: E402


def conn(i, retrans, loss, drop, rtt=4.0):
    return {"id": i, "state": "read", "packetsRetrans": retrans, "packetsSendLoss": loss, "packetsSendDrop": drop,
            "msRTT": rtt}


def test_srt_watch_reports_what_happened_since_last_time():
    w = SrtWatch()
    assert w.update([conn("a", 100, 100, 0)]) == {"viewers": 1, "resent": 0, "lost": 0, "dropped": 0, "rtt_ms": 4}
    assert w.update([conn("a", 130, 131, 2, rtt=9.6)]) == {"viewers": 1, "resent": 30, "lost": 31, "dropped": 2,
                                                          "rtt_ms": 10}
    # A new viewer counts from zero; a viewer that left is forgotten.
    assert w.update([conn("b", 5, 5, 0)]) == {"viewers": 1, "resent": 5, "lost": 5, "dropped": 0, "rtt_ms": 4}
    assert w.update([]) is None


def test_srt_drop_line_only_when_packets_arrived_too_late():
    assert srt_drop_line({"viewers": 1, "resent": 30, "lost": 31, "dropped": 0, "rtt_ms": 10}, 300) is None
    assert srt_drop_line({"viewers": 1, "resent": 30, "lost": 40, "dropped": 7, "rtt_ms": 120}, 300) == (
        "An SRT viewer lost 7 packets that could not be resent in time (300 ms allowed, 120 ms round trip). "
        "Raise the SRT delay under Settings, Stream, or improve the WiFi")


def test_health_line_includes_the_srt_link():
    snap = {"cpu_percent": 40, "temp_c": 53, "mem_used_mb": 800, "mem_total_mb": 7091, "wifi_dbm": -50,
            "stream": None, "srt": {"viewers": 1, "resent": 12, "lost": 12, "dropped": 0, "rtt_ms": 4}}
    assert health_line(snap).endswith("; SRT: 1 viewer, 12 packets resent, 0 too late, 4 ms round trip")


# ---------- backup recording (v0.1.9) ----------

from ezcam.watchdog import RecordingControl  # noqa: E402


class FakeApi:
    def __init__(self, record=False):
        self.record = record
        self.patches = []

    def get(self):
        return {"record": self.record}

    def patch(self, record):
        self.patches.append(record)
        self.record = record
        return True


def test_recording_follows_the_streaming_software(caplog):
    import logging

    from ezcam.config import Config

    api = FakeApi()
    rc = RecordingControl(api.get, api.patch)
    with caplog.at_level(logging.INFO):
        rc.update(0.0, Config(), viewer=False, data_ok=True)
        rc.update(5.0, Config(), viewer=True, data_ok=True)
        rc.update(10.0, Config(), viewer=True, data_ok=True)
        rc.update(15.0, Config(), viewer=False, data_ok=True)
        rc.update(320.0, Config(), viewer=False, data_ok=True)
    assert api.patches == [True, False]
    lines = [r.message for r in caplog.records]
    assert "Recording started: keeping the last 8 h on the box" in lines
    assert "Recording stopped: Streamlabs or OBS has been gone for 5 minutes" in lines


def test_recording_is_switched_back_on_after_the_stream_server_restarts():
    from ezcam.config import Config

    api = FakeApi()
    rc = RecordingControl(api.get, api.patch, check_s=30)
    rc.update(0.0, Config(), viewer=True, data_ok=True)
    api.record = False                                   # the stream server restarted with record: false
    rc.update(10.0, Config(), viewer=True, data_ok=True)
    assert api.patches == [True]                         # not looked at again yet
    rc.update(31.0, Config(), viewer=True, data_ok=True)
    assert api.patches == [True, True]


def test_always_mode_is_left_to_the_stream_server():
    from ezcam.config import Config

    api = FakeApi(record=True)
    rc = RecordingControl(api.get, api.patch)
    rc.update(0.0, Config(recording_mode="always"), viewer=False, data_ok=True)
    assert api.patches == []


# ---------- microphone level (v0.1.9) ----------

def test_audio_snapshot_for_the_page(tmp_path):
    from ezcam.audio import AudioLevels
    from ezcam.watchdog import write_audio_state

    a = AudioLevels()
    a.feed(b"lavfi.astats.Overall.Peak_level=-12.0\nlavfi.astats.Overall.RMS_level=-18.0\n", now=100.0)
    path = tmp_path / "audio.json"
    write_audio_state(a, now=100.2, wall=5000.0, path=path)
    import json
    assert json.loads(path.read_text()) == {"at": 5000.0, "peak_db": -12.0, "rms_db": -18.0}


def test_mic_silence_line():
    from ezcam.watchdog import mic_silence_line

    assert mic_silence_line(was_silent=False, silent_s=65) == ("The microphone has been silent for over a minute",
                                                               "warning")
    assert mic_silence_line(was_silent=True, silent_s=70) is None
    assert mic_silence_line(was_silent=True, silent_s=0) == ("The microphone has sound again", "info")
    assert mic_silence_line(was_silent=False, silent_s=10) is None


# ---------- straight to Twitch (v0.1.9) ----------

def test_twitch_runner_starts_and_stops_the_service(caplog):
    import logging

    from ezcam.config import Config
    from ezcam.watchdog import TwitchRunner

    ran = []
    t = TwitchRunner(run=lambda args, **kw: ran.append(args))
    cfg = Config(twitch_mode="manual", twitch_stream_key="live_1")
    with caplog.at_level(logging.INFO):
        t.update(0.0, cfg, viewer=False, streaming=True, control={"manual": True, "stop_backup": 0})
        t.update(2.0, cfg, viewer=False, streaming=True, control={"manual": True, "stop_backup": 0})
        t.update(4.0, cfg, viewer=False, streaming=True, control={"manual": False, "stop_backup": 0})
    assert ran == [["systemctl", "--no-block", "start", "ezcam-twitch.service"],
                   ["systemctl", "--no-block", "stop", "ezcam-twitch.service"]]
    assert [r.message for r in caplog.records] == ["Live on Twitch from the box (started on the page)",
                                                   "Stopped streaming to Twitch from the box"]
    assert t.state() == {"live": False, "reason": None, "refused": False}


# ---------- one failing job never stops the watchdog (v0.2.0) ----------

def test_safely_logs_a_failure_once_a_minute_and_carries_on(caplog):
    import logging

    from ezcam.watchdog import Safely

    s = Safely()
    calls = []

    def boom():
        calls.append(1)
        raise ValueError("bad answer from the stream server")

    with caplog.at_level(logging.WARNING):
        assert s.run("recording", boom, default="fallback", now=0.0) == "fallback"
        assert s.run("recording", boom, now=30.0) is None
        assert s.run("recording", boom, now=61.0) is None
        assert s.run("twitch", lambda: 5, now=62.0) == 5
    assert len(calls) == 3
    msgs = [r.message for r in caplog.records]
    assert msgs == ["Watchdog job 'recording' failed: ValueError: bad answer from the stream server",
                    "Watchdog job 'recording' failed: ValueError: bad answer from the stream server"]


def test_one_pass_survives_failing_jobs_and_still_checks_for_stalls(monkeypatch, tmp_path):
    import ezcam.watchdog as wd

    def boom(*a, **k):
        raise OSError("stream server went away")

    for name in ("fetch_path_info", "outside_readers", "list_cameras", "list_mics", "cleanup", "fetch_srt_conns"):
        monkeypatch.setattr(wd, name, boom)
    monkeypatch.setattr(wd, "write_snapshot", boom)
    monkeypatch.setattr(wd, "event", lambda *a, **k: None)
    monkeypatch.setattr(wd, "_n_restarts", lambda: None)
    monkeypatch.setattr(wd, "INTERVAL_S", 0)
    monkeypatch.setattr(wd, "SAVED_CONFIG", tmp_path / "ezcam.conf")
    monkeypatch.setattr(wd, "PIPELINE_STATE", tmp_path / "pipeline.json")
    seen = []

    class Detector:
        stall_s = 20

        def update(self, now, has_camera, received, started=None, frames=None):
            seen.append(received)
            return False

    class Recorder:
        def update(self, *a):
            raise RuntimeError("recording api")

    out = wd._loop_once(wd.Safely(), Detector(), wd.HealthReporter(), None, wd.ViewerWatch(), wd.DeviceWatch(),
                        wd.FpsGuard(), wd.CodecGuard(), wd.ViewerDropWatch(), wd.SrtWatch(), Recorder(), wd.TwitchRunner(),
                        wd.AudioLevels(), wd.RestartWatch(), 0.0, 0.0, None, False, 0.0)
    assert seen == [None]               # the stall check ran despite every other job failing
    assert len(out) == 5


# ---------- HEVC that cannot keep up falls back to H.264 (v0.2.0) ----------

def test_codec_guard_falls_back_after_20s_of_hevc_shortfall():
    from ezcam.watchdog import CodecGuard
    g = CodecGuard()
    slow = {"stutter": True, "camera_fps": 22.6}
    assert g.feed(0, slow, "hevc", 60.0) is False
    assert g.feed(15, slow, "hevc", 60.0) is False
    assert g.feed(21, slow, "hevc", 60.0) is True
    assert g.feed(40, slow, "hevc", 60.0) is False           # once only


def test_codec_guard_leaves_h264_and_a_short_hiccup_alone():
    from ezcam.watchdog import CodecGuard
    g = CodecGuard()
    slow, fine = {"stutter": True, "camera_fps": 22.6}, {"stutter": False, "camera_fps": 59.6}
    assert g.feed(0, slow, "h264", 60.0) is False and g.feed(30, slow, "h264", 60.0) is False
    assert g.feed(31, slow, "hevc", 60.0) is False
    assert g.feed(40, fine, "hevc", 60.0) is False           # recovered: the clock starts again
    assert g.feed(55, slow, "hevc", 60.0) is False and g.feed(70, slow, "hevc", 60.0) is False
    assert g.feed(76, slow, "hevc", 60.0) is True


# ---------- a new stream start gets its own grace (v0.2.0) ----------

def test_a_restarted_stream_gets_the_full_grace_again():
    # From a real box: every settings change restarted the stream, and 3 s later the detector
    # (still counting from before the restart) restarted it again.
    d = StallDetector()
    assert d.update(0, True, 100, started=1.0) is False
    assert d.update(30, True, 900, started=1.0) is False      # streaming
    assert d.update(40, True, 900, started=2.0) is False      # restarted at 40: no bytes yet
    assert d.update(48, True, 900, started=2.0) is False      # 8 s in: still within its grace
    assert d.update(54, True, 900, started=2.0) is False      # 14 s in
    assert d.update(56, True, 900, started=2.0) is True       # 16 s in, nothing: now a stall


def test_second_camera_frames_per_second():
    from ezcam.watchdog import PipFrames
    f = PipFrames()
    assert f.rate(0.0) is None
    frame = b"frame:1 pts:1 pts_time:0.03\nezcam.pip=1\n"
    t = 0.0
    for i in range(150):                    # 30 fps for 5 s, cut into small packets like FFmpeg's
        data = frame
        f.feed(data[:20], t)
        f.feed(data[20:], t)
        t += 1 / 30
    assert f.rate(t) == 30.0
    assert f.rate(t + 11) is None           # nothing for over 10 s: not running


def test_health_line_names_the_second_camera_rate():
    from ezcam.watchdog import health_line
    assert "second camera 29.8 fps" in health_line({"stream": None, "pip_fps": 29.8})
    assert "second camera" not in health_line({"stream": None, "pip_fps": None})


def test_the_boxs_own_readers_are_not_blamed_on_a_viewers_network():
    # From a real box: the lip-sync test's reader (on 127.0.0.1) fell behind, and the timeline
    # said "A viewer's network fell behind".
    w = ViewerDropWatch()
    w.feed("INF [RTSPS] [session d8f00081] created by 127.0.0.1:50938", 0)
    w.feed("WAR [RTSPS] [session d8f00081] reader is too slow, discarding 2492 frames", 1)
    w.feed("INF [RTSPS] [session aa11bb22] created by 192.168.1.20:41000", 2)
    w.feed("WAR [RTSPS] [session aa11bb22] reader is too slow, discarding 30 frames", 3)
    lines = w.flush(70)
    assert "A viewer's network fell behind: 30 frames" in lines
    assert "The box's own reader (lip-sync test or Twitch output) fell behind: 2492 frames" in lines


def test_only_the_boxs_own_reader_fell_behind():
    w = ViewerDropWatch()
    w.feed("INF [RTSPS] [session d8f00081] created by 127.0.0.1:50938", 0)
    w.feed("WAR [RTSPS] [session d8f00081] reader is too slow, discarding 100 frames", 1)
    line = w.flush(70)
    assert line.startswith("The box's own reader") and "viewer's network" not in line


# ---------- the Workspace stops the stream on purpose (v0.2.5) ----------

def test_watchdog_does_not_restart_the_stream_for_the_workspace(monkeypatch, tmp_path):
    import ezcam.watchdog as wd
    from ezcam import workspace

    def boom(*a, **k):
        raise OSError("not needed here")

    for name in ("fetch_path_info", "outside_readers", "list_cameras", "list_mics", "cleanup", "fetch_srt_conns"):
        monkeypatch.setattr(wd, name, boom)
    monkeypatch.setattr(wd, "write_snapshot", lambda *a, **k: None)
    monkeypatch.setattr(wd, "event", lambda *a, **k: None)
    monkeypatch.setattr(wd, "_n_restarts", lambda: None)
    monkeypatch.setattr(wd, "INTERVAL_S", 0)
    monkeypatch.setattr(wd, "SAVED_CONFIG", tmp_path / "ezcam.conf")
    monkeypatch.setattr(wd, "PIPELINE_STATE", tmp_path / "pipeline.json")
    runs = []
    monkeypatch.setattr(wd.subprocess, "run", lambda args, **k: runs.append(args))

    class Stalled:
        stall_s = 20

        def update(self, *a, **k):
            return True                      # would restart the stream

        def reset(self):
            pass

    def one_pass():
        wd._loop_once(wd.Safely(), Stalled(), wd.HealthReporter(), None, wd.ViewerWatch(), wd.DeviceWatch(),
                      wd.FpsGuard(), wd.CodecGuard(), wd.ViewerDropWatch(), wd.SrtWatch(),
                      wd.RecordingControl(lambda: None, lambda on: True), wd.TwitchRunner(run=lambda *a, **k: None),
                      wd.AudioLevels(), wd.RestartWatch(), 0.0, 0.0, None, False, 0.0)

    restart = ["systemctl", "--no-block", "restart", "ezcam-pipeline.service"]
    workspace.set_busy({"job": "j1"})
    one_pass()
    assert restart not in runs
    workspace.clear_busy()
    monkeypatch.setattr(wd, "stream_is_off", lambda: True)       # the kill switch: the same
    one_pass()
    assert restart not in runs
    monkeypatch.setattr(wd, "stream_is_off", lambda: False)
    seen = tmp_path / "viewer-seen"
    monkeypatch.setattr(wd, "VIEWER_SEEN", seen)
    one_pass()
    assert restart in runs                   # without the mark the same stall restarts the stream
    assert not seen.exists()
    monkeypatch.setattr(wd, "outside_readers", lambda: [{"kind": "rtsp", "address": "192.168.1.20"}])
    one_pass()
    assert seen.exists()                     # the setup checklist: Streamlabs or OBS opened the stream once


# ---------- live detection in the watchdog (v0.2.5) ----------

def test_live_watch_follows_the_settings_and_never_blocks(tmp_path):
    from ezcam.config import Config
    from ezcam.live import LiveTracker
    from ezcam.watchdog import LiveWatch
    made = []

    class Fake:
        def __init__(self, kind, *a, **k):
            self.kind, self.args, self.answer = kind, a, (True, None)
            made.append(self)

        def start(self):
            pass

        def stop(self):
            self.stopped = True

        def state(self, now):
            return self.answer

    lw = LiveWatch(LiveTracker(tmp_path / "l.json", tmp_path / "p.json"),
                   make_twitch=lambda *a, **k: Fake("twitch", *a), make_streamlabs=lambda *a, **k: Fake("streamlabs", *a))
    assert lw.update(0, Config(), []) == (None, []) and made == []
    tw = Config(live_detection="twitch", twitch_channel="c", twitch_client_id="i", twitch_client_secret="s")
    live, lines = lw.update(1, tw, [])
    assert live is True and lines == [("Live on Twitch", "info")] and made[-1].kind == "twitch"
    sl = Config(live_detection="streamlabs", streamlabs_token="t")
    lw.update(2, sl, ["192.168.1.20"])
    assert made[-1].kind == "streamlabs" and getattr(made[-2], "stopped", False)
    address_fn = made[-1].args[0]
    assert address_fn() == "192.168.1.20"                 # the computer watching the stream
    lw.update(3, Config(live_detection="streamlabs", streamlabs_token="t", streamlabs_address="10.0.0.5"), [])
    assert made[-1].args[0]() == "10.0.0.5"               # a manual address wins


# ---------- v0.3.0 bug hunt ----------

def test_backup_recording_goes_on_when_obs_drops_out(caplog):
    # From a real box: the backup stopped 2 s after OBS was gone, so a network failure left a hole in
    # the backup exactly when it was needed.
    import logging

    from ezcam.config import Config
    api = FakeApi()
    rc = RecordingControl(api.get, api.patch)
    with caplog.at_level(logging.INFO):
        rc.update(0.0, Config(), viewer=True, data_ok=True)
        for t in range(10, 300, 10):
            rc.update(float(t), Config(), viewer=False, data_ok=True)
        rc.update(300.0, Config(), viewer=True, data_ok=True)          # back again: one recording, no gap
        rc.update(310.0, Config(), viewer=False, data_ok=True)
        assert api.patches == [True]
        rc.update(620.0, Config(), viewer=False, data_ok=True)
    assert api.patches == [True, False]
    assert [r.message for r in caplog.records][-1] == "Recording stopped: Streamlabs or OBS has been gone for 5 minutes"


def test_recording_stops_at_once_when_it_is_meant_to(caplog):
    import logging

    from ezcam.config import Config
    for cfg, live, line in ((Config(recording=False), None, "Recording stopped"),
                            (Config(live_detection="twitch", live_record_only=True), False, "Recording stopped: no longer live")):
        api = FakeApi()
        rc = RecordingControl(api.get, api.patch)
        with caplog.at_level(logging.INFO):
            caplog.clear()
            rc.update(0.0, Config(live_detection=cfg.live_detection), viewer=True, data_ok=True, live=None if live is None else True)
            rc.update(10.0, cfg, viewer=True, data_ok=True, live=live)
        assert api.patches == [True, False] and [r.message for r in caplog.records][-1] == line


def test_turning_recording_off_is_on_the_timeline_from_always_on_too(caplog):
    import logging

    from ezcam.config import Config
    api = FakeApi(record=True)
    rc = RecordingControl(api.get, api.patch)
    with caplog.at_level(logging.INFO):
        rc.update(0.0, Config(recording_mode="always"), viewer=False, data_ok=True)
        rc.update(5.0, Config(recording_mode="always", recording=False), viewer=False, data_ok=True)
    assert api.patches == [False] and [r.message for r in caplog.records] == ["Recording stopped"]


def test_recording_is_back_soon_after_the_stream_server_restarted():
    from ezcam.config import Config
    api = FakeApi()
    rc = RecordingControl(api.get, api.patch)
    rc.update(0.0, Config(), viewer=True, data_ok=True)
    api.record = False                                                 # a restarted stream server
    rc.update(8.0, Config(), viewer=True, data_ok=True)
    assert api.patches == [True, True]


def test_guards_step_in_again_after_a_settings_change():
    # "...until the next settings change": after one, 60 fps or HEVC was tried again, and nobody stepped in.
    from ezcam.watchdog import CodecGuard
    g, slow = CodecGuard(), {"stutter": True, "camera_fps": 22.6}
    assert g.feed(0, slow, "hevc", 60.0) is False and g.feed(21, slow, "hevc", 60.0) is True
    assert g.feed(25, slow, "h264", 60.0) is False                     # switched
    assert g.feed(100, slow, "hevc", 60.0) is False and g.feed(121, slow, "hevc", 60.0) is True
    f = FpsGuard()
    for t in (0, 30):
        assert f.feed(t, {"stutter": True}, 95, 60, True) is None
    assert f.feed(61, {"stutter": True}, 95, 60, True) == 30
    assert f.feed(70, {"stutter": True}, 95, 60, False) is None        # while lowered, "auto" is off
    assert f.feed(200, {"stutter": True}, 95, 60, True) is None and f.feed(261, {"stutter": True}, 95, 60, True) == 30


def test_a_silent_stream_server_is_restarted():
    # Alive but not answering: only the stream was restarted, every 25 s, to no avail.
    from ezcam.watchdog import ServerWatch
    w = ServerWatch()
    assert w.update(0, True) is False
    assert [w.update(t, False) for t in range(2, 30, 2)] == [False] * 14
    assert w.update(33, False) is True
    assert w.update(35, False) is False                                # it gets time to start
    assert w.update(60, False) is False and w.update(66, False) is True
    assert w.update(70, True) is False and w.update(75, False) is False


def test_a_camera_without_a_picture_does_not_flood_the_timeline():
    # A capture stick whose camera is switched off for the night: 3 lines every 25 s, for hours.
    from ezcam.watchdog import NoVideo
    n = NoVideo()
    said = [n.stalled(t) for t in range(0, 25 * 5, 25)]
    assert [level for _, level in said[:3]] == ["warning"] * 3 and "restarting the stream" in said[0][0]
    assert "every minute" in said[3][0] and said[4] is None
    assert n.quiet is True and n.stall_s == 45
    assert n.video(5000) == ("The camera sends video again after 1 h 23 m", "info")
    assert n.quiet is False and n.stall_s == 10 and n.video(5010) is None
    n.stalled(6000)                                                    # one hiccup needs no "again" line
    assert n.video(6010) is None


def test_viewer_drops_are_followed_again_when_the_journal_restarts(monkeypatch):
    import ezcam.watchdog as wd
    starts = []

    class Proc:
        def __init__(self, *a, **k):
            starts.append(k.get("errors"))
            self.stdout = iter(["x [session ab12] reader is too slow, discarding 5 frames\n"])

        def wait(self):
            return 0

    monkeypatch.setattr(wd.subprocess, "Popen", Proc)
    naps = []

    def nap(s):
        naps.append(s)
        if len(naps) == 3:
            raise SystemExit
    monkeypatch.setattr(wd.time, "sleep", nap)
    w = wd.ViewerDropWatch()
    try:
        w.follow()
    except SystemExit:
        pass
    assert len(starts) == 3 and starts[0] == "replace" and w.frames == 15


def test_a_step_of_the_clock_is_noticed():
    from ezcam.watchdog import ClockWatch
    c = ClockWatch()
    assert c.update(1000.0, 10.0) is None
    assert c.update(1002.1, 12.0) is None                              # a little drift is normal
    assert round(c.update(4604.0, 14.0)) == 3600
    assert c.update(4606.0, 16.0) is None
    assert round(c.update(4600.0, 18.0)) == -8


def _pass(monkeypatch, tmp_path, **more):
    """One pass of the real loop with a streaming camera; returns what it ran and said."""
    import json

    import ezcam.watchdog as wd
    ran, said = [], []
    monkeypatch.setattr(wd.subprocess, "run", lambda args, **k: ran.append(args))
    monkeypatch.setattr(wd, "event", lambda text, level="info": said.append(text))
    for name, value in (("fetch_path_info", {"bytesReceived": 5000, "ready": True}), ("outside_readers", []),
                        ("list_cameras", []), ("list_mics", []), ("fetch_srt_conns", []), ("_n_restarts", None),
                        ("workspace_busy", None), ("stream_is_off", False)):
        monkeypatch.setattr(wd, name, lambda *a, _v=more.pop(name, value), **k: _v)
    monkeypatch.setattr(wd, "INTERVAL_S", 0)
    monkeypatch.setattr(wd, "SAVED_CONFIG", tmp_path / "ezcam.conf")
    monkeypatch.setattr(wd, "PIPELINE_STATE", tmp_path / "pipeline.json")
    monkeypatch.setattr(wd, "HEALTH_STATE", tmp_path / "health.json")
    monkeypatch.setattr(wd, "NO_VIDEO", tmp_path / "no-video")
    monkeypatch.setattr(wd, "VIEWER_SEEN", tmp_path / "seen")
    (tmp_path / "pipeline.json").write_text(json.dumps({"status": "starting", "updated_at": 1.0, "camera": {"fps": 60.0}, **more.pop("state", {})}))
    wd._loop_once(wd.Safely(), more.pop("detector", wd.StallDetector()), wd.HealthReporter(), more.pop("listener", None), wd.ViewerWatch(),
                  wd.DeviceWatch(), wd.FpsGuard(), wd.CodecGuard(), wd.ViewerDropWatch(), wd.SrtWatch(),
                  wd.RecordingControl(lambda: None, lambda on: True), wd.TwitchRunner(run=lambda *a, **k: None),
                  wd.AudioLevels(), wd.RestartWatch(), 0.0, 0.0, None, False, 0.0, **more)
    return ran, said


RESTART_STREAM = ["systemctl", "--no-block", "restart", "ezcam-pipeline.service"]
RESTART_SERVER = ["systemctl", "--no-block", "restart", "mediamtx.service"]


def test_the_loop_restarts_the_stream_when_the_clock_was_set(monkeypatch, tmp_path):
    from ezcam.watchdog import ClockWatch
    clock = ClockWatch()
    clock.offset = -5.0                                   # the clock then jumps to today
    ran, said = _pass(monkeypatch, tmp_path, clock=clock)
    assert RESTART_STREAM in ran and any("clock was set" in s and "ahead" in s for s in said)
    assert ran.index(RESTART_STREAM) < ran.index(["systemctl", "kill", "--signal=KILL", "ezcam-pipeline.service"])
    ran, said = _pass(monkeypatch, tmp_path, clock=clock)
    assert RESTART_STREAM not in ran
    clock.offset += 12
    ran, said = _pass(monkeypatch, tmp_path, clock=clock)
    assert any("clock was set 12 s back" in s for s in said)


def test_the_loop_restarts_a_silent_stream_server(monkeypatch, tmp_path):
    from ezcam.watchdog import ServerWatch
    server = ServerWatch()
    server.last = -1000.0
    ran, said = _pass(monkeypatch, tmp_path, server=server, fetch_path_info=None)
    assert RESTART_SERVER in ran and any("stream server no longer answers" in s for s in said)
    ran, _ = _pass(monkeypatch, tmp_path, server=ServerWatch())
    assert RESTART_SERVER not in ran


def test_the_loop_keeps_a_dark_camera_off_the_timeline(monkeypatch, tmp_path):
    from ezcam.watchdog import NoVideo

    class Stalled:
        stall_s = 10

        def update(self, *a, **k):
            return True
    n = NoVideo()
    lines = [_pass(monkeypatch, tmp_path, detector=Stalled(), no_video=n, fetch_path_info={"bytesReceived": 0})[1] for _ in range(6)]
    assert [len(x) for x in lines] == [1, 1, 1, 1, 0, 0] and (tmp_path / "no-video").exists()
    ran, said = _pass(monkeypatch, tmp_path, no_video=n, fetch_path_info={"bytesReceived": 9000, "ready": True})
    assert any("sends video again" in s for s in said) and not (tmp_path / "no-video").exists()


def test_services_say_that_they_work(tmp_path):
    import socket

    from ezcam.alive import ping
    assert ping({}) is False
    path = str(tmp_path / "notify")
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
        s.bind(path)
        s.settimeout(2)
        assert ping({"NOTIFY_SOCKET": path}) is True and s.recv(100) == b"WATCHDOG=1"
    assert ping({"NOTIFY_SOCKET": str(tmp_path / "gone")}) is False


# ---------- a camera that hangs in the middle of a stream ----------

def test_a_picture_that_stands_still_is_a_stall_even_if_data_arrives():
    d = StallDetector()
    assert not any(d.update(t, True, t * 1000, frames=t * 30) for t in range(0, 40, 2))
    assert [t for t in range(40, 60, 2) if d.update(t, True, t * 1000, frames=38 * 30)] == [50]


def test_the_server_giving_up_on_a_hanging_stream_is_no_progress():
    # Its count jumps back to 0 after ten seconds without data: the restart came ten seconds later for it.
    d = StallDetector()
    assert not any(d.update(t, True, t * 1000, frames=t * 30) for t in range(0, 40, 2))
    assert [t for t in range(40, 60, 2) if d.update(t, True, 38000 if t < 48 else 0, frames=38 * 30)] == [50]


def test_both_signs_must_move_on_and_a_silent_ffmpeg_is_judged_by_its_data():
    d = StallDetector()
    assert [t for t in range(0, 18, 2) if d.update(t, True, 5000, frames=t * 30)] == [16]     # counted, but nothing arrives
    d = StallDetector()
    assert not any(d.update(t, True, t * 1000) for t in range(0, 100, 2))
    assert not any(d.update(t, True, t * 1000, frames=None if t % 8 else 77) for t in range(100, 200, 2))


def test_the_loop_restarts_a_hanging_camera(monkeypatch, tmp_path):
    import ezcam.watchdog as wd

    class Reports:
        count = 100

        def frames(self):
            return self.count

        def wait(self, s):
            return None
    now, detector, reports = [1000.0], StallDetector(), Reports()
    monkeypatch.setattr(wd.time, "monotonic", lambda: now[0])
    ran = []
    for n in range(30):
        now[0] += 2
        reports.count += 60 if n < 15 else 0
        ran.append(RESTART_STREAM in _pass(monkeypatch, tmp_path, detector=detector, listener=reports,
                                           fetch_path_info={"bytesReceived": n * 9000, "ready": True})[0])
    assert True not in ran[:19] and ran[20]


def test_video_is_back_only_with_new_frames():
    from ezcam.watchdog import NoVideo
    n = NoVideo()
    for t in range(4):
        n.stalled(t)
    assert n.look(10, 1000, frames=50) is None and n.look(12, 2000, frames=50) is None and n.quiet
    assert "sends video again" in n.look(14, 3000, frames=80)[0]


def test_codec_guard_does_not_blame_hevc_for_a_dark_camera():
    from ezcam.watchdog import CodecGuard
    g = CodecGuard()
    dark = {"stutter": True, "camera_fps": 0.0}
    assert not any(g.feed(t, dark, "hevc", 60) for t in range(0, 120, 5))


# ---------- straight to Twitch: honest about a connection that is refused ----------

def test_a_stream_that_twitch_keeps_refusing_is_not_called_live(monkeypatch):
    # With a wrong key Twitch hangs up at once and the service starts again, for hours; the page said "Live from the box".
    import ezcam.watchdog as wd
    from ezcam.config import Config
    from ezcam.status import twitch_label
    said, restarts = [], [0]
    monkeypatch.setattr(wd, "event", lambda text, level="info": said.append((text, level)))
    t = wd.TwitchRunner(run=lambda args, **kw: None, restarts=lambda: restarts[0])
    cfg = Config(twitch_mode="manual", twitch_stream_key="live_1")
    now = 0.0

    def go(seconds, hang_up_every=None):
        nonlocal now
        for _ in range(int(seconds / 2)):
            now += 2
            if hang_up_every and now % hang_up_every == 0:
                restarts[0] += 1
            t.update(now, cfg, False, True, {"manual": True})
    go(60)
    assert twitch_label(cfg, t.state()) == "Live from the box" and len(said) == 1
    go(60, hang_up_every=10)
    assert t.state()["live"] and "stream key" in twitch_label(cfg, t.state())
    assert [level for _, level in said] == ["info", "warning"] and "live_1" not in str(said)
    go(300, hang_up_every=10)
    assert len(said) == 2                                               # said once
    go(60)
    assert twitch_label(cfg, t.state()) == "Live from the box" and len(said) == 3 and said[2][1] == "info"
    restarts[0] += 1                                                    # one drop of the connection is no refusal
    go(60)
    assert len(said) == 3
    t.update(now + 2, cfg, False, True, {"manual": False})
    assert t.state() == {"live": False, "reason": None, "refused": False}


# ---------- Mute, gain and the Be Right Back card always reach the stream ----------

def test_a_mute_pressed_while_the_stream_starts_is_not_lost():
    # FFmpeg wasn't listening yet: the page said "muted" and the sound went on until the next change.
    from ezcam.watchdog import ControlsWatch
    sent, listening = [], [False]
    c = ControlsWatch(send=lambda port, command: sent.append((port, command)) or listening[0])
    muted = {5555: "volume@mic volume 0.000"}
    c.update("start 1", False, muted)
    assert sent == []                                                   # nothing runs yet
    c.update("start 1", True, muted)
    c.update("start 1", True, muted)
    assert len(sent) == 2                                               # not taken: tried again
    listening[0] = True
    for _ in range(5):
        c.update("start 1", True, muted)
    assert len(sent) == 3                                               # taken: once is enough
    c.update("start 1", True, {5555: "volume@mic volume 1.000", 5556: "streamselect map 1"})
    assert sent[3:] == [(5555, "volume@mic volume 1.000"), (5556, "streamselect map 1")]
    c.update("start 2", True, muted)
    assert sent[-1] == (5555, "volume@mic volume 0.000") and len(sent) == 6       # and again for a new stream


def test_a_stream_that_never_listens_is_not_asked_every_two_seconds():
    from ezcam.watchdog import ControlsWatch
    asked = []
    c = ControlsWatch(send=lambda port, command: asked.append(command) and False)
    for now in range(0, 600, 2):
        c.update("start 1", True, {5555: "a"}, now=now)
    assert 12 <= len(asked) <= 16                                       # five times at once, then once a minute
    c.update("start 2", True, {5555: "a"}, now=601)
    assert len(asked) <= 17 and asked[-1] == "a"


def test_the_loop_checks_what_was_pressed(monkeypatch, tmp_path):
    import json

    import ezcam.watchdog as wd
    from ezcam.config import Config, to_text
    (tmp_path / "ezcam.conf").write_text(to_text(Config(mic_muted=True, brb_enabled=True)))
    monkeypatch.setattr(wd, "BRB_STATE", tmp_path / "brb.json")
    (tmp_path / "brb.json").write_text(json.dumps({"on": True}))
    sent = []
    c = wd.ControlsWatch(send=lambda port, command: sent.append(command) or True)
    _pass(monkeypatch, tmp_path, controls=c)
    assert "volume@mic volume 0.000" in sent and "streamselect map 1" not in sent       # this stream has no card in it
    _pass(monkeypatch, tmp_path, controls=c, state={"extras": {"brb": True}})
    assert sent[-1] == "streamselect map 1"
    n = len(sent)
    _pass(monkeypatch, tmp_path, controls=c, state={"extras": {"brb": True}}, fetch_path_info={"bytesReceived": 0, "ready": False})
    assert len(sent) == n


def test_one_unanswered_question_does_not_cut_the_broadcast_to_twitch(monkeypatch, tmp_path):
    # Found by tests/life.py: the stream server was busy for a moment, and viewers on Twitch lost the picture.
    from ezcam.config import Config
    from ezcam.watchdog import TwitchRunner
    ran = []
    t = TwitchRunner(run=lambda args, **k: ran.append(args[2]), restarts=lambda: 0)
    cfg = Config(twitch_mode="always", twitch_stream_key="live_1")
    t.update(0, cfg, False, None, {})                      # nothing known yet: not live
    assert ran == []
    t.update(2, cfg, False, True, {})
    t.update(4, cfg, False, None, {})                      # no answer: no news
    assert ran == ["start"] and t.live
    t.update(6, cfg, False, False, {})                     # an answer: there is no stream
    t.update(8, cfg, False, None, {})
    assert ran == ["start", "stop"] and not t.live

    seen = []
    import ezcam.watchdog as wd
    monkeypatch.setattr(wd.TwitchRunner, "update", lambda self, now, cfg, viewer, streaming, *a, **k: seen.append(streaming))
    _pass(monkeypatch, tmp_path)
    _pass(monkeypatch, tmp_path, fetch_path_info=None)
    _pass(monkeypatch, tmp_path, fetch_path_info=None, stream_is_off=True)          # the stop button: that is known
    assert seen == [True, None, False]


def test_a_picture_long_after_the_start_means_that_the_camera_was_off(monkeypatch, tmp_path):
    from ezcam.watchdog import LateVideo
    late = LateVideo()
    assert not late.update(0, "a", False) and not late.update(4, "a", True)                      # as usual
    assert not late.update(60, "a", True)
    assert not late.update(100, "b", False) and late.update(112, "b", True)                      # the camera was just switched on
    assert not late.update(114, "b", True)                                                       # said once
    # Where the graphics chip really can't, and pictures always come late, this must not go round in circles.
    late.excused_at = 112
    late.update(200, "c", False)
    assert not late.update(220, "c", True)
    late.update(4000, "d", False)
    assert late.update(4020, "d", True)

    import ezcam.watchdog as wd

    class Late:
        excused_at = None

        def update(self, *_a):
            return True
    for was_off in (True, False):
        monkeypatch.setattr(wd, "clear_guards", lambda: was_off)
        late = Late()
        ran, said = _pass(monkeypatch, tmp_path, late=late)
        assert (RESTART_STREAM in ran) is was_off and any("It was the camera" in s for s in said) is was_off
        assert (late.excused_at is not None) is was_off
    monkeypatch.setattr(wd, "clear_guards", lambda: True)
    assert _pass(monkeypatch, tmp_path, late=Late(), stream_is_off=True)[0] == []


# ---------- a stream that falls further and further behind (v0.3.0) ----------

def test_a_stream_that_falls_behind_is_noticed():
    # Seen in a VM without a graphics chip: 8 of 30 fps, and after 5 minutes the stream was 4 minutes behind.
    from ezcam.watchdog import LagGuard
    g = LagGuard()
    slow = {"encode_fps": 25.0}
    assert not g.feed(0, slow, 3.0, 30.0) and not g.feed(5, slow, 7.9, 30.0)
    assert not g.feed(10, slow, 9.0, 30.0) and not g.feed(15, slow, 10.0, 30.0)
    assert g.feed(20, slow, 11.0, 30.0)                                                  # 10 seconds later it is still so
    assert not g.feed(25, slow, 12.0, 30.0)                                              # said once; then from the beginning
    assert not any(g.feed(t, {"encode_fps": 45.0}, 20.0, 30.0) for t in range(40, 80, 5))         # it is catching up by itself
    assert not any(g.feed(t, {"encode_fps": 0.0}, 60.0, 30.0) for t in range(80, 120, 5))         # no picture: not the box's fault
    assert not any(g.feed(t, slow, None, 30.0) or g.feed(t, None, 20.0, 30.0) for t in range(120, 160, 5))


def test_what_the_box_does_about_it():
    from ezcam.watchdog import easier
    assert easier("hevc", 60.0, True, None) == ("codec", None)
    assert easier("h264", 60.0, True, None) == ("limit", 30) and easier("h264", 59.94, True, None) == ("limit", 30)
    assert easier("h264", 30.0, True, 30) == ("limit", 15) and easier("h264", 25.0, True, None) == ("limit", 15)
    assert easier("h264", 30.0, True, 15) is None                                         # this camera has no slower mode
    assert easier("h264", 15.0, True, 15) is None
    assert easier("h264", 60.0, False, None) is None                                      # chosen by the user: it stays


def test_the_guards_go_by_the_time_of_the_report(monkeypatch, tmp_path):
    # Found by a simulated life: the stream server hung, the watchdog restarted the stream, and the last
    # report from before that was held against the box again and again until the 10 seconds were over.
    import ezcam.watchdog as wd
    given = []
    _numbers(monkeypatch, wd)
    for guard in ("FpsGuard", "CodecGuard", "LagGuard"):
        real = getattr(wd, guard)
        monkeypatch.setattr(wd, guard, type(guard, (real,), {"feed": lambda self, at, *a, _real=real: given.append(at) or _real.feed(self, at, *a)}))
    lag = wd.LagGuard()
    for _ in range(3):
        assert RESTART_STREAM not in _pass(monkeypatch, tmp_path, lag=lag, state={"codec": "hevc", "framerate_auto": True})[0]
    assert given == [123.0] * 9


def _numbers(monkeypatch, wd):
    """A reporter whose newest report, a bad one, came at 123.0."""
    made = []

    class Reporter(wd.HealthReporter):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.last_at, self.behind = 123.0, 10.0
            self.monitor.latest = {"camera_fps": 5.0, "encode_fps": 5.0, "stutter": True}
            made.append(self)
    monkeypatch.setattr(wd, "HealthReporter", Reporter)
    return made


@pytest.mark.parametrize("acts", ["FpsGuard", "CodecGuard", "LagGuard"])
def test_one_guard_acts_and_then_all_start_from_scratch(monkeypatch, tmp_path, acts):
    # Two of them restarted the stream one after the other, two seconds apart, for the same reason.
    import ezcam.watchdog as wd
    monkeypatch.setattr(wd, "FPS_LIMIT", tmp_path / "fps_limit.json")
    monkeypatch.setattr(wd, "HEVC_SLOW", tmp_path / "hevc_slow.json")
    made = _numbers(monkeypatch, wd)
    order = ["FpsGuard", "CodecGuard", "LagGuard"]
    for guard in order[order.index(acts):]:                         # this one and those after it would act
        monkeypatch.setattr(wd, guard, type(guard, (getattr(wd, guard),), {"feed": lambda self, *a, _g=guard: 30 if _g == "FpsGuard" else True}))
    ran, _said = _pass(monkeypatch, tmp_path, lag=wd.LagGuard(), state={"codec": "hevc", "framerate_auto": True})
    assert ran.count(RESTART_STREAM) == 1
    assert made[-1].monitor.latest is None and made[-1].behind is None


def test_a_guard_that_leaves_the_stream_alone_keeps_its_numbers(monkeypatch, tmp_path):
    # Else the page says "in step" although the stream is behind, and every stutter is announced as a new one.
    import ezcam.watchdog as wd
    made = _numbers(monkeypatch, wd)
    lag = type("Lagging", (wd.LagGuard,), {"feed": lambda self, *_a: True})()
    ran, _said = _pass(monkeypatch, tmp_path, lag=lag, state={"codec": "h264", "framerate_auto": False, "updated_at": wd.time.time() - 60})
    assert RESTART_STREAM not in ran and made[-1].monitor.latest and made[-1].behind == 10.0


def test_the_loop_makes_it_easier_or_catches_up(monkeypatch, tmp_path):
    import json

    import ezcam.watchdog as wd
    from ezcam.config import Config, to_text

    class Lagging(wd.LagGuard):
        def feed(self, *_a):
            return True

    monkeypatch.setattr(wd, "FPS_LIMIT", tmp_path / "fps_limit.json")
    monkeypatch.setattr(wd, "HEVC_SLOW", tmp_path / "hevc_slow.json")
    guard = Lagging()
    conf = tmp_path / "ezcam.conf"
    conf.write_text(to_text(Config()))
    ran, said = _pass(monkeypatch, tmp_path, lag=guard, state={"codec": "h264", "framerate_auto": True})
    assert ran.count(RESTART_STREAM) == 1 and "30 fps" in said[-1]
    assert json.loads((tmp_path / "fps_limit.json").read_text()) == {"limit": 30, "from": 60.0}
    state = {"codec": "h264", "framerate_auto": True, "camera": {"fps": 30.0}}
    ran, said = _pass(monkeypatch, tmp_path, lag=guard, state=state)
    assert json.loads((tmp_path / "fps_limit.json").read_text()) == {"limit": 15, "from": 60.0} and "15 fps" in said[-1]
    # Nothing left to make easier: start again in step, but not all the time.
    ran, said = _pass(monkeypatch, tmp_path, lag=guard, state=state)
    assert ran.count(RESTART_STREAM) == 1 and "catch up" in said[-1]
    # (Also after the watchdog itself was restarted: a new guard knows no more than this.)
    state["updated_at"] = wd.time.time() - 500
    assert RESTART_STREAM not in _pass(monkeypatch, tmp_path, lag=Lagging(), state=state)[0]
    state["updated_at"] = wd.time.time() + 5000                    # the clock was set back: that must not stop it for hours
    assert RESTART_STREAM in _pass(monkeypatch, tmp_path, lag=Lagging(), state=state)[0]
    ran, said = _pass(monkeypatch, tmp_path, lag=Lagging(), state={"codec": "hevc", "framerate_auto": False})
    assert ran.count(RESTART_STREAM) == 1 and (tmp_path / "hevc_slow.json").exists() and "H.264" in said[-1]
    # A virtual machine without a graphics chip is always too slow: its tests are about other things.
    conf.write_text(to_text(Config(test_camera=True)))
    assert RESTART_STREAM not in _pass(monkeypatch, tmp_path, lag=Lagging(), state={"codec": "hevc"})[0]


def test_a_new_stream_is_never_measured_against_the_one_before():
    # tests/life.py: after a stream of 3 seconds, the next one already had more pictures at its first report.
    r = HealthReporter(read_text=lambda _p: "", temp=lambda: None)

    def report(now, frame, out_s, stream):
        return r.step(now, (now, {"frame": frame, "dup": 0, "drop": 0, "out_s": out_s}), 30.0, stream=stream)
    for n in range(4):
        assert report(5 * n, 150 * n + 1, 5.0 * n, "a") == []
    report(100, 60, 2.0, "b")                                              # a short one, long after
    said = [line for n in range(6) for line in report(300 + 5 * n, 90 + 150 * n, 3.0 + 5 * n, "c")]
    assert not [line for line in said if "tutter" in line] and r.behind == 0


# ---------- a viewer who leaves is no bad WiFi; the normal clean-up is no warning (v0.3.0) ----------

def test_packets_lost_to_a_viewer_who_leaves_are_not_blamed_on_the_wifi():
    # Seen on a real box: the computer with OBS was shut down; 53 packets "too late", gone 8 seconds later.
    w = SrtWatch()
    w.update([conn("a", 0, 0, 0)], now=0)
    assert w.update([conn("a", 0, 0, 53)], now=60)["dropped"] == 53
    asked = []

    def nobody():
        asked.append(1)
        return []
    assert w.real_loss(65, nobody) is None and not asked            # too early to tell
    assert w.real_loss(76, nobody) is None and asked == [1]
    assert w.real_loss(81, nobody) is None and asked == [1]         # settled: not asked again


def test_packets_lost_to_a_viewer_who_stays_are_reported_once():
    w = SrtWatch()
    w.update([conn("a", 0, 0, 0), conn("b", 0, 0, 0)], now=0)
    w.update([conn("a", 9, 9, 7), conn("b", 0, 0, 0)], now=60)
    there = lambda: [conn("a", 9, 9, 7)]                            # noqa: E731
    assert w.real_loss(76, there)["dropped"] == 7
    assert w.real_loss(81, there) is None
    w.update([conn("a", 9, 9, 9), conn("b", 0, 0, 0)], now=120)     # another loss; this time only the other one stays
    assert w.real_loss(136, lambda: [conn("b", 0, 0, 0)]) is None


@pytest.mark.parametrize("old, space, live, lines", [
    (1, 0, 0, [("Recordings: deleted 1 old file, as set under Settings, Recording", "info")]),
    (3, 0, 0, [("Recordings: deleted 3 old files, as set under Settings, Recording", "info")]),
    (0, 1, 0, [("Recordings: deleted 1 file to keep space free", "warning")]),
    (2, 3, 1, [("Recordings: deleted 2 old files, as set under Settings, Recording", "info"),
               ("Recordings: deleted 2 files to keep space free", "warning"),
               ("Recordings: deleted 1 file made while you were live, to keep space free", "warning")]),
    (0, 0, 0, []),
])
def test_what_the_clean_up_says(old, space, live, lines):
    from ezcam.watchdog import cleanup_lines
    assert cleanup_lines(old + space, old, live) == lines
