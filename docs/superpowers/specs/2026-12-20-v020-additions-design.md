# v0.2.0 additions — design

Date: 2026-12-20
Status: Proposed (asked for by the owner after testing v0.1.9); ships with the new desktop and
phone pages (`2026-12-20-status-page-layout-design.md`)

## 1. Camera list updates by itself

Why: plugging in a camera needed a page reload before it showed in the dropdown.
How: the page re-reads `/api/cameras` (and `/api/mics`) whenever the device list in
`/api/status` changes; `/api/status` gains `devices: {"cameras": [...], "mics": [...]}` (names
only). The pick-lists keep the current choice. No polling beyond the existing status call.

## 2. Picture-in-picture: both cameras on Status and Box health

Why: with a second camera only the main one was measured.
What the owner sees: on the Live tab, the Status and Box health cards list the second camera
next to the main one, with its own frames per second ("Second camera: 29.9 of 30 fps"), the
same way as the main camera. Nothing is drawn in the video itself.
How (measuring only): the second camera's branch in the filter graph gets
`metadata=mode=add:key=ezcam.pip:value=1,metadata=mode=print:key=ezcam.pip:file=udp\://127.0.0.1\:9994?pkt_size=64`
(metadata only: works on graphics-chip frames). The watchdog counts those packets every 5 s
as the second camera's frames per second, the way it counts mic levels. A shortfall is a
stutter warning naming that camera.

## 3. Frame rate per camera

Why: picture settings are already kept per camera; frame rate was one setting for all.
How: the per-camera store (`/data/camera-controls.json`, by camera key) also keeps
`framerate`. The Camera picture card gets "Frame rate for this camera" (Automatic, 24–60). The
stream uses that camera's frame rate if set, else the general setting. Lighting presets set the
frame rate for the current camera only. The general setting stays as the default for cameras
with none of their own.

## 4. WiFi band

Why: to force 5 GHz (or 2.4 GHz for range).
How: new setting `wifi_band` = `auto` (default) | `2.4` | `5`, in `ezcam.conf`, the System
tab's WiFi card and the example file. Applied as NetworkManager `802-11-wireless.band` (`bg` /
`a`; removed for auto) on the box's WiFi connection.

## 5. Go back to an older version

Why: to undo an update that misbehaves, or try an older release.
What the owner sees, on the Update card:
- "Go back to v0.1.9" when the previous version is still on the box (instant: no download).
- "Install an older version": a list of older releases from GitHub (with their files
  attached), and Install. Downloads and installs into the spare slot like an update.
- Both ask to confirm, say the stream stops for about a minute, and put a line on the
  timeline.

How it stays safe (the A/B rule: never remove the running version until the next one has
proved itself):
- The older version is started once with `bootctl set-oneshot` (its entry ID found with
  `bootctl list --json=short` by path). The running version's boot file stays.
- A persistent note on the data partition (`/data/update/going-back.json`: target and from)
  tells `bless` what is happening.
- If the older version comes up healthy (the existing health wait), `bless` removes the newer
  boot file(s), so normal starts boot the older version from then on, and clears the note.
- If it fails to start or is not healthy before the next restart, the one-shot is used up and
  the box starts the version it came from; `bless` there says "Going back to vX did not work;
  still on vY" on the timeline and clears the note.
- After going back, the Update card offers the newer release again as an update.
- Not offered while an install is running or the running version is still on trial.

## Checks

- Unit tests for each part (fakes for bootctl, lsblk, the GitHub API, NetworkManager).
- The VM test gains a step: after the self-update, go back to the previous version and check
  the box is running and has accepted it.
