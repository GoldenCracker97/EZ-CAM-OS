# v0.2.8 settings layout: plan

**Spec:** `docs/superpowers/specs/2026-12-22-v028-settings-layout-design.md`. Built in one go by one person, tests with each step.

**How it fits today's page:** a topic is a card (`templates/cards/<topic>.html`) on the new `settings` tab. `form.settings`,
`collect()` and `POST /api/settings` stay; only who presses Save changes.

- [x] **1. Places.** `TAB_CARDS`: live, recordings (+ workspace, saved on the desktop page), settings (camera, sound, stream, extras,
  recording, twitch, wifi, passwords, box), system (update, restart, stability, logs). Every setting once per page; old
  addresses (`#system/wifi`, `#camera/video`, `#workspace`, ...) open the new place.
- [x] **2. Topics.** List with current values; one topic open beside it (computer) or full-screen (phone). Advanced folded, with
  the number of settings not at their default. Long help behind "More about this". Preview beside the camera controls.
- [x] **3. Save bar.** Count, strongest effect, Discard, Save; over all topics; failed save keeps everything; asks before leaving.
  On the phone it takes the top bar's place, so the tabs and the kill switch stay in reach.
- [x] **4. Search** over names, help and everyday words.
- [x] **5. Setup checklist** on the Live tab. "Stream opened once" is `/data/viewer-seen`, written by the watchdog.
- [x] **6. Words.** Messages and docs name the new places; a test checks that every "under Settings, X" exists.
- [x] **7. Checks.** layout, warn, settings-save, password, live, view, monkey, screenshots; whole test suite as both users.
