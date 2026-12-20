# EZ-RTSP-OS

Turn a small Intel mini PC into a plug-and-play **HDMI-to-network camera** for streaming.

Your DSLR's HDMI output goes into an Elgato Cam Link 4K, which plugs into the mini PC. A USB mic plugs in too. The box joins your WiFi and serves one stream with video and mic audio. Streamlabs (or OBS) on your streaming computer picks up that stream and sends it to Twitch.

```
Canon T7 ──HDMI──▶ Cam Link 4K ──USB──▶ Beelink box ──WiFi──▶ Streamlabs ──▶ Twitch
                                USB mic ──▶ ┘
```

You never need a screen or keyboard on the box after the one-time install.

- **Stream address:** `rtsp://ezcam.local:8554/camera`
- **Status page:** `http://ezcam.local`
- **Settings:** one file, `ezcam.conf`, on any USB stick or SD card, or the status page

<p>
  <img src="docs/images/status-page.png" alt="The Live tab of the EZCam status page: live preview and stream address on the left, status and box health on the right" width="760">
</p>
<p>
  <img src="docs/images/status-page-settings.png" alt="The Settings tab: security notes, camera and microphone choosers, and settings for WiFi, video, box name and protection" width="376" align="top">
  <img src="docs/images/status-page-system.png" alt="The System tab: update, restart and logs" width="376" align="top">
</p>

*The status page's three tabs: Live, Settings and System (shown with sample data).*

---

## What you need

- An Intel mini PC with a drive inside. Built and tested for the **Beelink BOXNUC7CJYH1** (Intel NUC7CJYH: Celeron J4005, Intel WiFi 9462, SD card slot, 2.5" SATA drive bay).
- A camera:
  - a camera with HDMI out plus an **Elgato Cam Link 4K** (or a similar USB capture device), or
  - any standard **USB webcam**.
- Optional: a **USB microphone**. Without one, the box uses a webcam's built-in mic if it has one, or sends silent audio. The NUC's own headphone/mic jack is never used.
- **Two USB sticks** (or one used twice): one for the installer (4 GB or bigger), one for the settings file (any size). An SD card works for the settings file too.
- A screen and keyboard **for the one-time install only**.

> ⚠️ **Installing erases the box's internal drive completely.** Anything on it, including Windows, will be gone.

---

## 1. Flash the installer

1. Download `ezcam-installer-<version>.iso` from the [Releases](../../releases) page.
2. Write it to a USB stick (4 GB or bigger). Everything on the stick will be erased.
   - **Windows:** [Rufus](https://rufus.ie). Pick the stick, pick the `.iso`, click **Start**. If Rufus asks about "ISOHybrid", choose **Write in DD Image mode**.
   - **Mac / Windows / Linux:** [balenaEtcher](https://etcher.balena.io). Flash from file, select the stick, then click **Flash**.
   - **Linux:** GNOME Disks → select the stick → ⋮ menu → **Restore Disk Image…**. Or from a terminal (replace `sdX` with your stick; check with `lsblk` first):

     ```bash
     sudo dd if=ezcam-installer-<version>.iso of=/dev/sdX bs=4M status=progress conv=fsync
     ```

## 2. Install (one time, with a screen)

1. Connect a screen and keyboard to the Beelink and turn it on. Press **F2** (or **Del**) to open the BIOS settings.
2. Change these three settings, then save and exit:
   - **Boot order:** internal drive first.
   - **After power loss** (sometimes "Restore on AC power loss"): **Power On**. The box then starts by itself whenever it gets power.
   - **Secure Boot:** **Disabled**.
3. Plug in the installer stick. Turn the box on and press **F10** (or **F7** / **F12**; it depends on the model) for the boot menu. Choose the USB stick.
4. The installer starts on its own and shows its progress. It asks no questions. After a few minutes it says **"Done. Remove the USB stick, then power the box back on."** and switches off.
5. Remove the installer stick. You can unplug the screen and keyboard now. You won't need them again.

## 3. Make your settings stick

1. Download **`ezcam.conf`** from the [Releases](../../releases) page, next to the installer. (It's also on the status page later, and in the source as [`ezcam.conf.example`](src/ezcam/ezcam.conf.example).)
2. Save it on any USB stick or SD card as **`ezcam.conf`**. FAT32, exFAT and NTFS all work. Put it in the top folder, not inside a folder.
3. Open it in any text editor (Notepad is fine) and fill in your WiFi:

   ```
   wifi_ssid = YourWiFiName
   wifi_password = YourWiFiPassword
   ```

   Everything else is optional. The file explains each setting. Your WiFi name and password are used exactly as written, including spaces and symbols.

> Windows tip: if Notepad saves it as `ezcam.conf.txt`, that's fine; the box reads that too.

## 4. Plug in and go

1. Plug the camera (via the Cam Link), the mic and your settings stick into the box.
2. Turn the camera on and plug in the box's power.
3. About a minute later the box is on your WiFi and streaming. Open **http://ezcam.local** on any computer or phone on the same WiFi to see the status page with a live preview. The preview shows the picture only; the microphone audio is in the stream itself, so check it on the source's audio meter in Streamlabs or OBS.

The box remembers its settings, so you can take the settings stick out once it's running. It keeps using those settings, through restarts, until you plug in a stick with a new `ezcam.conf`.

## 5. Add it to Streamlabs

1. In Streamlabs, add a source: **Media Source**.
2. Untick **Local File**.
3. **Input:** `rtsp://ezcam.local:8554/camera`
4. **FFmpeg Options** (if shown): `rtsp_transport=tcp`. This makes WiFi streaming more reliable.
5. Tick **Restart playback when source becomes active**, and set a **reconnect delay** (2–5 s) if offered.

OBS works the same way (Media Source, untick Local File).

> If `ezcam.local` doesn't work on your computer, use the box's IP address instead (shown in your router's device list), e.g. `rtsp://192.168.1.50:8554/camera`.

---

## Changing settings later

Either:

- **Edit the file:** change `ezcam.conf` on your stick on any computer, then plug the stick into the box. The box picks it up within seconds; no restart needed. A new file **replaces** all the old settings, and anything you leave out goes back to its default.
- **Use the status page:** `http://ezcam.local` → **Settings** tab. Everything in `ezcam.conf` can be changed there except remote login (SSH), which is only turned on in the file. Passwords are never shown: leave a password box empty to keep it, or tick **Remove** to clear it. A value the box can't use is refused with a message instead of being saved. If your settings stick is plugged in, the page updates the file on it too, so the stick and the box stay in sync.

## Choosing the camera

With both a Cam Link and a webcam plugged in, the box uses the **Cam Link**. To use the webcam instead, pick it from the camera dropdown on the status page's **Settings** tab, or put its name in `ezcam.conf`:

```
camera = HD Pro Webcam C920
```

If the chosen camera is unplugged, the box switches back to the automatic choice and says so on the status page.

## Choosing the microphone

By default the box picks the microphone itself: a dedicated **USB mic** if one is plugged in, otherwise the **webcam's built-in mic**, otherwise silent audio. To override that, use the microphone dropdown on the status page's **Settings** tab, or set it in `ezcam.conf`:

```
mic = HD Pro Webcam C920
```

- `mic = auto` is the default behaviour above.
- `mic = none` sends silent audio, for when the mic is on the streaming computer instead.
- With a Cam Link, the camera's own sound (carried over HDMI) appears in the list as **Cam Link 4K**. Automatic never picks it.

If the chosen microphone is unplugged, the box switches back to the automatic choice and says so on the status page. Changing the microphone restarts the stream for a few seconds.

## Security

Out of the box, anyone on your home network can watch the stream and open the status page. The box can't be reached from the internet unless you forward a port to it on your router (don't). To lock it down, set these under **Settings → Protection** on the status page, or add them to `ezcam.conf`:

```
stream_password = MyStreamPass1
stream_encryption = true
web_password = MyPagePass
setup_hotspot_password = MyHotspotPass
```

| Setting | What it protects |
|---|---|
| `stream_password` | Watching the stream needs the user name `ezcam` and this password. Use 8 or more letters, numbers or `. _ -`. |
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

Replace `PASSWORD` with your stream password. Keep `rtsp_transport=tcp` in the FFmpeg Options.

With a password or encryption on, the status page's preview opens in its own tab instead of being embedded. With encryption, the browser warns once about the box's own certificate; that is expected, because the box makes its certificate itself.

The **Security** card on the **Settings** tab lists which of these are still open, and a dot on the tab shows that something is.

What this does not cover: the status page itself is not encrypted, and `ezcam.conf` (with your WiFi password) is stored as plain text on the stick and on the box.

## If the box can't join your WiFi

About 90 seconds after starting without a network, the box creates its own WiFi network:

- **Network:** `EZCam-Setup`
- **Password:** `ezcamsetup` (changeable with `setup_hotspot_password`)

Join it with your phone. A setup page should open by itself; if not, go to **http://10.42.0.1**. Enter your WiFi details, and the box restarts and joins your WiFi. While the hotspot is on and nobody is connected to it, the box keeps retrying your WiFi every few minutes.

You can also just fix `ezcam.conf` on the stick and plug it in. A network cable works too: wired Ethernet is used automatically.

## Updating

**From the status page.** On the **System** tab, the **Update** card shows the installed version and tells you when a newer release is available. Click **Install update** and confirm. The box downloads the new version (about 700 MB), checks it, installs it next to the running one, and restarts. The stream keeps running until the restart, which takes about a minute. Your settings are kept. The box never updates by itself.

If the new version doesn't start properly, the box goes back to the previous version on its own after two attempts, and the Update card says so. If a new version ever hangs without restarting, switch the box off and on twice to trigger the same fallback.

**First time only: one more stick install.** Self-updating needs a drive layout with two system slots, which arrived in v0.1.3. A box installed with an older version shows "This box needs one install from a USB stick before it can update itself." Flash the newest installer `.iso` and boot the box from it once, just like the first install. It rearranges the drive and **keeps your saved settings**. After that, updates come from the status page.

**From a stick, any time.** Booting the newest installer stick always works too: it replaces the system and keeps your saved settings.

The box needs to reach `github.com` to find and download updates. It trusts what is published on this project's GitHub releases, checked against the release's checksums.

---

## Canon T7 tips

- **Auto power off:** set it to **Disable** in the camera menu, or the camera switches off mid-stream.
- **Power:** use a dummy battery (AC adapter), not the battery.
- **Overlays:** the T7 doesn't have a fully clean HDMI output, so some on-screen info may show on the stream. Switch the lens to **manual focus (MF)** to hide the focus box, and press **INFO** until the least information is shown. Check the result in the status page preview.
- The T7 may stop HDMI output after about 30 minutes; see [docs/hardware-test.md](docs/hardware-test.md).

## Troubleshooting

Open **http://ezcam.local**:

| Status page says | What to do |
|---|---|
| No camera connected | Check the Cam Link/webcam USB cable. |
| No camera signal | The camera is off, asleep, or its HDMI cable is loose. |
| Settings from: Not set up yet | Plug in a USB stick or SD card with `ezcam.conf` on it. |
| Warnings under Status | A setting in `ezcam.conf` was wrong and its default was used instead; the message says which. |
| Streamlabs: Not connected | Check the address in your Media Source (see step 5). |

**Logs** on the status page's **System** tab show what the box is doing. They are kept on the box across restarts, power cuts and updates (up to 300 MB, oldest removed first). **Timeline** lists what happened, one line each: starts and shutdowns (including ones that were not clean), stream starts and stops with the camera, picture size, microphone and how the video is decoded, cameras and microphones being plugged in or out, streaming software connecting, network changes, settings changes and every update step. **Details** shows everything each part of the box wrote. **Download logs** saves one text file for the span you pick (since the box started, the last 24 hours, the last 7 days or everything kept) with the box's status, the connected devices and the drivers each one got, the timeline and the logs. It has no passwords in it: handy for attaching to a bug report. **Restart the box**, on the same tab, reboots it without pulling the power.

**Webcams keep a steady frame rate.** In dim light a webcam normally slows itself down to let in more light (a C920 drops from 30 to 24 or 15 fps), which looks like stutter. The box turns that off before streaming, so the picture may be a little darker instead; more light on your face fixes both.

**Hardware decoding.** Most webcams send compressed (JPEG) video at full HD. The box decodes it on its graphics chip when it can, shown as **Decoding** on the Status card. If that keeps failing, it switches to the processor by itself until the next restart, and says so on the timeline.

**Box health** on the **Live** tab shows the frames the camera really delivers each second, CPU load, temperature and memory, refreshed every few seconds. When the camera falls short of its frame rate, that row turns red and the Status card says the picture is stuttering.

**If the picture stutters**, the logs say when and what the box was doing. A line starting with `Stutter:` appears when frames had to be repeated or dropped, with the camera's real frame rate, CPU load, temperature and WiFi signal at that moment; `Stream is smooth again` marks the end. Every five minutes a `Stream health` line sums up the same numbers. Every minute a `Health:` line records the camera's frame rate, CPU, temperature, memory and WiFi signal, stream or not, so a problem can be traced back in time. Stutter on the viewer's side of the network shows up as the stream server's own `reader is too slow` lines.

## Settings reference

| Setting | Default | What it does |
|---|---|---|
| `wifi_ssid` | (none) | Your WiFi name. Required for WiFi. |
| `wifi_password` | (none) | Your WiFi password. Leave empty for an open network. |
| `wifi_country` | `US` | Two-letter country code for WiFi channels. |
| `hostname` | `ezcam` | The box's name: `http://<hostname>.local`. |
| `video_bitrate_mbps` | `12` | Stream quality, 1–50. Lower it if the picture stutters over weak WiFi. |
| `camera` | `auto` | `auto`, or a camera name as shown on the status page. |
| `mic` | `auto` | `auto`, `none` (silent), or a microphone name as shown on the status page. |
| `framerate` | `auto` | `auto`, or a number up to 60. |
| `audio_delay_ms` | `0` | Holds the sound back by this many milliseconds (0–2000) when it comes before the picture in Streamlabs or OBS. Start around 100 and adjust. |
| `setup_hotspot_password` | `ezcamsetup` | Password of the `EZCam-Setup` hotspot (8+ characters). |
| `web_password` | (none) | Password for the status page. Any user name works. |
| `stream_password` | (none) | Password for watching the stream (user name `ezcam`). 8+ letters, numbers or `. _ -`. |
| `stream_encryption` | `false` | `true` encrypts the stream; the address becomes `rtsps://…:8322/camera`. |
| `theme` | `default` | Look of the status page: `default` (light or dark, like your device), `christmas`, `purple-green` or `orange-black`. Also under **Settings → Box → Page theme**, where picking one previews it before you save. |
| `ssh_enabled` / `ssh_password` | `false` | Remote login for troubleshooting (user `ezcam`). |

The box also reads `ezcam.conf.txt`, uppercase `EZCAM.CONF`, Windows (CRLF) line endings and files saved by Notepad.

---

## For developers

- `src/ezcam/`: the Python control software (settings, camera and mic detection, FFmpeg command, WiFi/hotspot, watchdog, web page, installer).
- `os/system/`: the system image ([mkosi](https://github.com/systemd/mkosi), Debian 13). The root is read-only, settings live on a small data partition, and [MediaMTX](https://github.com/bluenviron/mediamtx) serves RTSP and the WebRTC preview.
- `os/installer/`: the installer ISO ([live-build](https://live-team.pages.debian.net/live-manual/)).
- Design: [docs/superpowers/specs/2026-12-19-ez-rtsp-os-design.md](docs/superpowers/specs/2026-12-19-ez-rtsp-os-design.md)

Run the tests:

```bash
pip install pytest flask && python -m pytest
```

Build the installer ISO (needs Docker; output goes to `out/`):

```bash
scripts/build.sh
```

Test it in a virtual machine (needs QEMU and OVMF):

```bash
tests/vm/smoke.sh out/ezcam-installer-*.iso
```

CI builds the ISO on every push. For `v*` tags it attaches the ISO, a sample `ezcam.conf`, and the files a box downloads to update itself (`ezcam-root-<version>.raw.zst`, `ezcam-uki-<version>.efi`, `SHA256SUMS`) to the GitHub release.

How self-update works: [docs/superpowers/specs/2026-12-20-self-update-design.md](docs/superpowers/specs/2026-12-20-self-update-design.md).
