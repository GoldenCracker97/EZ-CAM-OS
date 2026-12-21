# Live detection, live behaviours and warning icons Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The box learns when she is live (from Twitch or Streamlabs, the user picks), a When live card adjusts what changes while live, and ⚠ icons (with a server-enforced "Are you sure?" while live) mark everything that can disrupt the stream.

**Architecture:** `ezcam.live` holds the Twitch and Streamlabs checkers and a tracker that writes `/run/ezcam/live.json` and `/data/live-periods.json`; the watchdog runs it and uses it for recording, the Twitch backup and retention. `apply.py` becomes the one source for which settings disrupt what; the page renders icons and the confirmation from it.

**Tech Stack:** Python 3 stdlib (urllib for Twitch, a minimal RFC 6455 websocket client for Streamlabs), Flask, vanilla JS, pytest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-21-live-detection-design.md`

## Global Constraints

- Settings (exact names, defaults): `live_detection` `off` (`off|twitch|streamlabs`), `twitch_channel` "", `twitch_client_id` "", `twitch_client_secret` "", `streamlabs_token` "", `streamlabs_address` "" (empty = automatic), `live_record_only` true, `live_badge` true, `live_confirm` true, `live_backup_guard` true, `live_keep_days` 7 (1–90). None of them restart the stream.
- Secrets `twitch_client_secret`, `streamlabs_token`: never sent to the page (only `*_set` booleans), empty field keeps the saved value, masked in every log line and in the log download.
- Twitch: `POST https://id.twitch.tv/oauth2/token` (client_id, client_secret, grant_type=client_credentials); `GET https://api.twitch.tv/helix/streams?user_login=<channel>` with `Client-Id` and `Authorization: Bearer`; live = non-empty `data`; check every 60 s; on 401 get a new token once.
- Streamlabs: websocket `ws://<address>:59650/api/websocket`; auth `{"jsonrpc":"2.0","id":1,"method":"auth","params":{"resource":"TcpServerService","args":[token]}}`; status `{"jsonrpc":"2.0","id":2,"method":"getModel","params":{"resource":"StreamingService"}}` → `result.streamingStatus`; subscription `{"jsonrpc":"2.0","id":3,"method":"streamingStatusChange","params":{"resource":"StreamingService"}}`; `live` and `reconnecting` count as live; reconnect back-off 5 s doubling to 60 s.
- Warning icons show a **bubble next to the icon on hover** (and focus; tap on phones) with the spec's few-sentence texts, kept on screen and never covering its field.
- Required texts: next to the Twitch choice "Twitch is checked about once a minute, so the box can learn you're live up to a minute late."; under Record only while live (Twitch chosen) "The first minute of a stream may not be recorded. Streamlabs reports live instantly."; confirm "She's live. This will {effect}. Continue?"; icon notes exactly as the spec's "Warning icons" list.
- While detection has a problem the box behaves as if detection were Off, and the card says so.
- Every change: `python3 -m pytest -q` (root and unprivileged), `tests/ui/settings-save.js`, `tests/ui/layout.js`.

## Review Focus

1. **Twitch unreachable or keys wrong at boot**: recording and backup behave exactly as with detection Off, one timeline line per problem (not every minute). Test in Task 3 (`test_problem_logged_once_and_behaves_as_off`).
2. **Streamlabs closed mid-stream (websocket drops)**: the live period does not end on the drop alone; it ends when Streamlabs comes back reporting offline, or after 5 minutes without an answer. Test in Task 2 (`test_dropped_connection_keeps_live_for_five_minutes`).
3. **A stale page saving a ⚠ setting while live without the confirmation**: the box refuses (409, "She's live: confirm first"). Test in Task 7 (`test_disruptive_save_refused_while_live_without_confirm`).
4. **Box restarts during a live stream**: the open live period in `/data/live-periods.json` is closed at the restart time and a new one opens when detection reports live again; pieces from both are kept as live. Test in Task 3 (`test_open_period_closed_after_restart`).
5. **A setting added later to `PIPELINE_KEYS` without an icon on the page**: the template test fails. Test in Task 7 (`test_every_disruptive_setting_has_an_icon`).

---

### Task 1: Live settings

**Files:**
- Modify: `src/ezcam/config.py` (fields, parsing, `VERBATIM_KEYS` += the two secrets, `to_text`, `blank_text` comments), `src/ezcam/web/__init__.py` (`SETTINGS_KEYS`, `BOOL_KEYS`, `/api/status` `settings` with `twitch_client_secret_set`, `streamlabs_token_set`), log masking where existing secrets are masked (`src/ezcam/report.py`, `src/ezcam/hwreport.py`, `src/ezcam/logstore.py` — follow how `stream_password` is masked), `src/ezcam/ezcam.conf.example`
- Test: `tests/test_config.py`, `tests/test_web.py`, `tests/test_report.py`

**Interfaces:**
- Produces: `Config` fields as in Global Constraints.

- [ ] **Step 1: Write the failing tests** — `test_live_settings_defaults_and_validation` (defaults; `live_detection = obs` → warning "must be off, twitch or streamlabs"; `live_keep_days = 91` → warning, default kept; `twitch_channel` must match `^[A-Za-z0-9_]{1,25}$`); `test_live_secrets_never_reach_the_page` (`/api/status` has `twitch_client_secret_set: true` and no secret value; saving `{"twitch_client_secret": ""}` keeps the saved one); `test_live_secrets_masked_in_log_download`.
- [ ] **Step 2: Run** — fail.
- [ ] **Step 3: Implement** following the existing patterns for `twitch_stream_key` and `stream_password`.
- [ ] **Step 4: Run** `python3 -m pytest -q` — pass.
- [ ] **Step 5: Commit** — "Settings for live detection".

### Task 2: Checkers (Twitch, Streamlabs) and a minimal websocket client

**Files:**
- Create: `src/ezcam/wsclient.py`, `src/ezcam/live.py`
- Test: `tests/test_live.py`, `tests/test_wsclient.py`

**Interfaces:**
- Produces:
  - `wsclient.connect(host: str, port: int, path: str, timeout: float) -> WebSocket` with `send_text(s: str)`, `recv_text(timeout: float) -> str | None` (None on timeout; raises `ConnectionError` on close), `close()`. Client frames masked; handles text, ping→pong, close; no extensions.
  - `TwitchLive(client_id, client_secret, channel, http=urllib_http)` with `check(now: float) -> tuple[bool | None, str | None]` (live or None when unknown, problem text or None); `http(method, url, headers, body) -> (status, json)`.
  - `StreamlabsLive(address_fn: Callable[[], str | None], token: str, connect=wsclient.connect)` with `start()` (daemon thread), `state(now: float) -> tuple[bool | None, str | None]`, `stop()`. `address_fn` returns the manual address or the first outside reader's address.
  - Problem texts (exact): "Twitch didn't accept the client ID or secret", "Can't reach Twitch", "No Twitch channel set", "Streamlabs isn't answering at {address} (is Remote Control on?)", "Streamlabs refused the token", "Waiting for Streamlabs to connect to the stream".

- [ ] **Step 1: Write the failing tests**
  - `test_twitch_live_and_offline` (fake http: token then `{"data": [{"type": "live"}]}` → `(True, None)`; `{"data": []}` → `(False, None)`), `test_twitch_reuses_token_and_renews_once_on_401`, `test_twitch_bad_keys_and_unreachable` (exact problem texts).
  - `test_wsclient_round_trip` against a tiny local server thread (stdlib `socket` + handshake) that echoes a text frame and sends a ping.
  - `test_streamlabs_follows_status_changes` (fake socket feeding auth ok, model `offline`, then event `live`, then `ending`; assert `state()` goes `False → True → False`), `test_streamlabs_reconnecting_counts_as_live`, `test_streamlabs_refused_token`, `test_dropped_connection_keeps_live_for_five_minutes` (after `live`, the connection raises; `state(now+299)` → `True`, `state(now+301)` → `None` with the "isn't answering" problem).
- [ ] **Step 2: Run** — fail.
- [ ] **Step 3: Implement.** Streamlabs event messages arrive as `{"jsonrpc":"2.0","result":{"_type":"EVENT","resourceId":"StreamingService.streamingStatusChange","data":"<status>"}}`; accept the status from either `result.streamingStatus` (model) or `result.data` (event).
- [ ] **Step 4: Run** `python3 -m pytest -q` — pass.
- [ ] **Step 5: Commit** — "Live checkers: Twitch API and Streamlabs remote control".

### Task 3: Live tracker and live periods

**Files:**
- Modify: `src/ezcam/live.py` (`LiveTracker`), `src/ezcam/paths.py` (`LIVE_STATE = RUN_DIR / "live.json"`, `LIVE_PERIODS = SAVED_CONFIG.parent / "live-periods.json"`), `tests/conftest.py` (redirect both)
- Test: `tests/test_live.py`

**Interfaces:**
- Produces: `LiveTracker(state_path, periods_path)` with `update(now: float, cfg: Config, live: bool | None, problem: str | None) -> list[tuple[str, str]]` (timeline lines with levels) and `live_now() -> bool | None` (None = unknown/off → act as Off); writes `{"on", "since", "source", "problem"}`; `load_periods(path) -> list[tuple[float, float | None]]`; `overlaps_live(start: float, end: float, periods) -> bool`; periods older than 90 days dropped. Lines: "Live on Twitch" / "Live on Streamlabs", "No longer live ({duration})", "Live detection problem: {problem}".

- [ ] **Step 1: Write the failing tests** — `test_tracker_lines_and_periods`, `test_problem_logged_once_and_behaves_as_off` (same problem three times → one line, `live_now()` None), `test_open_period_closed_after_restart` (a new tracker finding an open period closes it at its start time), `test_overlaps_live`.
- [ ] **Step 2: Run** — fail. **Step 3: Implement.** **Step 4: Run** — pass.
- [ ] **Step 5: Commit** — "Live tracker and live periods".

### Task 4: Watchdog uses live: recording and Twitch backup

**Files:**
- Modify: `src/ezcam/watchdog.py` (create the checker for `cfg.live_detection`, recreate it when the source or its settings change; call the tracker each pass), `src/ezcam/recordings.py` (`want_recording(cfg, viewer, data_ok, live=None)`), `src/ezcam/twitch.py` (`TwitchControl.decide(now, cfg, viewer, streaming, live=None)`), `src/ezcam/watchdog.py` `RecordingControl.update(..., live=None)` and its stop line
- Test: `tests/test_recordings.py`, `tests/test_twitch.py`, `tests/test_watchdog.py`

**Interfaces:**
- Produces: with `live_detection != "off"`, `live_record_only` and `live` not None, recording (mode "streaming") follows `live`; stop line "Recording stopped: no longer live". With `live_backup_guard` and `live` not None, a backup only arms if `live` was True when the viewer disappeared. `live is None` → today's behaviour.

- [ ] **Step 1: Write the failing tests** — `test_records_only_while_live`, `test_unknown_live_falls_back_to_viewers`, `test_backup_needs_live_when_streamlabs_left`, `test_backup_unchanged_with_detection_off`.
- [ ] **Step 2–4:** run (fail), implement, run (pass).
- [ ] **Step 5: Commit** — "Recording and Twitch backup follow live status".

### Task 5: Retention: live pieces kept longer, deletion moves to the box

**Files:**
- Modify: `src/ezcam/mediamtx.py` (`recordDeleteAfter: 0s`), `src/ezcam/recordings.py` (`cleanup(..., live_periods=(), live_keep_days=0)`; `list_recordings` items gain `"live": bool`), `src/ezcam/watchdog.py` (pass periods and `live_keep_days` when detection is on)
- Test: `tests/test_recordings.py`, `tests/test_mediamtx.py`

**Interfaces:**
- Produces: age deletion: a piece overlapping a live period is deleted after `live_keep_days` days, others after `recording_keep_hours`; the space rule still deletes the oldest pieces (live or not) when free space is short, logging "Recordings: deleted {n} live recordings to keep space free" when any deleted piece was live.

- [ ] **Step 1: Write the failing tests** — `test_live_pieces_kept_days_not_hours`, `test_space_still_wins_over_live`, `test_mediamtx_no_longer_deletes_recordings_itself` (`"recordDeleteAfter: 0s"` in the rendered config with recording on).
- [ ] **Step 2–4:** run (fail), implement, run (pass).
- [ ] **Step 5: Commit** — "Recordings: the box does the age deletion; live recordings kept longer".

### Task 6: When live card, LIVE badge, Live badges

**Files:**
- Create: `src/ezcam/web/templates/cards/live.html`
- Modify: `src/ezcam/web/__init__.py` (`TAB_CARDS["system"]` adds `"live"` after `"twitch"`; `CARD_TITLES["live"] = "When live"`; `/api/status` gains `"live": {"on", "since", "source", "problem"}` from `LIVE_STATE`), `src/ezcam/web/templates/base.html` (`<span id="live_badge" class="pill pill-live" hidden>`), phone Live screen, `src/ezcam/web/static/app.js`, `src/ezcam/web/static/style.css`, `tests/ui/sample_server.py`, `README.md`
- Test: `tests/test_web.py`, `tests/ui/settings-save.js` (add the card's form)

- [ ] **Step 1: Write the failing tests** — `test_when_live_card_shows_the_required_twitch_notes` (both exact texts present when Twitch is chosen); `test_status_reports_live`; UI: the source radio shows only that source's fields; the LIVE badge reads "LIVE 1:12:05" from a sample `since`; recordings with `live: true` show a **Live** badge, and the Workspace's stream list marks streams containing live pieces with the same badge (`/api/workspace` streams gain `"live": bool`); the Streamlabs address line reads "Streamlabs computer: 192.168.1.20 (found automatically)".
- [ ] **Step 2–4:** run (fail), implement per the spec's card sketch, run all checks (pass).
- [ ] **Step 5: Commit** — "When live card and LIVE badges".

### Task 7: Warning icons and the live confirmation

**Files:**
- Modify: `src/ezcam/apply.py` (`DISRUPTION_NOTES`, `disruption(key: str) -> str | None`, `DISRUPTIVE_BUTTONS: dict[str, str]`), `src/ezcam/web/__init__.py` (Jinja global `warn(key)` returning the icon markup or "", used after each label; `live_confirm_needed(keys_or_action) -> Response | None` used by `/api/settings`, reboot, update install, go-back, workspace start, sync apply, camera choice, per-camera frame rate), every settings card template, `src/ezcam/web/static/app.js` (`confirmLive(effect)` before posting; adds `"confirm_live": true`), `src/ezcam/web/static/style.css` (`.warn`)
- Test: `tests/test_web.py`, `tests/test_apply.py`

**Interfaces:**
- Produces: icon markup `<span class="warn" tabindex="0" aria-describedby="warn-{key}">⚠<span class="bubble" role="tooltip" id="warn-{key}">{note}</span></span>` (CSS shows `.bubble` on `:hover` and `:focus-within`; `app.js` toggles a `.open` class on tap and closes it on a tap elsewhere, and flips the bubble with a `.left` class when it would leave the screen); `disruption()` notes exactly as the spec (pipeline, stream with the address/password addition for `stream_password`, `stream_encryption`, `protocol`; network with the `hostname` addition); `DISRUPTIVE_BUTTONS` keys `reboot`, `update`, `go_back`, `workspace_start`, `sync_apply`, `use_camera`, `camera_framerate`, `restart_stream`. While live (`live.on` and `cfg.live_confirm`), a request touching any of these without `"confirm_live": true` gets 409 `{"ok": false, "error": "She's live: confirm first", "confirm": "<effect>"}`.

- [ ] **Step 1: Write the failing tests**
  - `test_every_disruptive_setting_has_an_icon` — render the desktop and phone pages; for every `<input|select name=X>` with X in `NETWORK_KEYS | PIPELINE_KEYS | STREAM_KEYS`, its label contains `class="warn"`; for every other named field, it doesn't.
  - `test_icon_notes_match_the_design` — `disruption("hostname")` ends with "The box's name is part of the stream address, so update the address in Streamlabs or OBS."; `disruption("video_bitrate_mbps")` starts with "Saving this restarts the stream."; `disruption("mic_gain_db") is None`.
  - UI check (add to `tests/ui/layout.js` or a new `tests/ui/warn.js`): hovering the icon next to the video bitrate shows a visible bubble whose text starts "Saving this restarts the stream."; the bubble's box lies inside the viewport at 1280 px and at the phone size, and does not overlap the bitrate input; on the phone size a tap opens it and a tap on the page body closes it.
  - `test_disruptive_save_refused_while_live_without_confirm` and `test_confirmed_save_goes_through_while_live`; `test_no_confirmation_needed_when_not_live_or_switched_off`.
- [ ] **Step 2–4:** run (fail), implement, run all checks (pass).
- [ ] **Step 5: Commit** — "⚠ icons on disruptive settings; the box asks for confirmation while live".

### Task 8: Docs and VM test

**Files:**
- Modify: `README.md` ("When live" section: both sources and their setup steps — Twitch: dev.twitch.tv → Applications → Register, OAuth redirect `http://localhost`, category Other, copy Client ID and a New Secret; Streamlabs: Settings → Remote Control → Allow third party connections, copy the token — the Twitch delay note, the five switches; the ⚠ icon meaning), `tests/vm/smoke.sh`

- [ ] **Step 1: VM test** — with detection Off (default), fetch the status page and assert it contains `class="warn"` next to `video_bitrate_mbps` and none next to `mic_gain_db`; save `live_detection = twitch` with a fake channel and keys, wait 90 s, assert the When live status reads a Twitch problem (the VM has no internet: "Can't reach Twitch") and recording still follows Streamlabs (the 15-minute soak viewer kept recording on).
- [ ] **Step 2:** `bash -n tests/vm/smoke.sh` — ok.
- [ ] **Step 3: Commit** — "Docs and VM test for live detection".
