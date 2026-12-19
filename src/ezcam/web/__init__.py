"""Status and setup web page (port 80)."""
from __future__ import annotations

import base64
import dataclasses
import hmac
import time
from pathlib import Path

from flask import Flask, Response, jsonify, redirect, render_template, request, send_file

from ..apply import actions_for
from ..config import load_saved, to_text
from ..configsource import apply_text
from ..network import HOTSPOT_ADDRESS
from ..status import bitrate_mbps, summarize

SETTINGS_KEYS = {"wifi_ssid", "wifi_password", "video_bitrate_mbps", "hostname", "camera"}
CAPTIVE_PATHS = ["/generate_204", "/gen_204", "/hotspot-detect.html", "/connecttest.txt", "/ncsi.txt",
                 "/library/test/success.html"]
EXAMPLE = Path(__file__).resolve().parent.parent / "ezcam.conf.example"
STICK_FAILED = ("Your USB stick or SD card couldn't be updated, so it will override this change "
                "next time it's plugged in.")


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
        return render_template("status.html", host=bare_host(), hostname=cfg.hostname)

    @app.get("/api/status")
    def api_status():
        info = system.path_info()
        bitrate = None
        if info and isinstance(info.get("bytesReceived"), int):
            cur = (time.monotonic(), info["bytesReceived"])
            bitrate = bitrate_mbps(sample["prev"], cur)
            sample["prev"] = cur
        return jsonify(summarize(config(), system.pipeline_state(), system.config_state(), info,
                                 system.wifi_status(), system.uptime_s(), bitrate))

    @app.get("/api/cameras")
    def api_cameras():
        return jsonify([{"name": "auto", "kind": "auto"}] +
                       [{"name": c.name, "kind": c.kind} for c in system.cameras()])

    def save(values: dict) -> dict:
        current = config()
        merged = dataclasses.replace(current, **{k: str(v) for k, v in values.items()})
        result = apply_text(to_text(merged), system.saved_config_path())
        actions = actions_for(result.changed)
        if actions:
            system.run_actions(actions, result.config)
        written = system.write_back(to_text(result.config))
        stick = "not_present" if written is None else ("updated" if written else "failed")
        return {"ok": True, "warnings": result.warnings, "stick": stick,
                "stick_message": STICK_FAILED if stick == "failed" else None}

    @app.post("/api/settings")
    def api_settings():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not data or set(data) - SETTINGS_KEYS:
            return jsonify({"ok": False, "error": "Unknown or missing settings"}), 400
        return jsonify(save(data))

    @app.post("/api/setup-wifi")
    def api_setup_wifi():
        data = request.get_json(silent=True) or {}
        ssid = str(data.get("wifi_ssid") or "")
        if not ssid:
            return jsonify({"ok": False, "error": "Enter the WiFi name"}), 400
        out = save({"wifi_ssid": ssid, "wifi_password": str(data.get("wifi_password") or "")})
        system.reboot_soon()
        return jsonify(out)

    @app.get("/api/logs")
    def api_logs():
        return Response(system.logs(200), mimetype="text/plain")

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
