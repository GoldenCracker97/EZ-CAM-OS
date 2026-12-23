[← EZ-RTSP-OS](../README.md) · [Hardware](hardware.md) · [Install and update](install.md) · [Everyday use](guide.md) · [Security](security.md) · [Troubleshooting](troubleshooting.md) · [Camera tips](camera-tips.md) · [Settings reference](settings.md) · [For developers](developers.md)

# Camera tips

**Canon T7**

- **Auto power off:** set it to **Disable** in the camera menu, or the camera switches off mid-stream.
- **Power:** use a dummy battery (AC adapter), not the battery.
- **Overlays:** the T7 doesn't have a fully clean HDMI output, so some on-screen info may show on the stream. Switch the lens to **manual focus (MF)** to hide the focus box, and press **INFO** until the least information is shown. Check the result in the status page preview.
- The T7 may stop HDMI output after about 30 minutes; see [docs/hardware-test.md](hardware-test.md).

**Webcams**

- Light your face well: webcams look much better, and need no slow-down in dim light.
- **Let it warm up:** a webcam that has been off for a while may deliver slightly fewer frames at first. The Logitech BRIO we test with needs about half an hour to settle, so start the stream 30 minutes before going live.
- The **Logitech BRIO** sends uncompressed video at 1080p 30 fps (light work for the box) but only compressed video at 60 fps. Choose 30 under **Settings → Camera and picture → Frame rate for this camera** if 60 fps stutters.
