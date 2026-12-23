<div align="center">

# EZ-RTSP-OS

**Turn a small mini PC into a plug-and-play camera box for live streaming.**<br>
Plug in a camera and a mic, power it on, and Streamlabs or OBS picks up the picture and sound over your WiFi.

[![Latest release](https://img.shields.io/github/v/release/GoldenCracker97/EZ-RTSP-OS?label=release)](../../releases/latest)
[![Checks](https://github.com/GoldenCracker97/EZ-RTSP-OS/actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)
![1080p60](https://img.shields.io/badge/video-1080p60%20H.264%20%2F%20HEVC-blue)
![RTSP and SRT](https://img.shields.io/badge/stream-RTSP%20%7C%20SRT-blue)

<img src="docs/images/status-page.png" alt="The status page on a computer: Live tab with the preview, a LIVE badge, stream addresses with Copy buttons, the microphone meter and box health" width="820">

</div>

## How it works

```
 Camera ──HDMI──▶ capture device ──USB──┐
 or a USB webcam ─────────────USB───────┼──▶ mini PC (EZ-RTSP-OS) ──WiFi──▶ Streamlabs / OBS ──▶ Twitch
 USB microphone ──────────────USB───────┘
```

No screen or keyboard on the box after a one-time install. Settings come from one file on a USB stick or SD card, or from the box's web page at `https://ezcam.local`.

## Features

| | |
|---|---|
| 🔌 **Plug and play.** Powers on and streams; starts by itself after a power cut. | 🎥 **Any common camera.** DSLR or camcorder through an HDMI capture device, or a USB webcam. |
| ⚡ **Hardware encoding** on the Intel or AMD graphics chip, up to 1080p at 60 fps, H.264 or HEVC. | 📡 **RTSP or SRT.** SRT rides out WiFi dips. Optional password and encryption. |
| 🖥️ **A status page** for computers and phones: live preview with sound, box health, a recording light, and every setting sorted by topic with search. | 🔴 **Knows when you're live** (Twitch or Streamlabs): records only then and shows a LIVE badge. |
| 💾 **Backup recording** of the last hours, in 4-hour files, with live streams kept longer. | ✂️ **Workspace** to shrink and join recordings: presets, quality slider, trim, queue. |
| 🎚️ **Mic level, gain and mute**, live. A lip-sync test with your phone sets the sound delay. | 🖼️ **Picture extras:** a second camera in a corner, your logo, a Be right back card. |
| 🎞️ **Clips and backups:** grab any part of a recording at once; back up settings (never passwords). | 📍 **Easy to find:** announces itself on your network, at `https://ezcam.local`. |
| 🔁 **Straight to Twitch** from the box, by hand or as a backup if the streaming PC drops out. | ⚠️ **Explains itself:** every setting that interrupts the stream says so, and asks first while live. |
| 🛑 **Kill switch:** one press on any tab stops the camera and mic everywhere, until you press it again. | 🔁 **Recovers by itself** after dropouts, stalls and power cuts, and keeps a timeline of what happened. |
| 🔒 **Secure by default:** HTTPS page, a firewall, its own setup WiFi password, and easy stream passwords. | ⬆️ **Updates itself**, falls back if an update doesn't start, and can go back to any older version. |

Everything beyond streaming is optional and can be switched off.

## Quick start

1. **Flash** `ezcam-installer-<version>.iso` from [Releases](../../releases) to a USB stick with [Rufus](https://rufus.ie) or [balenaEtcher](https://etcher.balena.io).
2. **Install:** boot the mini PC from that stick once, with a screen and keyboard. It installs itself and switches off. ⚠️ This erases the PC's drive.
3. **Settings:** download `ezcam.conf` from Releases, fill in your WiFi name and password, save it on a second stick or SD card, and plug it into the box. The box keeps the settings and blanks the file on the stick.
4. **Stream:** power on, open `https://ezcam.local`, press **Copy** under **Stream address**, and paste it into a **Media Source** in Streamlabs or OBS.

The full steps, including the BIOS settings to check, are in the [install guide](docs/install.md).

## Tested on

| | |
|---|---|
| **Mini PC** | Beelink BOXNUC7CJYH1 (Intel Celeron J4005, UHD 600 graphics, Intel 9462 WiFi) |
| **Capture** | Elgato Cam Link 4K, with a Canon EOS Rebel T7 |
| **Webcams** | Logitech C920, Logitech BRIO |
| **Microphone** | Audio-Technica AT2020USB+ |

These are examples, not requirements. Any PC that boots in UEFI mode and has an Intel or AMD graphics chip should work, and so should most USB webcams, HDMI capture devices and USB mics. See [hardware](docs/hardware.md) for what to look for, and please attach the status page's **Download logs** file to an issue if you try something new.

## Screenshots

<p>
  <img src="docs/images/status-page-workspace.png" alt="The Workspace tab: a recorded stream with trim times, the Archive preset, the quality slider with the estimated size, the queue and saved videos" width="540" align="top">
  <img src="docs/images/status-page-phone.png" alt="The phone page's Live screen: preview, status line, big Mute button, the mic meter and tiles, with tabs at the bottom" width="140" align="top">
  <img src="docs/images/status-page-phone-card.png" alt="A settings topic opened on the phone page: Stream, with ⚠ icons and Back at the top" width="140" align="top">
</p>

*Sample data. The Workspace on a computer, and the phone page.*

## Guide

| | |
|---|---|
| 🧰 [Install and update](docs/install.md) | Flash, install, settings stick, Streamlabs and OBS, updates |
| 📖 [Everyday use](docs/guide.md) | Camera, microphone, lip-sync, recordings, Workspace, extras, Twitch, live detection, the status page |
| ⚙️ [Settings reference](docs/settings.md) | Every setting in `ezcam.conf` |
| 🔒 [Security](docs/security.md) | Passwords, encryption, what is and isn't protected |
| 🩺 [Troubleshooting](docs/troubleshooting.md) | WiFi setup hotspot and common problems |
| 📷 [Camera tips](docs/camera-tips.md) | Getting a clean HDMI picture from a DSLR |
| 🖥️ [Hardware](docs/hardware.md) | What the box needs, and what has been tested |
| 🛠️ [For developers](docs/developers.md) | Building the image, tests, project layout |

## License

EZ-RTSP-OS is free software under the [GNU General Public License, version 3](LICENSE). You may use, change and share it; if you share a changed version, share its code under the same license. It comes without any warranty.

The system image also contains other software under its own licenses: see [what's inside](docs/licenses.md).
