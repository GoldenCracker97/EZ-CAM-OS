[← EZ-RTSP-OS](../README.md) · [Hardware](hardware.md) · [Install and update](install.md) · [Everyday use](guide.md) · [Security](security.md) · [Troubleshooting](troubleshooting.md) · [Camera tips](camera-tips.md) · [Settings reference](settings.md) · [For developers](developers.md)

# Security

Out of the box, anyone on your home network can watch the stream and open the status page. The box can't be reached from the internet unless you forward a port to it on your router (don't). To lock it down, set these under **Settings → Passwords** on the status page, or add them to `ezcam.conf`:

```
stream_password = MyStreamPass1
stream_encryption = true
web_password = MyPagePass
setup_hotspot_password = MyHotspotPass
```

| Setting | What it protects |
|---|---|
| `stream_password` | Watching the stream needs the user name `ezcam` and this password: 8 or more characters, letters, numbers and most symbols (not spaces; the page says plainly if a character can't be used). **Make one for me** under **Settings → Passwords** creates a strong one, and **Copy** on the Live tab puts it into the address for you. |
| `stream_encryption` | The stream is encrypted on your network, so captured traffic can't be watched. |
| `web_password` | The status page asks for this password (any user name). |
| `setup_hotspot_password` | Your own password for the `EZCam-Setup` hotspot. Without one, the box makes its own (see below). |

The stream address changes with these settings. The status page always shows the right one:

| Settings | Address for Streamlabs / OBS |
|---|---|
| neither | `rtsp://ezcam.local:8554/camera` |
| password | `rtsp://ezcam:PASSWORD@ezcam.local:8554/camera` |
| encryption | `rtsps://ezcam.local:8322/camera` |
| both | `rtsps://ezcam:PASSWORD@ezcam.local:8322/camera` |

**Copy** on the status page gives the address with your password inside. Anyone who can open the status page can copy it, so set a page password if others use your network. Keep `rtsp_transport=tcp` in the FFmpeg Options.

The status page's preview needs only the page's own login, never the stream password: the box logs in to the stream for you. So whoever can open the status page can see the camera. The picture is always encrypted on its way to the browser.

The preview has its own sound: browsers can't play the stream's AAC sound, so while someone watches the preview the box makes a copy of the picture with the sound in Opus (about 1% of the processor). It stops about 15 seconds after the last preview closes, and never touches the stream that Streamlabs, OBS, SRT and recordings get.

**Settings → Passwords** lists which of these are still open, and a dot on the **Settings** tab shows that something is.

## Built-in protections

These are on for every box, with nothing to set:

| Protection | What it does |
|---|---|
| **HTTPS status page** | The page is encrypted (`https://ezcam.local`), so the page password and settings can't be read off your WiFi. Plain `http://` just sends you to the encrypted page. The browser warns once about the box's own certificate; that is expected. (While the setup hotspot runs, its setup page stays plain, because phones look for it that way.) |
| **Firewall** | Only what the box serves right now can reach it: the status page, the stream ports your settings use, the preview, and SSH only when it is on. It follows your settings by itself. |
| **Own setup WiFi password** | A new box's `EZCam-Setup` hotspot uses the shared password `ezcamsetup`, so it can be set up. Once the box has read a settings stick or joined a network, it makes its own. That password is written at the top of the blank settings file left on the stick, and shown under **Settings → Passwords** (with **Make one for me** for a new one). A box updated from an older version keeps `ezcamsetup` until you change it there. |
| **Wrong-password lockout** | After 5 different wrong page passwords in 10 minutes, that device waits 5 minutes. Other devices aren't affected, and neither is a page left open with an old password. |
| **Least privilege** | The status page runs as its own limited user. It can write only its own state and the overlay pictures, and asks a small helper for everything else (saving settings, restarting, updates). The helper takes a fixed list of requests, checks each one, and never lets the page turn on SSH or change where updates come from. The other services are sandboxed too. |
| **Browser protections** | Other websites can't embed the page or run scripts in it, and it never asks for your camera, microphone or location. |
| **Password reminder** | Until a page password is set, a banner says so (**Not now** hides it for a day). |

Backups (**Settings → This box → Download backup**) never contain a password, key or token. Restoring one keeps the box's own. It never changes the WiFi, SSH or the update server either.

What this does not cover: the box keeps its settings (with your WiFi password) on its own drive, readable only by the box itself. The settings stick doesn't keep them: once the box has saved them, it replaces the file on the stick with a blank one.
