# Hardware test checklist

Things that can only be checked on the real devices. Work through them once after the first install.

**Test hardware**

| Part | Model |
|---|---|
| Mini PC | Beelink BOXNUC7CJYH1 (Intel NUC7CJYH): Celeron J4005 "Gemini Lake", Intel UHD 600 graphics, Intel Wireless-AC 9462, SDXC slot, 8 GB DDR4 |
| Internal drive | Patriot Burst 120 GB 2.5" SATA SSD (PBU120GS25SSDR) |
| Camera | Canon EOS Rebel T7 on a dummy battery |
| Capture | Elgato Cam Link 4K |
| Mic | any USB microphone |

Most checks use the status page (`https://ezcam.local`). A few use SSH: set `ssh_enabled = true` and `ssh_password = <8+ characters>` in `ezcam.conf`, then `ssh ezcam@ezcam.local`.

## 1. Installer picks the right drive

- [ ] Boot the installer with only the SATA SSD inside. It shows `Installing onto /dev/sda` and finishes with "Done".
- [ ] Repeat with an SD card in the slot. It still picks `/dev/sda` and leaves the SD card alone.

**Pass:** it installs to the SSD, and the box boots from the SSD with the stick removed.

## 2. Hardware encoding works (Intel UHD 600)

- [ ] Status page → **Encoder** shows **Hardware (Intel)**.
- [ ] Over SSH: `cat /run/ezcam/encoder.json` shows `"kind": "vaapi"` and a driver (`iHD` or `i965`).

**Pass:** hardware encoding. If it shows **Software**, the stream still works but uses more CPU; run `vainfo` over SSH and note the output.

## 3. What the T7 sends over HDMI

- [ ] Over SSH, with the T7 on and in live view: `v4l2-ctl -d /dev/video0 --list-formats-ext` and `v4l2-ctl -d /dev/video0 --get-fmt-video`.
- [ ] Note the resolution, frame rate, and whether `Field` is `None` (progressive) or interlaced.
- [ ] Status page → **Picture** matches.
- [ ] In the preview, note which overlays appear. Try manual focus and the INFO button to reduce them.

**Pass:** 1920×1080 picture. Interlaced input is fine; the box deinterlaces it.

## 4. Long stream (T7 HDMI time limit)

- [ ] Stream for **45 minutes** with the T7 in live view, watching in Streamlabs.

**Pass:** no drop at around 30 minutes. If the picture stops, the status page shows "No camera signal" and the stream comes back when the camera is woken. That's a camera limit to note, not a box fault.

## 5. Setup hotspot (Intel 9462 access-point mode)

- [ ] Put a wrong WiFi password in `ezcam.conf` and plug in the stick.
- [ ] Within about 2 minutes, an `EZCam-Setup` network appears. Join it (password `ezcamsetup`).
- [ ] The setup page opens by itself (or at `http://10.42.0.1`). Enter the right WiFi details.

**Pass:** the box restarts and joins your WiFi.

## End-to-end checks

- [ ] **Streamlabs:** the Media Source `rtsp://ezcam.local:8554/camera` shows the picture, and the status page says **Streamlabs: Connected**.
- [ ] **Lip sync:** after 1 hour of streaming, speech still lines up with lips.
- [ ] **Lip-sync test:** open it on a phone from the Sound settings and follow it. It says how far the sound is from the picture; after **Use this sound delay**, a second run says about 0 ms. (Before v0.3.0 it never heard the beeps.)
- [ ] **Straight to Twitch:** with the stream key plus `?bandwidthtest=true` at its end, Twitch takes the stream without going live. Press **Go live**: the card says "Live from the box", and [inspector.twitch.tv](https://inspector.twitch.tv) shows the stream with sound. With a wrong key the page says that Twitch doesn't take it. (Before v0.3.0 it never worked.)
- [ ] **Camera unplug:** unplug the Cam Link mid-stream, then plug it back in. The stream returns within about 15 seconds without touching the box.
- [ ] **Mic unplug:** unplug and replug the USB mic. Audio returns; while it's out, the status page shows "No mic (silent audio)".
- [ ] **Power cut:** pull the box's power mid-stream and plug it back in. The box starts by itself, and the stream returns within about 2 minutes.
- [ ] **Spare webcam:** with OBS connected, unplug a webcam that isn't used. The stream goes on without a break.
- [ ] **Webcam:** plug in a USB webcam with the Cam Link unplugged; it's used automatically. Pick it from the camera dropdown (**Settings → Camera and picture**) with both plugged in.
- [ ] **SD card settings:** put `ezcam.conf` on an SD card in the slot, with no USB stick. The status page shows the settings came from it.
- [ ] **Mic chooser:** with a USB mic and a webcam plugged in, pick the webcam's mic in the microphone dropdown (**Settings → Sound**); the Audio row changes to it after the stream restarts. Pick "No microphone" and the stream goes silent. Pick Automatic and the USB mic returns.
- [ ] **Cam Link audio:** with the T7 on the Cam Link, "Cam Link 4K (camera's HDMI audio)" is listed, and choosing it carries the camera's own sound.
- [ ] **Stream password:** set `stream_password`. OBS/Streamlabs with the old address shows nothing; with `rtsp://ezcam:PASSWORD@ezcam.local:8554/camera` the picture returns.
- [ ] **Stream encryption:** set `stream_encryption = true`. The address `rtsps://ezcam:PASSWORD@ezcam.local:8322/camera` plays in OBS and in **Streamlabs** (not yet confirmed anywhere), and `rtsp://ezcam.local:8554/camera` no longer connects. Note the NUC's CPU use with encryption on.
- [ ] **Protected preview:** with both settings on, the preview still plays right on the Live tab, with sound, and asks for nothing but the page's login. Check it on a computer, an iPhone and in Firefox.
- [ ] **Move to two system slots:** boot the v0.1.3 (or newer) installer on a box installed with an older version. It says the drive is rearranged, and afterwards WiFi and the other settings still work without the settings stick.
- [ ] **Kill switch:** press **Stop stream** with OBS connected. The picture goes at once, the webcam's light goes out, and it stays off for a minute. **Start stream** brings it back, also in OBS.
- [ ] **Recording light:** REC shows next to the version about half a minute after OBS connects, and goes out when OBS is closed.
- [ ] **Self-update:** when a newer release exists, the Update card offers it. Install it: the stream runs during the download, the box restarts once, and the card shows the new version.
- [ ] **Onboard mic ignored:** with no USB mic, the status page shows "No mic (silent audio)", never the NUC's headphone/mic jack.
