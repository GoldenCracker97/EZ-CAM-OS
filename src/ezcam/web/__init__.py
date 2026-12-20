"""Status and setup web page (port 80)."""
from __future__ import annotations

import base64
import dataclasses
import hmac
import json
import logging
import time
from pathlib import Path

from flask import Flask, Response, jsonify, redirect, render_template, request, send_file

from ..apply import actions_for
from ..config import load_saved, to_text
from ..configsource import apply_text
from ..mediamtx import stream_address
from ..network import HOTSPOT_ADDRESS
from ..status import bitrate_mbps, summarize

SETTINGS_KEYS = {"wifi_ssid", "wifi_password", "video_bitrate_mbps", "hostname", "camera", "mic"}
CAPTIVE_PATHS = ["/generate_204", "/gen_204", "/hotspot-detect.html", "/connecttest.txt", "/ncsi.txt",
                 "/library/test/success.html"]
EXAMPLE = Path(__file__).resolve().parent.parent / "ezcam.conf.example"
UPDATE_CHECK_MAX_AGE_S = 6 * 3600
UPDATE_BUSY_PHASES = {"downloading", "verifying", "writing", "restarting"}
STICK_FAILED = ("Your USB stick or SD card couldn't be updated, so it will override this change "
                "next time it's plugged in.")


def quiet_request_log() -> None:
    """Keep per-request lines (the page polls every 2 s) out of the box's logs."""
    logging.getLogger("werkzeug").setLevel(logging.WARNING)


def create_app(system) -> Flask:
    app = Flask(__name__)
    sample: dict = {"prev": None}

    def config():
        return load_saved(system.saved_config_path()).config

    def bare_host() -> str:
        return (request.host or "").rsplit(":", 1)[0] if not (request.host or "").startswith("[") else request.host

    @app.before_request
    def require_password():
        if request.path in CAPTIVE_PATHS:
            return None
        password = config().web_password
        if not password:
            return None
        header = request.headers.get("Authorization", "")
        if header.startswith("Basic "):
            try:
                given = base64.b64decode(header[6:]).decode("utf-8", "replace").split(":", 1)[1]
            except (ValueError, IndexError):
                given = ""
            if hmac.compare_digest(given.encode(), password.encode()):
                return None
        return Response("Password required", 401, {"WWW-Authenticate": 'Basic realm="EZCam"'})

    @app.get("/")
    def index():
        cfg = config()
        if system.hotspot_active() and bare_host() != f"{cfg.hostname}.local":
            return render_template("setup.html", ssid=cfg.wifi_ssid)
        scheme = "https" if cfg.stream_encryption else "http"
        return render_template("status.html", host=bare_host(), hostname=cfg.hostname,
                               stream_url=stream_address(cfg),
                               preview_url=f"{scheme}://{bare_host()}:8889/camera",
                               preview_embedded=not (cfg.stream_password or cfg.stream_encryption),
                               stream_protected=bool(cfg.stream_password),
                               stream_encrypted=cfg.stream_encryption)

    @app.get("/api/status")
    def api_status():
        info = system.path_info()
        bitrate = None
        if info and isinstance(info.get("bytesReceived"), int):
            cur = (time.monotonic(), info["bytesReceived"])
            bitrate = bitrate_mbps(sample["prev"], cur)
            sample["prev"] = cur
        cfg = config()
        out = summarize(cfg, system.pipeline_state(), system.config_state(), info,
                        system.wifi_status(), system.uptime_s(), bitrate)
        out["version"] = system.version()
        out["settings"] = {"wifi_ssid": cfg.wifi_ssid, "hostname": cfg.hostname,
                           "video_bitrate_mbps": cfg.video_bitrate_mbps, "camera": cfg.camera,
                           "mic": cfg.mic}
        return jsonify(out)

    @app.get("/api/cameras")
    def api_cameras():
        return jsonify([{"name": "auto", "kind": "auto"}] +
                       [{"name": c.name, "kind": c.kind} for c in system.cameras()])

    @app.get("/api/mics")
    def api_mics():
        return jsonify([{"name": "auto", "kind": "auto"}] +
                       [{"name": name, "kind": kind} for name, kind in system.mics()] +
                       [{"name": "none", "kind": "none"}])

    def clean(values: dict) -> bool:
        """Only plain single-line text or numbers: a line break would add lines to ezcam.conf."""
        return all(isinstance(v, (str, int, float)) and not isinstance(v, bool)
                   and not any(ord(c) < 32 or ord(c) == 127 for c in str(v)) for v in values.values())

    def save(values: dict, apply: bool = True) -> dict:
        current = config()
        merged = dataclasses.replace(current, **{k: str(v) for k, v in values.items()})
        result = apply_text(to_text(merged), system.saved_config_path())
        actions = actions_for(result.changed) if apply else []
        if actions:
            system.run_actions(actions, result.config)
        written = system.write_back(to_text(result.config))
        stick = "not_present" if written is None else ("updated" if written else "failed")
        return {"ok": True, "warnings": result.warnings, "stick": stick,
                "stick_message": STICK_FAILED if stick == "failed" else None}

    @app.post("/api/settings")
    def api_settings():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not data or set(data) - SETTINGS_KEYS or not clean(data):
            return jsonify({"ok": False, "error": "Unknown or missing settings"}), 400
        return jsonify(save(data))

    @app.post("/api/setup-wifi")
    def api_setup_wifi():
        data = request.get_json(silent=True)
        data = data if isinstance(data, dict) else {}
        values = {"wifi_ssid": data.get("wifi_ssid") or "", "wifi_password": data.get("wifi_password") or ""}
        if not values["wifi_ssid"] or not clean(values):
            return jsonify({"ok": False, "error": "Enter the WiFi name"}), 400
        # Only save here: switching the radio now would cut the hotspot before this reply
        # arrives. The restart applies the new settings.
        out = save(values, apply=False)
        system.reboot_soon()
        return jsonify(out)

    @app.post("/api/reboot")
    def api_reboot():
        # Only a JSON request with an explicit confirmation: a link or a plain form on
        # some other web page must not be able to restart the box.
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("confirm") is not True:
            return jsonify({"ok": False, "error": "Confirmation needed"}), 400
        system.reboot_soon()
        return jsonify({"ok": True})

    def update_state() -> dict:
        state = {"installed": system.version(), "latest": None, "available": False, "can_install": False,
                 "reason": "", "message": "", "phase": "idle", "percent": None, "failed": None,
                 "booted": None, "accepted": None, "checked_at": None}
        state.update(system.update_state())
        return state

    @app.get("/api/update")
    def api_update():
        state = update_state()
        age = time.time() - (state["checked_at"] or 0)
        if state["phase"] not in UPDATE_BUSY_PHASES and age > UPDATE_CHECK_MAX_AGE_S:
            system.start_update_check()      # runs in the background; the page polls for the result
        return jsonify(state)

    @app.post("/api/update/check")
    def api_update_check():
        system.start_update_check()
        return jsonify({"ok": True})

    @app.post("/api/update/install")
    def api_update_install():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("confirm") is not True:
            return jsonify({"ok": False, "error": "Confirmation needed"}), 400
        state = update_state()
        if state["phase"] in UPDATE_BUSY_PHASES:
            return jsonify({"ok": False, "error": "An update is already being installed."}), 409
        if not state["can_install"]:
            return jsonify({"ok": False, "error": state["reason"] or "There is no update to install."}), 409
        system.start_update_install()
        return jsonify({"ok": True})

    @app.get("/api/logs")
    def api_logs():
        return Response(system.logs(200), mimetype="text/plain")

    @app.get("/api/logs/download")
    def api_logs_download():
        """Everything needed to look into a problem, as one text file. No passwords."""
        cfg = config()
        status = summarize(cfg, system.pipeline_state(), system.config_state(), system.path_info(),
                           system.wifi_status(), system.uptime_s(), None)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        text = (
            "EZ-RTSP-OS logs\n"
            f"Version: {system.version()}\n"
            f"Saved at: {time.strftime('%Y-%m-%d %H:%M:%S %Z')}\n"
            "\n== Status ==\n" + json.dumps(status, indent=2, sort_keys=True) + "\n"
            "\n== Update ==\n" + json.dumps(update_state(), indent=2, sort_keys=True) + "\n"
            "\n== Logs since the box started ==\n" + system.full_logs()
        )
        return Response(text, mimetype="text/plain", headers={
            "Content-Disposition": f'attachment; filename="ezcam-logs-{cfg.hostname}-{stamp}.txt"'})

    @app.get("/ezcam.conf.example")
    def example():
        return send_file(EXAMPLE, mimetype="text/plain", as_attachment=True, download_name="ezcam.conf")

    def captive():
        if system.hotspot_active():
            return redirect(f"http://{HOTSPOT_ADDRESS}/", 302)
        return Response("Not found", 404)

    for path in CAPTIVE_PATHS:
        app.add_url_rule(path, f"captive{path}", captive)

    return app
