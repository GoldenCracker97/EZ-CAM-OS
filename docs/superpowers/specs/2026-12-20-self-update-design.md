# Self-update from the status page — design

Date: 2026-12-20
Status: Approved in conversation ("Build update button")

## Intent

Updating today means flashing a USB stick and booting the box from it with a
screen attached. The user wants the box to update itself from the project's
GitHub releases, started by a button on the status page. It must never update
on its own, and a failed or interrupted update must not leave the box unusable.

## What the user sees

```
UPDATE
Version v0.1.3 is installed.
Version v0.1.4 is available.   [ Install update ]
```

- The box looks for a newer release when the status page is opened (at most
  every few hours) and when "Check now" is clicked.
- "Install update" asks for confirmation, then shows progress (downloading,
  checking, writing). The stream keeps running until the box restarts at the
  end; the restart takes about a minute.
- After the restart the card shows the new version. If the new version did not
  start properly, the box is back on the old version and the card says so.
- A box installed before this feature shows: "This box needs one install from
  a USB stick before it can update itself."

## Rules

- Never automatic. Only the button starts an install.
- Two system slots on the drive. The running slot is never written; an update
  goes to the other slot.
- The download is verified against the release's `SHA256SUMS` (fetched over
  HTTPS from the same release) before anything is written, and the written
  system is checked after writing.
- The new version gets two start attempts. It is accepted only after the box
  is healthy (status page and stream server both answering). If it is not
  healthy within 3 minutes the box restarts; after two failed attempts the
  boot loader goes back to the previous version by itself.
- Settings (the data partition) are untouched by updates.
- Moving an existing box to the two-slot layout needs one install from a USB
  stick. That install keeps the saved settings.

## Non-goals

- Automatic or scheduled updates.
- Signed releases (the box trusts the GitHub repository over HTTPS; signing
  with a project key is a possible later step).
- Updating a box that has no network route to GitHub.
- Recovering from a new version that hangs before it can restart itself:
  switching the box off and on twice makes the boot loader fall back.

## Approaches

1. **Two slots, own small updater, boot loader's try counter (chosen).**
   Power-cut safe, automatic fallback, and the logic is small enough to unit
   test and to exercise in the VM test.
2. **systemd-sysupdate.** Built for this, but its matching rules and signature
   handling would be configured blind here, with slow test cycles.
3. **Overwrite the running system in place.** No layout change, but a power
   cut mid-write would brick the box.
4. **Update only the Python code.** Small downloads, but system changes would
   still need the stick, and the two could drift apart.

## How it gets made (my calls)

**Drive layout** (GPT): `ezcam-esp` 512 MiB, two 4 GiB root partitions, then
`ezcam-data`. A root partition's label names what it holds:
`ezcam-root-<version>`, or `ezcam-root-empty`.

**Boot.** Each version has one boot file (UKI) on the ESP,
`EFI/Linux/ezcam_<version>.efi`, whose kernel command line says
`root=PARTLABEL=ezcam-root-<version>`. systemd-boot starts the newest. A new
version is installed as `ezcam_<version>+2.efi` (two tries left); systemd-boot
counts the tries down and stops using it at zero.

**Release assets** (built by CI for each tag): `ezcam-installer-<v>.iso`,
`ezcam-root-<v>.raw.zst`, `ezcam-uki-<v>.efi`, `SHA256SUMS`, `ezcam.conf`.

**Updater** (`python3 -m ezcam.update check|install|bless`):
- `check`: asks `https://api.github.com/repos/<repo>/releases/latest` (the
  repo is recorded in the image at build time), compares versions, records the
  result in `/run/ezcam/update.json`.
- `install`: needs the two-slot layout and the three assets. Downloads to
  `/data/update`, verifies SHA-256, writes the root image to the inactive
  slot, checks it with `fsck.erofs`, relabels the slot, removes other
  versions' boot files (never the running one), adds the new boot file with
  the try counter, cleans up, restarts.
- `bless` (at every start): if the running version is still on trial, wait up
  to 3 minutes for the status page and the stream server; healthy → remove the
  try counter; not healthy → restart. Also records a version that ran out of
  tries so the status page can say the update failed.
- systemd's own `systemd-bless-boot` is masked so only the health check
  accepts a version.

**Installer.** Blank drive: creates the two-slot layout. Two-slot drive:
rewrites the ESP and the first slot, keeps data. Old one-slot drive: copies
`ezcam.conf`, `ssh/` and `tls/` from the data partition into memory,
recreates the layout, puts them back.

**Testing hook.** `update_url` in `ezcam.conf` points the updater at another
server speaking the same API. The VM test uses it to install a good update
(and checks the box runs the new version) and a deliberately unhealthy one
(and checks the box falls back).

## Left to the builder

- Exact timings for cache age and progress reporting.
- Wording on the status page.
