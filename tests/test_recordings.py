import os
from pathlib import Path

import pytest

from ezcam import recordings
from ezcam.config import Config, parse, to_text
from ezcam.recordings import cleanup, disk_usage, list_recordings, want_recording


def make(folder: Path, name: str, size: int, mtime: float):
    p = folder / name
    with open(p, "wb") as f:                 # sparse: the size without using the space
        f.truncate(size)
    os.utime(p, (mtime, mtime))
    return p


# ---------- settings ----------

def test_recording_settings_and_defaults():
    c = parse("").config
    assert (c.recording, c.recording_mode, c.recording_keep_hours, c.recording_file_minutes, c.recording_max_gb) == \
        (True, "streaming", 8, 240, 0)
    c = parse("recording = no\nrecording_mode = always\nrecording_keep_hours = 24\n"
              "recording_file_minutes = 30\nrecording_max_gb = 40").config
    assert (c.recording, c.recording_mode, c.recording_keep_hours, c.recording_file_minutes, c.recording_max_gb) == \
        (False, "always", 24, 30, 40)
    for bad in ("recording_keep_hours = 0", "recording_keep_hours = 1000", "recording_file_minutes = 241",
                "recording_mode = sometimes", "recording_max_gb = -1"):
        r = parse(bad)
        assert r.warnings, bad
    text = to_text(Config())
    for key in ("recording = true", "recording_mode = streaming", "recording_keep_hours = 8",
                "recording_file_minutes = 240", "recording_max_gb = 0"):
        assert key in text, key
    from ezcam.apply import actions_for
    # Changing how recordings are made or kept never interrupts the stream (v0.2.9).
    assert actions_for({"recording_keep_hours"}) == []           # the box's own clean-up reads it each time
    for key in ("recording", "recording_mode", "recording_file_minutes"):
        assert actions_for({key}) == ["recording"]
    assert actions_for({"recording", "protocol"}) == ["stream", "pipeline"]        # that restart reads them all


# ---------- the stream server's settings ----------

def test_stream_server_records_to_the_data_partition():
    from ezcam.mediamtx import render_config

    t = render_config(Config(), "k", "c", data_ok=True)
    assert "    recordPath: /data/recordings/%path/%Y-%m-%d_%H-%M-%S-%f\n" in t
    assert "    recordFormat: fmp4\n    recordPartDuration: 1s\n" in t
    assert "    recordSegmentDuration: 240m\n    recordDeleteAfter: 0s\n" in t   # the box deletes old ones itself
    assert "    record: false\n" in t                        # "streaming": the watchdog turns it on and off
    assert "    record: true\n" in render_config(Config(recording_mode="always"), "k", "c", data_ok=True)


def test_never_records_without_the_data_partition_or_when_off():
    from ezcam.mediamtx import render_config

    # Without the data partition the folder would be in memory and fill it.
    for cfg, ok in ((Config(recording_mode="always"), False), (Config(recording=False, recording_mode="always"), True)):
        t = render_config(cfg, "k", "c", data_ok=ok)
        assert "    record: false\n" in t and ("recordPath" in t) == ok      # ready to be switched on


# ---------- when to record ----------

def test_want_recording():
    assert want_recording(Config(), viewer=True, data_ok=True) is True
    assert want_recording(Config(), viewer=False, data_ok=True) is False
    assert want_recording(Config(recording_mode="always"), viewer=False, data_ok=True) is True
    assert want_recording(Config(recording=False), viewer=True, data_ok=True) is False
    assert want_recording(Config(), viewer=True, data_ok=False) is False


# ---------- files, space and the meter ----------

def test_list_newest_first_with_the_growing_one_marked(tmp_path):
    make(tmp_path, "2026-12-20_10-00-00-000000.mp4", 1000, 1000.0)
    make(tmp_path, "2026-12-20_10-10-00-000000.mp4", 2000, 1600.0)
    make(tmp_path, "notes.txt", 5, 1000.0)
    files = list_recordings(tmp_path, now=1605.0)
    assert [(f["name"], f["size"], f["current"]) for f in files] == [
        ("2026-12-20_10-10-00-000000.mp4", 2000, True), ("2026-12-20_10-00-00-000000.mp4", 1000, False)]
    assert files[1]["start"] == "2026-12-20 10:00:00"


def test_cleanup_deletes_oldest_until_under_the_cap(tmp_path):
    for i in range(5):
        make(tmp_path, f"2026-12-20_10-{i:02d}-00-000000.mp4", 1_000_000_000, 1000.0 + i)
    removed = cleanup(tmp_path, max_gb=3, disk=lambda p: (100e9, 50e9, 50e9))
    assert removed == 2
    assert sorted(p.name for p in tmp_path.iterdir())[0] == "2026-12-20_10-02-00-000000.mp4"


def test_cleanup_keeps_a_tenth_of_the_partition_free(tmp_path):
    for i in range(4):
        make(tmp_path, f"2026-12-20_10-{i:02d}-00-000000.mp4", 1_000_000_000, 1000.0 + i)
    free = {"v": 8e9}

    def disk(p):
        return (100e9, 100e9 - free["v"], free["v"])

    real_unlink = Path.unlink

    def unlink(self, missing_ok=False):
        free["v"] += self.stat().st_size
        real_unlink(self, missing_ok=missing_ok)

    import pytest
    mp = pytest.MonkeyPatch()
    mp.setattr(Path, "unlink", unlink)
    try:
        assert cleanup(tmp_path, max_gb=0, disk=disk) == 2           # 8 GB free -> 10 GB free
    finally:
        mp.undo()


def test_cleanup_never_touches_the_file_being_written(tmp_path):
    make(tmp_path, "2026-12-20_10-00-00-000000.mp4", 5_000_000_000, 1000.0)
    assert cleanup(tmp_path, max_gb=1, disk=lambda p: (100e9, 50e9, 50e9)) == 0


def test_disk_usage(tmp_path):
    make(tmp_path, "2026-12-20_10-00-00-000000.mp4", 3000, 1000.0)
    d = disk_usage(tmp_path, disk=lambda p: (10_000, 6_000, 4_000))
    assert d == {"total": 10_000, "used": 6_000, "free": 4_000, "recordings": 3000}


# ---------- space available and recording time (v0.1.9) ----------

from ezcam.recordings import estimate  # noqa: E402

GB = 1_000_000_000


def test_estimate_space_and_hours_at_the_current_bitrate():
    disk = {"total": 110 * GB, "used": 30 * GB, "free": 80 * GB, "recordings": 21 * GB}
    e = estimate(disk, Config(video_bitrate_mbps=12, recording_keep_hours=8))
    # Recordings may use what they have plus the free space, less the tenth kept free: 21 + 80 - 11 = 90 GB.
    assert e["available_bytes"] == 90 * GB
    assert e["bytes_per_hour"] == 5_472_000_000                       # (12 + 0.16) Mbps for an hour
    assert e["hours"] == 16.4 and e["keep_needs_bytes"] == 65_664_000_000 and e["fits"] is True   # 8 h plus one 4-hour piece


def test_estimate_respects_the_space_limit_and_warns_when_the_keep_time_wont_fit():
    disk = {"total": 110 * GB, "used": 30 * GB, "free": 80 * GB, "recordings": 21 * GB}
    e = estimate(disk, Config(video_bitrate_mbps=20, recording_keep_hours=24, recording_max_gb=40))
    assert e["available_bytes"] == 40 * GB and e["hours"] == 4.4 and e["fits"] is False


def test_estimate_without_the_data_partition():
    e = estimate({"total": 0, "used": 0, "free": 0, "recordings": 0}, Config())
    assert e["available_bytes"] == 0 and e["hours"] == 0 and e["fits"] is False


def test_cleanup_also_deletes_by_age(tmp_path):
    # Not left to the stream server alone, which may skip it while recording is switched off.
    now = 100_000.0
    make(tmp_path, "2026-12-20_01-00-00-000000.mp4", 1000, now - 10 * 3600)
    make(tmp_path, "2026-12-20_05-00-00-000000.mp4", 1000, now - 6 * 3600)
    make(tmp_path, "2026-12-20_10-00-00-000000.mp4", 1000, now - 60)
    assert cleanup(tmp_path, max_gb=0, disk=lambda p: (100e9, 1e9, 99e9), keep_hours=8, now=now) == 1
    assert sorted(p.name for p in tmp_path.iterdir())[0] == "2026-12-20_05-00-00-000000.mp4"


def test_estimate_counts_the_extra_piece_kept_with_long_pieces():
    cfg = Config(video_bitrate_mbps=20, recording_keep_hours=8, recording_file_minutes=240)
    e = estimate({"total": 110e9, "free": 100e9, "recordings": 0}, cfg)
    assert e["keep_needs_bytes"] == 12 * e["bytes_per_hour"]


# ---------- streams: runs of back-to-back pieces (Workspace) ----------

import time  # noqa: E402

from ezcam.recordings import group_streams  # noqa: E402


def _name(ts: float) -> str:
    return time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(ts)) + "-000000.mp4"


def test_group_streams_splits_on_gaps_and_skips_the_current_one(tmp_path):
    t0 = time.mktime((2026, 12, 21, 16, 0, 0, 0, 0, -1))
    p1 = make(tmp_path, _name(t0), 100, t0 + 600)                  # 16:00-16:10
    p2 = make(tmp_path, _name(t0 + 605), 200, t0 + 1200)           # starts 5 s after p1 ends
    p3 = make(tmp_path, _name(t0 + 1800), 300, t0 + 2400)          # 10 min gap: a new stream
    now = time.time()
    make(tmp_path, _name(t0 + 2405), 400, now)                     # still being written
    items = list_recordings(tmp_path, now=now)
    assert all("start_ts" in i and "end" in i for i in items)
    streams = group_streams(items)
    assert [s["pieces"] for s in streams] == [[p1.name, p2.name]]  # p3 runs into the current piece
    s = streams[0]
    assert s["id"] == p1.name[:-4] and s["size"] == 300
    assert s["start_ts"] == t0 and s["end_ts"] == t0 + 1200 and s["seconds"] == 1200
    assert p3.name not in s["pieces"]


# ---------- recording follows live status (v0.2.5) ----------

LIVE_CFG = Config(live_detection="twitch", twitch_channel="c", twitch_client_id="i", twitch_client_secret="s")


def test_records_only_while_live():
    assert want_recording(LIVE_CFG, viewer=True, data_ok=True, live=False) is False   # Streamlabs open, not live
    assert want_recording(LIVE_CFG, viewer=False, data_ok=True, live=True) is True
    from dataclasses import replace
    assert want_recording(replace(LIVE_CFG, live_record_only=False), viewer=True, data_ok=True, live=False) is True
    assert want_recording(replace(LIVE_CFG, recording_mode="always"), viewer=False, data_ok=True, live=False) is True
    assert want_recording(LIVE_CFG, viewer=False, data_ok=False, live=True) is False


def test_unknown_live_falls_back_to_viewers():
    assert want_recording(LIVE_CFG, viewer=True, data_ok=True, live=None) is True
    assert want_recording(LIVE_CFG, viewer=False, data_ok=True, live=None) is False
    assert want_recording(Config(), viewer=True, data_ok=True, live=False) is True        # detection off


# ---------- live recordings are kept longer; the box does all age deletion (v0.2.5) ----------

def _at(ts):
    return time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(ts)) + "-000000.mp4"


def test_live_pieces_kept_days_not_hours(tmp_path):
    now = time.mktime((2026, 12, 21, 12, 0, 0, 0, 0, -1))
    day = 86400
    old_plain = make(tmp_path, _at(now - 30 * 3600), 1000, now - 29 * 3600)
    old_live = make(tmp_path, _at(now - 30 * 3600 + 60), 1000, now - 29 * 3600 + 60)
    ancient_live = make(tmp_path, _at(now - 9 * day), 1000, now - 9 * day + 3600)
    make(tmp_path, _at(now - 60), 1000, now)                                   # being written
    periods = [(now - 30 * 3600 + 30, now - 29 * 3600 + 30), (now - 9 * day, now - 9 * day + 3600)]
    # old_plain overlaps the first period's start too, so give it its own time before the period
    os.utime(old_plain, (now - 30 * 3600 + 10, now - 30 * 3600 + 10))
    n = cleanup(tmp_path, 0, disk=lambda p: (100e9, 10e9, 90e9), keep_hours=8, now=now,
                live_periods=periods, live_keep_days=7)
    assert n == 2 and not old_plain.exists() and not ancient_live.exists() and old_live.exists()


def test_space_still_wins_over_live(tmp_path):
    now = time.mktime((2026, 12, 21, 12, 0, 0, 0, 0, -1))
    live_piece = make(tmp_path, _at(now - 7200), 5_000_000_000, now - 3600)
    make(tmp_path, _at(now - 60), 1000, now)
    deleted_live = []
    n = cleanup(tmp_path, 1, disk=lambda p: (100e9, 50e9, 50e9), keep_hours=8, now=now,
                live_periods=[(now - 7200, None)], live_keep_days=7, deleted_live=deleted_live)
    assert n == 1 and not live_piece.exists() and deleted_live == [live_piece.name]


def test_recordings_are_marked_live(tmp_path):
    now = time.mktime((2026, 12, 21, 12, 0, 0, 0, 0, -1))
    make(tmp_path, _at(now - 7200), 1000, now - 3600)
    make(tmp_path, _at(now - 3500), 1000, now - 3000)
    items = list_recordings(tmp_path, now=now, periods=[(now - 3400, now - 3300)])
    assert [i["live"] for i in items] == [True, False]


def test_streams_are_marked_live_when_any_piece_was():
    items = [{"name": "a.mp4", "start": "x", "start_ts": 0, "end": 600, "size": 1, "current": False, "live": False},
             {"name": "b.mp4", "start": "y", "start_ts": 605, "end": 1200, "size": 1, "current": False, "live": True}]
    assert group_streams(items)[0]["live"] is True


# ---------- the recording light (v0.2.7) ----------

from ezcam.recordings import recording_light, recording_since  # noqa: E402


def _piece(folder, start, end):
    """A recording file that starts and was last written at these times."""
    p = folder / (time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(start)) + "-000000.mp4")
    p.write_bytes(b"x")
    os.utime(p, (end, end))
    return p


def test_recording_since_goes_back_over_joined_pieces(tmp_path):
    now = 1_797_800_000.0
    assert recording_since(tmp_path / "missing", now) is None and recording_since(tmp_path, now) is None
    _piece(tmp_path, now - 9000, now - 8000)                     # an earlier recording: a gap of 400 s follows
    _piece(tmp_path, now - 7600, now - 4000)
    _piece(tmp_path, now - 4000, now - 400)
    last = _piece(tmp_path, now - 399, now - 2)
    (tmp_path / "notes.txt").write_text("not a recording")
    assert recording_since(tmp_path, now) == now - 7600
    os.utime(last, (now - 7, now - 7))                           # nothing written for 7 s: it stopped
    assert recording_since(tmp_path, now) is None


def test_recording_since_looks_at_old_pieces_only_once(tmp_path, monkeypatch):
    now, cache = 1_797_800_000.0, {}
    for i in range(50, 0, -1):
        _piece(tmp_path, now - 60 * i, now - 60 * (i - 1))
    assert recording_since(tmp_path, now, cache) == now - 3000
    real, looked = os.stat, []
    monkeypatch.setattr("ezcam.recordings.os.stat", lambda p, **k: looked.append(p) or real(p, **k))
    assert recording_since(tmp_path, now + 1, cache) == now - 3000 and len(looked) == 1


@pytest.mark.parametrize("cfg, kw, on, problem, words", [
    ({}, {"since": 100.0}, True, False, "Recording"),
    ({"recording": False}, {}, False, False, "turned off"),
    ({}, {"streaming": False}, False, False, "no stream"),
    ({}, {"streaming": False, "since": 100.0}, False, False, "no stream"),     # just stopped: the light goes out with it
    ({}, {"viewer": False}, False, False, "Starts when Streamlabs or OBS connects"),
    ({}, {"viewer": True, "wanted_s": 20}, False, False, "Starting"),
    ({}, {"viewer": True, "wanted_s": 91}, False, True, "although it should be"),
    ({"recording_mode": "always"}, {"viewer": False, "wanted_s": 91}, False, True, "although it should be"),
    ({"live_detection": "twitch", "twitch_channel": "c"}, {"viewer": True, "live": False}, False, False, "Starts when you're live"),
    # Live detection isn't working: the box records for any viewer, so the light must say so too.
    ({"live_detection": "twitch", "twitch_channel": "c"}, {"viewer": False, "live": None}, False, False, "Streamlabs or OBS"),
])
def test_recording_light_says_what_is_happening_and_why(cfg, kw, on, problem, words):
    given = {"since": None, "streaming": True, "viewer": True, "live": None, "wanted_s": 0, "now": 1000.0, **kw}
    light = recording_light(Config(**cfg), **given)
    assert light["on"] is on and light["problem"] is problem and words in light["text"], light
    assert light["for_s"] == (900 if on else None)


def test_recording_settings_reach_the_running_server_without_a_restart(monkeypatch):
    import io
    import json

    from ezcam import apply, mediamtx

    sent, ran = [], []
    monkeypatch.setattr(mediamtx.os.path, "ismount", lambda p: True)

    def opener(req, timeout):
        sent.append((req.method, req.full_url.split("/v3/")[1], json.loads(req.data)))
        return io.BytesIO()

    real = mediamtx.apply_recording
    monkeypatch.setattr(mediamtx, "apply_recording", lambda cfg: real(cfg, opener=opener))
    apply.run_actions(["recording"], Config(recording_file_minutes=30), run=lambda *a, **k: ran.append(a[0]))
    apply.run_actions(["recording"], Config(recording_mode="always"), run=lambda *a, **k: ran.append(a[0]))
    assert ran == [] and sent == [
        ("PATCH", "config/paths/patch/camera", {"recordSegmentDuration": "30m"}),     # the watchdog switches it
        ("PATCH", "config/paths/patch/camera", {"recordSegmentDuration": "240m", "record": True})]

    def refused(req, timeout):
        raise ConnectionRefusedError
    monkeypatch.setattr(mediamtx, "apply_recording", lambda cfg: real(cfg, opener=refused))
    apply.run_actions(["recording"], Config(), run=lambda *a, **k: ran.append(a[0]))
    assert ran == [["systemctl", "--no-block", "try-restart", "mediamtx.service"]]     # then it reads them itself


def test_leaving_always_recording_is_noticed_at_once():
    from ezcam.watchdog import RecordingControl

    state, set_to = {"record": True}, []
    rc = RecordingControl(lambda: state, lambda on: set_to.append(on) or True)
    rc.update(0.0, Config(), viewer=False, data_ok=True)              # off, looked at just now
    set_to.clear()
    rc.update(1.0, Config(recording_mode="always"), viewer=False, data_ok=True)
    rc.update(2.0, Config(), viewer=False, data_ok=True)
    assert set_to == [False]


# ---------- v0.3.0 bug hunt ----------

def test_cleanup_spares_the_file_being_written_whatever_its_name(tmp_path):
    # The box started with a wrong clock (2020) and got the right time while recording: the file's name
    # is old, but it is still being written. For space it would have been the first to go.
    now = 1.8e9
    writing = make(tmp_path, "2020-01-01_00-00-10-000000.mp4", 10, now - 1)
    old = make(tmp_path, "2026-12-20_10-00-00-000000.mp4", 10, now - 90000)
    newest = make(tmp_path, "2026-12-24_10-00-00-000000.mp4", 10, now - 5000)
    full = lambda folder: (100, 99, 1)                                     # noqa: E731
    assert cleanup(tmp_path, 0, disk=full, keep_hours=8, now=now) == 1
    assert writing.exists() and newest.exists() and not old.exists()


def test_a_recording_deleted_while_the_list_is_made(tmp_path, monkeypatch):
    # The clean-up runs every minute: the Recordings tab then showed an error.
    make(tmp_path, "2026-12-24_10-00-00-000000.mp4", 10, 1.8e9)
    make(tmp_path, "2026-12-24_11-00-00-000000.mp4", 10, 1.8e9)
    real = recordings._files

    def files(folder):
        found = real(folder)
        found[0].unlink(missing_ok=True)
        return found
    monkeypatch.setattr(recordings, "_files", files)
    assert [f["name"] for f in list_recordings(tmp_path)] == ["2026-12-24_11-00-00-000000.mp4"]


def test_the_storage_meter_works_before_the_first_recording(tmp_path):
    # The stream server makes the folders with the first recording; until then a fresh box said "0 GB free".
    asked = []
    got = disk_usage(tmp_path / "recordings" / "camera", disk=lambda folder: asked.append(folder) or (100, 40, 60))
    assert asked == [tmp_path] and got == {"total": 100, "used": 40, "free": 60, "recordings": 0}


# ---------- the clean-up against a simple model (v0.3.0) ----------

def _case(tmp_path, seed):
    """A folder of recordings of random age and size, some of them held by the Workspace queue as well."""
    import random
    rnd, now = random.Random(seed), 1_800_000_000.0
    folder, queue = tmp_path / f"rec{seed}", tmp_path / f"queue{seed}"
    folder.mkdir(), queue.mkdir()
    names = []
    for n in range(rnd.randint(0, 14)):
        start = now - rnd.choice([600, 5 * 3600, 20 * 3600, 5 * 86400]) * rnd.random() - 700
        name = time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(start)) + f"-{n:06d}.mp4"
        (folder / name).write_bytes(b"x" * rnd.randint(1, 9) * 1000)
        os.utime(folder / name, (min(now - 70, start + rnd.randint(1, 600)),) * 2)
        if rnd.random() < 0.3:
            os.link(folder / name, queue / name)
        names.append(name)
    if names and rnd.random() < 0.5:                                      # one is being written
        os.utime(folder / rnd.choice(names), (now - rnd.randint(0, 50),) * 2)
    return rnd, now, folder, queue


@pytest.mark.parametrize("seed", range(150))
def test_the_clean_up_keeps_to_its_rules(tmp_path, seed):
    rnd, now, folder, queue = _case(tmp_path, seed)
    before = {p.name: p.stat() for p in folder.iterdir()}
    names = sorted(before)
    capacity = rnd.choice([30_000, 60_000, 200_000])

    def disk(_folder):                                                    # a file held twice takes its space once
        inodes = {p.stat().st_ino: p.stat().st_size for d in (folder, queue) for p in d.iterdir()}
        return capacity, sum(inodes.values()), max(0, capacity - sum(inodes.values()))
    keep_hours, periods = rnd.choice([0, 8, 48]), []
    if names and rnd.random() < 0.5:
        start = recordings._start_ts(rnd.choice(names))
        periods = [(start - 60, start + 60)]
    days = 7 if periods else 0
    removed = recordings.cleanup(folder, 0, disk=disk, keep_hours=keep_hours, now=now, live_periods=periods, live_keep_days=days)
    after = {p.name for p in folder.iterdir()}
    gone = [n for n in names if n not in after]
    assert removed == len(gone)
    safe = {n for n in names if abs(now - before[n].st_mtime) < 60} | set(names[-1:])
    assert not safe & set(gone), "it deleted the newest one, or the one being recorded"

    def too_old(n):
        live = any(recordings._start_ts(n) <= e and before[n].st_mtime >= s for s, e in periods)
        return keep_hours and now - before[n].st_mtime > (days * 86400 if days and live else keep_hours * 3600)
    assert {n for n in names if too_old(n)} - safe <= set(gone), "one is too old and still there"
    for_space = [n for n in gone if not too_old(n)]
    assert not any(before[n].st_nlink > 1 for n in for_space), "deleted for space, although the Workspace still holds it"
    free_at_last = disk(folder)[2] >= recordings.FREE_SHARE * capacity
    loose = [n for n in names if n not in safe and before[n].st_nlink == 1]
    assert for_space == [n for n in loose if not too_old(n)][:len(for_space)], "not the oldest first"
    assert free_at_last or not (set(loose) & after), "too little space, and it stopped deleting"


def test_cleanup_tells_apart_what_was_old_and_what_was_in_the_way(tmp_path):
    now = 1_800_000_000
    for i, age_h in enumerate((30, 20, 5, 4, 0.5)):
        p = tmp_path / (time.strftime("%Y-%m-%d_%H-%M-%S", time.gmtime(now - age_h * 3600)) + f"-{i:06d}.mp4")
        p.write_bytes(b"x" * 1000)
        os.utime(p, (now - age_h * 3600,) * 2)
    old: list[str] = []
    n = cleanup(tmp_path, disk=lambda _f: (100, 99, 1), keep_hours=8, now=now, deleted_old=old)
    assert n == 4 and len(old) == 2                                 # the newest one always stays
