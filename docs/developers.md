[← EZ-CAM-OS](../README.md) · [Hardware](hardware.md) · [Install and update](install.md) · [Everyday use](guide.md) · [Security](security.md) · [Troubleshooting](troubleshooting.md) · [Camera tips](camera-tips.md) · [Settings reference](settings.md) · [For developers](developers.md)

# For developers

- `src/ezcam/`: the Python control software: settings, camera and mic detection, the FFmpeg command, WiFi and hotspot, the watchdog, timeline and kept logs, the status page, self-update and the installer.
- `os/system/`: the system image ([mkosi](https://github.com/systemd/mkosi), Debian 13). The root is read-only with a throw-away layer on top; settings and logs live on a small data partition; [MediaMTX](https://github.com/bluenviron/mediamtx) serves RTSP and the WebRTC preview.
- `os/installer/`: the installer ISO ([live-build](https://live-team.pages.debian.net/live-manual/)).
- `tests/`: unit tests, and `tests/vm/smoke.sh`, the end-to-end test in a virtual machine.
- Design notes: [docs/superpowers/specs/](superpowers/specs/).

Run the unit tests:

```bash
pip install pytest flask && python -m pytest
```

Build the installer ISO (needs Docker; output goes to `out/`):

```bash
scripts/build.sh
```

Test it in a virtual machine (needs QEMU, OVMF and FFmpeg; KVM makes it much faster). It installs, checks the box, streams from the kernel's virtual test camera for 15 minutes, updates, self-updates and rolls back. `SOAK_S` shortens the streaming run:

```bash
SOAK_S=60 tests/vm/smoke.sh out/ezcam-installer-*.iso build/test-updates
```

**Before a pull request**, `tests/check-all.sh` runs everything that can be checked without a real box: the unit tests, the browser checks with a usual and a wide font, everything that uses FFmpeg with the box's own version, a real Firefox and Safari's engine (in Docker), and a booted box with the current source, where pretend USB microphones and a webcam are plugged in and out while it streams. `--quick` leaves the virtual machine out.

**A box's life in fast forward.** `python3 tests/life.py [seed] [rounds]` runs the box's real control logic (stream starter, watchdog, plug logic, settings, recording, Twitch, stop button) on a pretend box with its own clock: weeks in a minute. Random things happen to it, and after each round it must do exactly what its settings say. A finding names the seed; the same seed plays the same life again, and `--say` tells it line by line. `tests/test_network_life.py` does the same with WiFi, router, cable and phone, and `tests/test_update_powercut.py` cuts the power at every step of an update.

**A booted box in minutes.** `tests/vm/dev.py --keep` boots the newest image built here and copies the current source in; `tests/vm/dev.py --run "journalctl -u ezcam-pipeline"` copies it in again and runs a command there as root. `--source <folder>` takes another checkout, to see whether an old version had a bug too. A change to the package list or the kernel needs a new build.

**Breaking it on purpose.** With that VM running:

| Command | What it does |
|---|---|
| `tests/vm/dev.py --look CMD` | runs CMD there without copying or restarting anything |
| `tests/vm/dev.py --break [WAYS]` | kills, freezes and starves its parts, sets the clock, fills the drive, darkens the camera, pulls the network cable, and checks that it mends itself (`tests/vm/break_it.py`) |
| `tests/vm/dev.py --power-cut 3` | pulls its plug three times while it writes |
| `tests/vm/dev.py --sticks` | settings sticks in FAT, exFAT and NTFS, and one with two partitions |
| `tests/vm/dev.py --run "SLOW=4 python3 /run/wifi_test.py"` | a pretend WiFi with a router and a phone: odd names and passwords, WPA3, the setup hotspot, and the way back |
| `tests/vm/dev.py --run "python3 /run/soak.py 30"` | half an hour of questions, saves and lost connections: nothing may grow |

`tests/vm/upgrade.py <folder with a release's files>` updates a VM from that release to the version built here, and back. **Before a release, run it with the latest release's files**: it is the step every box in use takes.

**Reading a log.** `scripts/read-log.py <downloaded log>` tells its short story: every interruption with what came just before it, how steady the camera was, the viewers' connections, unknown errors, and whether a password can be read in it.

**CI** runs the unit tests and the browser checks on every pull request, push to `main` and release tag, then builds the image and runs the VM test. A newer push cancels an older pull request run, and pull requests that change only documentation skip the image build.

**Monthly refresh:** `.github/workflows/refresh.yml` runs on the 3rd of each month, or by hand from the Actions tab, where **dry run** only builds and tests, and **force** publishes even if the latest release is recent. It creates the next patch release on `main` and calls the CI workflow to build, test and attach it. If that build fails, it deletes the release again.

**Releases:** publish a GitHub release with a new `vX.Y.Z` tag on `main`. CI then attaches the installer ISO, a sample `ezcam.conf`, and the files a box downloads to update itself (`ezcam-root-<version>.raw.zst`, `ezcam-uki-<version>.efi`, `SHA256SUMS`), about 20 minutes later.

**A newer FFmpeg or stream server** can change things that no unit test sees. After changing `os/mediamtx.version`, or when Debian's FFmpeg changes, run `tests/check-all.sh`: `tests/box/stream.py` tries straight to Twitch, the lip-sync test, mute, the Be Right Back card, recording and the Workspace for real.

**Browser checks.** `tests/ui/run-all.sh` runs every check of the status page in a real browser, on a computer and a phone screen, in about two minutes (needs Playwright, FFmpeg and `scripts/fetch-mediamtx.sh`).

**Preview check.** `node tests/ui/preview.js` plays a stand-in camera through the real stream server and the status page in a browser (run `scripts/fetch-mediamtx.sh` once first). `node tests/ui/killswitch.js` presses the kill switch the same way.

**README pictures.** `node tests/ui/screenshots.js` retakes them from the sample status page (sample data only; the preview shows the silhouette in `tests/ui/assets/sample-preview.png`).
