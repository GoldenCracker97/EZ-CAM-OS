import os
import time
from pathlib import Path

from ezcam.workspace import (PRESETS, Queue, add_job, build_command, output_name, parse_progress, remove_job,
                             validate_settings)


def test_presets_match_the_design():
    assert PRESETS["smaller"] == {"label": "Smaller", "resolution": "1080p60", "codec": "hevc", "mbps": 6}
    assert PRESETS["archive"]["resolution"] == "720p30" and PRESETS["archive"]["mbps"] == 2.5
    assert PRESETS["plays-anywhere"]["codec"] == "h264" and PRESETS["plays-anywhere"]["mbps"] == 4
    assert PRESETS["join"]["codec"] is None


def test_validate_rejects_out_of_range_quality():
    assert validate_settings({"preset": "custom", "resolution": "720p30", "codec": "hevc", "mbps": 9}) is not None
    assert validate_settings({"preset": "custom", "resolution": "720p30", "codec": "hevc", "mbps": 8}) is None
    assert validate_settings({"preset": "join"}) is None
    assert validate_settings({"preset": "nope"}) is not None


def test_shrink_command_uses_the_graphics_chip_and_copies_sound(tmp_path):
    job = {"trim": [60, 3660], "settings": {"preset": "archive", "resolution": "720p30", "codec": "hevc", "mbps": 2.5}}
    cmd = build_command(job, tmp_path / "list.txt", tmp_path / "out.mp4.part", recorded_height=1080)
    s = " ".join(cmd)
    assert "-hwaccel vaapi" in s and "-f concat" in s and "-ss 60" in s and "-to 3660" in s
    assert "scale_vaapi=w=-2:h=720" in s and "fps=30" in s and "-c:v hevc_vaapi" in s and "-b:v 2.5M" in s
    assert "-c:a copy" in s and "+faststart" in s and cmd[-1].endswith("out.mp4.part")


def test_join_only_copies_everything(tmp_path):
    job = {"trim": [0, 600], "settings": {"preset": "join"}}
    s = " ".join(build_command(job, tmp_path / "l.txt", tmp_path / "o.mp4.part", recorded_height=1080))
    assert "-c copy" in s and "vaapi" not in s


def test_job_survives_originals_being_deleted(tmp_path):
    rec, src = tmp_path / "rec", tmp_path / "src"
    rec.mkdir()
    (rec / "2026-12-21_16-33-00-000000.mp4").write_bytes(b"x" * 10)
    q = Queue(tmp_path / "queue.json")
    stream = {"id": "2026-12-21_16-33-00-000000", "pieces": ["2026-12-21_16-33-00-000000.mp4"],
              "seconds": 600, "start_ts": 0, "size": 10}
    job = add_job(q, src, rec, stream, (0, 600), {"preset": "join"}, False)
    (rec / "2026-12-21_16-33-00-000000.mp4").unlink()
    assert (src / job["id"] / "2026-12-21_16-33-00-000000.mp4").read_bytes() == b"x" * 10
    assert q.load()[0]["state"] == "waiting"
    assert remove_job(q, src, job["id"]) and not (src / job["id"]).exists() and q.load() == []


def test_output_names_never_overwrite():
    start = time.mktime((2026, 12, 21, 16, 33, 0, 0, 0, -1))
    name = output_name(start, 4 * 3600 + 8 * 60, "smaller", set())
    assert name == "2026-12-21_1633-2041_smaller.mp4"
    assert output_name(start, 4 * 3600 + 8 * 60, "smaller", {name}) == "2026-12-21_1633-2041_smaller-2.mp4"


def test_progress_is_read_from_ffmpeg():
    assert parse_progress("out_time_us=1800000000", 3600) == 50.0
    assert parse_progress("frame=10", 3600) is None


# ---------- the queue service (Task 5) ----------

import pytest  # noqa: E402

from ezcam import workspace  # noqa: E402
from ezcam.workspace import restore, run_queue  # noqa: E402


class FakeEnv:
    def __init__(self, tmp, free=10**12, total=10**12, result=(0, "")):
        self.queue = Queue(tmp / "workspace" / "queue.json")
        self.sources_root = tmp / "workspace" / "sources"
        self.saved_dir = tmp / "saved"
        self.recordings_dir = tmp / "rec"
        self.speed_path = tmp / "workspace" / "speed.json"
        self.recordings_dir.mkdir(parents=True)
        self.calls, self.lines, self.free, self.total, self.result = [], [], free, total, result
        self.t = 1000.0
        self.length = 600.0                          # what the finished file turns out to be

    def stop_stream(self):
        self.calls.append("stop")
        assert workspace.busy() is not None          # the mark is set before the stream stops

    def start_stream(self):
        self.calls.append("start")
        assert workspace.busy() is None              # and cleared before it starts

    def free_bytes(self):
        return self.free

    def total_bytes(self):
        return self.total

    def recorded_height(self):
        return 1080

    def seconds_of(self, path):
        return self.length

    def now(self):
        self.t += 1
        return self.t

    def event(self, line, level="info"):
        self.lines.append(line)

    def run_ffmpeg(self, cmd, on_progress):
        out = cmd[-1]
        self.calls.append("run:" + ("join" if "copy" in cmd and "-c" in cmd else "shrink"))
        if isinstance(self.result, BaseException) or (isinstance(self.result, type) and issubclass(self.result, BaseException)):
            raise self.result
        on_progress(50.0)
        if self.result[0] == 0:
            with open(out, "wb") as f:
                f.write(b"video")
        else:
            with open(out, "wb") as f:
                f.write(b"half")
        return self.result


def _queue(env, presets, delete_originals=False):
    jobs = []
    for i, preset in enumerate(presets):
        name = f"2026-12-21_16-{30 + i:02d}-00-000000.mp4"
        (env.recordings_dir / name).write_bytes(b"x" * 100)
        stream = {"id": name[:-4], "pieces": [name], "seconds": 600, "start_ts": 1.8e9 + i * 3600, "size": 100}
        settings = {"preset": preset} if preset == "join" else {"preset": preset, **{k: v for k, v in PRESETS[preset].items() if k != "label"}}
        jobs.append(add_job(env.queue, env.sources_root, env.recordings_dir, stream, (0, 600), settings, delete_originals))
    return jobs


def test_queue_stops_stream_only_for_shrink_jobs(tmp_path):
    env = FakeEnv(tmp_path)
    _queue(env, ["join", "smaller", "join"])
    assert run_queue(env) == 0
    assert env.calls == ["run:join", "stop", "run:shrink", "start", "run:join"]
    jobs = env.queue.load()
    assert [j["state"] for j in jobs] == ["done"] * 3
    assert all((env.saved_dir / j["output"]).exists() for j in jobs)
    assert not list(env.saved_dir.glob("*.part")) and workspace.busy() is None
    assert "Stream stopped for the workspace" in env.lines and "Stream back after the workspace" in env.lines


def test_job_fails_without_space_and_stream_returns(tmp_path):
    env = FakeEnv(tmp_path, free=10**9, total=10**11)      # less than a tenth of the partition free
    _queue(env, ["smaller"])
    run_queue(env)
    job = env.queue.load()[0]
    assert job["state"] == "failed" and job["error"] == "Not enough space"
    assert not any(c.startswith("run:") for c in env.calls) and workspace.busy() is None
    assert "stop" not in env.calls or env.calls[-1] == "start"


def test_failed_ffmpeg_keeps_its_last_line_and_deletes_part(tmp_path):
    env = FakeEnv(tmp_path, result=(1, "Error while decoding"))
    _queue(env, ["archive"])
    run_queue(env)
    job = env.queue.load()[0]
    assert job["state"] == "failed" and job["error"] == "Error while decoding"
    assert not list(env.saved_dir.glob("*")) and env.calls[-1] == "start" and workspace.busy() is None


def test_cancel_marks_cancelled_and_keeps_the_rest_waiting(tmp_path):
    env = FakeEnv(tmp_path, result=KeyboardInterrupt)
    _queue(env, ["smaller", "archive"])
    run_queue(env)
    assert [j["state"] for j in env.queue.load()] == ["cancelled", "waiting"]
    assert env.calls[-1] == "start" and workspace.busy() is None and not list(env.saved_dir.glob("*"))


def test_start_after_crash_marks_interrupted_and_restores_stream(tmp_path):
    env = FakeEnv(tmp_path)
    job = _queue(env, ["smaller"])[0]
    jobs = env.queue.load()
    jobs[0]["state"], jobs[0]["output"] = "running", "x.mp4"
    env.queue.save(jobs)
    env.saved_dir.mkdir()
    (env.saved_dir / "x.mp4.part").write_bytes(b"half")
    workspace.set_busy({"job": job["id"]})
    restore(env)
    assert env.calls == ["start"] and workspace.busy() is None
    assert env.queue.load()[0]["state"] == "interrupted" and not (env.saved_dir / "x.mp4.part").exists()
    env.calls.clear()
    run_queue(env)
    assert env.calls == []                         # an interrupted job is not restarted by itself


def test_delete_originals_after_success(tmp_path):
    env = FakeEnv(tmp_path)
    job = _queue(env, ["join"], delete_originals=True)[0]
    run_queue(env)
    assert not (env.recordings_dir / job["pieces"][0]).exists()
    env2 = FakeEnv(tmp_path / "b", result=(1, "boom"))
    job2 = _queue(env2, ["join"], delete_originals=True)[0]
    run_queue(env2)
    assert (env2.recordings_dir / job2["pieces"][0]).exists()     # kept when the job failed


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="needs ffmpeg")
def test_real_ffmpeg_joins_pieces_and_reports_progress(tmp_path):
    import subprocess
    env = FakeEnv(tmp_path)
    names = []
    for i in range(2):
        name = f"2026-12-21_16-3{i}-00-000000.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc=size=320x240:rate=30", "-f", "lavfi", "-i", "sine", "-t", "3", "-c:v", "libx264",
                        "-preset", "ultrafast", "-g", "30", "-c:a", "aac", "-movflags",
                        "+frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", str(env.recordings_dir / name)],
                       check=True)
        names.append(name)
    stream = {"id": names[0][:-4], "pieces": names, "seconds": 6, "start_ts": 1.8e9, "size": 1}
    add_job(env.queue, env.sources_root, env.recordings_dir, stream, (1, 5), {"preset": "join"}, False)
    seen = []
    real = workspace.RealEnv.run_ffmpeg

    def run(cmd, on_progress):
        return real(None, cmd, lambda p: (seen.append(p), on_progress(p)))

    env.run_ffmpeg = run
    run_queue(env)
    job = env.queue.load()[0]
    assert job["state"] == "done", job
    out = env.saved_dir / job["output"]
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out)],
                               capture_output=True, text=True).stdout)
    assert abs(dur - 4) < 0.6 and seen and seen[-1] >= 90


# ---------- v0.3.0 bug hunt ----------

def test_originals_are_kept_when_the_new_file_is_too_short(tmp_path):
    # FFmpeg reports success even when a piece can't be read and the rest is missing.
    env = FakeEnv(tmp_path)
    env.length = 250.0
    _queue(env, ["join"], delete_originals=True)
    run_queue(env)
    assert len(list(env.recordings_dir.iterdir())) == 1
    assert any("shorter" in line and "kept" in line for line in env.lines)
    env.length = None                                    # it can't be measured: not good enough to delete anything
    _queue(env, ["join"], delete_originals=True)
    run_queue(env)
    assert len(list(env.recordings_dir.iterdir())) == 1


def test_real_ffmpeg_says_success_with_a_piece_missing_and_the_originals_stay(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    env = FakeEnv(tmp_path)
    real = workspace.RealEnv.__new__(workspace.RealEnv)
    env.run_ffmpeg, env.seconds_of = real.run_ffmpeg, real.seconds_of
    names = [f"2026-12-21_16-3{i}-00-000000.mp4" for i in range(3)]
    for n in names:
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10", "-f", "lavfi",
                        "-i", "sine", "-t", "6", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-movflags",
                        "frag_keyframe+empty_moov", str(env.recordings_dir / n)], check=True)
    for broken, left in ((False, 0), (True, 3)):
        for n in names:
            if not (env.recordings_dir / n).exists():
                shutil.copy(tmp_path / n, env.recordings_dir / n)
            shutil.copy(env.recordings_dir / n, tmp_path / n)
        if broken:
            (env.recordings_dir / names[1]).write_bytes(b"")   # a power cut right after the file was made
        stream = {"id": names[0][:-4], "pieces": names, "seconds": 18, "start_ts": 1.8e9, "size": 100}
        add_job(env.queue, env.sources_root, env.recordings_dir, stream, (0, 18), {"preset": "join"}, True)
        run_queue(env)
        assert len(list(env.recordings_dir.iterdir())) == left, env.lines


# ---------- nothing is deleted before the new file is on the drive (v0.3.0) ----------

def test_the_new_file_is_on_the_drive_before_anything_is_deleted(tmp_path, monkeypatch):
    # Linux keeps new files in memory for up to half a minute: a power cut then could lose both.
    env, order = FakeEnv(tmp_path), []
    _queue(env, ["smaller"], delete_originals=True)
    fsync, unlink = os.fsync, Path.unlink
    monkeypatch.setattr(workspace.os, "fsync", lambda fd: order.append(("on the drive", os.readlink(f"/proc/self/fd/{fd}"))) or fsync(fd))
    monkeypatch.setattr(workspace.Path, "unlink", lambda self, missing_ok=False: order.append(("deleted", str(self))) or unlink(self, missing_ok=missing_ok))
    run_queue(env)
    video, = (tmp_path / "saved").glob("*.mp4")
    first = next(n for n, (what, path) in enumerate(order) if what == "deleted" and path.endswith(".mp4") and "/saved/" not in path)
    written = [path for what, path in order[:first] if what == "on the drive"]
    assert str(video) + ".part" in written or str(video) in written
    assert str(video.parent) in written                                 # and its name in the folder
    assert not list(env.recordings_dir.glob("*.mp4"))


def test_a_drive_error_while_writing_out_keeps_the_originals(tmp_path, monkeypatch):
    env = FakeEnv(tmp_path)
    _queue(env, ["smaller"], delete_originals=True)

    def broken(_path):
        raise OSError(5, "Input/output error")
    monkeypatch.setattr(workspace, "_write_out", broken)
    run_queue(env)
    job, = env.queue.load()
    assert job["state"] == "failed" and "Input/output error" in job["error"]
    assert len(list(env.recordings_dir.glob("*.mp4"))) == 1 and not list((tmp_path / "saved").iterdir())
    assert env.calls[-1] == "start"                                     # the stream is back all the same


def test_links_that_belong_to_no_job_give_their_space_back(tmp_path):
    env = FakeEnv(tmp_path)
    waiting, done = _queue(env, ["join", "join"])
    workspace._update(env.queue, done["id"], state="done")
    lost = env.sources_root / "20261221-101010-abcd"                    # the power went out before the job was in the queue
    fresh = env.sources_root / "20261221-101011-abcd"                   # the page is adding this one right now
    other = env.sources_root / "something-else"
    for folder in (lost, fresh, other):
        folder.mkdir()
        (folder / "a.mp4").write_bytes(b"x")
    for folder in (env.sources_root / waiting["id"], env.sources_root / done["id"], lost, other):
        os.utime(folder, (time.time() - 3600,) * 2)
    workspace.restore(env)
    assert sorted(p.name for p in env.sources_root.iterdir()) == sorted([waiting["id"], fresh.name, other.name])
