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
    machine_id = _machine_id(machine_id_file)
    if machine_id is None:
        event(NOT_KEPT + "this box has no machine ID.", "warning")
        return 0
    try:
        store, target = log_dir / "journal", var_journal / machine_id
        store.mkdir(parents=True, exist_ok=True)
        target.mkdir(parents=True, exist_ok=True)
        marker.touch()
        result = run(["mount", "--bind", str(store), str(target)], capture_output=True)
    except OSError as e:
        event(NOT_KEPT + str(e), "warning")
        return 0
    if result.returncode != 0:
        event(NOT_KEPT + ((result.stderr or b"").decode(errors="replace").strip() or "the folder could not be mounted"),
              "warning")
    return 0


def stop(log_dir: Path = LOG_DIR, var_journal: Path = VAR_JOURNAL, machine_id_file: Path = MACHINE_ID_FILE,
         is_mount=os.path.ismount, run=subprocess.run) -> int:
    machine_id = _machine_id(machine_id_file)
    if machine_id is None or not is_mount(log_dir.parent):
        return 0
    event("Box shutting down")
    try:
        # The journal goes back to memory, so its folder (and then the data partition) can be unmounted cleanly.
        run(["journalctl", "--sync"], capture_output=True)
        run(["journalctl", "--relinquish-var"], capture_output=True)
        run(["umount", str(var_journal / machine_id)], capture_output=True)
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
