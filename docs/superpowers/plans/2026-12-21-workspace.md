# Workspace (shrink and join recordings) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Workspace tab where the user turns a recorded stream (or a trimmed part) into one smaller or joined file, through a queue that stops the stream only while shrinking; plus 4-hour recording pieces by default.

**Architecture:** `ezcam.workspace` holds presets, the queue file and the FFmpeg commands; `ezcam-workspace.service` runs the queue, stopping the stream with a busy mark that the stream runner and watchdog respect. The page gets a Workspace tab, a busy banner, and Saved badges in Recordings.

**Tech Stack:** Python 3 (Flask page, systemd services), FFmpeg 7.1 VA-API (`hevc_vaapi`, `h264_vaapi`, `scale_vaapi`), MediaMTX fMP4 recordings, vanilla JS page, pytest, Playwright UI checks, the QEMU VM test.

**Spec:** `docs/superpowers/specs/2026-12-21-workspace-design.md`

## Global Constraints

- `recording_file_minutes`: default **240**, allowed **1–240**.
- Presets (exact): Smaller = 1080p 60 fps, HEVC, 6 Mbps; Archive = 720p 30 fps, HEVC, 2.5 Mbps; Plays anywhere = 720p 30 fps, H.264, 4 Mbps; Join only = copied.
- Resolution options: `1080p60` (as recorded), `1080p30`, `720p30`, `480p30`; only at or below the recording.
- Quality slider ranges (Mbps): 1080p60 1–20, 1080p30 1–12, 720p30 0.5–8, 480p30 0.3–4.
- Audio is copied (`-c:a copy`) in every preset.
- Paths: queue `/data/workspace/queue.json`, protected pieces `/data/workspace/sources/<job id>/`, saved videos `/data/saved/`, busy mark `/run/ezcam/workspace-busy.json`.
- Output name: `<date>_<HHMM>-<HHMM>_<preset>.mp4` (preset slug: `smaller`, `archive`, `plays-anywhere`, `join`, `custom`), number appended if taken.
- Confirm text (Start queue): "The stream stops while videos are shrunk, about {time}. Streamlabs or OBS will lose the picture and the backup recording pauses. The stream comes back by itself when the queue ends."
- Refusal text during a job: "Not while the workspace is shrinking videos".
- Busy banner: "Stream off: shrinking videos (job {n} of {total}, {percent}%, about {left} left)" with Cancel.
- Saved videos are never deleted automatically. Every page change runs `python3 -m pytest -q` as root and unprivileged, `tests/ui/settings-save.js` and `tests/ui/layout.js`.

## Review Focus

1. **A queued stream whose pieces MediaMTX deletes before the job runs**: the job still has its data (hard links). Test in Task 3 (`test_job_survives_originals_being_deleted`).
2. **The box restarts mid-shrink**: the stream comes back, the job is marked interrupted, its `.part` file is gone, and the queue does not restart by itself. Test in Task 5 (`test_start_after_crash_marks_interrupted_and_restores_stream`).
3. **Not enough space for the output**: the job fails with "Not enough space" before FFmpeg runs, and the stream comes back. Test in Task 5 (`test_job_fails_without_space_and_stream_returns`).
4. **A settings save or device event during a job**: the stream does not take the graphics chip (runner waits on the mark). Test in Task 4 (`test_runner_waits_while_workspace_busy`).
5. **Trim times outside the stream or end before start**: refused with a clear message, nothing queued. Test in Task 6 (`test_add_job_rejects_bad_trim`).

---

### Task 1: 4-hour recording pieces by default

**Files:**
- Modify: `src/ezcam/config.py`, `src/ezcam/recordings.py` (`estimate`), `src/ezcam/web/templates/cards/recording.html`, `src/ezcam/ezcam.conf.example` (regenerate from `blank_text()`), `README.md` (settings table row)
- Test: `tests/test_config.py`, `tests/test_recordings.py`

**Interfaces:**
- Produces: `Config.recording_file_minutes = 240`; `estimate(disk, cfg)["keep_needs_bytes"]` now covers `recording_keep_hours` plus one piece.

- [ ] **Step 1: Write the failing tests**

```python
def test_recording_pieces_default_to_four_hours_and_allow_up_to_240():
    assert Config().recording_file_minutes == 240
    assert parse("recording_file_minutes = 240\n").config.recording_file_minutes == 240
    r = parse("recording_file_minutes = 241\n")
    assert r.config.recording_file_minutes == 240 and any("1 to 240" in w for w in r.warnings)

def test_estimate_counts_the_extra_piece_kept_with_long_pieces():
    cfg = Config(video_bitrate_mbps=20, recording_keep_hours=8, recording_file_minutes=240)
    e = estimate({"total": 110e9, "free": 100e9, "recordings": 0}, cfg)
    assert e["keep_needs_bytes"] == 12 * e["bytes_per_hour"]
```

- [ ] **Step 2: Run them to see them fail** — `python3 -m pytest -q tests/test_config.py tests/test_recordings.py -k "four_hours or extra_piece"`: 2 failed.
- [ ] **Step 3: Implement** — default 240; range tuple `("recording_file_minutes", 1, 240, "minutes")`; `keep_needs_bytes = per_hour * cfg.recording_keep_hours + per_hour * cfg.recording_file_minutes // 60`; the card label "Each file covers (minutes, 1–240)" with `max="240"`; config comment "minutes per file (1 to 240)"; README row `| recording_file_minutes | 240 | Length of each recording file (1–240 minutes). A new file also starts whenever the stream restarts. |`; regenerate `ezcam.conf.example`.
- [ ] **Step 4: Run all tests** — `python3 -m pytest -q`: all pass (fix any test that pinned 10 or 60 to the new values).
- [ ] **Step 5: Commit** — `git commit -m "Recordings: 4-hour files by default (1 to 240 minutes)"`.

### Task 2: Recorded streams (runs of back-to-back pieces)

**Files:**
- Modify: `src/ezcam/recordings.py`
- Test: `tests/test_recordings.py`

**Interfaces:**
- Produces: `list_recordings()` items gain `"end": float` (the file's mtime, epoch seconds) and `"start_ts": float`. `group_streams(items: list[dict], gap_s: float = 30) -> list[dict]`, newest first, each `{"id": str (first piece's name without extension), "start": "YYYY-MM-DD HH:MM:SS", "start_ts": float, "end_ts": float, "seconds": int, "size": int, "pieces": [names oldest first]}`; a stream containing the piece being recorded (`current`) is left out.

- [ ] **Step 1: Write the failing test** — `test_group_streams_splits_on_gaps_and_skips_the_current_one`: pieces p1, p2 (starts 5 s after p1's end), p3 (starts 10 min after p2's end) and p4 (`current`, starts 5 s after p3's end). Expect exactly one stream, pieces `["p1", "p2"]`: p3 and p4 form a stream that is still being recorded, so it is left out. Assert `seconds == round(p2.end_ts - p1.start_ts)` and `size == p1.size + p2.size`.
- [ ] **Step 2: Run it** — fails (`group_streams` not defined).
- [ ] **Step 3: Implement** `group_streams` (sort oldest first; a new stream when `start_ts - previous end > gap_s`) and the two new keys in `list_recordings` (start parsed from the name as local time with `time.mktime`).
- [ ] **Step 4: Run** `python3 -m pytest -q tests/test_recordings.py` — pass.
- [ ] **Step 5: Commit** — "Recordings: group pieces into streams".

### Task 3: Workspace core: presets, queue, protected pieces, commands

**Files:**
- Create: `src/ezcam/workspace.py`
- Modify: `src/ezcam/paths.py` (`WORKSPACE_DIR = Path("/data/workspace")`, `SAVED_DIR = Path("/data/saved")`, `WORKSPACE_BUSY = RUN_DIR / "workspace-busy.json"`)
- Test: `tests/test_workspace.py`

**Interfaces:**
- Produces:
  - `PRESETS: dict[str, dict]` keyed `smaller|archive|plays-anywhere|join` → `{"label", "resolution", "codec" ("hevc"|"h264"|None), "mbps" (float|None)}`.
  - `RESOLUTIONS = {"1080p60": (1080, None), "1080p30": (1080, 30), "720p30": (720, 30), "480p30": (480, 30)}`; `MBPS_RANGE = {"1080p60": (1, 20), "1080p30": (1, 12), "720p30": (0.5, 8), "480p30": (0.3, 4)}`.
  - `validate_settings(s: dict) -> str | None` (error text or None): preset known; for non-join, resolution known, codec `hevc|h264`, mbps within range.
  - `estimate_bytes(settings: dict, seconds: float, source_bytes_per_s: float) -> int` (join: `source_bytes_per_s * seconds`; else `(mbps + 0.16) * 1e6 / 8 * seconds`).
  - `output_name(start_ts: float, seconds: float, preset_slug: str, taken: set[str]) -> str`.
  - `Queue(path: Path)` with `load() -> list[dict]`, `save(jobs)`, and context manager `locked()` (fcntl lock on `path.with_suffix(".lock")`).
  - `add_job(queue: Queue, sources_root: Path, recordings_dir: Path, stream: dict, trim: tuple[float, float], settings: dict, delete_originals: bool) -> dict` → job `{"id", "stream_id", "pieces", "trim": [start_s, end_s], "settings", "delete_originals", "state": "waiting", "percent": 0, "error": None, "output": None, "estimate_bytes"}`; hard-links each piece into `sources_root/<id>/`.
  - `remove_job(queue, sources_root, job_id) -> bool` (only `waiting|done|failed|cancelled|interrupted`; deletes its links).
  - `build_command(job: dict, list_path: Path, out_path: Path, recorded_height: int) -> list[str]`.
  - `parse_progress(line: str, total_s: float) -> float | None` (percent from `out_time_us=`).
- Consumes: Task 2's stream dicts.

- [ ] **Step 1: Write the failing tests** (in `tests/test_workspace.py`):

```python
def test_presets_match_the_design():
    assert PRESETS["smaller"] == {"label": "Smaller", "resolution": "1080p60", "codec": "hevc", "mbps": 6}
    assert PRESETS["archive"]["resolution"] == "720p30" and PRESETS["archive"]["mbps"] == 2.5
    assert PRESETS["plays-anywhere"]["codec"] == "h264" and PRESETS["plays-anywhere"]["mbps"] == 4
    assert PRESETS["join"]["codec"] is None

def test_validate_rejects_out_of_range_quality():
    assert validate_settings({"preset": "custom", "resolution": "720p30", "codec": "hevc", "mbps": 9}) is not None
    assert validate_settings({"preset": "custom", "resolution": "720p30", "codec": "hevc", "mbps": 8}) is None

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
    rec, src = tmp_path / "rec", tmp_path / "src"; rec.mkdir()
    (rec / "2026-12-21_16-33-00-000000.mp4").write_bytes(b"x" * 10)
    q = Queue(tmp_path / "queue.json")
    stream = {"id": "2026-12-21_16-33-00-000000", "pieces": ["2026-12-21_16-33-00-000000.mp4"],
              "seconds": 600, "start_ts": 0, "size": 10}
    job = add_job(q, src, rec, stream, (0, 600), {"preset": "join"}, False)
    (rec / "2026-12-21_16-33-00-000000.mp4").unlink()
    assert (src / job["id"] / "2026-12-21_16-33-00-000000.mp4").read_bytes() == b"x" * 10
    assert remove_job(q, src, job["id"]) and not (src / job["id"]).exists() and q.load() == []

def test_output_names_never_overwrite():
    name = output_name(time.mktime((2026, 12, 21, 16, 33, 0, 0, 0, -1)), 4 * 3600 + 8 * 60, "smaller", set())
    assert name == "2026-12-21_1633-2041_smaller.mp4"
    assert output_name(time.mktime((2026, 12, 21, 16, 33, 0, 0, 0, -1)), 4 * 3600 + 8 * 60, "smaller", {name}) \
        == "2026-12-21_1633-2041_smaller-2.mp4"

def test_progress_is_read_from_ffmpeg():
    assert parse_progress("out_time_us=1800000000", 3600) == 50.0
    assert parse_progress("frame=10", 3600) is None
```

- [ ] **Step 2: Run** `python3 -m pytest -q tests/test_workspace.py` — fails (module missing).
- [ ] **Step 3: Implement `src/ezcam/workspace.py`** with the interfaces above. Shrink command: `ffmpeg -hide_banner -loglevel error -nostdin -init_hw_device vaapi=va:/dev/dri/renderD128 -hwaccel vaapi -hwaccel_device va -hwaccel_output_format vaapi -f concat -safe 0 -i <list> -ss <start> -to <end> -map 0:v:0 -map 0:a:0? -vf scale_vaapi=w=-2:h=<h>[,fps=30] -c:v <codec>_vaapi -rc_mode CBR -b:v <m>M -maxrate <m>M -bufsize <2m>M -g <2 s of frames> -c:a copy -movflags +faststart -progress pipe:1 -f mp4 <out>`; omit the scale when the height equals `recorded_height` and fps is None. Join: `-f concat -safe 0 -i <list> -ss -to -map 0 -c copy -movflags +faststart -progress pipe:1 -f mp4 <out>`. Job ids: `time.strftime("%Y%m%d-%H%M%S")` plus 4 random hex.
- [ ] **Step 4: Check the commands against the box's FFmpeg 7.1** — in the `ezcam-ff7` image, make three 20 s fMP4 test pieces (as MediaMTX writes them: `-f mp4 -movflags +frag_keyframe+empty_moov`), then run the join command and (software stand-in) the same concat/trim with `libx265` instead of VA-API; expect exit 0, one continuous file whose duration is the trimmed length ±1 s (`ffprobe -show_entries format=duration`), and no audio gap at piece boundaries. If boundaries are not clean, add `-fflags +genpts` and note it in the module docstring.
- [ ] **Step 5: Run** `python3 -m pytest -q` — pass.
- [ ] **Step 6: Commit** — "Workspace: presets, queue, protected pieces and FFmpeg commands".

### Task 4: Standing aside while the workspace is busy

**Files:**
- Modify: `src/ezcam/workspace.py` (`busy() -> dict | None`, `set_busy(info: dict)`, `clear_busy()` using `WORKSPACE_BUSY`), `src/ezcam/runner.py` (`main`), `src/ezcam/watchdog.py` (`_loop_once`), `tests/conftest.py` (redirect `WORKSPACE_BUSY` for `runner`, `watchdog`, `workspace`)
- Test: `tests/test_runner.py`, `tests/test_watchdog.py`

**Interfaces:**
- Produces: `workspace.busy()`; runner writes `PIPELINE_STATE` `{"status": "workspace", "camera": None}` and sleeps `WAIT_S` while busy, before the encoder probe; the watchdog skips the stall detector, frame-rate guard, codec guard and stutter reporting while busy and resets the stall detector when the mark goes away.

- [ ] **Step 1: Write the failing tests**
  - `test_runner_waits_while_workspace_busy` — with the busy mark present and `_encoder`, `plan_pipeline` and `os.execvp` replaced by recorders, run one loop pass (make `time.sleep` raise a sentinel to stop); assert `_encoder` and `execvp` were not called and the written state has `status == "workspace"`.
  - `test_watchdog_does_not_restart_the_stream_for_the_workspace` — a `_loop_once` pass with the mark present and a stall detector that would fire; assert no `systemctl restart ezcam-pipeline.service` was run.
- [ ] **Step 2: Run them** — both fail.
- [ ] **Step 3: Implement** the checks (one `busy()` read per pass; the stream status label "Stream off: the workspace is shrinking videos" in `status.CAMERA_LABELS["workspace"]`).
- [ ] **Step 4: Run** `python3 -m pytest -q` — pass.
- [ ] **Step 5: Commit** — "Stream runner and watchdog stand aside while the workspace is busy".

### Task 5: The queue service

**Files:**
- Modify: `src/ezcam/workspace.py` (`run_queue(env) -> int`, `restore(env) -> None`, `main(argv) -> int`, class `RealEnv`)
- Create: `os/system/mkosi.extra/usr/lib/systemd/system/ezcam-workspace.service`
- Test: `tests/test_workspace.py`, `tests/test_os_files.py`

**Interfaces:**
- Produces: `python3 -m ezcam.workspace` runs the queue; `python3 -m ezcam.workspace --restore` (ExecStopPost) clears the mark and starts the stream if a mark was left. `env` methods (faked in tests): `stop_stream()`, `start_stream()`, `free_bytes() -> int`, `total_bytes() -> int`, `run_ffmpeg(cmd, on_progress) -> (returncode, last_error_line)`, `recorded_height() -> int`, `now() -> float`.
- Consumes: Task 3 (`Queue`, `build_command`, `parse_progress`, `estimate_bytes`, `output_name`), Task 4 (`set_busy`, `clear_busy`, `busy`).

- [ ] **Step 1: Write the failing tests** with a `FakeEnv` recording calls:
  - `test_queue_stops_stream_only_for_shrink_jobs` — queue `[join, smaller, join]`; assert the call order `run(join), stop_stream, run(smaller), start_stream, run(join)` — the stream stops just before the first shrink job and comes back after the last one; all jobs `done`, outputs in `saved/` without `.part`.
  - `test_job_fails_without_space_and_stream_returns` — `free_bytes` below `estimate_bytes * 1.1 + 0.1 * total`; job `failed` with error "Not enough space", FFmpeg never run, `start_stream` called, mark cleared.
  - `test_failed_ffmpeg_keeps_its_last_line_and_deletes_part` — returncode 1, last line "Error while decoding"; job `failed`, error equals that line, no `.part` left, stream back.
  - `test_cancel_marks_cancelled_and_keeps_the_rest_waiting` — `run_ffmpeg` raises `KeyboardInterrupt` (stand-in for SIGTERM handler); first job `cancelled`, second `waiting`, stream back.
  - `test_start_after_crash_marks_interrupted_and_restores_stream` — a job left `running` and a `.part` file; `restore(env)` then `run_queue` with no waiting jobs: the job is `interrupted`, `.part` deleted, `start_stream` called, nothing else run.
  - `test_delete_originals_after_success` — `delete_originals=True`: the original pieces in the recordings folder are gone after success, and kept after failure.
  - `test_workspace_unit_brings_the_stream_back` (os files) — the unit has `ExecStart=/usr/bin/python3 -m ezcam.workspace`, `ExecStopPost=/usr/bin/python3 -m ezcam.workspace --restore`, `KillSignal=SIGTERM`, no `Restart=`.
- [ ] **Step 2: Run them** — fail.
- [ ] **Step 3: Implement** `run_queue`: load waiting jobs in order; space check; for the first shrink job `set_busy({"job": id, "n": i, "total": k, "percent": 0, "left_s": None, "started": now})`, log "Stream stopped for the workspace", `stop_stream()`; write the concat list (`file '<link>'` lines) next to the links; run; update `percent` and `left_s` in the queue and the mark at most once a second; on success rename `.part` → final, record `output`, `size`, and the measured speed (`seconds / elapsed`) per kind in `/data/workspace/speed.json`; delete links; after the last shrink job (or on failure/cancel) `clear_busy()`, `start_stream()`, log "Stream back after the workspace". Install a SIGTERM handler that raises `KeyboardInterrupt`. Timeline lines exactly as the spec's "Timeline lines". `restore`: if a mark exists, clear it and start the stream; mark any `running` job `interrupted` and delete its `.part`.
- [ ] **Step 4: Run** `python3 -m pytest -q` — pass.
- [ ] **Step 5: Commit** — "Workspace queue service: stops the stream only while shrinking, always brings it back".

### Task 6: Page endpoints

**Files:**
- Modify: `src/ezcam/web/__init__.py`, `src/ezcam/web/system.py` (`workspace_queue()`, `start_workspace()` = `systemctl --no-block start ezcam-workspace.service`, `stop_workspace()` = `systemctl --no-block stop ezcam-workspace.service`, `saved_dir()`, `workspace_busy()`), `tests/test_web.py` (`FakeSystem` gains the same, backed by `tmp`)
- Test: `tests/test_web.py`

**Interfaces:**
- Produces (JSON):
  - `GET /api/workspace` → `{"streams": [...Task 2 + "estimate" per preset], "presets": PRESETS, "resolutions": [...allowed for the recording], "queue": [...jobs], "saved": [{"name", "size", "preset", "seconds"}], "busy": busy()|None, "speed": {"shrink": x, "join": y}}`.
  - `POST /api/workspace/jobs` `{stream_id, start_s, end_s, settings, delete_originals}` → `{"ok": True, "job": {...}}` or 400 with `error`.
  - `DELETE /api/workspace/jobs/<id>` → `{"ok": bool}` (409 while it runs).
  - `POST /api/workspace/start` `{"confirm": true}` → starts the service (409 while an update is installing).
  - `POST /api/workspace/cancel` `{"confirm": true}`.
  - `GET /saved/<name>` (download, name must match `^[\w.-]+\.mp4$` and exist) and `POST /api/saved/delete` `{"names": [...], "confirm": true}`.
  - While `busy()`: `POST /api/update/install`, `/api/update/go-back`, `/api/sync/start`, `/api/twitch` (Go live) and the stream restart refuse with 409 and the exact refusal text.
  - `/api/status` gains `"workspace": busy()|None`; `/api/recordings` items gain `"saved_in": str|None` and the response gains `"saved": [...]`.

- [ ] **Step 1: Write the failing tests**: `test_add_job_rejects_bad_trim` (end ≤ start, end beyond the stream, negative start: each 400 with a message, queue unchanged); `test_add_and_remove_job`; `test_start_needs_confirmation`; `test_start_refused_while_update_installs`; `test_update_and_sync_refused_while_busy` (exact text); `test_saved_download_and_delete_only_saved_names` (`../x.mp4` → 404); `test_recordings_flag_pieces_in_saved_videos`.
- [ ] **Step 2: Run** — fail.
- [ ] **Step 3: Implement** the endpoints using Task 3/5 functions (the page never runs FFmpeg itself; it only edits the queue through `Queue.locked()` and starts or stops the service). "saved_in" comes from the jobs whose `output` exists and whose `pieces` include the recording's name.
- [ ] **Step 4: Run** `python3 -m pytest -q` — pass.
- [ ] **Step 5: Commit** — "Workspace endpoints on the status page".

### Task 7: Workspace tab, busy banner, Saved badges

**Files:**
- Create: `src/ezcam/web/templates/cards/workspace.html`, `src/ezcam/web/templates/cards/saved.html`
- Modify: `src/ezcam/web/__init__.py` (`TAB_CARDS["workspace"] = ["workspace", "saved"]` between recordings and system on desktop; `TAB_TITLES["workspace"] = "Workspace"`; `CARD_TITLES` "Workspace", "Saved videos"; the phone page omits the tab), `src/ezcam/web/templates/base.html` (banner `<div id="busy" hidden>`), `src/ezcam/web/templates/cards/storage.html`, `src/ezcam/web/static/app.js`, `src/ezcam/web/static/style.css`, `tests/ui/sample_server.py`, `README.md`
- Test: `tests/test_web.py`, new `tests/ui/workspace.js`

**Interfaces:**
- Consumes: Task 6 JSON.

- [ ] **Step 1: Write the failing tests** — `test_workspace_tab_on_desktop_not_on_phone`; `test_banner_element_on_every_page`; UI check `tests/ui/workspace.js` against the sample server: picking **Archive** fills resolution `720p30` and quality 2.5 with "≈ 4.5 GB" for a 4-hour stream; moving the slider switches the preset to **Custom**; **Add to queue** lists the job; **Start queue** shows the exact confirm text and, on Cancel, sends nothing; with the sample server's busy state the banner reads "Stream off: shrinking videos (job 1 of 2, 40%, about 50 min left)"; Recordings shows a "Saved · Archive · 720p30 HEVC" badge and an "in …" note on a used piece. Phone layout check (`layout.js`) still exits 0.
- [ ] **Step 2: Run** — fail.
- [ ] **Step 3: Implement** the cards per the spec's sketch (existing card style; slider `<input type="range">` with min/max/step from `MBPS_RANGE`, size shown with `gb()`); the banner polls with the existing `refresh()` loop; Join only hides Resolution and Quality and shows "Cuts land on the nearest second"; the storage card counts saved videos and warns "Saved videos leave room for less than {keep} h of backup recording" when `available < keep_needs_bytes`. README: a "Workspace" section (what it does, presets table, stream stops during shrinking, saved videos kept).
- [ ] **Step 4: Run** `python3 -m pytest -q` (root and unprivileged), `node tests/ui/settings-save.js`, `node tests/ui/layout.js`, `node tests/ui/workspace.js` — all pass.
- [ ] **Step 5: Commit** — "Workspace tab, busy banner and Saved badges".

### Task 8: VM test

**Files:**
- Modify: `tests/vm/smoke.sh`

- [ ] **Step 1: Add after the Be Right Back check:** queue a Join only job for the first 20 s of the newest finished stream and a Smaller job for the same 20 s (via the endpoints, with confirmation), start the queue, wait up to 5 min for both `done`; assert the timeline has "Stream stopped for the workspace" then "Stream back after the workspace", the stream is publishing again within 60 s, the Smaller output's codec is `hevc` (`ffprobe` through `/saved/<name>`), and no "No video for over" line appeared during the job. Test images use the vivid camera; to have a finished stream, set `recording_file_minutes = 1` in the VM's config stick.
- [ ] **Step 2: Run** `bash -n tests/vm/smoke.sh` — syntax ok (the full run happens in CI).
- [ ] **Step 3: Commit** — "VM test: a workspace queue stops and restores the stream".
