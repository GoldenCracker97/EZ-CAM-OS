"""The box's root helper: the few privileged things the status page may ask for.

The status page runs as the unprivileged user ezcam-web. It asks this helper (a root service on
a Unix socket only ezcam-web's group may open) for a fixed list of operations; every argument is
checked here again, and anything else is refused and logged.

One request per connection: a JSON line {"action": ..., "args": {...}}, answered with one JSON
line {"ok": ..., ...}.
"""
from __future__ import annotations

import grp
import json
import logging
import math
import os
import re
import socket
import subprocess
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from .apply import run_actions
from .camctl import STORE, update_saved
from .config import OWNER_ONLY_KEYS, load_saved, parse, to_text
from .configsource import apply_text, still_true
from .events import event
from .paths import CONFIG_STATE, RUN_DIR, SAVED_CONFIG, SAVED_DIR
from .recordings import RECORDINGS_DIR
from .state import read_json, write_json_atomic
from .update import valid_version

log = logging.getLogger("ezcam.actions")
SOCKET = RUN_DIR / "actions.sock"
GROUP = "ezcam-data"
RECORDING_NAME = re.compile(r"^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d-\d+\.mp4$")
SAVED_NAME = re.compile(r"^[\w.-]+\.mp4$")
JOB_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")
CAMERA = re.compile(r"^[\w:.-]{1,64}$")
CONTROL = re.compile(r"^[a-z0-9_]{1,64}$")
SETTING_ACTIONS = {"network", "stream", "recording", "pipeline", "mic", "twitch"}      # not ssh: never from the page
MAX_REQUEST = 4 * 1024 * 1024             # "delete all" can name a week of one-minute files
SIMPLE = {   # action -> command, no arguments
    # In 3 seconds, so the page still gets its answer. Without AccuracySec, systemd may take up to a minute longer.
    "reboot": ["systemd-run", "--on-active=3", "--timer-property=AccuracySec=100ms", "systemctl", "reboot"],
    "update_check": ["systemctl", "--no-block", "start", "ezcam-update-check.service"],
    "update_install": ["systemctl", "--no-block", "start", "ezcam-update.service"],
    "workspace_start": ["systemctl", "--no-block", "start", "ezcam-workspace.service"],
    "workspace_stop": ["systemctl", "--no-block", "stop", "ezcam-workspace.service"],
}


@dataclass
class Env:
    run: Callable = subprocess.run
    recordings_dir: Path = RECORDINGS_DIR
    saved_dir: Path = SAVED_DIR
    saved_config: Path = SAVED_CONFIG
    camera_store: Path = STORE
    config_state: Path = CONFIG_STATE
    current_recordings: Callable[[], set] = field(default=lambda: _current_recordings())
    workspace: object = None         # (queue, sources_root) for the real box, made on first use


def _current_recordings() -> set:
    from .recordings import list_recordings
    return {f["name"] for f in list_recordings(RECORDINGS_DIR) if f.get("current")}


class Refused(Exception):
    pass


def _args(args: dict, allowed: dict) -> dict:
    """The arguments, exactly these keys with these types."""
    if not isinstance(args, dict) or set(args) != set(allowed):
        raise Refused("wrong arguments")
    for k, t in allowed.items():
        if not isinstance(args[k], t) or (t is int and isinstance(args[k], bool)):
            raise Refused(f"{k} has the wrong type")
    return args


def handle(req, env: Env) -> dict:
    try:
        if not isinstance(req, dict) or not isinstance(req.get("action"), str) or set(req) - {"action", "args"}:
            raise Refused("not a request")
        name, args = req["action"], req.get("args", {})
        if name in SIMPLE:
            _args(args, {})
            env.run(SIMPLE[name])
            return {"ok": True}
        if name == "go_back":
            version = _args(args, {"version": str})["version"]
            if not valid_version(version):
                raise Refused("not a version")
            env.run(["systemctl", "--no-block", "start", f"ezcam-go-back@{version}.service"])
            return {"ok": True}
        if name == "run_actions":
            acts = _args(args, {"actions": list})["actions"]
            if not acts or not all(isinstance(a, str) and a in SETTING_ACTIONS for a in acts):
                raise Refused("unknown setting action")
            run_actions(acts, load_saved(env.saved_config).config, run=env.run)
            return {"ok": True}
        if name == "save_settings":
            # Whatever the page sends, SSH and the test settings stay as the owner's file set them.
            asked = parse(_args(args, {"text": str})["text"]).config
            current = load_saved(env.saved_config).config
            kept = replace(asked, **{k: getattr(current, k) for k in OWNER_ONLY_KEYS})
            result = apply_text(to_text(kept), env.saved_config)
            _settle_warnings(env.config_state, result)
            return {"ok": True, "changed": sorted(result.changed), "warnings": result.warnings}
        if name == "camera_settings":
            a = _args(args, {"camera": str, "changes": dict})
            if not CAMERA.match(a["camera"]) or len(a["changes"]) > 100 or not all(
                    CONTROL.match(k) and (v is None or (isinstance(v, int) and not isinstance(v, bool)))
                    for k, v in a["changes"].items()):
                raise Refused("not camera settings")
            update_saved(a["camera"], a["changes"], env.camera_store)
            return {"ok": True}
        if name == "delete_recordings":
            return _delete(_args(args, {"names": list})["names"], RECORDING_NAME, env.recordings_dir,
                           env.current_recordings())
        if name == "delete_saved":
            return _delete(_args(args, {"names": list})["names"], SAVED_NAME, env.saved_dir)
        if name == "workspace_add":
            a = _args(args, {"stream_id": str, "trim": list, "settings": dict, "delete_originals": bool})
            return _workspace_add(a, env)
        if name == "workspace_remove":
            job_id = _args(args, {"id": str})["id"]
            if not JOB_ID.match(job_id):
                raise Refused("not a job id")
            from . import workspace as ws
            queue, sources = _workspace(env)
            return {"ok": ws.remove_job(queue, sources, job_id)}
        raise Refused("unknown action")
    except Refused as e:
        what = req.get("action") if isinstance(req, dict) else type(req).__name__
        event(f"Helper refused a request from the status page ({what}: {e})", "warning")
        return {"ok": False, "error": "Refused"}


def _settle_warnings(path: Path, result) -> None:
    """The page's warnings about the settings: without those that this save has dealt with."""
    state = read_json(path, {})
    if not state:
        return
    before = [w for w in state.get("warnings") or [] if isinstance(w, str)]
    new = {**state, "warnings": still_true(before, result.config, result.changed),
           "source": "saved" if state.get("source") == "default" else state.get("source")}
    if new != state:
        write_json_atomic(path, new)


def _delete(names: list, pattern: re.Pattern, folder: Path, keep=frozenset()) -> dict:
    if not names or not all(isinstance(n, str) and pattern.match(n) for n in names):
        raise Refused("not file names of this kind")
    deleted = 0
    for n in names:
        if n in keep:
            continue                                  # still being written
        try:
            (Path(folder) / n).unlink()
            deleted += 1
        except FileNotFoundError:
            pass
    return {"ok": True, "deleted": deleted}


def _workspace(env: Env):
    if env.workspace is None:
        from .paths import WORKSPACE_DIR
        from .workspace import Queue
        env.workspace = (Queue(WORKSPACE_DIR / "queue.json"), WORKSPACE_DIR / "sources")
    return env.workspace


def _workspace_add(a: dict, env: Env) -> dict:
    from . import workspace as ws
    from .recordings import group_streams, list_recordings
    trim = a["trim"]
    if len(trim) != 2 or not all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                 and math.isfinite(x) for x in trim):
        raise Refused("bad trim")
    settings = {k: a["settings"][k] for k in ("preset", "resolution", "codec", "mbps") if k in a["settings"]}
    if set(a["settings"]) - set(settings) or ws.validate_settings(settings):
        raise Refused("bad settings")
    stream = next((s for s in group_streams(list_recordings(Path(env.recordings_dir))) if s["id"] == a["stream_id"]),
                  None)
    if stream is None:
        return {"ok": False, "error": "gone"}
    start, end = float(trim[0]), float(trim[1])
    if start < 0 or end <= start or end > stream["seconds"] + 1:
        raise Refused("trim outside the recording")
    queue, sources = _workspace(env)
    try:
        job = ws.add_job(queue, sources, Path(env.recordings_dir), stream, (start, min(end, stream["seconds"])),
                         settings, a["delete_originals"])
    except FileNotFoundError:
        return {"ok": False, "error": "gone"}
    return {"ok": True, "job": job}


# ---------- the socket ----------

def make_server(path: Path = SOCKET) -> socket.socket:
    path = Path(path)
    path.unlink(missing_ok=True)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(str(path))
    try:
        os.chown(path, 0, grp.getgrnam(GROUP).gr_gid)
        os.chmod(path, 0o660)
    except (KeyError, PermissionError):
        os.chmod(path, 0o600)                     # tests, or no group: only the owner
    s.listen(8)
    return s


def serve_once(server: socket.socket, env: Env) -> None:
    conn, _ = server.accept()
    _answer(conn, env)


def _answer(conn: socket.socket, env: Env) -> None:
    with conn:
        conn.settimeout(10)
        data = b""
        try:
            while not data.endswith(b"\n") and len(data) < MAX_REQUEST:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data += chunk
            try:
                req = json.loads(data.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                req = None
        except OSError:
            return                                    # the page went away
        try:
            answer = handle(req, env)
        except Exception as e:                        # e.g. the drive is read-only: say so, and stay up
            log.exception("The request failed")
            answer = {"ok": False, "error": str(e) or type(e).__name__}
        try:
            conn.sendall((json.dumps(answer) + "\n").encode())
        except OSError:
            pass


def request(action: str, path: Path = SOCKET, timeout: float = 60, **args) -> dict:
    """Ask the helper; a missing helper is an answer, not an exception."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(str(path))
            s.sendall((json.dumps({"action": action, "args": args}) + "\n").encode())
            data = b""
            while not data.endswith(b"\n"):
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
        return json.loads(data.decode("utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "error": "The box's helper isn't answering; restart the box if this stays."}


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    import threading
    server, env = make_server(), Env()
    while True:                          # one thread per request: a WiFi change mustn't hold up a reboot
        conn, _ = server.accept()
        threading.Thread(target=_answer, args=(conn, env), daemon=True).start()


if __name__ == "__main__":
    raise SystemExit(main())
