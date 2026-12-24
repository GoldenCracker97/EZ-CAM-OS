[← EZ-CAM-OS](../README.md) · [Hardware](hardware.md) · [Install and update](install.md) · [Everyday use](guide.md) · [Security](security.md) · [Troubleshooting](troubleshooting.md) · [Camera tips](camera-tips.md) · [Settings reference](settings.md) · [For developers](developers.md)

# Everyday use

## Changing settings

Either:

- **Edit the file:** change `ezcam.conf` on your stick on any computer, then plug the stick into the box. The box picks it up within seconds; no restart needed. Only the settings the file fills in change; empty lines and lines starting with `#` leave the box's setting as it is, so a stick with just your WiFi details won't undo what you set on the status page. Afterwards the box blanks the file on the stick (no passwords left on it). A password can't be removed from a stick; do that on the status page.
- **Use the status page:** `https://ezcam.local`. Everything you can set is on the **Settings** tab, sorted into nine topics, with a search box on top. Changes collect in a bar that says what saving does to the stream; press **Save** or **Discard**.

## Choosing the camera

With an HDMI capture device (Cam Link or capture stick) and a webcam plugged in, the box uses the **capture device**. To use the webcam instead, pick it from the camera dropdown under **Settings → Camera and picture** (the list updates by itself when you plug a camera in), or put its name in `ezcam.conf`:

```
camera = HD Pro Webcam C920
```

If the chosen camera is unplugged, the box switches back to the automatic choice and says so on the status page. Plugging in another webcam or microphone never takes over a running stream: on automatic, the ones in use stay. Only an HDMI capture device goes before a webcam.

## Choosing the microphone

By default the box picks the microphone itself: a dedicated **USB mic** if one is plugged in, otherwise the **webcam's built-in mic**, otherwise silent audio. To override that, use the microphone dropdown under **Settings → Sound**, or set it in `ezcam.conf`:

```
mic = HD Pro Webcam C920
```

- `mic = auto` is the default behaviour above.
- `mic = none` sends silent audio, for when the mic is on the streaming computer instead.
- With a Cam Link, the camera's own sound (carried over HDMI) appears in the list as **Cam Link 4K**. Automatic never picks it.

If the chosen microphone is unplugged, the box switches back to the automatic choice and says so on the status page. Changing the microphone restarts the stream for a few seconds.

## Sound and picture in sync

A webcam needs a moment to capture and compress each picture, while a USB mic delivers sound almost at once, so the sound can come slightly **before** the picture. The box times every picture from the moment the camera took it, and since v0.1.9 the stream server passes the box's own timing on to Streamlabs and OBS unchanged. Before, it stamped packets on arrival, which could shift the sound by about a fifth of a second.

**Let the box measure it:** open **https://ezcam.local/sync** on your phone, turn its sound up, hold the screen toward the camera close to the mic, and press **Start**. The phone flashes and beeps for about 30 seconds. The box watches its own stream for the flashes, listens for the beeps, and offers the matching **Sound delay**. It's good to a few tens of milliseconds. The box records its own stream for 30 seconds first and measures the recording afterwards, so a busy box can't miss flashes, and stray sounds or flashes are left out. **Use this delay** keeps the result for the camera in use: each camera remembers its own sound delay, and switching cameras applies it by itself. You can also set it by hand under **Settings → Camera and picture** (`audio_delay_ms`).

The **Microphone** card on the **Live** tab shows the level as you speak (the bar turns red when it's too loud), with **Mute** and a **Gain** slider. Both change the stream at once, without a restart. If an unmuted microphone stays silent for a minute while streaming, the Status card and the timeline say so.

## Camera picture and lighting presets

**Settings → Camera and picture** lists the picture controls your camera offers: brightness, contrast, gain, white balance, exposure, focus, zoom and flicker. Changes show at once and are saved for that camera model, then put back every time it streams. **Reset** returns to the camera's own defaults. Settings the camera handles itself while an automatic mode is on are greyed out.

**Presets** set gain and brightness for the light you have, worked out from each camera's own ranges:

- **Bright room:** automatic exposure, normal gain.
- **Dim room:** more gain and brightness, and 30 fps for this camera, which lets in twice the light of 60.
- **Night:** full gain, and 30 fps for this camera.

**Frame rate for this camera** gives each camera its own frame rate (for example 60 for the BRIO, 30 for a
webcam in a dim corner); "Same as the general setting" follows **Frame rate** under Video. A frame-rate change
restarts the stream for a moment.

## Backup recordings

The box keeps the stream on its own drive, so nothing is lost if the network or the streaming PC fails. By default it records **while Streamlabs or OBS is connected**, sparing the drive (and for 5 minutes after they drop out, so a network failure leaves no gap), in 4-hour files (a new file also starts whenever the stream restarts), and keeps the **last 8 hours**. **Settings → Recording** changes:

- when it records (or **always**),
- how many hours it keeps,
- how long each file is,
- a space limit.

A tenth of the drive is always left free, oldest files first.

**Recordings** shows a meter of the drive's space (recordings, other, free), the **space available for recordings** with about how many hours it holds at your current bitrate, and whether the hours you keep fit (right beside the recording settings). It lists the files with **Download** and **Delete** buttons, and **Delete all recordings** clears them (the file being recorded right now is kept); they play in VLC or any video player. A file's size follows the video bitrate: at 30 Mbps an hour is about 13.5 GB, at 20 Mbps about 9 GB, at 12 Mbps about 5.4 GB. Old recordings are deleted a whole file at a time, so the box holds up to the hours you keep plus one file. Saved videos made in the Workspace are listed at the top with a **Saved** badge, and a recording that went into one says so. The box never records without its data partition. The default (record only while streaming) also spares the SSD: recording around the clock writes about 130 GB a day at 12 Mbps.

### Clips

**Recordings → Clips** gives you any part of a recording without waiting: pick the recording, a start and an end (up to 2 hours), then **Watch** it in the page or **Download** an MP4. It is cut straight from the recording, so the stream keeps running and nothing is re-encoded.

## Settings backup

**Settings → This box → Download backup** saves one file with your settings, each camera's picture settings, and your logo and Be right back pictures. It holds **no passwords, keys or tokens**. **Restore** reads such a file, lists what would change, and applies it when you confirm; the box keeps its own passwords and WiFi (on a new box, set them as usual). A file with settings the box can't use is refused before anything changes.

## Finding the box on your network

The box announces itself on your network as **EZCam (its name)**, with its status page and stream, so network browsers and apps that look for cameras can find it. Nothing secret is announced.

## Workspace: shrink and join recordings

**Workspace**, on the **Recordings** tab of the computer page, turns a recorded stream, or part of it, into **one file**, smaller or simply joined. Pick the stream, trim its start and end, pick a preset (or adjust it), and **Add to queue**:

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

## Picture extras

All off by default, under **Settings → Extras**:

- **Second camera in a corner:** any other connected camera, in the corner and at the width you choose (720p at 30 fps at most, to save USB bandwidth and work). It needs its own USB port. With **Camera** on Automatic it is never the main picture, unless it is the only camera connected: then it stands in until the other one is back. This is the heaviest extra, so try it with your cameras and watch **Box health**.
- **Logo:** upload a PNG (see-through parts stay see-through), pick a corner and a width.
- **Be right back:** adds a button to the **Live** tab that switches the picture to a card and back at once, without restarting the stream. Upload your own card (PNG or JPEG) or use the plain one. The microphone stays on; mute it on the Live tab if you like.

They're drawn on the graphics chip. If they keep stopping the stream, the box turns them off and says so on the page and the timeline; they get one more try at the next start of the stream, and restarting the box brings them back. Clocks and alerts belong in Streamlabs or OBS, which do them well.

## Straight to Twitch

The box can stream to your Twitch channel itself, without Streamlabs or OBS (no overlays or scenes). Add your **stream key** under **Settings → Twitch** (Twitch: Creator Dashboard → Settings → Stream). It's never shown on the page and is hidden in the logs. Then choose a mode:

- **Manual:** **Go live** and **Stop** buttons on the Live tab.
- **Backup:** if Streamlabs or OBS drops out after streaming for at least 5 minutes and isn't back within 20 seconds, the box takes over until it comes back, for at most 10 minutes by default.
  - Closing Streamlabs at the end of a stream looks the same as a crash, so the box may go live for that time; press **Stop** on the Live tab to end it.
  - Don't use Backup if you sometimes close Streamlabs before ending the stream on Twitch.
- **Always:** the box is your streamer.

It sends 6 Mbps by default (Twitch's usual limit), re-encoded on the graphics chip.

## When you're live

The box can find out when you are actually live, not just when Streamlabs or OBS is open. **Settings → Twitch → Find out when I'm live from**:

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

## The kill switch

**Stop stream** on the status page turns the camera and the microphone off at once, for everyone: Streamlabs, OBS, Twitch from the box, the preview and the recording. It never asks first, not even while you're live.

- It stays off until you press **Start stream** or the box restarts. Changing settings doesn't bring it back. Installing an update restarts the box, so that does.
- The page says **Stream stopped** only once the stream is really gone. If it can't stop it, it says so: unplug the camera or the box.
- If the box was streaming to Twitch itself, press **Go live** again afterwards. With Twitch set to **Always**, it goes live again by itself.
- The box can't end a Twitch stream that Streamlabs or OBS sends. Viewers there lose the camera picture, but the rest of the scene stays on until you end the stream in Streamlabs or OBS.

## The status page

The installed version is shown next to the name at the top of every tab.

A new box shows a short **Finish setting up** list on the **Live** tab: camera found, on your network, stream opened in Streamlabs or OBS, page password set. It ticks itself off and goes away when all are done, or with **Hide this**.

- **On every tab:** a red **REC** light next to the version while the box is recording, and **Stop stream**, the kill switch (on the phone page it's on the **Live** tab).
- **Live:** the preview (press its speaker for sound), the recording light with how long it has been recording or why it isn't, the stream addresses with **Copy** buttons, the Microphone card (level, mute, gain), the Be right back and Twitch buttons when turned on, the Status card (camera, picture, audio, encoder, decoding, network, whether Streamlabs or OBS is connected) and **Box health**.
- **Recordings:** the drive space meter, the recordings with **Download** and **Delete** (a **Saved** badge marks saved videos, a **Live** badge recordings made while live), and **Clips**. On the computer page also the [Workspace](#workspace-shrink-and-join-recordings).
- **Settings:** nine topics: **Camera and picture**, **Sound**, **Stream** (quality, format, password, encryption), **Extras** (second camera, logo, Be right back), **Recording**, **Twitch**, **WiFi**, **Passwords** and **This box** (name, theme, backup). Each shows what it is set to now. Settings most people never need are folded under **Advanced**. On a computer the preview sits beside the camera's picture controls.
- **System:** **Update**, **Restart the box**, **Stability** and **Logs**. **Stability** sums up the last 24 hours and 7 days from the kept logs: streaming time, stutter, stream restarts, network drops, frames lost by viewers, SRT packets lost, unclean shutdowns and automatic changes.

The box picks the page by itself on every visit: the phone page on a phone, the desktop page on a computer or tablet. **Desktop view** (phone page, **System** tab) and **Phone view** (desktop page, menu) switch by hand; a bar at the top then offers **Switch back**. The next visit is automatic again. The phone page has the same tabs, without the Workspace, laid out to fit the screen without scrolling. While you're live a **LIVE** badge with a timer shows at the top of every page, and while the Workspace has the stream stopped a banner shows the progress with a **Cancel** button. A ⚠ marks every setting that interrupts the stream; hover over it or tap it for an explanation.

**Logs** are kept on the box across restarts, power cuts and updates (up to 300 MB, oldest removed first). **Timeline** lists what happened, one line each: starts and shutdowns (including ones that were not clean), stream starts and stops with the camera, picture size, microphone and how the video is decoded, cameras and microphones plugged in or out, streaming software connecting, network changes, settings changes and every update step. **Details** shows everything each part of the box wrote. **Download logs** saves one text file for the span you pick (since the box started, the last 24 hours, the last 7 days or everything kept) with the status, the connected devices and their drivers, the timeline and the logs. It contains no passwords.

---

## Built for stable streaming

The box looks after the stream by itself and says on the timeline when it steps in:

- **Steady webcam frame rate.** In dim light a webcam normally slows down to let in more light (a C920 drops from 30 to 24 or 15 fps), which looks like stutter. The box turns that off; the picture may be a little darker instead.
- **Hardware decoding with a fallback.** Webcams send compressed (JPEG) video at full HD. The graphics chip decodes it when it can (**Decoding** on the Status card); if that keeps failing, the processor takes over until the next restart. A small PC's processor can't decode full-HD JPEG at 60 fps smoothly, so without the graphics chip's decoder an automatic frame rate stops at 30 fps, and the Status card says why.
- **Frame rate steps down when the box can't keep up.** On automatic frame rate, a minute of stutter with the processor above 90%, or a stream that has fallen 8 seconds behind, lowers 60 fps to 30 fps (and 30 to 15) until the next restart or settings change. A frame rate you chose is left alone; if it is too much, the stream starts again every 10 minutes or so to catch up, and the page says so.
- **No power saving where it hurts.** WiFi and USB power saving are off: both cause sudden lag and dropouts.
- **Room for weak WiFi.** The stream server holds several seconds of video for each viewer, so a short WiFi dip on the streaming computer's side doesn't throw frames away.
- **Restarts instead of freezes.** The stream restarts by itself if video stops. The PC's hardware watchdog restarts the whole box if the system ever stops answering. If the stream keeps restarting (4 times in an hour), the Status card and the timeline say so.
- **Safe updates.** A new version runs on trial; if it isn't healthy, the box goes back to the previous one.
- **Tested before every release:** each change is installed in a virtual machine, updated, rolled back, and made to stream for 15 minutes without a single restart.
