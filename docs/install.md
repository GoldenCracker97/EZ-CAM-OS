[← EZ-RTSP-OS](../README.md) · [Hardware](hardware.md) · [Install and update](install.md) · [Everyday use](guide.md) · [Security](security.md) · [Troubleshooting](troubleshooting.md) · [Camera tips](camera-tips.md) · [Settings reference](settings.md) · [For developers](developers.md)

# Install

## 1. Flash the installer

1. Download `ezcam-installer-<version>.iso` from the [Releases](../../../releases) page.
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
6. Optional, for a quicker start: back in the BIOS, turn on **Fast Boot** (it skips the BIOS's own hardware scan,
   a few seconds). Do this only after installing: with Fast Boot on, some BIOSes skip USB sticks at power-on, so
   turn it off again before booting an installer stick. Settings sticks still work, since the box itself reads them.

## 3. Make your settings stick

1. Download **`ezcam.conf`** from the [Releases](../../../releases) page, next to the installer. (It's also on the status page later, and in the source as [`ezcam.conf.example`](../src/ezcam/ezcam.conf.example).)
2. Save it on any USB stick or SD card as **`ezcam.conf`**. FAT32, exFAT and NTFS all work. Put it in the top folder, not inside a folder.
3. Open it in any text editor (Notepad is fine) and fill in your WiFi:

   ```
   wifi_ssid = YourWiFiName
   wifi_password = YourWiFiPassword
   ```

   That's all the box needs; everything else is set on the status page. Your WiFi name and password are used exactly as written, including spaces and symbols. (Any setting from the [settings reference](settings.md) can also be typed into the file.)

   Once the box has saved your settings, it replaces the file on the stick with a blank one, so your WiFi password doesn't stay on the stick. That's expected; the box keeps the settings. The top of the blank file tells the box's own setup WiFi password, in case the box ever can't join your WiFi: keep the stick, or write it down.

> Windows tip: if Notepad saves it as `ezcam.conf.txt`, that's fine; the box reads that too.

## 4. Plug in and go

1. Plug the camera (or capture device), the mic and your settings stick into the box.
2. Turn the camera on and plug in the box's power.
3. About a minute later the box is on your WiFi and streaming. Open **https://ezcam.local** on any computer or phone on the same WiFi (the browser warns once about the box's own certificate: choose to continue). The status page shows a live preview and the exact stream address to use. The preview starts muted; press its speaker to hear the microphone.

The box remembers its settings, so you can take the settings stick out once it's running. It keeps them through restarts until you plug in a stick with a new `ezcam.conf`.

## 5. Add it to Streamlabs or OBS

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

**Or use SRT, which copes better with WiFi.** SRT resends lost packets within a small delay (300 ms, adjustable under **Settings → Stream → Advanced → SRT delay**), so a WiFi dip doesn't freeze or tear the picture. While an SRT viewer is connected, **Box health** shows an **SRT link** row and the minute-by-minute `Health:` line records the link: packets resent, packets that came too late, and the round-trip time. The timeline warns when packets couldn't be resent in time. The status page shows the SRT address under the RTSP one, for example `srt://ezcam.local:8890?streamid=read:camera`. In OBS, add a **Media Source**, untick **Local File**, paste the address, and set **Input Format** to `mpegts`. Streamlabs Desktop is built on OBS and should work the same way, but this hasn't been confirmed yet. With a stream password, the address carries it (`…read:camera:ezcam:PASSWORD`); with encryption on, it also has `&passphrase=PASSWORD`. With encryption on, SRT needs a stream password of 10 or more characters, because it is also the SRT passphrase; otherwise SRT stays off and the page says why. Both are on by default; to offer just one, choose **Camera → Video → Protocol**. Both addresses are on the **Stream address** card, each with its own **Copy** button.

---

## Updating

**From the status page.** On the **System** tab, the **Update** card shows the installed version and tells you when a newer release is available. Click **Install update** and confirm. The box downloads the new version (about 700 MB), checks it, installs it next to the running one, and restarts. The stream keeps running until the restart, which takes about a minute. Your settings are kept. The box never updates by itself.

**Updating from v0.2.5 or older:** the status page moves to HTTPS. When the box is back (about a minute), open **https://ezcam.local** and accept the box's certificate once; the page that was open during the update can't follow it there. Your stream address doesn't change.

If the new version doesn't start properly, the box goes back to the previous version on its own after two attempts, and the Update card says so. If a new version ever hangs without restarting, switch the box off and on twice to trigger the same fallback.

**Going back.** The Update card also offers older versions. **Go back to v0.x.y** returns to the version still kept on the box, without a download. **Install an older version** downloads any older release that has update files (v0.1.3 and later). Either way the older version starts once, and only takes over after it has started properly; if it doesn't, the box comes back to the version you were on by itself. A newer release is then offered again as an update. After going back to v0.1.9 or older, that version's Update card says the update to the newer one "did not start properly": that is expected, and its next update clears it.

**First time only: one more stick install.** Self-updating needs a drive layout with two system slots, which arrived in v0.1.3. A box installed with an older version shows "This box needs one install from a USB stick before it can update itself." Flash the newest installer `.iso` and boot the box from it once, just like the first install. It rearranges the drive and **keeps your saved settings**. After that, updates come from the status page.

**Monthly security refresh.** On the 3rd of each month, the project rebuilds the system with Debian's latest security fixes and publishes it as the next patch release (for example v0.1.8 to v0.1.9). It shows up on the Update card like any release, and you choose when to install it. It skips a month when the latest release is less than 14 days old, since that one already has recent fixes.

**From a stick, any time.** Booting the newest installer stick always works too: it replaces the system and keeps your saved settings.

The box needs to reach `github.com` to find and download updates. It trusts what is published on this project's GitHub releases, checked against the release's checksums.
