# Status page layout: desktop and phone pages — design

Date: 2026-12-20
Status: Approved in conversation (desktop layout, phone layout, iPhone 16 baseline); part of v0.2.0

## Why

The owner found the page hard to use: "too much scrolling and empty space on the sides". The
page is capped at 1180 px wide and the Settings and System tabs stack everything in one
column. They could not find the recording retention setting, which exists. Settings are also
split from the things they control (the recordings list is on System, their settings on
Settings; Twitch's Go live is on Live, its settings on Settings).

## Goals

- Any setting is found in a couple of seconds, next to the thing it controls.
- Desktop: no empty side bars; far less scrolling.
- Phone: **no scrolling at all** on an iPhone 16 (Safari visible area 393×659 CSS px,
  Playwright's "iPhone 16" profile).
- A dedicated page for each kind of device, chosen automatically, with a way to switch.

## Non-goals / anti-goals

- No setting changes what it does; no new settings. Layout only (plus per-card Save).
- Content must not be duplicated between the two pages: a card is written once and used by
  both, so a new setting can never appear on one page and not the other.
- The setup page (hotspot) and the lip-sync page are left as they are.

## Approaches considered

1. Fill the width (fluid page, cards flow into columns). Smallest change.
2. Fill the width and regroup the tabs (Live / Camera / Recordings / System).
3. A side menu on wide screens.
4. One page that rearranges itself by screen width, versus dedicated pages by device.

The owner picked 1 + 2 + 3 together, and dedicated pages per device (4, the second half).

## Choosing the page

- The server picks from the browser's User-Agent: phones (`Mobi` / `iPhone` / `Android` with
  `Mobile`) get the phone page; everything else, tablets included, the desktop page.
- A link at the bottom ("Desktop view" / "Phone view") overrides it, kept in a cookie
  (`ezcam_view=phone|desktop`) for that browser.
- Same URL (`/`); same `/api/*`; one `app.js` for both, with small page-specific parts.

## Tabs and cards (both pages)

- **Live:** preview, status, stream address (RTSP/SRT), mic (level, gain, mute), Be right back,
  Twitch Go live, box health.
- **Camera:** camera and mic choice; picture controls and lighting presets; video (codec, frame
  rate, bitrate, protocol, sound delay and the lip-sync test link); picture extras (PiP, logo,
  BRB card).
- **Recordings:** space meter and estimated time, the file list with downloads, recording
  settings (on/off, when, keep the last N hours, file length, space cap).
- **System:** update, restart, WiFi, box (name, theme, WiFi country), passwords and
  encryption, Twitch settings, stability report, logs.

Each settings card has its own Save button that sends only that card's fields (the existing
`/api/settings` already takes a partial set). Twitch settings, picture extras and recording
collapse to one line when switched off.

## Desktop page

- Page fills the screen width (no 1180 px cap; side padding only).
- Wide screens (≥ 1100 px): a side menu on the left with the four tabs; under the open tab,
  its cards as links that scroll to them. Narrower: tabs across the top.
- Cards flow into as many columns as fit (about 22 rem each); the preview, the recordings list
  and the logs span two columns.

## Phone page (iPhone 16 baseline, no scrolling)

- Tab bar fixed at the bottom; a slim header at the top (name, version, live dot).
- Each tab is exactly one screen:
  - Live: preview, one status line, big Mute / BRB / Go live buttons, one line each for mic
    level and box health; the stream address as a tap-to-copy line.
  - Camera, Recordings, System: a grid of large tiles, one per card.
- Tapping a tile opens it full-screen with ‹ Back and Save at the top. Every such screen fits
  393×659; a card too big for one screen is split into two screens (the picture controls).
- Lists are paged, never scrolled: recordings 5 at a time with ‹ ›; logs offer only the
  download button on the phone.
- The keyboard covering the screen while typing is accepted (a phone limit).

## Left to the builder

- Exact tile labels and which fields go on a split second screen.
- How the shared cards are factored (Jinja includes or macros) and how the per-card Save
  collects its fields.

## Checks

- Tests: the right page per User-Agent and cookie; both pages carry every settings field;
  per-card Save posts only its fields.
- Screenshots with Playwright: phone page at the iPhone 16 profile, every tab and every opened
  tile, asserting the document does not scroll (scrollHeight ≤ viewport height); desktop at
  1366×768 and 1920×1080.
