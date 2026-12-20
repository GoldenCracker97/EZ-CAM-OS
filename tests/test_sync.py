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


def test_measure_command_reads_the_boxs_own_stream_for_ten_seconds(tmp_path):
    cmd = measure_command(Config(), EncoderChoice("vaapi", "iHD", True), tmp_path)
    s = " ".join(cmd)
    assert "rtsp://127.0.0.1:8554/camera" in s and cmd[cmd.index("-t") + 1] == "20"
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
