# Knowing when she's live, live behaviours, and warning icons — design

Date: 2026-12-21
Status: Approved by the user (2026-12-21)

## Intent

Today the box treats "Streamlabs or OBS is reading the stream" as "streaming": it records then,
and the Twitch backup arms itself then. But Streamlabs reads the stream whether or not she is
broadcasting, so recordings pile up while Streamlabs merely sits open, and closing Streamlabs
after a stream looks like a crash to the backup. The user wants the box to know when she is
actually live, from **Twitch or Streamlabs (the user picks)**, and a **settings card to adjust
what the box does while she's live**. They also want **small warning icons next to every setting
or button that can disrupt the stream**, so nobody breaks a live stream from the page by
accident.

## Goals

- Live detection with a choice of source: **Off** (today's behaviour), **Twitch**, **Streamlabs**.
- A **When live** card (System tab) with the source, its setup, a status line, and switches:
  1. Record only while live (instead of whenever Streamlabs or OBS is reading).
  2. Show a LIVE badge with a timer on every page (desktop and phone).
  3. Ask "She's live. Are you sure?" before anything that disrupts the stream.
  4. Twitch backup only takes over if she was live when Streamlabs or OBS disappeared.
  5. Mark recordings made while live with a **Live** badge and keep them **N days** (default 7)
     instead of the usual `recording_keep_hours`.
  All switches default on; they only act when detection is on.
- A **warning icon** (⚠) next to every setting and button that can disrupt the stream, with a
  short explanation on hover or tap. The icons are derived from the same lists the box uses to
  decide what a change restarts, so they can't drift out of date.

## Non-goals

- No OBS integration (the user chose Twitch and Streamlabs).
- No control of Streamlabs (no starting or stopping her stream from the box); read-only status.
- No Twitch chat, titles, viewer counts or other Twitch data beyond live / not live.

## Anti-goals

- A detection failure (Twitch unreachable, wrong token, Streamlabs closed) changes nothing
  silently: the box falls back to today's behaviour and says so on the card.
- A secret (Twitch client secret, Streamlabs token) appears on the page, in logs or in the
  log download.
- A warning icon is missing from a setting that restarts the stream, or present on one that
  doesn't.

## Constraints

- **Twitch:** Helix `GET https://api.twitch.tv/helix/streams?user_login=<channel>` with an app
  access token (client credentials: `POST https://id.twitch.tv/oauth2/token` with client id,
  client secret, `grant_type=client_credentials`) and the `Client-Id` header. Live = a stream
  object in `data`; offline = empty `data`. The token is reused until it expires. Twitch
  reports a new stream up to about a minute late. The user makes a free app at dev.twitch.tv
  to get the client id and secret.
- **Streamlabs Desktop:** remote control over SockJS/websocket on port **59650** (path `/api`;
  raw websocket at `/api/websocket`), JSON-RPC 2.0. Auth: method `auth`,
  `params: {resource: "TcpServerService", args: [<token>]}`. Status: method `getModel`,
  `params: {resource: "StreamingService"}` → `streamingStatus` (`offline`, `starting`, `live`,
  `ending`, `reconnecting`); changes via the subscription `streamingStatusChange` on
  `StreamingService`. The user turns on Settings → Remote Control → "Allow third party
  connections" and copies the token. (Names confirmed from published Streamlabs client
  libraries; the docs site was not reachable from here: the builder verifies against a real
  Streamlabs Desktop.)
- The box finds Streamlabs' computer itself: it is the address reading the stream
  (`status.outside_readers()`). A manual address field covers setups where that guess is wrong.
- Python on the box has no websocket client: add Debian's `python3-websocket`
  (websocket-client) to the image, or implement the few frames needed; builder's call.
- Recordings: MediaMTX currently deletes pieces older than `recording_keep_hours` itself
  (`recordDeleteAfter`). Keeping live pieces longer means the box's own `recordings.cleanup`
  must do all age-based deletion (MediaMTX's set to off), with live pieces exempt for N days.
  This also has to respect the Workspace design's protected (hard-linked) pieces.
- Which settings disrupt what is defined in `apply.py` (`NETWORK_KEYS`, `PIPELINE_KEYS`,
  `STREAM_KEYS`); `MIC_KEYS` and `TWITCH_KEYS` apply without a restart.

## Approaches considered

- **Detection source:** Twitch API (works with any software, about a minute late, needs a
  Twitch developer app), Streamlabs remote control (instant, needs a token, Streamlabs only),
  OBS remote control (instant, OBS only). The user chose **Twitch and Streamlabs, user picks**.
- **Warning icons:** (a) derived from `apply.py`'s key lists and a small table of disruptive
  buttons, passed to the templates, with a test that every flagged setting on the page has an
  icon (chosen: one source of truth, can't drift); (b) hand-placed in each template (simple but
  drifts when settings are added). (a) is the designer's pick.

## Design

### When live card (System tab)

```
When live
┌──────────────────────────────────────────────────┐
│ Find out from: ( ) Off  (•) Twitch  ( ) Streamlabs  │
│   Twitch channel [ ________ ]                     │
│   Client ID [ ________ ]  Client secret [ ●●●●●● ]  │
│   How to get these (2 min on dev.twitch.tv) ▸     │
│   Status: Live for 1 h 12 m ✓                      │
│                                                  │
│ While she's live:                                │
│ [x] Record only while live                        │
│ [x] Show a LIVE badge and timer on every page      │
│ [x] Ask "She's live. Are you sure?" before anything  │
│     marked ⚠                                      │
│ [x] Twitch backup only takes over if she was live   │
│ [x] Mark live recordings and keep them [ 7 ] days   │
│                                          [ Save ] │
└──────────────────────────────────────────────────┘
```

- Streamlabs shows instead: **Token** [●●●●] and "Streamlabs computer: 192.168.1.20 (found
  automatically) [change]", plus "In Streamlabs: Settings → Remote Control → Allow third party
  connections, then copy the token".
- **Status line** (refreshed with the page): "Live for 1 h 12 m", "Not live", "Checking…", or a
  problem in plain words: "Twitch didn't accept the client ID or secret", "Can't reach Twitch",
  "Streamlabs isn't answering at 192.168.1.20 (is Remote Control on?)", "Streamlabs refused the
  token". While there's a problem the box acts as if detection were Off and the card says so.
- Secrets behave like the existing passwords: never sent back to the page (a "set" mark only),
  empty box keeps the saved one, masked in every log line.

### Settings (ezcam.conf and the page)

`live_detection` (`off`|`twitch`|`streamlabs`, default `off`), `twitch_channel`,
`twitch_client_id`, `twitch_client_secret`, `streamlabs_token`, `streamlabs_address` (empty =
automatic), `live_record_only`, `live_badge`, `live_confirm`, `live_backup_guard` (all `true`),
`live_keep_days` (1–90, default 7). None of these restart the stream.

### How the box knows

- A small part of the watchdog (it already runs every few seconds and owns recording and the
  Twitch backup) keeps `/run/ezcam/live.json`: `{live, since, source, problem}`.
  - Twitch: asks every 60 s (token cached until it expires; on 401 it gets a new one once).
  - Streamlabs: keeps one websocket open, authenticates, reads `getModel` once, then follows
    `streamingStatusChange`; `live` and `reconnecting` count as live. Reconnects with back-off
    (5 s → 60 s) when Streamlabs closes. Address: the manual one, else the first outside reader's
    address, else "waiting for Streamlabs to connect to the stream".
- Each live period is appended to `/data/live-periods.json` (start, end; open end while live),
  so recordings can be matched to live time after a restart. Kept 90 days.
- Timeline: "Live on Twitch", "No longer live (1 h 12 m)", "Live detection problem: …" (once
  per problem, not every check).

### What changes while live (each behind its switch)

1. **Record only while live:** with detection working, recording follows live instead of
   readers (`recording_mode` "streaming" becomes "while live"; "always" still means always).
   Twitch reports late, so the first minute of a Twitch-detected stream may be missing. The card
   always shows this (user's requirement), in two places while Twitch is chosen: next to the
   Twitch choice ("Twitch is checked about once a minute, so the box can learn you're live up to
   a minute late.") and under this switch ("The first minute of a stream may not be recorded.
   Streamlabs reports live instantly.").
2. **LIVE badge:** a red "LIVE 1:12:05" in the page header (desktop) and on the phone's Live
   screen, from `/api/status` (`live: {on, since, source}`).
3. **Are you sure?** While live, any save that changes a ⚠ setting, and any ⚠ button, first
   shows "She's live. This will <effect>. Continue?" with Cancel as the default. The page asks;
   the box also refuses the request unless it carries the confirmation, so a stale page can't
   skip it.
4. **Backup guard:** the Twitch backup only starts if she was live (by detection) at the moment
   Streamlabs or OBS disappeared; closing Streamlabs after ending the stream no longer triggers
   it. With detection off, today's rule (Streamlabs watched for 5 minutes) stays.
5. **Live recordings:** a piece that overlaps a live period gets a **Live** badge in the
   Recordings tab and is kept `live_keep_days` instead of `recording_keep_hours`. Space still
   wins: when the disk is short, the existing clean-up deletes the oldest pieces, live or not
   (it warns first in the Recordings tab when live pieces are what's left to delete). The
   Workspace's stream list marks live streams too.

### Warning icons

- Every setting in `NETWORK_KEYS`, `PIPELINE_KEYS` or `STREAM_KEYS` that appears on a page gets
  a ⚠ after its label. Every disruptive button gets one: Restart stream, Restart box, Install
  update, Go back to a version, Start queue (Workspace), Apply (lip-sync result), Use this camera
  (camera list), per-camera frame rate.
- **Hovering the icon shows a bubble next to it** (user's requirement) with a few sentences:
  what happens, for how long, and what to do. Keyboard focus shows it too, and on phones a tap
  opens it and a tap elsewhere closes it. The bubble stays inside the screen (flips to the other
  side near an edge) and never covers the field it explains. Texts:
  - pipeline keys: "Saving this restarts the stream. Streamlabs or OBS sees a few seconds without
    picture, then the stream comes back by itself. Best changed when she isn't live."
  - stream keys: "Saving this restarts the stream server. Streamlabs or OBS disconnects for a few
    seconds and reconnects by itself." `stream_password`, `stream_encryption`, `protocol` add:
    "The stream address or password changes too, so update it in Streamlabs or OBS."
  - network keys: "Saving this reconnects the box's WiFi. The box is off the network for about
    20 seconds, so the stream drops and comes back." `hostname` adds: "The box's name is part of
    the stream address, so update the address in Streamlabs or OBS."
  - Restart box / Install update / Go back: "The box restarts. The stream is off for about 30
    seconds, then comes back by itself."
  - Start queue: "The stream stops until the queue finishes. Streamlabs or OBS loses the picture
    and the backup recording pauses."
  - Use this camera / per-camera frame rate / Apply (lip-sync): the pipeline text.
- The map comes from Python (`apply.py`'s lists plus a small `DISRUPTIVE_BUTTONS` table) and is
  passed to the templates, so the icons and the "Are you sure?" check use one list. A test walks
  every page form and fails if a flagged setting lacks the icon or an unflagged one has it.

## Calls made by the designer (the user can change these)

- Twitch checked every 60 s; Streamlabs followed live with reconnects.
- `reconnecting` in Streamlabs counts as live (a WiFi blip shouldn't end a live period).
- While detection has a problem, the box behaves as if detection were Off.
- Live recordings kept 7 days by default; disk space can still force their deletion.
- The confirmation is enforced by the box, not only the page.
- One ⚠ icon style with a specific bubble text per setting, rather than several icon colours.

## Left to the builder

- Websocket client choice (Debian `python3-websocket` vs a minimal built-in client) and
  confirming the Streamlabs messages against a real Streamlabs Desktop (the user can test).
- Moving age-based deletion from MediaMTX to `recordings.cleanup` without a gap (old pieces
  are cleaned at the first run after the update).
- Exact placement of the LIVE badge within the existing headers.
