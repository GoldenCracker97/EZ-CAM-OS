# Workspace: shrink and join recordings on the box — design

Date: 2026-12-21
Status: Approved by the user (2026-12-21)

## Intent

Backup recordings are an exact copy of the stream, so at 20–30 Mbps they are large (about
9–13.5 GB an hour) and come in 10-minute pieces. The user wants smaller files and long files
(their example: 4-hour chunks) without lowering the quality of the live stream. Their idea: a
**Workspace** tab, a light HandBrake on the box, where they pick recordings afterwards and the box
shrinks and joins them. The box has room for about 100 GB of recordings, and downloading
30–50 GB files over WiFi is slow, so smaller saved files are what they keep and download.

## Goals

- A **Workspace** tab (desktop page) with the HandBrake parts the user uses: **presets**, a
  **quality slider**, **resolution**, **trim**, and a **queue**.
- The output of every job is **one file**: a whole stream, or a trimmed part of it, joined from
  its 10-minute pieces. This is how the user gets 4-hour (or whole-stream) files.
- Shrinking runs on the graphics chip with the **stream stopped**, after a warning the user
  confirms; the stream comes back by itself when the queue ends, fails or is cancelled, or the
  box restarts.
- **Join only** (no shrinking) never stops the stream.
- **Saved videos** are never deleted automatically; they can be downloaded and deleted.
- Saved videos are **flagged in the Recordings tab** too, and recording pieces that went into a
  saved video say so.
- **Recording pieces default to 4 hours** (user's decision): `recording_file_minutes` default 240,
  allowed 1–240. A new piece still starts whenever the stream restarts. With 4-hour pieces the
  "keep the last N hours" rule deletes a whole piece at a time, so the box holds up to N hours
  plus one piece; when space runs short the existing clean-up deletes the oldest finished piece
  (never the one being written). The storage meter's estimate accounts for that extra piece.

## Non-goals

- Recordings stay an exact copy of the stream (no shrinking while recording).
- No shrinking while streaming, no software (processor) encoding: the J4005 is too slow, and
  sharing the graphics chip with the live stream risks stutter.
- Not a video editor: no cuts in the middle, filters, subtitles or chapters.
- The phone page does not get the editor (its no-scrolling layout can't hold it).

## Anti-goals (a failure even if it works)

- The stream stops without the user having confirmed the warning, or fails to come back.
- The watchdog, an update or a settings save restarts the stream in the middle of a job (two
  users of the graphics chip), or a job runs while an update is installing.
- A recording that is waiting in the queue gets deleted by the normal clean-up before its job
  runs.
- Saved videos quietly fill the disk so the backup recording stops working without a word.

## Constraints

- Box: Celeron J4005, UHD 600 graphics, FFmpeg 7.1 (VA-API: `h264_vaapi`, `hevc_vaapi`,
  `scale_vaapi`, hardware H.264 decoding), data partition about 110 GB (a tenth always kept free).
- Recordings are fMP4 pieces in `/data/recordings/camera/`, named by start time
  (`YYYY-MM-DD_HH-MM-SS-ffffff.mp4`). MediaMTX deletes pieces older than `recording_keep_hours`
  itself (`recordDeleteAfter`), and `recordings.cleanup` deletes the oldest to keep space free.
- `ezcam-pipeline.service` is restarted by: the watchdog (stall, frame-rate and HEVC guards),
  settings saves (`apply.run_actions`), udev device events (`try-restart`, only when running),
  and the lip-sync test. All of these must leave it alone during a shrink job.
- Every change needs tests; the VM test must cover the stream stopping and coming back.

## Approaches considered

1. **A separate job service on the box (chosen by the user).** `ezcam-workspace.service` runs
   the queue; it stops the stream, runs FFmpeg on the graphics chip, and brings the stream back.
   The watchdog and the stream runner see a "workspace busy" mark and stand aside. Most robust:
   it survives page restarts, logs to the journal, and the stream comes back on every way out.
2. **Run FFmpeg from the status page process.** Simpler, but anything that restarts the page
   (saving settings) kills the job halfway, and the page would run heavy work. Rejected.
3. **Join only on the box, shrink on a computer (HandBrake).** Least box work, but the user has
   to download the big file and shrink it themselves. Kept only as the "Join only" preset.

## Design

### What the user sees (desktop, new Workspace tab)

```
Workspace
┌ Source ───────────────────────────────────────────┐
│ Stream: [ Dec 21, 16:33 – 20:41 (4 h 08 m, 33 GB) ▾ ] │
│ Trim:   start [00:00:00]  end [04:08:12]  = 4 h 08 m │
├ Settings ─────────────────────────────────────────┤
│ Preset:     [ Smaller ▾ ]   (Custom once you change any) │
│ Resolution: [ 1080p 60 fps (as recorded) ▾ ]         │
│ Quality:    Low ──────●──── High   6 Mbps ≈ 11 GB    │
│ [ ] Delete the original pieces when done            │
│                                  [ Add to queue ]   │
├ Queue ────────────────────────────────────────────┤
│ 1. Dec 21 stream · Smaller · ≈11 GB          [✕]   │
│ 2. Dec 20 stream · Archive · ≈2 GB           [✕]   │
│ [ Start queue ]  ≈ 2 h 30 m, the stream stops     │
├ Saved videos ─────────────────────────────────────┤
│ 2026-12-21_1633-2041_smaller.mp4  11.2 GB  [Download] [Delete] │
└───────────────────────────────────────────────────┘
```

- **Source.** A list of *streams*: runs of back-to-back pieces (the next piece starts within
  30 s of the previous one's last write). Each shows date, start–end, length and size. The piece
  being recorded right now is never offered.
- **Trim.** Start and end (hh:mm:ss) within the stream; defaults to all of it; the length is
  shown. Times are snapped to whole seconds; "Join only" cuts land on the nearest keyframe
  (the stream has one every second), which the page says.
- **Presets** fill the settings below; changing any setting shows **Custom**:

  | Preset | Resolution | Codec | Default quality | ≈ size for 4 h |
  |---|---|---|---|---|
  | Smaller | 1080p 60 fps (as recorded) | HEVC | 6 Mbps | 11 GB |
  | Archive | 720p 30 fps | HEVC | 2.5 Mbps | 4.5 GB |
  | Plays anywhere | 720p 30 fps | H.264 | 4 Mbps | 7 GB |
  | Join only | as recorded | (copied) | — | same as the pieces |

- **Resolution** is one menu that combines size and frame rate: 1080p 60 fps (as recorded),
  1080p 30 fps, 720p 30 fps, 480p 30 fps. Only sizes at or below the recording are offered.
  Hidden for Join only.
- **Quality** is a bitrate slider (Mbps) with the estimated file size shown live:
  1080p60 1–20, 1080p30 1–12, 720p30 0.5–8, 480p30 0.3–4. Hidden for Join only.
- **Codec** is part of the preset; Custom keeps the codec of the preset it started from, with a
  small HEVC / H.264 switch.
- **Delete the original pieces when done** (off by default): after a job succeeds, the pieces
  it used are deleted.
- **Queue.** Add, remove (while waiting), and **Start queue**. Start shows a confirm dialog:
  "The stream stops while videos are shrunk, about 2 h 30 m. Streamlabs or OBS will lose the
  picture and the backup recording pauses. The stream comes back by itself when the queue ends."
  When Streamlabs or OBS is connected right now, the dialog says so first. Each running job
  shows a progress bar, percent and time left; **Cancel** stops the job, deletes its partial file
  and brings the stream back. Finished and failed jobs stay listed until removed; a failed job
  shows FFmpeg's last error line.
- **Saved videos.** Name, size, preset, length; Download and Delete. Never deleted
  automatically.

### Everywhere else on the page

- While a shrink job runs, every page (desktop and phone) shows a banner on all tabs:
  "Stream off: shrinking videos (job 1 of 2, 40%, about 50 min left) [Cancel]". The phone
  page's Live screen shows the same line instead of the preview.
- **Recordings tab:** saved videos are listed at the top with a **Saved** badge naming the
  preset ("Saved · Smaller · 1080p60 HEVC"); pieces that went into a saved video carry
  "in <saved file name>".
- During a job: Install update, the lip-sync test, Restart stream and Go live (Twitch) are
  disabled with "Not while the workspace is shrinking videos". Saving settings works but does
  not restart the stream; the new settings apply when it comes back.
- **Storage meter** counts saved videos. When saved videos leave room for less than the
  `recording_keep_hours` the backup recording needs, the Recordings tab warns (it never deletes
  saved videos to make room).

### How it works

- **Queue file** `/data/workspace/queue.json` (jobs: id, source pieces, trim, preset and
  settings, output name, delete-originals, state waiting/running/done/failed/cancelled,
  progress, error). Written atomically by the page (add/remove/start/cancel requests) and by the
  job service (progress, results); a lock file serialises the two.
- **Queued pieces are protected** by hard-linking them into `/data/workspace/sources/<job id>/`
  when the job is added (same filesystem, no copy, no extra space at that moment). MediaMTX and
  `recordings.cleanup` may delete the originals by name; the links keep the data until the job is
  done or removed, then they are deleted. The storage meter counts linked data once.
- **`ezcam-workspace.service`** (started by the page's Start, or for Join-only jobs at once) runs
  `python3 -m ezcam.workspace`: for each waiting job in order:
  1. A shrink job writes the **busy mark** `/run/ezcam/workspace-busy.json` (job, started at),
     logs "Stream stopped for the workspace", and runs `systemctl stop ezcam-pipeline.service`.
     Join-only jobs skip this.
  2. Builds a concat list of the job's linked pieces and runs FFmpeg:
     - shrink: `-hwaccel vaapi -hwaccel_output_format vaapi -f concat -safe 0 -i list
       [-ss start -to end] -vf scale_vaapi=w=-2:h=<h>[,fps=30] -c:v hevc_vaapi|h264_vaapi
       -b:v/-maxrate/-bufsize <rate> -g <2 s> -c:a copy -movflags +faststart <tmp>`
     - join only: `-f concat -safe 0 -i list [-ss -to] -c copy -movflags +faststart <tmp>`
     with `-progress` to a pipe for percent and time left (from out_time against the trimmed
     length). Output goes to `/data/saved/<name>.mp4.part`, renamed when FFmpeg succeeds.
  3. Before starting a job, checks free space for its estimated size plus 10% and the tenth
     of the partition always kept free; if not, the job fails with "Not enough space".
  4. After the last shrink job (or a failure or cancel), removes the busy mark, runs
     `systemctl start ezcam-pipeline.service` and logs "Stream back after the workspace".
     This also runs in an `ExecStopPost` and at service start, so a crash or kill still brings
     the stream back.
- **Cancel**: the page asks the service to stop (SIGTERM to the service); FFmpeg is stopped,
  the `.part` file is deleted, the job is marked cancelled, the remaining jobs stay waiting, the
  stream comes back.
- **Box restart mid-queue**: the busy mark lives in `/run` and is gone; the stream starts as
  usual. At its next start the job service marks the interrupted job "interrupted" (partial
  file deleted) and does **not** continue on its own: the user presses Start again, because the
  stream only stops after a warning they confirmed.
- **Standing aside during a job** (busy mark present):
  - `runner.main` waits without opening the camera or the graphics chip (state
    "paused for the workspace") and starts once the mark is gone; so any restart attempt from
    udev, settings or the lip-sync path cannot take the graphics chip.
  - The watchdog's stall detector, frame-rate guard and HEVC guard do nothing, and the
    stability report does not count these stops as restarts or stutters.
  - `apply.run_actions` skips stream restarts (the stream picks up saved settings when it
    starts again).
  - Update install and the lip-sync test refuse with the message above; Start queue refuses
    while an update is installing.
- **Naming**: `<date>_<HHMM>-<HHMM>_<preset>.mp4` from the trimmed start and end; a number is
  added if the name exists.
- **Timeline lines**: "Workspace: <job> started (Smaller, 1080p60 HEVC, 6 Mbps)", "…done:
  <file> (11.2 GB, 1 h 52 m)", "…failed: <reason>", "…cancelled", "Stream stopped for the
  workspace", "Stream back after the workspace".

## Calls made by the designer (the user can change these)

- Presets and their default bitrates in the table above; audio is copied unchanged (no
  quality loss, no extra work).
- After a box restart the queue waits for the user instead of stopping the stream again.
- Saved videos are never deleted automatically; the page warns when they crowd out the
  backup recording.
- One job runs at a time; the order is the queue's order (no reordering beyond remove and
  re-add).
- The phone page shows the busy banner and progress only.
- Speeds are unknown until measured on the box; the time left comes from FFmpeg's progress, and
  the first estimate before a run uses a conservative guess (shrinking at 1.5× real time,
  joining at 20×), corrected after the first real job and saved for next time.

## Left to the builder

- Exact FFmpeg flags that the box's VA-API driver accepts for each preset (check with the
  box's FFmpeg 7.1 image), and whether `fps=30` runs on VA-API frames or needs to go before
  `hwupload` / after decoding.
- How the concat of fMP4 pieces behaves at piece boundaries (timestamps continuous, no
  audio gap); if not clean, use `-fflags +genpts` or the concat protocol instead.
- Page layout details within the existing card style; the busy banner placement.
- How the page signals the service (systemd units started by the page process, as other
  actions already do).
