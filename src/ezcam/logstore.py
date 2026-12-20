"""Keep the box's logs across restarts, power cuts and updates.

The system is read-only with a throw-away layer on top, so by itself the journal lives in
memory and is gone after a restart. Early in the start, before the journal is moved out of
memory, this binds a folder on the data partition over the journal's own folder. The data
partition is not touched by updates, so the logs survive those too.

Nothing here may stop the box from starting: on any problem the logs simply stay in memory.

    python3 -m ezcam.logstore start     (early in the start)
    python3 -m ezcam.logstore stop      (at shutdown)
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .events import event
from .paths import LOG_DIR

VAR_JOURNAL = Path("/var/log/journal")
MACHINE_ID_FILE = Path("/etc/machine-id")
NOT_KEPT = "Logs are not being kept across restarts: "


def _machine_id(path: Path) -> str | None:
    try:
        text = path.read_text().strip()
    except OSError:
        return None
    return text if len(text) == 32 and all(c in "0123456789abcdef" for c in text) else None


KEEP_OTHER_IDS = 3


def _prune_other_ids(store: Path, current: str | None) -> None:
    """The journal trims only the running machine's folder; keep a few others, newest first."""
    try:
        others = [d for d in store.iterdir() if d.is_dir() and d.name != current]
        others.sort(key=lambda d: d.stat().st_mtime, reverse=True)
        for d in others[KEEP_OTHER_IDS:]:
            shutil.rmtree(d, ignore_errors=True)
    except OSError:
        pass


def disk_health(ext4_dir: Path = Path("/sys/fs/ext4"), mounts: str | None = None, usage=shutil.disk_usage,
                data: Path = LOG_DIR.parent) -> None:
    """Put problems with the data partition on the timeline: recorded errors and low space."""
    try:
        mounts = Path("/proc/self/mounts").read_text() if mounts is None else mounts
        device = next((f[0] for f in (line.split() for line in mounts.splitlines())
                       if len(f) > 2 and f[1] == str(data)), None)
        if device:
            errors = (ext4_dir / Path(device).name / "errors_count").read_text().strip()
            if errors.isdigit() and int(errors) > 0:
                event(f"The data partition has recorded {int(errors)} errors since it was made; settings and logs "
                      "are kept there", "warning")
    except OSError:
        pass
    try:
        total, _used, free = usage(data)
        if total and free / total < 0.10:
            event(f"The data partition is nearly full ({round(free * 100 / total)}% free)", "warning")
    except OSError:
        pass


def start(version: str, log_dir: Path = LOG_DIR, var_journal: Path = VAR_JOURNAL,
          machine_id_file: Path = MACHINE_ID_FILE, is_mount=os.path.ismount, run=subprocess.run) -> int:
    started = f"Box started: version {version}"
    if not is_mount(log_dir.parent):
        event(started)
        event(NOT_KEPT + "the data partition is not available.", "warning")
        return 0
    marker = log_dir / "running"
    unclean = marker.exists()                       # a clean shutdown removes it
    event(started + (". The last shutdown was not clean (power cut or crash), so the last few "
                     "seconds of logs before it may be missing." if unclean else ""))
    if log_dir == LOG_DIR:                          # only on the box itself
        disk_health()
    store = log_dir / "journal"
    try:
        store.mkdir(parents=True, exist_ok=True)
        var_journal.mkdir(parents=True, exist_ok=True)
        marker.touch()
        _prune_other_ids(store, _machine_id(machine_id_file))
        # The whole folder: logs stay readable even if this box's machine ID ever changes.
        result = run(["mount", "--bind", str(store), str(var_journal)], capture_output=True)
    except OSError as e:
        event(NOT_KEPT + str(e), "warning")
        return 0
    if result.returncode != 0:
        event(NOT_KEPT + ((result.stderr or b"").decode(errors="replace").strip() or "the folder could not be mounted"),
              "warning")
    return 0


def stop(log_dir: Path = LOG_DIR, var_journal: Path = VAR_JOURNAL, machine_id_file: Path = MACHINE_ID_FILE,
         is_mount=os.path.ismount, run=subprocess.run) -> int:
    if not is_mount(log_dir.parent) or not (log_dir / "journal").is_dir():
        return 0
    event("Box shutting down")
    try:
        # Everything said so far is written out, then the journal goes back to memory,
        # so its folder (and then the data partition) can be unmounted cleanly.
        run(["journalctl", "--sync"], capture_output=True)
        run(["journalctl", "--relinquish-var"], capture_output=True)
        run(["umount", str(var_journal)], capture_output=True)
        (log_dir / "running").unlink(missing_ok=True)
        run(["sync"], capture_output=True)
    except OSError:
        pass
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["stop"]:
        return stop()
    from .update import read_build_info

    return start(read_build_info()["version"])


if __name__ == "__main__":
    raise SystemExit(main())
