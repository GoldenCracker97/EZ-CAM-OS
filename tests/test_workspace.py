import time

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
