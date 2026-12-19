# EZ-RTSP-OS — Design

Date: 2026-12-19
Status: Draft for approval

## Intent

A headless, plug-and-play box that turns a DSLR into a network camera. Her
Canon Rebel T7's HDMI output goes into an Elgato Cam Link 4K, which plugs into
an old Intel Beelink mini PC. A USB mic also plugs into the Beelink. The box
joins the home WiFi and serves one RTSP stream (video + mic audio). A plain USB
webcam can be used instead of the DSLR, for flexibility. Streamlabs
on her computer pulls that stream as a Media Source and handles going live on
Twitch.

The point: she gets DSLR picture quality on stream without running cables to
her streaming PC, and the box needs no attention. You plug it in and it works.

## Hardware (decided)

- Camera: Canon EOS Rebel T7, powered by a dummy battery (AC adapter).
- Capture: Elgato Cam Link 4K (USB 3, standard UVC video device).
- Alternative camera: any standard USB (UVC) webcam.
- Computer: an older Intel Beelink mini PC. No display, no keyboard in normal use.
- Audio: a USB microphone plugged into the Beelink.
- Network: home WiFi. Ethernet is used automatically if plugged in (builder's call, see below).

## Goals

1. **Plug and play.** The OS is imaged onto the Beelink's internal drive once,
   with no settings. Settings come from one config file, `ezcam.conf`, on any
   USB flash drive: plug the stick in, power on, and the stream comes up with
   nothing else to do. To change settings, edit the file on any computer and
   plug the stick back in.
2. **One fixed stream address**, the same every boot: `rtsp://ezcam.local:8554/camera`.
   She adds it to Streamlabs once.
3. **Quality.** 1080p with the Intel hardware encoder, at a high bitrate,
   since the stream only crosses the home network.
4. **Mic audio in sync with the video**, both captured on the box.
5. **Self-healing.** If the camera, Cam Link, webcam, mic or WiFi drops out, the box
   recovers by itself with no reboot or screen needed.
6. **Safe to pull the power** at any time without corrupting anything.
7. **Headless.** A status web page at `http://ezcam.local` stands in for a screen.
8. **Recoverable without a screen.** If WiFi can't be joined, the box starts its
   own setup hotspot.

## Non-goals (v1)

- Streaming directly to Twitch. Streamlabs does that.
- Overlays, scenes or switching on the box.
- More than one camera streaming at once, or more than one stream. (Several
  cameras may be plugged in, but only one is used at a time.)
- Access from outside the home network.
- Over-the-air updates. Updating means booting a newer installer stick once;
  it keeps the saved settings.
- Support for Raspberry Pi or other non-x86 hardware.
- Fixing the T7's on-screen overlays over HDMI. That's a camera limitation,
  covered by tips in the user guide.

## Anti-goals (failure even if it "works")

- Needing a screen or keyboard after the one-time BIOS setup.
- A stream that silently dies and only comes back after a reboot.
- Audio that drifts out of sync with the video over a long stream.
- A config change that needs Linux knowledge (SSH, editing system files).
- A power cut that leaves the box unbootable or loses its saved settings.

## Approaches considered

1. **Custom Debian-based image (chosen).** A build script produces one
   installer image, flashed to a USB stick, which installs the OS onto the
   Beelink's internal drive. It uses standard Debian packages, so Intel
   WiFi, VA-API encoding, UVC capture and USB audio work out of the box. Root
   is read-only. Trade-off: a 1–2 GB image and a boot of about 20–30 s.
2. **Buildroot appliance.** Tiny, fast-booting and very robust, but getting
   firmware, VA-API and audio right costs much more effort, and changes are slower.
3. **Install script on stock Ubuntu.** Quickest to write, but needs a manual OS
   install (which needs a screen), is easy to corrupt, and isn't plug and play.

Picked: option 1. It's the most reliable result for the least effort on Intel hardware.

## How it works

### Installing onto the Beelink

Imaging and configuring are separate steps. The installer is generic: it holds
no settings and has no effect on how the box behaves afterward.

1. Flash the installer image to a USB stick (with balenaEtcher or Raspberry Pi
   Imager).
2. During the one-time BIOS session (a screen is attached for this anyway; see
   below), boot the stick once from the Beelink's boot menu.
3. The installer runs on its own: it **wipes the internal drive** (any Windows
   on it is erased), installs EZ-RTSP-OS, shows progress on screen, and powers
   off when done. No questions are asked, and no settings are copied.
4. Remove the installer stick. The box is now a blank EZ-RTSP-OS box.

When ready to use it: plug a USB stick with `ezcam.conf` on it into the box,
power on, and it starts streaming. The config stick is any ordinary USB flash
drive; it doesn't have to be the installer stick.

With no config available, the box boots, starts the setup hotspot (see
Networking), and waits for a config stick.

Guard against reinstall loops: the BIOS boot order is internal drive first, so
the box boots the internal drive even if the installer stick is left in. The
installer only runs when chosen from the boot menu.

**Updating** means booting a newer installer stick the same way. It replaces the
system and keeps saved settings (if any), then powers off.

### Internal drive layout

- **EFI system partition** with the bootloader.
- **Root filesystem: read-only** (squashfs or erofs), with tmpfs for `/var`,
  `/tmp` and logs. Pulling the power can't corrupt it.
- **Small data partition** (ext4 with journaling, or similar) holding the saved
  `ezcam.conf`. Writes are atomic (write to a temp file, fsync, rename), so a
  power cut mid-save leaves either the old or the new settings, never a broken file.

### Where settings come from

1. **Config stick (wins).** At boot, and whenever a USB drive is plugged in,
   the box looks for `ezcam.conf` at the root of any USB drive or SD card in the
   Beelink's SD slot (FAT32, exFAT or NTFS; mounted read-only to read it). If found, it **replaces** the saved
   settings (keys missing from the file use defaults, not old values), is saved
   to the data partition, and applied (restarting WiFi and the pipeline as
   needed). If the file is unchanged from the saved one, nothing restarts. The
   stick can then stay in or be pulled out.
2. **Saved settings** on the internal drive: the last config used. They stay in
   effect, across reboots, until a new `ezcam.conf` is plugged in.
3. **Built-in defaults** for anything not set.

Settings changed on the status page are saved to the internal drive. If a
config stick is plugged in at the time, the page also writes the change to the
stick, so the stick doesn't undo it on the next boot. If the stick can't be
written, the page warns that the stick will override the change.

The status page shows where the current settings came from (stick or saved).

### Config file: `ezcam.conf`

Plain `key = value` text with comments, shipped with sensible defaults. Only
the WiFi lines are required. Proposed keys:

```
# Required
wifi_ssid = MyNetwork
wifi_password = secret
# Optional (defaults shown)
wifi_country = US
hostname = ezcam
video_bitrate_mbps = 12
camera = auto             # auto = Cam Link if present, else first webcam;
                          # or a camera name as shown on the status page
framerate = auto          # use whatever the camera reports
setup_hotspot_password = ezcamsetup
web_password =            # empty = no password on the status page
ssh_enabled = false
```

A missing or invalid value falls back to its default, and the status page
shows a warning. The box should never fail to boot because of a typo.

### Video and audio pipeline

- **MediaMTX** is the RTSP server. It serves `rtsp://<host>:8554/camera`, and
  its built-in WebRTC/HLS output gives the status page a live preview at no extra cost.
- **FFmpeg** (managed by a systemd service) captures and encodes:
  - Video from the selected camera via V4L2. Cam Link: raw video at whatever
    resolution and frame rate it reports (expected 1080p); deinterlace if the
    signal is interlaced. Webcam: pick its best mode up to 1080p, preferring
    MJPEG at 1080p (decoded with VA-API where possible, otherwise on the CPU)
    over low-resolution raw modes.
  - H.264 with VA-API (`h264_vaapi`), falling back to `libx264 -preset veryfast`
    if VA-API isn't available. Ship both the `iHD` and `i965` VA drivers, since
    the Beelink's exact CPU generation is unknown.
  - Constant-ish bitrate at `video_bitrate_mbps`, keyframe every 1 s so
    Streamlabs recovers quickly after a drop, no B-frames, for low latency.
  - Audio via ALSA, encoded as AAC 48 kHz. Priority: the dedicated USB mic,
    then the selected webcam's built-in mic, then silent audio. Video and audio
    come from the same FFmpeg process with wall-clock timestamps, to keep them in sync.
  - Silent audio when no mic is available keeps the stream layout the same.
  - Camera HDMI audio is ignored.
- **Device detection:** find cameras and mics by USB ID or name, not by
  `/dev/videoN` order. Cam Link USB ID `0fd9:0066` (verify on hardware); any
  other UVC capture device counts as a webcam. A USB audio device that belongs
  to a webcam (same USB parent) is that webcam's mic; any other USB audio
  capture device (excluding the Cam Link's HDMI audio) is the dedicated mic.
- **Camera choice:** `camera = auto` uses the Cam Link if present, otherwise
  the first webcam. A specific camera can be chosen in `ezcam.conf` or from a
  dropdown on the status page. If the chosen camera is unplugged, fall back to
  auto and show that on the status page. The stream address never changes.

### Self-healing

- The pipeline service restarts automatically on failure, with backoff
  (e.g. 2 s, up to 10 s).
- udev rules restart the pipeline when a camera or mic is plugged in or
  unplugged.
- If the camera is off or sends no signal, keep retrying quietly and report
  "No camera signal" on the status page.
- A watchdog checks that frames are actually flowing (via the MediaMTX API).
  If they stall for more than about 10 s, it restarts the pipeline.
- In the user guide, note that the Streamlabs Media Source needs "reconnect"
  enabled and the RTSP transport set to TCP for WiFi reliability.

### Networking

- **NetworkManager** manages WiFi from `ezcam.conf`. Ethernet, if plugged in,
  is used automatically and preferred.
- The hostname comes from the config (default `ezcam`) and is announced with
  Avahi/mDNS, so `ezcam.local` works from Windows 10+, macOS and phones.
- **Setup hotspot:** if WiFi hasn't connected within about 90 s of boot,
  start an access point called `EZCam-Setup` (WPA2, password from config,
  default `ezcamsetup`). The setup page opens at `http://10.42.0.1`, where she
  can enter WiFi details, save, and reboot. While the hotspot runs, the box
  keeps retrying the configured WiFi.

### Status web page (port 80)

A small, simple web app. Python with a light framework is fine; the language is
the builder's choice. It shows:

- Live preview, from MediaMTX WebRTC.
- Camera dropdown listing the connected cameras (Auto, Cam Link, webcams).
- Status: active camera and its signal (resolution/fps), active mic, encoder in use
  (hardware or software), current bitrate, whether Streamlabs is connected,
  WiFi network and signal strength, uptime.
- The stream address, with a copy button.
- Settings: WiFi, bitrate, hostname. Saving writes `ezcam.conf` and restarts
  the affected services.
- Recent logs, for headless troubleshooting.
- Optional password if `web_password` is set.

### One-time Beelink BIOS setup (documented, done once with a screen)

- Boot order: internal drive first. The installer stick is chosen once from
  the boot menu (the key varies by model, often F7 or F12).
- "Restore on AC power loss" (or similar) set to **Power On**, so the box
  starts whenever it gets power.
- Disable Secure Boot, unless the image ships a signed boot chain.

### Build and release

- A single build script (mkosi recommended) produces the installer image
  `ezcam-installer-<version>.img`, which carries the system image the
  installer writes to the internal drive.
  It runs locally inside Docker, so the build works on any machine.
- GitHub Actions builds the image on every tagged release and attaches it to the release.
- CI smoke test in QEMU: run the installer against a blank virtual disk, boot
  the installed disk, check that the services start and the status page
  responds, and check that a virtual USB drive's `ezcam.conf` is picked up. Optionally, test the pipeline with a fake
  `v4l2loopback` camera.

### User guide (README)

A short, step-by-step guide: flash the installer stick → connect a screen
once, set the BIOS, boot the stick to install → unplug the screen → copy the
template `ezcam.conf` (in the repo and on the status page) onto any USB stick
and fill in the WiFi → plug in the stick, camera and mic, power on → add the
Media Source in Streamlabs. Plus how to
change settings later (edit the file on the stick, plug it in) and how to update.
Mention that a USB webcam works as a plug-in alternative. Plus T7 tips: set auto power off to Disable, use manual focus to hide the focus
box, and keep the HDMI info display to a minimum.

## Hardware unknowns to verify early

These can't be settled from here and need testing on the real devices:

1. What the T7 actually outputs over HDMI in live view: resolution, interlaced
   or progressive, and which overlays appear.
2. Whether the T7 stops HDMI output after about 30 minutes in live view.
   If it does, that's a camera limit to document, not something to fix.
3. The Beelink's CPU generation, and whether VA-API H.264 works on it.
4. Whether the Beelink's WiFi chip supports access-point mode (for the setup
   hotspot). If not, the fallback is plugging in Ethernet, or fixing the
   config on the stick.
5. The Beelink's internal drive type (SATA or NVMe/eMMC), so the installer
   targets the right disk. The installer should pick the single internal
   non-USB disk, and refuse (with an on-screen message) if there are several.

## Left to the builder

- Exact image tool (mkosi suggested), installer mechanism, bootloader, and
  filesystem choices, as long as the requirements above hold.
- Web app language and framework, and its look.
- Exact retry timings and watchdog thresholds.
- Test strategy beyond the CI smoke test.
- Ethernet preference. Proposed: prefer wired when present.
- RTSP stream has no password by default (home network only). Adding an optional `rtsp_password` is fine if cheap.
