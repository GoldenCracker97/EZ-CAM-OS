# Microphone chooser — implementation plan

**Goal:** a `mic` setting (`auto` | `none` | name) and a status-page dropdown, with Automatic unchanged.

**Spec:** `docs/superpowers/specs/2026-12-20-mic-chooser-design.md`

**Global constraints:** Automatic keeps its order (USB mic, selected webcam's mic, silent) and never picks Cam Link audio. Only USB audio devices are listed. Names match case-insensitively. Test first for every behaviour.

## Review focus

1. Chosen mic unplugged mid-stream: falls back to Automatic and reports it.
2. `mic = none` with a USB mic plugged in: silent audio.
3. Cam Link audio is listed and selectable, but Automatic still skips it.
4. A webcam mic chosen by name while a USB mic is plugged in: the webcam mic wins.
5. Old `ezcam.conf` files without a `mic` line behave as before.

## Tasks

1. **Config** (`src/ezcam/config.py`, `ezcam.conf.example`, `tests/test_config.py`): `Config.mic: str = "auto"`; `auto`/`none` normalised to lower case; rendered after `camera` with a comment; example regenerated.
2. **Devices** (`src/ezcam/devices.py`, `tests/test_devices.py`): `list_mics` includes Cam Link audio; `mic_kind(mic, cameras) -> "usb-mic" | "webcam-mic" | "camera-audio"`; `select_audio` (Automatic) skips `camera-audio`; `choose_audio(mics, camera, cameras, setting) -> tuple[AudioSource, bool]` (bool = chosen mic missing, Automatic used).
3. **Runner and status** (`runner.py`, `status.py`, `apply.py`, tests): runner uses `choose_audio(…, cfg.mic)`; pipeline state gains `audio_fallback` and `audio_setting`; labels "Camera audio: <name>" and "Microphone off (silent audio)"; `audio_fallback_note`; `mic` joins `PIPELINE_KEYS`.
4. **Web** (`web/__init__.py`, `web/system.py`, `status.html`, `app.js`, `tests/test_web.py`): `GET /api/mics` → `auto`, each mic `{name, kind}`, `none`; `mic` accepted by `/api/settings` and returned in `settings`; dropdown preselected like the camera one.
5. **Tidy and docs**: `SuccessExitStatus=255` on the pipeline unit; `moq: false` in `mediamtx.yml` (verify MediaMTX loads it); README and `docs/hardware-test.md` mention the chooser.
