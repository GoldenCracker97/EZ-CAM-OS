# EZ-RTSP-OS

Turn a small mini PC into a plug-and-play **camera-to-network box** for live streaming. Plug in a camera and a mic, power it on, and Streamlabs or OBS on your streaming computer picks up the picture and sound over your WiFi.

```
Canon T7 ──HDMI──▶ Cam Link 4K ──USB──▶ mini PC ──WiFi──▶ Streamlabs / OBS ──▶ Twitch
          (or a USB webcam)  USB mic ──▶ ┘
```

No screen or keyboard on the box after the one-time install. Settings come from one file on a USB stick, or from the box's web page.

<p>
  <img src="docs/images/status-page.png" alt="The desktop status page: a side menu with Live, Camera, Recordings and System; the Live tab shows the preview, status, stream addresses, microphone and Twitch cards in columns" width="760">
</p>
<p>
  <img src="docs/images/status-page-camera.png" alt="The Camera tab on the desktop page: camera and microphone choice, video settings, picture controls and extras, each card with its own Save" width="500" align="top">
  <img src="docs/images/status-page-phone.png" alt="The phone page's Live screen: preview, status line, big Mute and Go live buttons, the mic meter and tiles, with tabs at the bottom" width="120" align="top">
  <img src="docs/images/status-page-phone-card.png" alt="A card opened full-screen on the phone page: the Video settings with Back and Save at the top" width="120" align="top">
</p>

*The status page on a computer and on a phone (sample data). Each device gets its own page; a link at the bottom switches.*

## Contents

- [Features](#features)
- [Quick start](#quick-start)
- [Hardware](#hardware)
- [Install](#install): [flash](#1-flash-the-installer) · [install](#2-install-one-time-with-a-screen) · [settings](#3-make-your-settings-stick) · [plug in](#4-plug-in-and-go) · [Streamlabs and OBS](#5-add-it-to-streamlabs-or-obs)
- [Everyday use](#everyday-use): [changing settings](#changing-settings) · [camera](#choosing-the-camera) · [microphone](#choosing-the-microphone) · [sound in sync](#sound-and-picture-in-sync) · [camera picture](#camera-picture-and-lighting-presets) · [recordings](#backup-recordings) · [workspace](#workspace-shrink-and-join-recordings) · [picture extras](#picture-extras) · [straight to Twitch](#straight-to-twitch) · [when you're live](#when-youre-live) · [the status page](#the-status-page)
- [Built for stable streaming](#built-for-stable-streaming)
- [Security](#security)
- [If the box can't join your WiFi](#if-the-box-cant-join-your-wifi)
- [Updating](#updating)
- [Camera tips](#camera-tips)
- [Troubleshooting](#troubleshooting)
- [Settings reference](#settings-reference)
- [For developers](#for-developers)

---

## Features

- **Plug and play.** Power on and it streams; it starts by itself after a power cut.
- **Any common camera.** A DSLR or camcorder through an HDMI capture device (Elgato Cam Link 4K or a cheap capture stick), or a USB webcam. Picks the best one by itself.
- **Picture and sound in one stream.** A USB mic, the webcam's mic, or the camera's own sound over HDMI.
- **Hardware video encoding** on the PC's Intel or AMD graphics chip, up to 1080p at 60 fps.
- **Settings from a USB stick, an SD card or the web page.** The box remembers them until you change them, and blanks the file on the stick afterwards so your WiFi password doesn't stay there.
- **RTSP or SRT.** SRT copes better with WiFi dips.
- **H.264 or HEVC.** HEVC gives a better picture at the same bitrate.
- **A status page** at `http://ezcam.local` with a live preview (with sound), box health, a stability report, settings, updates and logs. Separate layouts for computers and phones.
- **Optional passwords and encryption** for the stream and the page. **Make one for me** creates a strong stream password, and **Copy** puts it into the address for Streamlabs or OBS.
- **WPA2 and WPA3 WiFi**, 2.4 or 5 GHz, or a network cable.
- **Updates itself** from this project's releases, falls back by itself if an update doesn't start, and can go back to any older version.
- **Logs that survive restarts**, with a plain-language timeline of what happened.
- **Backup recording** of the last 8 hours on the box's drive, in 4-hour files, with a space meter and downloads.
- **A Workspace** to shrink and join recordings into one file each, with presets, a quality slider, trimming and a queue.
- **Microphone level, gain and mute** on the page, live, without restarting the stream.
- **Camera picture controls** (brightness, gain, white balance, exposure, focus, zoom) and **lighting presets**.
- **A lip-sync test** with your phone, which sets the sound delay for you.
- **Picture extras:** a second camera in a corner, your logo, and a **Be right back** card at the press of a button.
- **Straight to Twitch** from the box, by hand or as an automatic backup if your streaming PC drops out.
- **Knows when you're live** (from Twitch or Streamlabs): records only then, shows a LIVE badge, keeps live recordings longer, and asks before anything that would interrupt the stream.
- **⚠ next to every setting that interrupts the stream**, with a bubble that explains what happens.

Everything beyond streaming is optional and can be switched off on the status page.

## Quick start

1. Flash `ezcam-installer-<version>.iso` from [Releases](../../releases) to a USB stick and boot the mini PC from it once (it erases the PC's drive).
2. Put `ezcam.conf` (also on Releases) on a second stick, with your WiFi name and password filled in.
3. Plug the camera, the mic and that stick into the box, and power it on.
4. In Streamlabs or OBS, add a **Media Source** with the address shown on `http://ezcam.local`.

The full steps, with the BIOS settings to change, are under [Install](#install).

---

## Hardware

**You need:**

- A **mini PC with an Intel or AMD graphics chip** and a drive inside, that boots in **UEFI** mode. The graphics chip encodes the video; without one the box only runs in a slow, flagged emergency mode.
- A **camera**: a camera with HDMI out plus a USB HDMI capture device, or a USB webcam.
- Optional: a **USB microphone**. The PC's own headphone/mic jack is never used.
- **Two USB sticks** (or one used twice): one for the installer (4 GB or more), one for the settings file. An SD card works for the settings file too.
- A screen and keyboard **for the one-time install only**.

> ⚠️ **Installing erases the PC's internal drive completely**, including Windows.

**Tested hardware.** Any PC that meets the list above should work. The table shows what it has been tested on so far, as examples rather than requirements:

| Part | Status |
|---|---|
| Beelink BOXNUC7CJYH1 (Intel NUC7CJYH: Celeron J4005, UHD 600, WiFi 9462, SD slot) | ✅ Tested on real hardware: the main test box |
| Other Intel mini PCs with built-in graphics (about 2015 or newer) | Should work |
| AMD mini PCs (Ryzen with Radeon graphics) | Should work; not yet tested |
| PCs with only an NVIDIA graphics card, or no graphics chip | ⚠️ Emergency mode only (processor encoding, 30 fps at most) |
| PCs that only boot in legacy BIOS mode | ❌ Not supported: the system needs UEFI |
| Elgato Cam Link 4K | ✅ Tested: the main test capture device |
| Cheap USB HDMI capture sticks (MacroSilicon MS2109 / MS2130) | Should work; chosen like the Cam Link |
| Logitech C920 webcam | ✅ Tested |
| Logitech BRIO webcam | ✅ Tested. 1080p at 30 fps is light on the processor; 60 fps uses the graphics chip's JPEG decoding. Its built-in mic was not offered to the box in testing |
| Audio-Technica AT2020USB+ microphone | ✅ Tested |
| Other USB microphones that work without drivers on a PC or Mac | Should work |
| Canon EOS Rebel T7 (through the Cam Link 4K) | ✅ Tested; see [Camera tips](#camera-tips) |

If you try other hardware, the **Download logs** file on the status page lists every connected device and the driver it got: please attach it to an issue.

---

## Install

### 1. Flash the installer

1. Download `ezcam-installer-<version>.iso` from the [Releases](../../releases) page.
2. Write it to a USB stick (4 GB or bigger). Everything on the stick will be erased.
   - **Windows:** [Rufus](https://rufus.ie). Pick the stick, pick the `.iso`, click **Start**. If Rufus asks about "ISOHybrid", choose **Write in DD Image mode**.
   - **Mac / Windows / Linux:** [balenaEtcher](https://etcher.balena.io). Flash from file, select the stick, then click **Flash**.
   - **Linux:** GNOME Disks → select the stick → ⋮ menu → **Restore Disk Image…**. Or from a terminal (replace `sdX` with your stick; check with `lsblk` first):

     ```bash
     sudo dd if=ezcam-installer-<version>.iso of=/dev/sdX bs=4M status=progress conv=fsync
     ```

### 2. Install (one time, with a screen)

1. Connect a screen and keyboard to the Beelink and turn it on. Press **F2** (or **Del**) to open the BIOS settings.
2. Change these three settings, then save and exit:
   - **Boot order:** internal drive first.
   - **After power loss** (sometimes "Restore on AC power loss"): **Power On**. The box then starts by itself whenever it gets power.
   - **Secure Boot:** **Disabled**.
3. Plug in the installer stick. Turn the box on and press **F10** (or **F7** / **F12**; it depends on the model) for the boot menu. Choose the USB stick.
4. The installer starts on its own and shows its progress. It asks no questions. After a few minutes it says **"Done. Remove the USB stick, then power the box back on."** and switches off.
5. Remove the installer stick. You can unplug the screen and keyboard now. You won't need them again.
6. Optional, for a quicker start: back in the BIOS, turn on **Fast Boot** (it skips the BIOS's own hardware scan,
   a few seconds). Do this only after installing: with Fast Boot on, some BIOSes skip USB sticks at power-on, so
   turn it off again before booting an installer stick. Settings sticks still work, since the box itself reads them.

### 3. Make your settings stick

1. Download **`ezcam.conf`** from the [Releases](../../releases) page, next to the installer. (It's also on the status page later, and in the source as [`ezcam.conf.example`](src/ezcam/ezcam.conf.example).)
2. Save it on any USB stick or SD card as **`ezcam.conf`**. FAT32, exFAT and NTFS all work. Put it in the top folder, not inside a folder.
3. Open it in any text editor (Notepad is fine) and fill in your WiFi:

   ```
   wifi_ssid = YourWiFiName
   wifi_password = YourWiFiPassword
   ```

   Everything else is optional: remove the `#` in front of a setting to change it. Your WiFi name and password are used exactly as written, including spaces and symbols.

   Once the box has saved your settings, it replaces the file on the stick with a blank one, so your WiFi password doesn't stay on the stick. That's expected; the box keeps the settings.

> Windows tip: if Notepad saves it as `ezcam.conf.txt`, that's fine; the box reads that too.

### 4. Plug in and go

1. Plug the camera (or capture device), the mic and your settings stick into the box.
2. Turn the camera on and plug in the box's power.
3. About a minute later the box is on your WiFi and streaming. Open **http://ezcam.local** on any computer or phone on the same WiFi: the status page shows a live preview and the exact stream address to use. The preview starts muted; press its speaker to hear the microphone.

The box remembers its settings, so you can take the settings stick out once it's running. It keeps them through restarts until you plug in a stick with a new `ezcam.conf`.

### 5. Add it to Streamlabs or OBS

1. Add a source: **Media Source**.
2. Untick **Local File**.
3. **Input:** the stream address from the status page's **Live** tab. It depends on your security settings:

   | Security settings | Address |
   |---|---|
   | none (default) | `rtsp://ezcam.local:8554/camera` |
   | `stream_password` | `rtsp://ezcam:PASSWORD@ezcam.local:8554/camera` |
   | `stream_encryption` | `rtsps://ezcam.local:8322/camera` |
   | both | `rtsps://ezcam:PASSWORD@ezcam.local:8322/camera` |

   Easiest: press **Copy** on the status page's **Stream address** card. It copies the full address with your stream password already inside, ready to paste. (Typing it yourself: replace `PASSWORD` with your stream password, and `ezcam` after the `@` with your box name if you changed it; symbols like `@ # &` in the password then need writing as `%40 %23 %26`.)
4. **FFmpeg Options** (if shown): `rtsp_transport=tcp`. This makes streaming over WiFi more reliable.
5. Tick **Restart playback when source becomes active**, and set a **reconnect delay** of 2–5 s if offered.

> If `ezcam.local` doesn't work on your computer, use the box's IP address instead (from your router's device list), e.g. `rtsp://192.168.1.50:8554/camera`.

**Or use SRT, which copes better with WiFi.** SRT resends lost packets within a small delay (300 ms, adjustable under **Camera → Video → SRT delay**), so a WiFi dip doesn't freeze or tear the picture. While an SRT viewer is connected, **Box health** shows an **SRT link** row and the minute-by-minute `Health:` line records the link: packets resent, packets that came too late, and the round-trip time. The timeline warns when packets couldn't be resent in time. The status page shows the SRT address under the RTSP one, for example `srt://ezcam.local:8890?streamid=read:camera`. In OBS, add a **Media Source**, untick **Local File**, paste the address, and set **Input Format** to `mpegts`. Streamlabs Desktop is built on OBS and should work the same way, but this hasn't been confirmed yet. With a stream password, the address carries it (`…read:camera:ezcam:PASSWORD`); with encryption on, it also has `&passphrase=PASSWORD`. With encryption on, SRT needs a stream password of 10 or more characters, because it is also the SRT passphrase; otherwise SRT stays off and the page says why. Both are on by default; to offer just one, choose **Camera → Video → Protocol**. Both addresses are on the **Stream address** card, each with its own **Copy** button.

---

## Everyday use

### Changing settings

Either:

- **Edit the file:** change `ezcam.conf` on your stick on any computer, then plug the stick into the box. The box picks it up within seconds; no restart needed. Only the settings the file fills in change; empty lines and lines starting with `#` leave the box's setting as it is, so a stick with just your WiFi details won't undo what you set on the status page. Afterwards the box blanks the file on the stick (no passwords left on it). A password can't be removed from a stick; do that on the status page.
- **Use the status page:** `http://ezcam.local`. Settings sit next to what they control, on four tabs: **Live**, **Camera** (camera and mic, video, picture, extras), **Recordings** (the files and how long they are kept) and **System** (WiFi, passwords, box name and theme, Twitch, updates, logs). Each card has its own **Save**, which saves only that card. Everything in `ezcam.conf` can be changed there except remote login (SSH), which is only turned on in the file. Phones get a page made for them: tabs at the bottom, cards that open full-screen, and nothing to scroll. Passwords are never shown: leave a password box empty to keep it, or tick **Remove** to clear it. A value the box can't use is refused with a message instead of being saved. Settings are kept on the box only: the page never writes them (or your passwords) to a stick.

### Choosing the camera

With an HDMI capture device (Cam Link or capture stick) and a webcam plugged in, the box uses the **capture device**. To use the webcam instead, pick it from the camera dropdown on the status page's **Camera** tab (the list updates by itself when you plug a camera in), or put its name in `ezcam.conf`:

```
camera = HD Pro Webcam C920
```

If the chosen camera is unplugged, the box switches back to the automatic choice and says so on the status page.

### Choosing the microphone

By default the box picks the microphone itself: a dedicated **USB mic** if one is plugged in, otherwise the **webcam's built-in mic**, otherwise silent audio. To override that, use the microphone dropdown on the status page's **Camera** tab, or set it in `ezcam.conf`:

```
mic = HD Pro Webcam C920
```

- `mic = auto` is the default behaviour above.
- `mic = none` sends silent audio, for when the mic is on the streaming computer instead.
- With a Cam Link, the camera's own sound (carried over HDMI) appears in the list as **Cam Link 4K**. Automatic never picks it.

If the chosen microphone is unplugged, the box switches back to the automatic choice and says so on the status page. Changing the microphone restarts the stream for a few seconds.

### Sound and picture in sync

A webcam needs a moment to capture and compress each picture, while a USB mic delivers sound almost at once, so the sound can come slightly **before** the picture. The box times every picture from the moment the camera took it, and since v0.1.9 the stream server passes the box's own timing on to Streamlabs and OBS unchanged. Before, it stamped packets on arrival, which could shift the sound by about a fifth of a second.

**Let the box measure it:** open **http://ezcam.local/sync** on your phone, turn its sound up, hold the screen toward the camera close to the mic, and press **Start**. The phone flashes and beeps for about 30 seconds. The box watches its own stream for the flashes, listens for the beeps, and offers the matching **Sound delay**. It's good to a few tens of milliseconds. The box records its own stream for 30 seconds first and measures the recording afterwards, so a busy box can't miss flashes, and stray sounds or flashes are left out. **Use this delay** keeps the result for the camera in use: each camera remembers its own sound delay, and switching cameras applies it by itself. You can also set it by hand under **Camera → Video** (`audio_delay_ms`).

The **Microphone** card on the **Live** tab shows the level as you speak (the bar turns red when it's too loud), with **Mute** and a **Gain** slider. Both change the stream at once, without a restart. If an unmuted microphone stays silent for a minute while streaming, the Status card and the timeline say so.

### Camera picture and lighting presets

**Camera → Picture** lists the picture controls your camera offers: brightness, contrast, gain, white balance, exposure, focus, zoom and flicker. Changes show at once and are saved for that camera model, then put back every time it streams. **Reset** returns to the camera's own defaults. Settings the camera handles itself while an automatic mode is on are greyed out.

**Presets** set gain and brightness for the light you have, worked out from each camera's own ranges:

- **Bright room:** automatic exposure, normal gain.
- **Dim room:** more gain and brightness, and 30 fps for this camera, which lets in twice the light of 60.
- **Night:** full gain, and 30 fps for this camera.

**Frame rate for this camera** gives each camera its own frame rate (for example 60 for the BRIO, 30 for a
webcam in a dim corner); "Same as the general setting" follows **Frame rate** under Video. A frame-rate change
restarts the stream for a moment.

### Backup recordings

The box keeps the stream on its own drive, so nothing is lost if the network or the streaming PC fails. By default it records **while Streamlabs or OBS is connected**, sparing the drive, in 4-hour files (a new file also starts whenever the stream restarts), and keeps the **last 8 hours**. **Recordings → Recording settings** changes:

- when it records (or **always**),
- how many hours it keeps,
- how long each file is,
- a space limit.

A tenth of the drive is always left free, oldest files first.

**Recordings** shows a meter of the drive's space (recordings, other, free), the **space available for recordings** with about how many hours it holds at your current bitrate, and whether the hours you keep fit (right beside the recording settings). It lists the files with **Download** and **Delete** buttons, and **Delete all recordings** clears them (the file being recorded right now is kept); they play in VLC or any video player. A file's size follows the video bitrate: at 30 Mbps an hour is about 13.5 GB, at 20 Mbps about 9 GB, at 12 Mbps about 5.4 GB. Old recordings are deleted a whole file at a time, so the box holds up to the hours you keep plus one file. Saved videos made in the Workspace are listed at the top with a **Saved** badge, and a recording that went into one says so. The box never records without its data partition. The default (record only while streaming) also spares the SSD: recording around the clock writes about 130 GB a day at 12 Mbps.

### Workspace: shrink and join recordings

The **Workspace** tab (on the computer page) turns a recorded stream, or part of it, into **one file**, smaller or simply joined. Pick the stream, trim its start and end, pick a preset (or adjust it), and **Add to queue**:

| Preset | Picture | Format | Quality | About 4 hours |
|---|---|---|---|---|
| Smaller | 1080p 60 fps (as recorded) | HEVC | 6 Mbps | 11 GB |
| Archive | 720p 30 fps | HEVC | 2.5 Mbps | 4.8 GB |
| Plays anywhere | 720p 30 fps | H.264 | 4 Mbps | 7 GB |
| Join only | as recorded | copied | as recorded | same as the recording |

Changing the resolution, format or the **Quality** slider makes it **Custom**; the estimated file size updates as you go. Sound is always copied unchanged.

- **Shrinking stops the stream.** It uses the same graphics chip as the stream, so **Start queue** first warns how long the stream will be off. Streamlabs or OBS loses the picture and the backup recording pauses until the queue ends; then the stream comes back by itself, also if a job fails or you press **Cancel** (on the banner every page shows while it runs). If the box restarts in the middle, the stream comes back and the queue waits for you to start it again.
- **Join only** copies the pieces into one file in a few minutes and never stops the stream; cuts land on the nearest second.
- **Saved videos** are never deleted automatically; download or delete them under **Saved videos** or **Recordings**. Recordings waiting in the queue are kept until their job has run, even past the keep time. Tick **Delete the original pieces when done** to free their space afterwards.

### Picture extras

All off by default, under **Camera → Picture extras**:

- **Second camera in a corner:** any other connected camera, in the corner and at the width you choose (720p at 30 fps at most, to save USB bandwidth and work). It needs its own USB port. This is the heaviest extra, so try it with your cameras and watch **Box health**.
- **Logo:** upload a PNG (see-through parts stay see-through), pick a corner and a width.
- **Be right back:** adds a button to the **Live** tab that switches the picture to a card and back at once, without restarting the stream. Upload your own card (PNG or JPEG) or use the plain one. The microphone stays on; mute it on the Live tab if you like.

They're drawn on the graphics chip. If they keep stopping the stream, the box turns them off until it restarts and says so on the timeline. Clocks and alerts belong in Streamlabs or OBS, which do them well.

### Straight to Twitch

The box can stream to your Twitch channel itself, without Streamlabs or OBS (no overlays or scenes). Add your **stream key** under **System → Twitch** (Twitch: Creator Dashboard → Settings → Stream). It's never shown on the page and is hidden in the logs. Then choose a mode:

- **Manual:** **Go live** and **Stop** buttons on the Live tab.
- **Backup:** if Streamlabs or OBS drops out after streaming for at least 5 minutes, the box takes over until it comes back, for at most 10 minutes by default.
  - Closing Streamlabs at the end of a stream looks the same as a crash, so the box may go live for that time; press **Stop** on the Live tab to end it.
  - Don't use Backup if you sometimes close Streamlabs before ending the stream on Twitch.
- **Always:** the box is your streamer.

It sends 6 Mbps by default (Twitch's usual limit), re-encoded on the graphics chip.

### When you're live

The box can find out when you are actually live, not just when Streamlabs or OBS is open. **System → When live → Find out from**:

- **Twitch**: works whatever streams. The box asks Twitch about once a minute, so it learns you're live up to a minute late. It needs your channel name and a free Twitch app (2 minutes): on [dev.twitch.tv](https://dev.twitch.tv) open Your Console, Applications, **Register Your Application**, any name, OAuth Redirect URL `http://localhost`, category Other; copy the **Client ID**, then press **New Secret** and copy that.
- **Streamlabs**: instant. In Streamlabs open Settings, **Remote Control**, tick **Allow third party connections**, show the details and copy the **token** into the card. The box finds Streamlabs' computer by itself (it's the one watching the stream); you can type its address instead.

While you're live (each can be switched off):

- **Record only while live** instead of whenever Streamlabs is open. With Twitch the first minute may not be recorded.
- **A LIVE badge with a timer** on every page.
- **Ask before anything marked ⚠**: "You're live. This will restart the stream. Continue?" The box itself refuses those changes until the page has asked.
- **Twitch backup only takes over if you were live**, so closing Streamlabs after a stream doesn't start it.
- **Live recordings are kept for 7 days** (1–90) instead of the usual hours, with a **Live** badge. If the drive runs short, the oldest still go first.

If the box can't reach Twitch or Streamlabs, the card says why and everything works as if this were off.

**⚠ icons.** Every setting or button that interrupts the stream (restarts it, reconnects WiFi, changes the stream address or restarts the box) has a ⚠ next to it. Hover over it, or tap it on a phone, for a bubble that says what happens and for how long.

### The status page

The installed version is shown next to the name at the top of every tab.

- **Live:** the preview (press its speaker for sound), the stream addresses with **Copy** buttons, the Microphone card (level, mute, gain), the Be right back and Twitch buttons when turned on, the Status card (camera, picture, audio, encoder, decoding, network, whether Streamlabs or OBS is connected) and **Box health**.
- **Camera:** the camera and microphone choosers, video settings (codec, bitrate, frame rate, protocol, SRT delay, sound delay), the camera picture controls and lighting presets, and picture extras.
- **Recordings:** the drive space meter, the recordings with **Download** and **Delete** (saved videos have a **Saved** badge, recordings made while live a **Live** badge), and the recording settings.
- **Workspace** (computer page only): shrink and join recordings; see [Workspace](#workspace-shrink-and-join-recordings).
- **System:** **Update**, **WiFi** (including WPA3), **Passwords** (with **Make one for me**), **Box** (name, page theme), **Twitch**, **When live**, **Restart the box**, **Stability** and **Logs**. **Stability** sums up the last 24 hours and 7 days from the kept logs: streaming time, stutter, stream restarts, network drops, frames lost by viewers, SRT packets lost, unclean shutdowns and automatic changes.

The phone page has the same tabs except Workspace, laid out to fit the screen without scrolling. While you're live a **LIVE** badge with a timer shows at the top of every page, and while the Workspace has the stream stopped a banner shows the progress with a **Cancel** button. A ⚠ marks every setting that interrupts the stream; hover over it or tap it for an explanation.

**Logs** are kept on the box across restarts, power cuts and updates (up to 300 MB, oldest removed first). **Timeline** lists what happened, one line each: starts and shutdowns (including ones that were not clean), stream starts and stops with the camera, picture size, microphone and how the video is decoded, cameras and microphones plugged in or out, streaming software connecting, network changes, settings changes and every update step. **Details** shows everything each part of the box wrote. **Download logs** saves one text file for the span you pick (since the box started, the last 24 hours, the last 7 days or everything kept) with the status, the connected devices and their drivers, the timeline and the logs. It contains no passwords.

---

## Built for stable streaming

The box looks after the stream by itself and says on the timeline when it steps in:

- **Steady webcam frame rate.** In dim light a webcam normally slows down to let in more light (a C920 drops from 30 to 24 or 15 fps), which looks like stutter. The box turns that off; the picture may be a little darker instead.
- **Hardware decoding with a fallback.** Webcams send compressed (JPEG) video at full HD. The graphics chip decodes it when it can (**Decoding** on the Status card); if that keeps failing, the processor takes over until the next restart. A small PC's processor can't decode full-HD JPEG at 60 fps smoothly, so without the graphics chip's decoder an automatic frame rate stops at 30 fps, and the Status card says why.
- **Frame rate steps down when the box can't keep up.** On automatic frame rate, a minute of stutter with the processor above 90% lowers 60 fps to 30 fps until the next restart or settings change. A frame rate you chose is left alone.
- **No power saving where it hurts.** WiFi and USB power saving are off: both cause sudden lag and dropouts.
- **Room for weak WiFi.** The stream server holds several seconds of video for each viewer, so a short WiFi dip on the streaming computer's side doesn't throw frames away.
- **Restarts instead of freezes.** The stream restarts by itself if video stops. The PC's hardware watchdog restarts the whole box if the system ever stops answering. If the stream keeps restarting (4 times in an hour), the Status card and the timeline say so.
- **Safe updates.** A new version runs on trial; if it isn't healthy, the box goes back to the previous one.
- **Tested before every release:** each change is installed in a virtual machine, updated, rolled back, and made to stream for 15 minutes without a single restart.

---

## Security

Out of the box, anyone on your home network can watch the stream and open the status page. The box can't be reached from the internet unless you forward a port to it on your router (don't). To lock it down, set these under **System → Passwords** on the status page, or add them to `ezcam.conf`:

```
stream_password = MyStreamPass1
stream_encryption = true
web_password = MyPagePass
setup_hotspot_password = MyHotspotPass
```

| Setting | What it protects |
|---|---|
| `stream_password` | Watching the stream needs the user name `ezcam` and this password: 8 or more characters, letters, numbers and most symbols (not spaces; the page says plainly if a character can't be used). **Make one for me** under **System → Passwords** creates a strong one, and **Copy** on the Live tab puts it into the address for you. |
| `stream_encryption` | The stream is encrypted on your network, so captured traffic can't be watched. |
| `web_password` | The status page asks for this password (any user name). |
| `setup_hotspot_password` | Replaces the public default password of the `EZCam-Setup` hotspot. |

The stream address changes with these settings. The status page always shows the right one:

| Settings | Address for Streamlabs / OBS |
|---|---|
| neither | `rtsp://ezcam.local:8554/camera` |
| password | `rtsp://ezcam:PASSWORD@ezcam.local:8554/camera` |
| encryption | `rtsps://ezcam.local:8322/camera` |
| both | `rtsps://ezcam:PASSWORD@ezcam.local:8322/camera` |

**Copy** on the status page gives the address with your password inside. Anyone who can open the status page can copy it, so set a page password if others use your network. Keep `rtsp_transport=tcp` in the FFmpeg Options.

With a password or encryption on, the status page's preview opens in its own tab instead of being embedded. With encryption, the browser warns once about the box's own certificate; that is expected, because the box makes its certificate itself.

The preview has its own sound: browsers can't play the stream's AAC sound, so while someone watches the preview the box makes a copy of the picture with the sound in Opus (about 1% of the processor). It stops about 15 seconds after the last preview closes, needs the same stream password, and never touches the stream that Streamlabs, OBS, SRT and recordings get.

The **Passwords** card on the **System** tab lists which of these are still open, and a dot on the tab shows that something is.

What this does not cover: the status page itself is not encrypted, and the box keeps its settings (with your WiFi password) as plain text on its own drive. The settings stick doesn't keep them: once the box has saved them, it replaces the file on the stick with a blank one.

---

## If the box can't join your WiFi

About 90 seconds after starting without a network, the box creates its own WiFi network:

- **Network:** `EZCam-Setup`
- **Password:** `ezcamsetup` (changeable with `setup_hotspot_password`)

Join it with your phone. A setup page should open by itself; if not, go to **http://10.42.0.1**. Enter your WiFi details, and the box restarts and joins your WiFi. While the hotspot is on and nobody is connected to it, the box keeps retrying your WiFi every few minutes.

You can also just fix `ezcam.conf` on the stick and plug it in. A network cable works too: wired Ethernet is used automatically.

If your router is set to **WPA3 only**, the box needs to know: set **System → WiFi → Security** to **WPA3 only** (or `wifi_security = wpa3` in `ezcam.conf`). Mixed WPA2/WPA3 routers work with the default.

## Updating

**From the status page.** On the **System** tab, the **Update** card shows the installed version and tells you when a newer release is available. Click **Install update** and confirm. The box downloads the new version (about 700 MB), checks it, installs it next to the running one, and restarts. The stream keeps running until the restart, which takes about a minute. Your settings are kept. The box never updates by itself.

If the new version doesn't start properly, the box goes back to the previous version on its own after two attempts, and the Update card says so. If a new version ever hangs without restarting, switch the box off and on twice to trigger the same fallback.

**Going back.** The Update card also offers older versions. **Go back to v0.x.y** returns to the version still kept on the box, without a download. **Install an older version** downloads any older release that has update files (v0.1.3 and later). Either way the older version starts once, and only takes over after it has started properly; if it doesn't, the box comes back to the version you were on by itself. A newer release is then offered again as an update. After going back to v0.1.9 or older, that version's Update card says the update to the newer one "did not start properly": that is expected, and its next update clears it.

**First time only: one more stick install.** Self-updating needs a drive layout with two system slots, which arrived in v0.1.3. A box installed with an older version shows "This box needs one install from a USB stick before it can update itself." Flash the newest installer `.iso` and boot the box from it once, just like the first install. It rearranges the drive and **keeps your saved settings**. After that, updates come from the status page.

**Monthly security refresh.** On the 3rd of each month, the project rebuilds the system with Debian's latest security fixes and publishes it as the next patch release (for example v0.1.8 to v0.1.9). It shows up on the Update card like any release, and you choose when to install it. It skips a month when the latest release is less than 14 days old, since that one already has recent fixes.

**From a stick, any time.** Booting the newest installer stick always works too: it replaces the system and keeps your saved settings.

The box needs to reach `github.com` to find and download updates. It trusts what is published on this project's GitHub releases, checked against the release's checksums.

---

## Camera tips

**Canon T7**

- **Auto power off:** set it to **Disable** in the camera menu, or the camera switches off mid-stream.
- **Power:** use a dummy battery (AC adapter), not the battery.
- **Overlays:** the T7 doesn't have a fully clean HDMI output, so some on-screen info may show on the stream. Switch the lens to **manual focus (MF)** to hide the focus box, and press **INFO** until the least information is shown. Check the result in the status page preview.
- The T7 may stop HDMI output after about 30 minutes; see [docs/hardware-test.md](docs/hardware-test.md).

**Webcams**

- Light your face well: webcams look much better, and need no slow-down in dim light.
- The **Logitech BRIO** sends uncompressed video at 1080p 30 fps (light work for the box) but only compressed video at 60 fps. Choose 30 under **Camera → Picture → Frame rate for this camera** if 60 fps stutters.

---

## Troubleshooting

Open **http://ezcam.local**:

| Status page says | What to do |
|---|---|
| No camera connected | Check the camera's or capture device's USB cable. |
| No camera signal | The camera is off, asleep, or its HDMI cable is loose. |
| Settings from: Not set up yet | Plug in a USB stick or SD card with `ezcam.conf` on it. |
| The picture is stuttering | See the line under it: the camera, the box or uneven frames. Check **Box health** and the timeline. |
| No hardware video encoder was found | The PC has no usable Intel or AMD graphics chip; see [Hardware](#hardware). |
| Frame rate lowered to 30 fps | The box couldn't keep up at 60 fps. Choose a frame rate under **Camera → Video** to change it. |
| The stream restarted N times in the last hour | The timeline shows the reason before each restart. |
| Streamlabs: Not connected | Check the address in your Media Source (see [step 5](#5-add-it-to-streamlabs-or-obs)). |
| Warnings under Status | A setting in `ezcam.conf` was wrong and its default was used instead; the message says which. |

**Timeline lines and what they mean:**

| Timeline says | Meaning |
|---|---|
| `Stutter: … (camera delivered X of Y fps)` | The camera itself is sending fewer frames: often dim light, a slow USB port or a long cable. |
| `Stutter: … (the box encoded X of Y fps)` | The box can't keep up: lower the frame rate or the bitrate. |
| `Stutter: … (frames arrived unevenly …)` | The camera sends its full rate but in bursts; usually a busy USB bus. |
| `No video for over …; restarting the stream` | The camera stopped sending; the box restarted the stream. |
| `The last shutdown was not clean` | The power was cut or the box crashed; the last few seconds of logs may be missing. |
| `Hardware JPEG decoding kept failing` | The processor now decodes the webcam's video, which is heavier. |
| `Network connection lost` | WiFi dropped; the box reconnects by itself. If this happens often, switch to SRT, a non-radar (non-DFS) WiFi channel, or a cable. |
| `A viewer's network fell behind: …` | The streaming computer's connection couldn't keep up, so that viewer lost frames; the stream itself was fine. Move the streaming computer or the box closer to the router, use a cable, or lower the bitrate. |

When asking for help, attach the file from **System → Logs → Download logs**.

---

## Settings reference

| Setting | Default | What it does |
|---|---|---|
| `wifi_ssid` | (none) | Your WiFi name. Required for WiFi. |
| `wifi_password` | (none) | Your WiFi password. Leave empty for an open network. |
| `wifi_country` | `US` | Two-letter country code for WiFi channels. |
| `wifi_security` | `auto` | `auto` (WPA2, and mixed WPA2/WPA3 networks) or `wpa3` (WPA3-only networks; the WiFi password can then be any length). |
| `wifi_band` | `auto` | `auto`, `2.4` or `5` (GHz). Force 5 GHz for speed, or 2.4 GHz to reach further. |
| `hostname` | `ezcam` | The box's name: `http://<hostname>.local`. |
| `video_bitrate_mbps` | `12` | Stream quality, 1–50. Lower it if the picture stutters over weak WiFi. |
| `video_codec` | `h264` | `h264`, or `hevc` (H.265): a better picture at the same bitrate. Streamlabs or OBS must be able to play HEVC, and the status page preview may not show it. If the graphics chip can't encode HEVC, the box uses H.264 and says so. |
| `camera` | `auto` | `auto`, or a camera name as shown on the status page. |
| `mic` | `auto` | `auto`, `none` (silent), or a microphone name as shown on the status page. |
| `framerate` | `auto` | `auto`, or a number up to 60. |
| `audio_delay_ms` | `0` | Holds the sound back by this many milliseconds (0–2000) when it comes before the picture in Streamlabs or OBS. Start around 100 and adjust. |
| `setup_hotspot_password` | `ezcamsetup` | Password of the `EZCam-Setup` hotspot (8+ characters). |
| `web_password` | (none) | Password for the status page. Any user name works. |
| `stream_password` | (none) | Password for watching the stream (user name `ezcam`): 8 to 64 characters, letters, numbers and `! $ ( ) * + . ; < = > [ ] ^ _ - , @ # &` (the stream server's own limit). |
| `protocol` | `both` | What Streamlabs or OBS can use: `both`, `rtsp` or `srt`. The other one's port is then closed. If `srt` is chosen but SRT can't be encrypted (see `stream_password`), RTSP stays on. |
| `mic_gain_db` / `mic_muted` | `0` / `false` | Microphone gain (-20 to 20 dB) and mute; both change live. |
| `recording` | `true` | Keep the stream on the box's drive as a backup. |
| `recording_mode` | `streaming` | `streaming`: only while Streamlabs or OBS is connected; `always`. |
| `recording_keep_hours` | `8` | Hours of recordings kept (1–168). |
| `recording_file_minutes` | `240` | Length of each recording file (1–240 minutes). A new file also starts whenever the stream restarts. |
| `recording_max_gb` | `0` | Space limit for recordings in GB (0: none beyond keeping a tenth of the drive free). |
| `pip_camera` / `pip_corner` / `pip_size_pct` | (none) / `bottom-right` / `25` | A second camera in a corner: its name, which corner, its width in percent (10–50). |
| `logo_enabled` / `logo_corner` / `logo_size_pct` | `false` / `top-right` / `12` | Show the logo uploaded on the page, where, how wide (3–40 percent). |
| `brb_enabled` | `false` | A Be right back button on the Live tab. |
| `twitch_mode` | `off` | Straight to Twitch: `off`, `manual`, `backup` or `always`. |
| `twitch_stream_key` | (none) | Your Twitch stream key; never shown on the page. |
| `twitch_bitrate_mbps` / `twitch_backup_minutes` | `6` / `10` | Bitrate sent to Twitch (1–10); how long a backup lasts at most (1–120 minutes). |
| `twitch_server` | `rtmps://live.twitch.tv/app` | Twitch's ingest address (leave as is unless Twitch tells you otherwise). |
| `srt_latency_ms` | `300` | How long SRT may resend lost packets, 120–2000 ms. Raise it if the timeline says an SRT viewer lost packets; it adds that much delay. |
| `stream_encryption` | `false` | `true` encrypts the stream; the address becomes `rtsps://…:8322/camera`. |
| `theme` | `default` | Look of the status page: `default` (light or dark, like your device), `christmas`, `purple-green` or `orange-black`. Also under **System → Box → Page theme**, where picking one previews it before you save. |
| `live_detection` | `off` | How the box learns you're live: `off`, `twitch` (checked about once a minute) or `streamlabs` (instant). |
| `twitch_channel`, `twitch_client_id`, `twitch_client_secret` | empty | For `twitch`: your channel and a free app's keys from dev.twitch.tv. The secret is never shown on the page. |
| `streamlabs_token`, `streamlabs_address` | empty | For `streamlabs`: the Remote Control token, and its computer (empty = the computer watching the stream). |
| `live_record_only`, `live_badge`, `live_confirm`, `live_backup_guard` | `true` | While you're live: record only then, show the LIVE badge, ask before disruptive changes, Twitch backup only if you were live. |
| `live_keep_days` | `7` | Days to keep recordings made while live (1–90). |
| `ssh_enabled` / `ssh_password` | `false` | Remote login for troubleshooting (user `ezcam`). |

The box also reads `ezcam.conf.txt`, uppercase `EZCAM.CONF`, Windows (CRLF) line endings and files saved by Notepad.

---

## For developers

- `src/ezcam/`: the Python control software: settings, camera and mic detection, the FFmpeg command, WiFi and hotspot, the watchdog, timeline and kept logs, the status page, self-update and the installer.
- `os/system/`: the system image ([mkosi](https://github.com/systemd/mkosi), Debian 13). The root is read-only with a throw-away layer on top; settings and logs live on a small data partition; [MediaMTX](https://github.com/bluenviron/mediamtx) serves RTSP and the WebRTC preview.
- `os/installer/`: the installer ISO ([live-build](https://live-team.pages.debian.net/live-manual/)).
- `tests/`: unit tests, and `tests/vm/smoke.sh`, the end-to-end test in a virtual machine.
- Design notes: [docs/superpowers/specs/](docs/superpowers/specs/).

Run the unit tests:

```bash
pip install pytest flask && python -m pytest
```

Build the installer ISO (needs Docker; output goes to `out/`):

```bash
scripts/build.sh
```

Test it in a virtual machine (needs QEMU, OVMF and FFmpeg; KVM makes it much faster). It installs, checks the box, streams from the kernel's virtual test camera for 15 minutes, updates, self-updates and rolls back. `SOAK_S` shortens the streaming run:

```bash
SOAK_S=60 tests/vm/smoke.sh out/ezcam-installer-*.iso build/test-updates
```

**CI** runs the unit tests on every pull request, push to `main` and release tag, then builds the image and runs the VM test. A newer push cancels an older pull request run, and pull requests that change only documentation skip the image build.

**Monthly refresh:** `.github/workflows/refresh.yml` runs on the 3rd of each month, or by hand from the Actions tab, where **dry run** only builds and tests, and **force** publishes even if the latest release is recent. It creates the next patch release on `main` and calls the CI workflow to build, test and attach it. If that build fails, it deletes the release again.

**Releases:** publish a GitHub release with a new `vX.Y.Z` tag on `main`. CI then attaches the installer ISO, a sample `ezcam.conf`, and the files a box downloads to update itself (`ezcam-root-<version>.raw.zst`, `ezcam-uki-<version>.efi`, `SHA256SUMS`), about 20 minutes later.
