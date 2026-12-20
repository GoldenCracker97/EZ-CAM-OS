# Self-update — implementation plan

**Goal:** an "Install update" button that installs the latest GitHub release into a second system slot, with automatic fallback.

**Spec:** `docs/superpowers/specs/2026-12-20-self-update-design.md`

**Global constraints:** never automatic. Never write the running slot or delete the running version's boot file. Verify SHA-256 before writing. Labels: `ezcam-esp`, `ezcam-root-<version>` / `ezcam-root-empty`, `ezcam-data`. Boot files: `EFI/Linux/ezcam_<version>.efi`, trial name `ezcam_<version>+2.efi`. Version strings: `[A-Za-z0-9._-]`, at most 25 characters. Health wait 180 s. Test first.

## Review focus

1. Box on the old one-slot layout: no install offered, clear message.
2. Release without the update assets (v0.1.2 and older): no install offered.
3. Checksum mismatch or download cut short: nothing written, error shown, old system untouched.
4. Two updates in a row without a restart in between: the running slot is still never chosen.
5. Installer on an old one-slot box: settings survive the repartition.

## Tasks

1. **Update logic** (`src/ezcam/update.py`, `tests/test_update.py`): versions, release parsing, checksums, slot finding, boot-file naming and pruning, state file.
2. **Updater commands** (same module): `check`, `install`, `bless`, with injected download and command runner; tests with fakes and temp dirs.
3. **Config and web** (`config.py`, `web/`, `status.py`, tests): `update_url`; `GET /api/update`, `POST /api/update/check`, `POST /api/update/install`; Update card.
4. **Installer** (`installer.py`, tests): two-slot layout, versioned labels, migration from the old layout keeping settings.
5. **Image and build** (`os/system`, `scripts/build.sh`, `ci.yml`, tests): units for check, install and bless; mask `systemd-bless-boot`; packages `zstd`, `erofs-utils`; versioned kernel command line and boot file; build info; release assets and `SHA256SUMS`; test update payloads.
6. **VM test** (`tests/vm/smoke.sh`): good update → running the new version; unhealthy update → back on the previous version.
7. **Docs**: README (updating, first-time note), hardware checklist.
