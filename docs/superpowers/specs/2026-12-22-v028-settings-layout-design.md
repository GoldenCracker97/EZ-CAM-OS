# v0.2.8: settings that are easy to find and change

Date: 2026-12-22. Status: Approved 2026-12-23, for v0.2.8 together with bug fixes. v0.2.9 and v0.3.0 are for bug fixes only.

## Why

The status page grew card by card. The Live tab works well, but settings are spread over three tabs, expert
options sit beside everyday ones, and the System tab is one long page (9 cards, 790 words, more than half of it
help text). The page is used by a streamer who isn't technical, often on a phone, sometimes minutes before going
live.

**Goals**
- Any setting is found in seconds, by topic or by searching for it.
- It is always clear what is changed but not saved, and what saving will do to the stream.
- Everyday settings are in front; expert ones are one press away.
- A new box shows what is still to do.

**Must not happen**
- A setting that existed in v0.2.7 can no longer be found.
- The stream restarts without the page having said so.
- Scrolling on the phone page (iPhone 16 baseline).

**Not part of this:** how the stream works, the settings file and its names, the setup-hotspot page, alerts.

## Approaches considered

1. **Only fix the faults.** Done in v0.2.7. System stays crowded.
2. **Reorganise by topic (picked).** One Settings tab, one place per topic, current values visible, search, one save bar.
3. **A Simple/Expert switch.** Less on screen, but settings seem to disappear, and help written for one mode is
   wrong in the other.

## The four tabs, the same on both pages

| Tab | What it is for | Holds |
|---|---|---|
| **Live** | Watching and controlling the stream | Preview, status, stream address, microphone (level, mute, gain), Be right back, Go live on Twitch, box health, setup checklist |
| **Recordings** | What is on the box | Recordings, clips, storage; on a computer also **Shrink and join** (today's Workspace) and saved videos |
| **Settings** | Everything that can be set | The nine topics below |
| **System** | The box itself | Update, restart, stability, logs |

The header stays: version, REC, stream state, LIVE, Stop stream.

## Settings: nine topics

Each topic shows its current values in its row ("12 Mbps, password on"), so many visits need no press at all.

| Topic | Up front | Under Advanced |
|---|---|---|
| **Camera and picture** | Camera; lighting presets; this camera's frame rate; brightness, contrast and the camera's other controls | Frame rate for cameras without their own |
| **Sound** | Microphone; gain; lip-sync test | Sound delay in milliseconds |
| **Stream** | Picture quality (bitrate); video format; stream password with *Make one for me*; encryption | Protocol; SRT delay |
| **Extras** | Second camera in a corner; logo; Be right back button, each with its options once turned on | none |
| **Recording** | On or off; when to record; only while live; hours to keep | Minutes per file; space limit; days to keep live recordings |
| **Twitch** | Stream key; mode; how the box finds out you're live, with its keys; LIVE badge; ask before disruptive changes while live | Bitrate; backup minutes; backup only if you were live; server |
| **WiFi** | Name; password | Country; band; security |
| **Passwords** | Page password; setup hotspot password; a link to the stream password | none |
| **This box** | Name; page theme; backup and restore; blank settings file | none |

- **Computer:** tabs, then the topic list with the search box, then the open topic. In *Camera and picture* the live
  preview sits beside the controls, so a change is seen while it is made; this also uses the empty space on wide screens.
- **Phone:** the topic list fills the screen; a topic opens full-screen with **Back**. Longer topics keep the page
  arrows. Nothing scrolls.
- **Advanced** is folded. It says when something inside isn't at its default ("Advanced, 1 changed").

## Saving

- One bar at the bottom of the screen appears as soon as something differs from what is saved: *"2 changes. Saving
  restarts the stream for a few seconds."* with **Discard** and **Save**. With only harmless changes it says just
  "2 changes".
- Changes stay while moving between topics and tabs. Closing the page with unsaved changes asks first.
- If saving fails, the bar stays, says why, and nothing typed is lost.
- While you're live, a disruptive save still asks "You're live…", as today.
- Camera and microphone choice now go through the bar too, because they restart the stream.
- What you adjust by eye or ear stays instant: picture controls, lighting presets, gain, mute, Be right back. Buttons
  that do one thing (*Make one for me*, uploads, restore) act at once and ask first where they do today.

## Warnings and help

- The ⚠ icons and their bubbles stay, on every setting that disrupts the stream.
- At most one short line of help under a setting, only where its name isn't enough. Longer explanations move behind
  **More about this**.

## Finding a setting

A search box above the topics looks through setting names, help lines and everyday words ("lip sync", "blurry",
"quality", "wifi 5 GHz"). A result shows its topic, opens it (and Advanced, if needed) and highlights the setting.

## Setup checklist

On the Live tab of a box that isn't finished: **camera found**, **on your network**, **stream opened in Streamlabs or
OBS**, **page password set**. Each is ticked by the box itself and links to where it is done. It goes away when all are
done, or with **Hide this**. While it shows, it replaces the yellow page-password bar.

## Keeping things working

- Old addresses and bookmarks (`#system/wifi`, `#camera/video`, …) open the setting's new place.
- Messages that say where a setting is ("under Camera, Video") are updated, and a test checks that each one names a
  topic that exists.
- The settings file, backups and update path don't change, so going back to v0.2.7 is safe.
- All themes, neutral wording, and 44-pixel buttons on the phone.

## Left to the builder

- Colours, spacing and exact wording, within the page's current look.
- How the box remembers that Streamlabs or OBS has connected once (a small file written by the watchdog). "Hide this" is
  kept in the browser.
- The extra search words for each setting.

## How we know it works

- Every setting of v0.2.7 appears exactly once on each page and can be found by searching for its name.
- Browser checks: the save bar (count, effect, discard, failed save, leaving the page, while live), search, Advanced, old
  addresses, the checklist, and every phone screen without scrolling at 393 x 659.
- The VM test saves settings as before, since the way the box stores them doesn't change.
- Before the release: ten everyday tasks tried on the real box, on a computer and an iPhone (change the microphone, set the
  stream password, keep recordings longer, and so on), each without help.

## When

In v0.2.8, after Christmas Eve, so that v0.2.9 and v0.3.0 can iron out what it brings.
