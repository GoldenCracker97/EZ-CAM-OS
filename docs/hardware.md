[← EZ-RTSP-OS](../README.md) · [Hardware](hardware.md) · [Install and update](install.md) · [Everyday use](guide.md) · [Security](security.md) · [Troubleshooting](troubleshooting.md) · [Camera tips](camera-tips.md) · [Settings reference](settings.md) · [For developers](developers.md)

# Hardware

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
| Canon EOS Rebel T7 (through the Cam Link 4K) | ✅ Tested; see [Camera tips](camera-tips.md#camera-tips) |

If you try other hardware, the **Download logs** file on the status page lists every connected device and the driver it got: please attach it to an issue.
