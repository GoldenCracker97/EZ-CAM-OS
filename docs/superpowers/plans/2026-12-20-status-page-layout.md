# Desktop and Phone Status Pages Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the one status page with a full-width desktop page and a no-scroll phone page, chosen by device, built from the same cards, each settings card saving on its own.

**Architecture:** Every card becomes a Jinja partial in `templates/cards/`. `desktop.html` and `phone.html` extend `base.html` and include the same partials in different arrangements. `app.js` fills and saves settings generically from each form's own fields (no hard-coded field lists), so a new setting needs only a partial edit. The server picks the page from the User-Agent, overridable by a cookie.

**Tech Stack:** Flask/Jinja, vanilla JS, CSS grid; pytest; Playwright (Node) for layout checks.

**Spec:** `docs/superpowers/specs/2026-12-20-status-page-layout-design.md`

## Global Constraints

- Phone page: no document scroll at Playwright's "iPhone 16" profile (viewport 393×659).
- Same tabs on both pages, in this order: Live, Camera, Recordings, System.
- Tablets get the desktop page. Phone = UA contains `iPhone`, or `Android` together with `Mobile`, or `Mobi`.
- Cookie `ezcam_view` = `phone` | `desktop` overrides the UA; switch via `/view/phone` and `/view/desktop` (302 to `/`).
- No setting changes behaviour; `/api/*` unchanged. Setup page and `/sync` untouched.
- A setting's input appears exactly once per page.
- Each settings card sends only its own changed fields to `POST /api/settings`.

## Review Focus

1. Save before the status call has returned: must refuse ("haven't loaded yet"), never send blank defaults (an old bug, v0.1.4 review). Test in Task 1.
2. A password box left empty must not be sent; a "remove" tick sends `""`. Test in Task 1.
3. Saving one card while another card has unsaved edits: the other card's edits stay in its form and are not sent. Test in Task 1.
4. Unknown or garbage `ezcam_view` cookie value: falls back to the UA choice. Test in Task 2.
5. Phone screens with real-length content (5 recordings, all camera controls, 3 warnings) still fit 393×659. Test in Task 3.

---

### Task 1: Card partials, four tabs, per-card Save, full-width desktop page

**Files:**
- Create: `src/ezcam/web/templates/base.html`, `desktop.html`, `cards/*.html` (one per card below)
- Delete: `src/ezcam/web/templates/status.html`
- Modify: `src/ezcam/web/__init__.py` (render `desktop.html`), `src/ezcam/web/static/app.js`, `src/ezcam/web/static/style.css`
- Test: `tests/test_web.py`, `tests/ui/settings-save.js` (new)

**Interfaces:**
- Produces: card partials, each a `<section class="card" id="card-<name>" data-tab="<tab>" data-title="<Title>">`:
  - live: `preview`, `address`, `status`, `mic`, `brb`, `twitch-live`, `health`
  - camera: `devices` (camera/mic selects), `picture` (controls, presets), `video` (form), `extras` (form)
  - recordings: `storage` (meter + estimate + file list), `recording` (form)
  - system: `update`, `restart`, `wifi` (form), `box` (form: hostname, theme, wifi_country), `protection` (form + security notes), `twitch` (form), `stability`, `logs`
- Settings forms: `<form class="settings" data-card="<name>">` with its own `<button type="submit">Save</button>` and `<p class="hint save-result">`. Field markup rules the JS relies on:
  - plain fields: `name` = the setting key;
  - secrets: `data-secret` (sent only when non-empty; cleared after a save);
  - remove ticks: `data-clears="<key>"` (sends `<key>: ""`, wins over the secret box).
- `base.html` blocks: `body_class`, `nav`, `main`; it holds `<head>`, the theme attribute and `app.js`.
- `app.js`: `fillForms(settings: object)`, `collect(form: HTMLFormElement, was: object) -> object`, `showTab(name)` for `TABS = ["live","camera","recordings","system"]`.

- [ ] **Step 1: Write the failing tests** in `tests/test_web.py`:

```python
SETTING_INPUTS = ["wifi_ssid", "wifi_password", "wifi_country", "hostname", "theme", "video_codec",
                  "video_bitrate_mbps", "framerate", "protocol", "srt_latency_ms", "audio_delay_ms",
                  "pip_camera", "pip_corner", "pip_size_pct", "logo_enabled", "logo_corner", "logo_size_pct",
                  "brb_enabled", "twitch_mode", "twitch_stream_key", "twitch_bitrate_mbps",
                  "twitch_backup_minutes", "twitch_server", "recording", "recording_mode",
                  "recording_keep_hours", "recording_file_minutes", "recording_max_gb", "web_password",
                  "stream_password", "stream_encryption", "setup_hotspot_password"]

def test_desktop_page_has_four_tabs_and_every_setting_once(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).data.decode()
    for t in ("live", "camera", "recordings", "system"):
        assert f'id="tab-{t}"' in page and f'id="panel-{t}"' in page
    for name in SETTING_INPUTS:
        assert page.count(f'name="{name}"') == 1, name

def test_recording_settings_sit_with_the_recordings(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).data.decode()
    panel = page[page.index('id="panel-recordings"'):page.index('id="panel-system"')]
    assert 'id="recordings"' in panel and 'name="recording_keep_hours"' in panel

def test_each_settings_card_has_its_own_save(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).data.decode()
    assert page.count('class="settings"') == page.count('save-result') >= 7
```
Also update the existing page tests that look for `Settings` wording (`test_status_page_*`) to the new card ids.

- [ ] **Step 2: Run** `python3 -m pytest -q tests/test_web.py` — Expected: the three new tests FAIL.

- [ ] **Step 3: Split the template.** Move each block of `status.html` into its card partial unchanged except: the one big form becomes the per-card forms above; the Security notes move into `protection`; the recordings list and recording settings sit in the Recordings tab; Twitch's Go live card stays on Live, its settings go to System. Hints longer than one sentence get class `more` (the phone page hides them, Task 2). `desktop.html` puts each tab's partials in a `.panel.grid`.

- [ ] **Step 4: Desktop CSS.** `main` loses `max-width: 1180px` (keep padding). `.grid { grid-template-columns: repeat(auto-fill, minmax(22rem, 1fr)); }` with `#card-preview, #card-storage, #card-logs { grid-column: span 2 }` (1 column below 760 px). At ≥ 1100 px the `nav` becomes a fixed left side menu (12 rem) listing the four tabs; under the open tab, links to its cards (`href="#card-<name>"`, built in the template from each tab's list) that switch tab if needed and `scrollIntoView`.

- [ ] **Step 5: Generic JS.** Replace the hard-coded field lists in `refresh()` and the `submit` handler with `fillForms(settings)` (each `form.settings [name]` whose key is in `settings`: checkbox → `checked`, select missing the value → add `"<v> (not connected)"` option as today, else `value`) and `collect(form, loadedSettings)` (changed plain fields and checkboxes; secrets only when non-empty; `data-clears` ticks). One `submit` listener per `form.settings`; results go in that form's `.save-result`; reload after a save touching `web_password`, `stream_password` or `stream_encryption` as today. Keep the theme preview on change.

- [ ] **Step 6: Browser check** `tests/ui/settings-save.js` (Node + Playwright against `scratchpad/shot/serve.py`-style fake backend started by the script on port 8090, which records posted bodies). Assertions:
  - Save on `video` before `/api/status` answers → no POST, message contains "haven't loaded".
  - Change bitrate in `video` and hostname in `box`, Save `video` → body is exactly `{"video_bitrate_mbps":"20"}`; the hostname edit is still in its box.
  - `protection`: empty password boxes → nothing sent; tick "Remove the page password" → `{"web_password":""}`.
  Run: `node tests/ui/settings-save.js` — Expected: `ok` lines, exit 0.

- [ ] **Step 7: Run all tests**, as root and unprivileged:
`python3 -m pytest -q` and `PYTHONDONTWRITEBYTECODE=1 setpriv --reuid=65534 --regid=65534 --clear-groups env HOME=/tmp python3 -m pytest -q -p no:cacheprovider` — Expected: all pass.

- [ ] **Step 8: Commit** ("Status page: four tabs, per-card Save, full-width desktop layout").

### Task 2: Device choice and the phone page

**Files:**
- Create: `src/ezcam/web/templates/phone.html`
- Modify: `src/ezcam/web/__init__.py`, `app.js`, `style.css`, `base.html`
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: Task 1 partials, `TABS`, `showTab`.
- Produces: `page_view(user_agent: str, cookie: str | None) -> str` (`"phone"` | `"desktop"`) in `src/ezcam/web/__init__.py`; routes `GET /view/<kind>`; `<body data-view="phone|desktop">`; JS `openCard(name)` / `closeCard()`; `pager(listEl, perPage)`.

- [ ] **Step 1: Write the failing tests:**

```python
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1"
IPAD = "Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1"
PIXEL = "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"
TAB_ANDROID = "Mozilla/5.0 (Linux; Android 15; SM-X710) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"

def test_page_view_by_device_and_cookie():
    from ezcam.web import page_view
    assert page_view(IPHONE, None) == "phone" and page_view(PIXEL, None) == "phone"
    assert page_view(IPAD, None) == "desktop" and page_view(TAB_ANDROID, None) == "desktop"
    assert page_view(IPHONE, "desktop") == "desktop" and page_view(IPAD, "phone") == "phone"
    assert page_view(IPHONE, "garbage") == "phone" and page_view("", None) == "desktop"

def test_phone_gets_the_phone_page_with_every_setting_once(client):
    page = client.get("/", headers={"Host": "192.168.1.50", "User-Agent": IPHONE}).data.decode()
    assert 'data-view="phone"' in page and 'href="/view/desktop"' in page
    for name in SETTING_INPUTS:
        assert page.count(f'name="{name}"') == 1, name

def test_view_switch_sets_cookie_and_returns_home(client):
    r = client.get("/view/desktop", headers={"Host": "192.168.1.50"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/")
    assert "ezcam_view=desktop" in r.headers["Set-Cookie"]
    assert client.get("/view/tablet", headers={"Host": "192.168.1.50"}).status_code == 404
```

- [ ] **Step 2: Run** — Expected: FAIL (`page_view` not defined).

- [ ] **Step 3: Implement `page_view`** and the `/` choice (`desktop.html` or `phone.html`, same context), `/view/<kind>` (cookie `ezcam_view`, `max_age` one year, `samesite="Lax"`), and a "Phone view" / "Desktop view" link at the bottom of each page.

- [ ] **Step 4: Phone page.** Slim header (name, version, live pill); bottom tab bar (four tabs, fixed). Live tab: preview (16:9, full width), one status line (camera · resolution · Streamlabs), warnings collapsed to "⚠ N" that opens them as a card screen, Mute / BRB / Go live as big buttons, one-line mic meter, one-line health, address as tap-to-copy. Camera, Recordings and System tabs: a 2-column grid of tiles (`data-open="<card>"`) labelled from each partial's `data-title`. `openCard(name)` shows that card full-screen with a top bar "‹ Back · Title · Save" (Save submits the card's form; hidden for cards without one); hash `#<tab>/<card>`, so Back and the phone's back gesture both work.

- [ ] **Step 5: No-scroll rules (phone CSS/JS).** `body` height `100dvh`, `overflow: hidden`; screens use flex and fixed paddings. Hide `.hint.more`. `pager(listEl, perPage)` adds ‹ 1/3 › under a list: recordings 5 per page, camera controls 4 per page, stability rows fit as is. Logs card on the phone: download only (no viewer).

- [ ] **Step 6: Run all tests** (both ways, as in Task 1 Step 7) — Expected: pass.

- [ ] **Step 7: Commit** ("Status page: a dedicated phone page, chosen by device").

### Task 3: Layout checks and README pictures

**Files:**
- Create: `tests/ui/layout.js`
- Modify: `README.md` and its screenshots

**Interfaces:**
- Consumes: Task 2 routes and `data-open` tiles.

- [ ] **Step 1: Write `tests/ui/layout.js`** (Node + Playwright, same fake backend; sample data: 12 recordings, 14 camera controls, 3 warnings, Twitch and extras on). With `devices["iPhone 16"]`: for each tab, and each tile opened, assert `document.scrollingElement.scrollHeight <= innerHeight` and no element wider than the viewport; screenshot each to the scratchpad. Desktop at 1366×768 and 1920×1080: assert the side menu shows and the Live grid has ≥ 3 columns at 1920.

- [ ] **Step 2: Run** `node tests/ui/layout.js` — Expected: every screen `fits`, exit 0. Fix any screen that does not (split into a second screen or page it), rerun.

- [ ] **Step 3: README.** Replace the status page pictures with a desktop screenshot and a phone screenshot (sample data only; no real WiFi name); update the text naming tabs and where retention lives.

- [ ] **Step 4: Run all tests** (both ways) — Expected: pass.

- [ ] **Step 5: Commit** ("Status page: layout checks at iPhone 16 and desktop sizes; README pictures").
