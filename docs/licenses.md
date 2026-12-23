# Licenses

**EZ-RTSP-OS itself** (everything in this repository): GNU General Public License, version 3. The full text is in [LICENSE](../LICENSE), and on the box in `/usr/share/doc/ezcam/LICENSE`.

Copyright (C) 2026 GoldenCracker97. This program comes with no warranty, to the extent the law allows; see sections 15 to 17 of the license.

## What else is in the image

The installer and the system image also contain software made by others. Each part keeps its own license, and the GPL above doesn't change that.

| Software | License | Source code |
|---|---|---|
| [MediaMTX](https://github.com/bluenviron/mediamtx), the stream server | MIT | Its GitHub releases; the exact version is in `os/mediamtx.version` |
| [Debian 13](https://www.debian.org) packages: the Linux kernel, systemd, FFmpeg, Python, Flask, NetworkManager and others | Various, mostly GPL, LGPL, MIT and BSD | [Debian's source packages](https://www.debian.org/distrib/packages), and every past version at [snapshot.debian.org](https://snapshot.debian.org) |
| Firmware for WiFi, graphics and processors, and Intel's video driver (Debian's `non-free` and `non-free-firmware` parts) | The makers' own terms, which allow passing it on | Not available for all of it |

The license of each package is on the box in `/usr/share/doc/<package>/copyright`. The list of packages is in `os/system/mkosi.conf` and `os/installer/config/package-lists/installer.list.chroot`.

Twitch, Streamlabs, OBS, Elgato, Logitech, Canon and other names belong to their owners. This project isn't connected to any of them.
