[← EZ-CAM-OS](../README.md) · [Hardware](hardware.md) · [Install and update](install.md) · [Everyday use](guide.md) · [Security](security.md) · [Troubleshooting](troubleshooting.md) · [Camera tips](camera-tips.md) · [Settings reference](settings.md) · [For developers](developers.md)

# Troubleshooting

## If the box can't join your WiFi

About 90 seconds after starting without a network, the box creates its own WiFi network:

- **Network:** `EZCam-Setup`
- **Password:** the box's own, written at the top of the settings file it left on your USB stick or SD card (`# This box's setup WiFi password (EZCam-Setup): …`) and shown under **Settings → Passwords**. A new box that hasn't read a stick or joined a network yet uses `ezcamsetup`, so after a typo in the WiFi details you can join again with the same password. You can set your own with `setup_hotspot_password`.

Join it with your phone. A setup page should open by itself; if not, go to **http://10.42.0.1**. Enter your WiFi details, and the box restarts and joins your WiFi. While the hotspot is on, the box keeps retrying your WiFi every few minutes; with a phone connected, only after 15 minutes, so you can finish in peace.

You can also just fix `ezcam.conf` on the stick and plug it in. A network cable works too: wired Ethernet is used automatically.

If your router is set to **WPA3 only**, the box needs to know: set **Settings → WiFi → Advanced → Security** to **WPA3 only** (or `wifi_security = wpa3` in `ezcam.conf`). Mixed WPA2/WPA3 routers work with the default.

## Forgot the page password

Put a settings file on a USB stick or SD card with just this line, and plug it into the box:

```
remove_web_password = yes
```

About 30 seconds later the page opens without a password; set a new one under **Settings → Passwords**. (Or write `web_password = YourNewPassword` instead, to set a new one straight away.)

## Other problems

Open **https://ezcam.local**:

| Status page says | What to do |
|---|---|
| No camera connected | Check the camera's or capture device's USB cable. |
| No camera signal | The camera is off, asleep, or its HDMI cable is loose. |
| Settings from: Not set up yet | Plug in a USB stick or SD card with `ezcam.conf` on it. |
| The picture is stuttering | See the line under it: the camera, the box or uneven frames. Check **Box health** and the timeline. |
| No hardware video encoder was found | The PC has no usable Intel or AMD graphics chip; see [Hardware](hardware.md#hardware). |
| Frame rate lowered to 30 fps | The box couldn't keep up at 60 fps. Choose a frame rate under **Settings → Camera and picture** to change it. |
| The stream restarted N times in the last hour | The timeline shows the reason before each restart. |
| Streamlabs: Not connected | Check the address in your Media Source (see [step 5](install.md#5-add-it-to-streamlabs-or-obs)). |
| Warnings under Status | A setting in `ezcam.conf` was wrong and its default was used instead; the message says which. |

**Timeline lines and what they mean:**

| Timeline says | Meaning |
|---|---|
| `Stutter: … (camera delivered X of Y fps)` | The camera itself is sending fewer frames: often dim light, a slow USB port or a long cable. |
| `Stutter: … (the box encoded X of Y fps)` | The box can't keep up: lower the frame rate or the bitrate. |
| `The box could not keep up, and the stream was … s behind; …` | These settings are too much for the box, and it made them easier by itself. HEVC, 60 fps, a second camera and a logo cost the most. Changing any video setting tries the old ones again. |
| `Stutter: … (frames arrived unevenly …)` | The camera sends its full rate but in bursts; usually a busy USB bus. |
| `No video for over …; restarting the stream` | The camera stopped sending; the box restarted the stream. |
| `The last shutdown was not clean` | The power was cut or the box crashed; the last few seconds of logs may be missing. |
| `Hardware JPEG decoding kept failing` | The processor now decodes the webcam's video, which is heavier. |
| `Network connection lost` | WiFi dropped; the box reconnects by itself. If this happens often, switch to SRT, a non-radar (non-DFS) WiFi channel, or a cable. |
| `A viewer's network fell behind: …` | The streaming computer's connection couldn't keep up, so that viewer lost frames; the stream itself was fine. Move the streaming computer or the box closer to the router, use a cable, or lower the bitrate. |

When asking for help, attach the file from **System → Logs → Download logs**.
