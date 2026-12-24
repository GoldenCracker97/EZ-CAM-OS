from pathlib import Path
import json
from ezcam.sync import analyse, edges, measure_command, suggested_delay
from ezcam.config import Config
from ezcam.encoder import EncoderChoice


def series(times, base, high, width=0.1, step=0.02, length=10.0):
    """Samples of a level that jumps to `high` at each time in `times` for `width` seconds."""
    out, t = [], 0.0
    while t < length:
        out.append((round(t, 3), high if any(s <= t < s + width for s in times) else base))
        t += step
    return out


def test_edges_find_each_flash_once():
    assert edges(series([1.0, 2.0, 3.0], 16, 235)) == [1.0, 2.0, 3.0]
    assert edges([]) == [] and edges(series([], 16, 235)) == []          # nothing changes: nothing found


def test_sound_ahead_of_the_picture():
    flashes = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    video = series([t + 0.12 for t in flashes], 16, 235)                 # the picture arrives 120 ms late
    audio = series(flashes, -70.0, -12.0, step=0.01)
    r = analyse(video, audio)
    assert r["pairs"] == 6 and abs(r["offset_ms"] - (-120)) <= 20        # negative: sound comes first


def test_too_few_flashes_is_a_failure_not_a_guess():
    r = analyse(series([1.0], 16, 235), series([1.0], -70.0, -12.0))
    assert r["offset_ms"] is None and "flashes" in r["error"]


def test_suggested_delay_adds_to_what_is_set():
    assert suggested_delay(-120, current=100) == 220
    assert suggested_delay(80, current=50) == 0                          # sound late: less delay, never below 0
    assert suggested_delay(-3000, current=0) == 2000                     # capped


def test_capture_copies_the_boxs_own_stream_without_decoding(tmp_path):
    from ezcam.sync import CAPTURE_S, capture_command
    cmd = capture_command(Config(), tmp_path / "clip.ts")
    assert "rtsp://127.0.0.1:8554/camera" in cmd and cmd[cmd.index("-t") + 1] == str(CAPTURE_S) == "30"
    assert cmd[cmd.index("-c") + 1] == "copy" and cmd[-1] == str(tmp_path / "clip.ts")
    assert "-filter_complex" not in cmd and "-hwaccel" not in cmd


def test_measure_command_reads_the_recorded_clip(tmp_path):
    cmd = measure_command(Config(), EncoderChoice("vaapi", "iHD", True), tmp_path, tmp_path / "clip.ts")
    s = " ".join(cmd)
    assert cmd[cmd.index("-i") + 1] == str(tmp_path / "clip.ts") and "rtsp" not in s and "-t" not in cmd
    assert "signalstats" in s and "astats" in s and str(tmp_path / "video.txt") in s


def test_the_first_seconds_are_skipped_while_the_reader_lines_up_sound_and_picture():
    # Seen through the stream server: about 10 s at one offset, then a jump once timing reports arrive.
    flashes = [float(t) for t in range(1, 16)]
    video = series(flashes, 16, 235, length=16.0)
    beeps = [t - 0.41 if t < 10 else t + 0.10 for t in flashes]
    audio = series(beeps, -70.0, -12.0, step=0.01, length=16.0)
    r = analyse(video, audio, settle_s=10.5)
    assert r["pairs"] == 5 and abs(r["offset_ms"] - 100) <= 20


def test_inconsistent_timing_is_a_failure():
    flashes = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    video = series(flashes, 16, 235)
    audio = series([1.0, 2.2, 3.0, 4.25, 5.0, 6.3], -70.0, -12.0, step=0.01)
    r = analyse(video, audio)
    assert r["offset_ms"] is None and "kept changing" in r["error"]


# ---------- v0.2.0: no stale results, no password in errors ----------

def test_measurement_never_reuses_the_last_runs_files(tmp_path):
    from ezcam.encoder import EncoderChoice
    from ezcam.sync import run_measurement

    (tmp_path / "video.txt").write_text("frame:0 pts:0 pts_time:12\nlavfi.signalstats.YAVG=200\n")
    (tmp_path / "audio.txt").write_text("frame:0 pts:0 pts_time:12\nlavfi.astats.Overall.RMS_level=-10\n")
    out = run_measurement(Config(), EncoderChoice("software", None, False), folder=tmp_path, state=tmp_path / "s.json",
                          run=lambda *a, **k: None)          # FFmpeg wrote nothing this time
    assert out["state"] == "failed" and "could not be read" in out["error"]


def test_measurement_error_never_shows_the_stream_password(tmp_path):
    import subprocess

    from ezcam.encoder import EncoderChoice
    from ezcam.sync import run_measurement

    def slow(cmd, **k):
        raise subprocess.TimeoutExpired(cmd, 50)

    out = run_measurement(Config(stream_password="hunter2secret"), EncoderChoice("software", None, False),
                          folder=tmp_path, state=tmp_path / "s.json", run=slow)
    assert out["state"] == "failed"
    assert "hunter2secret" not in json.dumps(out) and "hunter2secret" not in (tmp_path / "s.json").read_text()


def test_measuring_shrinks_frames_on_the_graphics_chip_before_copying_them():
    # From a real box: copying every 1080p60 frame back from the graphics chip made the reader
    # fall behind (thousands of frames discarded), so flashes were missed.
    cmd = measure_command(Config(), EncoderChoice("vaapi", "iHD", True), Path("/tmp/s"), Path("/tmp/s/clip.ts"))
    assert cmd[cmd.index("-hwaccel_output_format") + 1] == "vaapi"
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert graph.startswith("[0:v]scale_vaapi=w=64:h=36:format=nv12,hwdownload,format=nv12,format=gray,signalstats")
    soft = measure_command(Config(), EncoderChoice("software", None, False), Path("/tmp/s"), Path("/tmp/s/clip.ts"))
    assert soft[soft.index("-filter_complex") + 1].startswith("[0:v]scale=64:36,format=gray,signalstats")



# ---------- v0.2.3: more pairs, stray readings dropped, record then measure ----------

def test_a_stray_reading_is_dropped_not_averaged_in():
    flashes = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]
    video = series(flashes, 16, 235, length=8.0)
    beeps = [t - 0.12 for t in flashes]
    beeps[3] = 4.0 + 0.30                       # a door slam, not the phone
    audio = series(beeps, -70.0, -12.0, step=0.01, length=8.0)
    r = analyse(video, audio)
    assert r["pairs"] == 6 and abs(r["offset_ms"] - (-120)) <= 20


def test_four_pairs_are_not_enough():
    flashes = [1.0, 2.0, 3.0, 4.0]
    r = analyse(series(flashes, 16, 235), series(flashes, -70.0, -12.0, step=0.01))
    assert r["offset_ms"] is None


def test_measurement_records_then_measures(tmp_path):
    from ezcam.sync import run_measurement
    calls = []

    def run(cmd, **k):
        calls.append(cmd)
        if "-c" in cmd:                                # the capture
            (tmp_path / "clip.ts").write_bytes(b"ts")
        else:                                          # the measuring, from the clip
            frames = "".join(f"frame:{i} pts:{i} pts_time:{12 + i}\nlavfi.signalstats.YAVG=235\n"
                             f"frame:{i} pts:{i} pts_time:{12.5 + i}\nlavfi.signalstats.YAVG=16\n" for i in range(8))
            beeps = "".join(f"frame:{i} pts:{i} pts_time:{11.88 + i}\nlavfi.astats.Overall.RMS_level=-12\n"
                            f"frame:{i} pts:{i} pts_time:{12.3 + i}\nlavfi.astats.Overall.RMS_level=-70\n" for i in range(8))
            (tmp_path / "video.txt").write_text("frame:0 pts:0 pts_time:11.9\nlavfi.signalstats.YAVG=16\n" + frames)
            (tmp_path / "audio.txt").write_text("frame:0 pts:0 pts_time:11.5\nlavfi.astats.Overall.RMS_level=-70\n" + beeps)
    out = run_measurement(Config(), EncoderChoice("software", None, False), folder=tmp_path,
                          state=tmp_path / "s.json", run=run, current_ms=40)
    assert len(calls) == 2 and "-c" in calls[0] and calls[1][calls[1].index("-i") + 1] == str(tmp_path / "clip.ts")
    assert out["state"] == "done" and abs(out["offset_ms"] - (-120)) <= 20
    assert out["current_ms"] == 40 and out["suggested_ms"] == 160      # this camera's delay plus the offset
    assert not (tmp_path / "clip.ts").exists()                        # the clip is not kept


def test_any_failure_ends_the_test_in_words(tmp_path, monkeypatch):
    # An error of an unexpected kind left "measuring" standing on the phone for good.
    from ezcam import sync
    from ezcam.config import Config
    from ezcam.encoder import EncoderChoice

    def odd(*a, **k):
        (tmp_path / "sync" / "clip.ts").write_bytes(b"x")
        raise RuntimeError("something odd")
    out = sync.run_measurement(Config(), EncoderChoice("software", None, False), tmp_path / "sync", tmp_path / "state.json", run=odd)
    assert out["state"] == "failed" and out["error"]


def test_the_processor_measures_when_the_graphics_chip_will_not(tmp_path):
    from ezcam.config import Config
    from ezcam.encoder import EncoderChoice
    from ezcam.sync import run_measurement
    calls = []

    def run(cmd, **k):
        calls.append(cmd)
        if "copy" in cmd:
            (tmp_path / "clip.ts").write_bytes(b"clip")
        elif "-hwaccel" not in cmd:                     # the chip wrote nothing; the processor does
            frames = "".join(f"frame:{i} pts:{i} pts_time:{11 + i / 30:.3f}\nlavfi.signalstats.YAVG={235 if i % 30 < 3 else 16}\n" for i in range(3, 500))
            beeps = "".join(f"frame:{i} pts:{i} pts_time:{11 + i / 100:.2f}\nlavfi.astats.Overall.RMS_level={-10 if 8 <= i % 100 < 13 else -70}\n" for i in range(1600))
            (tmp_path / "video.txt").write_text(frames)
            (tmp_path / "audio.txt").write_text(beeps)
    out = run_measurement(Config(), EncoderChoice("vaapi", "iHD", True), folder=tmp_path, state=tmp_path / "s.json", run=run)
    assert len(calls) == 3 and "-hwaccel" in calls[1] and "-hwaccel" not in calls[2]
    assert out["state"] == "done" and abs(out["offset_ms"] - 80) <= 20
