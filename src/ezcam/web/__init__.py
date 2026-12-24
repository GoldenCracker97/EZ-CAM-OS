"""Status and setup web page (port 80)."""
from __future__ import annotations

import base64
import dataclasses
import datetime
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import threading
import time
from time import monotonic
import urllib.parse
import urllib.request
from pathlib import Path

from flask import Flask, Response, jsonify, make_response, redirect, render_template, request, send_file

from markupsafe import Markup

from ..apply import DISRUPTIVE_BUTTONS, EFFECTS, actions_for, disruption, disruption_effect, disruption_kinds
from ..control import card_command
from ..backup import MAX_BYTES as MAX_BACKUP, BackupError, make_backup, merge_backup, read_backup
from ..config import OLD_HOTSPOT_DEFAULT, THEMES, Config, changed_keys, load_saved, make_password, parse, to_text
from ..camctl import LABELS as CAMERA_LABELS, preset_values
from ..events import event
from ..graph import image_size
from ..hwreport import span_of, span_title
from ..preview import PreviewError, webrtc_answer
from ..recordings import estimate, group_streams, recording_light, recording_since
from .. import workspace as ws
from ..redact import redact_chunks, redactor
from ..report import ROWS as REPORT_ROWS, format_report
from ..mediamtx import srt_address, srt_off_reason, stream_address
from ..network import HOTSPOT_ADDRESS
from ..status import bitrate_mbps, health_summary, summarize
from .serving import low_priority
from ..update import BUSY_PHASES, NOT_READY, ON_TRIAL, busy as update_busy

# Everything in ezcam.conf except remote login (ssh_*) and the test-only update server: on a page
# without a password those would let anyone on the network give themselves a login to the box.
RECORDING_NAME = re.compile(r"^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d-\d+\.mp4$")
SAVED_NAME = re.compile(r"^[\w.-]+\.mp4$")
WORKSPACE_BUSY_TEXT = "Not while the workspace is shrinking videos"
PRESET_NAMES = {"bright": "Bright room", "dim": "Dim room", "night": "Night"}
_PHONE = re.compile(r"iPhone|iPod|Mobi|Android.*Mobile", re.I)


def page_view(user_agent: str, chosen: str | None = None, device: str | None = None) -> tuple[str, bool]:
    """Which page to show, 'phone' or 'desktop', and whether that is a choice made by hand that
    differs from the automatic one. The browser decides on every visit (phones get the phone page;
    tablets, which say neither Mobi nor iPhone, the desktop one). `device` is the page's own
    correction for a phone that claims to be a computer ("Request Desktop Website"). `chosen`
    comes from the address (/?view=...), so it lasts only as long as that page stays open."""
    auto = device if device == "phone" else "phone" if _PHONE.search(user_agent or "") else "desktop"
    view = chosen if chosen in ("phone", "desktop") else auto
    return view, view != auto


# The status page's tabs and the cards on each (templates/cards/<name>.html), in order.
TAB_CARDS = {
    "live": ["preview", "setup", "status", "address", "mic", "brb", "twitch-live", "health"],
    "recordings": ["storage", "clip", "workspace", "saved"],
    "settings": ["camera", "sound", "stream", "extras", "recording", "twitch", "wifi", "passwords", "box"],   # the topics
    "system": ["update", "restart", "stability", "logs"],
}
TAB_TITLES = {"live": "Live", "recordings": "Recordings", "settings": "Settings", "system": "System"}
DESKTOP_ONLY_CARDS = {"workspace", "saved"}       # the phone page has no room for them
CARD_TITLES = {"setup": "Finish setting up", "preview": "Preview", "status": "Status", "address": "Stream address", "mic": "Microphone",
               "brb": "Be right back", "twitch-live": "Twitch", "health": "Box health",
               "storage": "Recordings", "clip": "Clips", "workspace": "Shrink and join", "saved": "Saved videos",
               "camera": "Camera and picture", "sound": "Sound", "stream": "Stream", "extras": "Extras", "recording": "Recording",
               "twitch": "Twitch", "wifi": "WiFi", "passwords": "Passwords", "box": "This box",
               "update": "Update", "restart": "Restart", "stability": "Stability", "logs": "Logs"}
# The page counts how many settings under Advanced aren't at these values.
DEFAULTS = {k: "auto" if v is None else v for k, v in dataclasses.asdict(Config()).items()}
OVERLAY_MAX_BYTES = 5 * 1024 * 1024
OVERLAY_MAX_PIXELS = 50_000_000       # a phone's 48 MP photo; a small PNG can hold far more and fill the memory
BOOL_KEYS = {"stream_encryption", "recording", "mic_muted", "logo_enabled", "brb_enabled",
             "live_record_only", "live_badge", "live_confirm", "live_backup_guard"}
SETTINGS_KEYS = {"wifi_ssid", "wifi_password", "wifi_country", "wifi_band", "wifi_security", "hostname", "video_bitrate_mbps", "audio_delay_ms",
                 "video_codec", "srt_latency_ms", "protocol", "recording", "recording_mode", "mic_gain_db", "mic_muted", "twitch_mode",
                 "twitch_stream_key", "twitch_server", "twitch_bitrate_mbps", "twitch_backup_minutes",
                 "pip_camera", "pip_corner", "pip_size_pct", "logo_enabled", "logo_corner", "logo_size_pct", "brb_enabled",
                 "recording_keep_hours", "recording_file_minutes", "recording_max_gb",
                 "live_detection", "twitch_channel", "twitch_client_id", "twitch_client_secret", "streamlabs_token",
                 "streamlabs_address", "live_record_only", "live_badge", "live_confirm", "live_backup_guard",
                 "live_keep_days",
                 "framerate",
                 "camera", "mic", "setup_hotspot_password", "web_password", "stream_password",
                 "stream_encryption", "theme"}
LOCAL_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain")
CAPTIVE_PATHS = ["/generate_204", "/gen_204", "/hotspot-detect.html", "/connecttest.txt", "/ncsi.txt",
                 "/library/test/success.html"]
EXAMPLE = Path(__file__).resolve().parent.parent / "ezcam.conf.example"
UPDATE_CHECK_MAX_AGE_S = 6 * 3600
UPDATE_BUSY_PHASES = set(BUSY_PHASES)
UPDATE_RETRY_S = 600          # a release whose files CI has not attached yet is looked at again sooner


def quiet_request_log() -> None:
    """Keep per-request lines (the page polls every 2 s) out of the box's logs."""
    logging.getLogger("werkzeug").setLevel(logging.WARNING)


PLAYBACK = "http://127.0.0.1:9996"
try:
    import pwd as _pwd
    PAGE_USER = _pwd.getpwuid(os.geteuid()).pw_name
except (ImportError, KeyError):
    PAGE_USER = str(os.geteuid())
CLIP_MAX_S = 2 * 3600                       # a clip is at most two hours


def open_playback(url: str, timeout: float = 30):
    """The stream server's playback answer (a stream to forward); its own function for the tests."""
    return urllib.request.urlopen(url, timeout=timeout)


class PasswordGuard:
    """Blocks an address for a while after repeated wrong page passwords; others are unaffected."""

    def __init__(self, max_tries: int = 5, window_s: float = 600, block_s: float = 300, clock=time.monotonic):
        self.max_tries, self.window_s, self.block_s, self.clock = max_tries, window_s, block_s, clock
        self.fails: dict[str, dict[bytes, float]] = {}
        self.until: dict[str, float] = {}

    def blocked(self, addr: str) -> bool:
        return self.until.get(addr, 0) > self.clock()

    def failed(self, addr: str, given: str) -> bool:
        """Count a wrong password; True when this one starts a block. Only different ones count:
        after the password is changed, an open tab keeps asking with the old one every few
        seconds, and that must not lock its owner out."""
        now = self.clock()
        recent = {k: t for k, t in self.fails.get(addr, {}).items() if now - t < self.window_s}
        recent[hashlib.sha256(given.encode()).digest()] = now
        self.fails[addr] = recent
        if len(recent) >= self.max_tries and not self.blocked(addr):
            self.until[addr] = now + self.block_s
            self.fails[addr] = {}
            return True
        return False

    def succeeded(self, addr: str) -> None:
        self.fails.pop(addr, None)


LOCKED_TEXT = "Too many wrong passwords. Try again in 5 minutes."
STILL_ON = "The stream is still running. Unplug the camera or the box to stop it now."
NOT_APPLIED = "Saved, but not in use yet: restart the box to apply it."
HELPER_FAILED = "The box couldn't do that just now. Restart the box if this stays."


def warn_icon(key: str, note: str | None) -> Markup:
    """A ⚠ that explains itself in a bubble on hover, focus or tap."""
    if not note:
        return Markup("")
    return Markup('<span class="warn" tabindex="0" aria-describedby="warn-{k}">⚠'
                  '<span class="bubble" role="tooltip" id="warn-{k}">{n}</span></span>').format(k=key, n=note)


def create_app(system, guard: PasswordGuard | None = None) -> Flask:
    app = Flask(__name__)
    guard = guard or PasswordGuard()
    app.jinja_env.globals["warn"] = lambda key: warn_icon(key, disruption(key))

    @app.after_request
    def add_security_headers(response):
        return security_headers(response)
    app.jinja_env.globals["warn_button"] = lambda name: warn_icon(name, DISRUPTIVE_BUTTONS[name][0])
    app.config["MAX_CONTENT_LENGTH"] = OVERLAY_MAX_BYTES + 1   # the largest thing the page sends is a picture
    sample: dict = {"bytes": [], "record_wanted": None, "recording": {}}
    sampling = threading.Lock()

    def config():
        return load_saved(system.saved_config_path()).config

    def bare_host() -> str:
        host = request.host or ""
        if host.startswith("["):                     # an IPv6 address, maybe with a port after it
            return host.split("]")[0] + "]"
        return host.rsplit(":", 1)[0]

    @app.before_request
    def local_names_only():
        """Refuse changes when the page was reached through a public domain name.

        A website can point its own name at the box's address and then talk to it from the
        visitor's browser. Such a name is never an IP address or a home-network name.
        """
        if request.method not in ("POST", "DELETE"):
            return None
        # A change sent by another website through the visitor's browser: the browser says
        # where the page that sent it came from, and it is not this box's own page. A hidden frame
        # only says "null"; newer browsers add whether the request is from the same site.
        origin = request.headers.get("Origin")
        if request.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none") or (
                origin and origin != "null" and urllib.parse.urlsplit(origin).netloc.lower() != (request.host or "").lower()):
            return jsonify({"ok": False, "error": "Changes are only accepted from the box's own page."}), 403
        if system.hotspot_active():
            return None                              # on the setup hotspot every name leads to the box
        host = bare_host().lower()
        try:
            ipaddress.ip_address(host.strip("[]").split("%")[0])
            return None
        except ValueError:
            pass
        if "." not in host or host.endswith(LOCAL_SUFFIXES):
            return None
        return jsonify({"ok": False, "error": f"Open this page as https://{config().hostname}.local "
                                              "or by the box's IP address to change anything."}), 403

    @app.before_request
    def require_password():
        if request.path in CAPTIVE_PATHS:
            return None
        password = config().web_password
        if not password:
            return None
        addr = request.remote_addr or "?"
        if guard.blocked(addr):
            return Response(LOCKED_TEXT, 429, {"Retry-After": "300"})
        header = request.headers.get("Authorization", "")
        if header.startswith("Basic "):
            try:
                given = base64.b64decode(header[6:]).split(b":", 1)[1]
            except (ValueError, IndexError):
                given = b""
            # Browsers don't agree on how to send letters like "ü": both ways are right.
            if any(hmac.compare_digest(given, password.encode(how, "replace")) for how in ("utf-8", "latin-1")
                   if how == "utf-8" or max(map(ord, password)) < 256):
                guard.succeeded(addr)
                return None
            if guard.failed(addr, given.decode("utf-8", "replace")):                   # a wrong password, not a first visit without one
                event(f"Status page: {guard.max_tries} wrong page passwords from {addr}; blocked for 5 minutes",
                      "warning")
        return Response("Password required", 401, {"WWW-Authenticate": 'Basic realm="EZCam", charset="UTF-8"'})

    @app.get("/")
    def index():
        cfg = config()
        if system.hotspot_active() and bare_host() != f"{cfg.hostname}.local":
            return render_template("setup.html", ssid=cfg.wifi_ssid, theme=cfg.theme)
        view, by_hand = page_view(request.headers.get("User-Agent", ""), request.args.get("view"), request.args.get("device"))
        tabs = {t: [c for c in cards if view == "desktop" or c not in DESKTOP_ONLY_CARDS] for t, cards in TAB_CARDS.items()}
        r = make_response(render_template(
                               f"{view}.html", host=bare_host(), hostname=cfg.hostname, view=view, by_hand=by_hand,
                               effects=json.dumps(disruption_kinds()),
                               defaults=json.dumps({k: v for k, v in DEFAULTS.items() if k in SETTINGS_KEYS}),
                               posing=request.args.get("device") == "phone",
                               tab_cards=tabs, tab_titles=TAB_TITLES, card_titles=CARD_TITLES,
                               stream_url=stream_address(cfg),
                               stream_protected=bool(cfg.stream_password), page_protected=bool(cfg.web_password),
                               stream_encrypted=cfg.stream_encryption, theme=cfg.theme, themes=THEMES,
                               version=system.version(), srt_url=srt_address(cfg), srt_note=srt_off_reason(cfg)))
        r.headers["Cache-Control"] = "no-cache"          # the same address gives a phone another page
        if "ezcam_view" in request.cookies:              # up to v0.2.6 a choice was remembered for a year
            r.delete_cookie("ezcam_view")
        return r

    def on_known(cfg, live: dict) -> bool:
        """Whether live detection can say if you're live (when it can't, the box acts as if it were off)."""
        return cfg.live_detection != "off" and not live.get("problem") and "on" in live

    def recording_now(cfg, streaming: bool, viewer: bool, live: bool | None) -> dict:
        """The recording light. How long the box should have been recording is counted here, from
        the first time the page saw it: starting takes the box up to half a minute."""
        since = recording_since(system.recordings_dir(), cache=sample["recording"])
        light = recording_light(cfg, since, streaming, viewer, live, 0)
        if light["on"] or light["text"][:8] != "Starting":
            sample["record_wanted"] = None
            return light
        if sample["record_wanted"] is None:
            sample["record_wanted"] = monotonic()
        return recording_light(cfg, since, streaming, viewer, live, monotonic() - sample["record_wanted"])

    def bitrate_now(received) -> float | None:
        """Over the last few seconds, whoever asks: two open pages can ask milliseconds apart."""
        if not isinstance(received, int):
            return None
        cur = (monotonic(), received)
        with sampling:
            seen = sample["bytes"]
            if seen and received < seen[-1][1]:
                seen.clear()                             # a new stream: the counter began again
            if not seen or cur[0] - seen[-1][0] >= 0.4:
                seen.append(cur)
            while len(seen) > 2 and cur[0] - seen[1][0] >= 2:
                seen.pop(0)
            return bitrate_mbps(seen[0], cur) if cur[0] - seen[0][0] >= 1 else None

    @app.get("/api/status")
    def api_status():
        info = system.path_info()
        cfg = config()
        readers = system.outside_readers()
        out = summarize(cfg, system.pipeline_state(), system.config_state(), info,
                        system.wifi_status(), system.uptime_s(), bitrate_now((info or {}).get("bytesReceived")),
                        health=health_summary(system.health_state(), time.time()), wired=system.wired_status(), outside=readers)
        out["version"] = system.version()
        out["workspace"] = system.workspace_busy()
        live = system.live_state() or {}
        outside = readers or []
        on = bool(live.get("on")) and cfg.live_detection != "off"
        out["live"] = {"on": on, "since": live.get("since") if on else None,
                       "live_for_s": round(time.time() - live["since"]) if on and live.get("since") else None,
                       "source": cfg.live_detection, "problem": live.get("problem") if cfg.live_detection != "off" else None,
                       "streamlabs_computer": cfg.streamlabs_address or (outside[0].get("address") if outside else None)}
        out["setup"] = {"camera": bool(out["camera_name"]), "network": bool(out["wifi"] or system.wired_status()),
                        "viewer": bool(outside) or system.viewer_seen(), "password": bool(cfg.web_password)}
        out["stream_off"] = system.stream_off()
        if out["stream_off"] and out["camera_status"] != "streaming":     # before the stream service says so itself
            out.update(camera_status="off", camera_label="Stream stopped")
        out["recording_now"] = light = recording_now(cfg, out["camera_status"] == "streaming", bool(outside),
                                                     bool(live.get("on")) if on_known(cfg, live) else None)
        if light["problem"]:
            out["warnings"].append("The stream isn't being recorded, although it should be. Check the space on the "
                                   "Recordings tab.")
        # Names only: the page reloads its pick-lists when this changes (a camera plugged in or out).
        out["devices"] = {"cameras": [c.name for c in system.cameras()], "mics": [name for name, _ in system.mics()]}
        hotspot_pw = system.hotspot_password(cfg)
        out["page_user"] = PAGE_USER                  # ezcam-web on the box: the page runs unprivileged
        out["settings"] = {"wifi_ssid": cfg.wifi_ssid, "wifi_country": cfg.wifi_country, "wifi_band": cfg.wifi_band,
                           "wifi_security": cfg.wifi_security,
                           "hostname": cfg.hostname,
                           "video_bitrate_mbps": cfg.video_bitrate_mbps, "audio_delay_ms": cfg.audio_delay_ms,
                           "video_codec": cfg.video_codec, "srt_latency_ms": cfg.srt_latency_ms,
                           "protocol": cfg.protocol, "recording": cfg.recording,
                           "mic_gain_db": cfg.mic_gain_db, "mic_muted": cfg.mic_muted,
                           "twitch_mode": cfg.twitch_mode, "twitch_key_set": bool(cfg.twitch_stream_key),
                           "twitch_server": cfg.twitch_server, "twitch_bitrate_mbps": cfg.twitch_bitrate_mbps,
                           "twitch_backup_minutes": cfg.twitch_backup_minutes,
                           "pip_camera": cfg.pip_camera, "pip_corner": cfg.pip_corner, "pip_size_pct": cfg.pip_size_pct,
                           "logo_enabled": cfg.logo_enabled, "logo_corner": cfg.logo_corner,
                           "logo_size_pct": cfg.logo_size_pct, "brb_enabled": cfg.brb_enabled,
                           "brb_on": bool(system.brb_state().get("on")),
                           "logo_uploaded": (system.overlays_dir() / "logo.png").is_file(),
                           "brb_uploaded": any(system.overlays_dir().glob("brb.*")),
                           "recording_mode": cfg.recording_mode, "recording_keep_hours": cfg.recording_keep_hours,
                           "recording_file_minutes": cfg.recording_file_minutes,
                           "recording_max_gb": cfg.recording_max_gb,
                           "framerate": "auto" if cfg.framerate is None else str(cfg.framerate),
                           "camera": cfg.camera, "mic": cfg.mic, "theme": cfg.theme,
                           "stream_encryption": cfg.stream_encryption,
                           # passwords are never sent to the page, only whether they are set
                           "web_password_set": bool(cfg.web_password),
                           "live_detection": cfg.live_detection, "twitch_channel": cfg.twitch_channel,
                           "twitch_client_id": cfg.twitch_client_id,
                           "twitch_client_secret_set": bool(cfg.twitch_client_secret),
                           "streamlabs_token_set": bool(cfg.streamlabs_token),
                           "streamlabs_address": cfg.streamlabs_address,
                           "live_record_only": cfg.live_record_only, "live_badge": cfg.live_badge,
                           "live_confirm": cfg.live_confirm, "live_backup_guard": cfg.live_backup_guard,
                           "live_keep_days": cfg.live_keep_days,
                           "stream_password_set": bool(cfg.stream_password),
                           "hotspot_password": hotspot_pw,
                           "hotspot_password_default": hotspot_pw == OLD_HOTSPOT_DEFAULT}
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
        return all(isinstance(v, bool) if k in BOOL_KEYS else
                   isinstance(v, (str, int, float)) and not isinstance(v, bool)
                   and not any(ord(c) < 32 or ord(c) == 127 for c in str(v)) for k, v in values.items())

    def problems(current: Config, merged: Config) -> list[str]:
        """What the settings file reader would complain about in the new values (and not in the old)."""
        before = parse(to_text(current)).warnings
        return [w.split(";")[0].strip() for w in parse(to_text(merged)).warnings if w not in before]

    SEVERITY = ("network", "hostname", "stream", "pipeline")

    def live_on() -> bool:
        cfg = config()
        return cfg.live_detection != "off" and cfg.live_confirm and bool((system.live_state() or {}).get("on"))

    def live_confirm_needed(effect: str | None, data) -> tuple | None:
        """While you're live, a request that disrupts the stream needs "confirm_live": true, which
        the page adds after asking. A stale page can't skip the question."""
        if not effect or not live_on() or (isinstance(data, dict) and data.get("confirm_live") is True):
            return None
        return jsonify({"ok": False, "error": "Live now: confirm first", "confirm": effect}), 409

    def settings_effect(data: dict) -> str | None:
        current = config()
        effects = set()
        for k, v in data.items():
            old = getattr(current, k, None)
            same = (old == v) if isinstance(v, bool) else (str(old if old is not None else "auto") == str(v))
            if not same and disruption_effect(k):
                effects.add(disruption_effect(k))
        for kind in SEVERITY:          # the strongest effect is the one to say
            if EFFECTS[kind] in effects:
                return EFFECTS[kind]
        return None

    saving = threading.Lock()

    def save(values: dict, apply: bool = True) -> dict:
        with saving:                                 # from reading to writing: two devices may save at once
            current = config()
            merged = dataclasses.replace(current, **{k: v if isinstance(v, bool) else str(v) for k, v in values.items()})
            wrong = problems(current, merged)
            if wrong:
                return {"ok": False, "error": "Not saved. " + " ".join(wrong)}
            result = system.save_settings(to_text(merged))
        if result is None:
            return {"ok": False, "error": "Not saved. " + HELPER_FAILED}
        if result.changed:                          # names only: values can be passwords
            event("Settings changed on the status page: " + ", ".join(sorted(result.changed)))
        warnings = list(result.warnings)
        actions = actions_for(result.changed) if apply else []
        if actions and system.run_actions(actions, result.config) is False:
            warnings.append(NOT_APPLIED)
        # Settings are kept on the box only; nothing (no password) is written back to a stick.
        return {"ok": True, "warnings": warnings}

    @app.post("/api/settings")
    def api_settings():
        data = request.get_json(silent=True)
        confirmed = isinstance(data, dict) and data.pop("confirm_live", None) is True
        if not isinstance(data, dict) or not data or set(data) - SETTINGS_KEYS or not clean(data):
            return jsonify({"ok": False, "error": "Unknown or missing settings"}), 400
        refused = live_confirm_needed(settings_effect(data), {"confirm_live": confirmed})
        if refused:
            return refused
        result = save(data)
        return jsonify(result), 200 if result["ok"] else 400

    @app.post("/api/stream-password/generate")
    def api_stream_password_generate():
        """Make a strong stream password (letters and numbers: works everywhere) and save it.
        It is never sent back; Copy address puts it into the address for Streamlabs."""
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("confirm") is not True:
            return jsonify({"ok": False, "error": "Confirmation needed"}), 400
        refused = live_confirm_needed(disruption_effect("stream_password"), data)
        if refused:
            return refused
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"   # no look-alikes
        password = "".join(secrets.choice(alphabet) for _ in range(20))
        result = save({"stream_password": password})
        if result["ok"]:
            event("A new stream password was made on the status page")
        return jsonify({"ok": result["ok"], "warnings": result.get("warnings", [])}), 200 if result["ok"] else 400

    @app.post("/api/hotspot-password/generate")
    def api_hotspot_password_generate():
        """A new setup-hotspot password, 10 easy-to-read characters, saved and shown on the card."""
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("confirm") is not True:
            return jsonify({"ok": False, "error": "Confirmation needed"}), 400
        result = save({"setup_hotspot_password": make_password(10)})
        if result["ok"]:
            event("A new setup hotspot password was made on the status page")
        return jsonify({"ok": result["ok"], "warnings": result.get("warnings", [])}), 200 if result["ok"] else 400

    @app.get("/api/backup")
    def api_backup():
        """Settings, camera picture settings and overlay pictures; never a password, key or token."""
        cfg = config()
        data = make_backup(system.saved_config_path(), system.camera_controls_path(), system.overlays_dir(),
                           system.version())
        name = f"ezcam-backup-{cfg.hostname}-{time.strftime('%Y-%m-%d')}.zip"
        return Response(data, 200, {"Content-Disposition": f'attachment; filename="{name}"',
                                    "Cache-Control": "no-store"}, mimetype="application/zip")

    @app.post("/api/restore")
    def api_restore():
        """Upload a backup: first a list of what would change, then (confirm=1) apply it, keeping
        this box's own passwords, keys and WiFi."""
        request.max_content_length = MAX_BACKUP + 65536        # two overlay pictures can pass the usual limit
        upload = request.files.get("backup")
        if upload is None:
            return jsonify({"ok": False, "error": "Choose a backup file."}), 400
        current = config()
        try:
            b = read_backup(upload.read(MAX_BACKUP + 1))
            merged = merge_backup(b.settings_text, current)
        except BackupError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        changes = sorted(changed_keys(current, merged))
        files = [f"overlay picture {n}" for n in sorted(b.overlays)] + (["camera picture settings"] if b.camera_controls else [])
        if request.form.get("confirm") != "1":
            return jsonify({"ok": True, "changes": changes, "files": files, "made": b.info.get("made"),
                            "version": b.info.get("version")})
        effect = EFFECTS["pipeline"] if (changes or files) else None
        refused = live_confirm_needed(effect, {"confirm_live": request.form.get("confirm_live") == "1"})
        if refused:
            return refused
        with saving:
            result = system.save_settings(to_text(merge_backup(b.settings_text, config())))
        if result is None:
            return jsonify({"ok": False, "error": "Not restored. " + HELPER_FAILED}), 503
        warnings = list(result.warnings)
        for name, data in b.overlays.items():
            try:
                put_overlay(name, data)
            except OSError:
                warnings.append(f"The overlay picture {name} couldn't be restored.")
        for camera, values in (b.camera_controls or {}).items():
            if isinstance(values, dict) and values and not system.save_camera_settings(camera, values):
                warnings.append(f"The picture settings for camera {camera} couldn't be restored.")
        actions = actions_for(result.changed)
        if (b.overlays or b.camera_controls) and "pipeline" not in actions:
            actions.append("pipeline")                  # the stream picks up the pictures and camera settings
        if actions and system.run_actions(actions, result.config) is False:
            warnings.append(NOT_APPLIED)
        event("Settings restored from a backup on the status page"
              + (": " + ", ".join(changes) if changes else " (no setting changed)"))
        return jsonify({"ok": True, "changes": changes, "warnings": warnings})

    @app.get("/api/stream-address")
    def api_stream_address():
        """The addresses for Streamlabs or OBS with the real password inside, converted so the
        symbols in it can't confuse the address. Only for whoever may open this page."""
        cfg = config()
        pw = urllib.parse.quote(cfg.stream_password, safe="")
        out = {"rtsp": None, "srt": None}
        shown = stream_address(cfg)
        if shown:
            out["rtsp"] = shown.replace("PASSWORD", pw)
        srt = srt_address(cfg)
        if srt:
            out["srt"] = srt.replace("PASSWORD", pw)
        resp = jsonify(out)
        resp.headers["Cache-Control"] = "no-store"
        return resp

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
        if not out["ok"]:
            return jsonify(out), 400
        if system.reboot_soon() is False:
            return jsonify({"ok": False, "error": "Saved. Unplug the box and plug it back in to use the new WiFi."}), 503
        return jsonify(out)

    @app.post("/api/reboot")
    def api_reboot():
        # Only a JSON request with an explicit confirmation: a link or a plain form on
        # some other web page must not be able to restart the box.
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("confirm") is not True:
            return jsonify({"ok": False, "error": "Confirmation needed"}), 400
        refused = live_confirm_needed(DISRUPTIVE_BUTTONS["reboot"][1], data)
        if refused:
            return refused
        event("Restart requested on the status page")
        if system.reboot_soon() is False:
            return jsonify({"ok": False, "error": HELPER_FAILED}), 503
        return jsonify({"ok": True})

    def update_state() -> dict:
        state = {"installed": system.version(), "latest": None, "available": False, "can_install": False,
                 "reason": "", "message": "", "phase": "idle", "percent": None, "failed": None,
                 "booted": None, "accepted": None, "checked_at": None, "previous": None, "older": []}
        state.update(system.update_state())
        if state["phase"] in UPDATE_BUSY_PHASES and not update_busy(state):
            state.update(phase="error", percent=None, message="The update stopped by itself. Nothing was changed; try again.")
        return state

    @app.get("/api/update")
    def api_update():
        state = update_state()
        age = time.time() - (state["checked_at"] or 0)
        limit = UPDATE_RETRY_S if state["reason"] == NOT_READY else UPDATE_CHECK_MAX_AGE_S
        outdated = state["reason"] == ON_TRIAL and state["booted"] and state["accepted"] == state["booted"]
        if state["phase"] not in UPDATE_BUSY_PHASES and (age > limit or outdated):
            system.start_update_check()      # runs in the background; the page polls for the result
        return jsonify(state)

    @app.post("/api/update/check")
    def api_update_check():
        if update_state()["phase"] in UPDATE_BUSY_PHASES:
            return jsonify({"ok": False, "error": "An update is being installed."}), 409
        system.start_update_check()
        return jsonify({"ok": True})

    @app.post("/api/update/install")
    def api_update_install():
        if system.workspace_busy() is not None:
            return jsonify({"ok": False, "error": WORKSPACE_BUSY_TEXT}), 409
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("confirm") is not True:
            return jsonify({"ok": False, "error": "Confirmation needed"}), 400
        state = update_state()
        if state["phase"] in UPDATE_BUSY_PHASES:
            return jsonify({"ok": False, "error": "An update is already being installed."}), 409
        if not state["can_install"]:
            return jsonify({"ok": False, "error": state["reason"] or "There is no update to install."}), 409
        refused = live_confirm_needed(DISRUPTIVE_BUTTONS["update"][1], data)
        if refused:
            return refused
        event("Update requested on the status page")
        if system.start_update_install() is False:
            return jsonify({"ok": False, "error": HELPER_FAILED}), 503
        return jsonify({"ok": True})

    @app.post("/api/update/go-back")
    def api_update_go_back():
        if system.workspace_busy() is not None:
            return jsonify({"ok": False, "error": WORKSPACE_BUSY_TEXT}), 409
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("confirm") is not True:
            return jsonify({"ok": False, "error": "Confirmation needed"}), 400
        state = update_state()
        version = data.get("version")
        if state["phase"] in UPDATE_BUSY_PHASES:
            return jsonify({"ok": False, "error": "An update is being installed."}), 409
        if not isinstance(version, str) or version not in [state["previous"], *(state["older"] or [])]:
            return jsonify({"ok": False, "error": "That version is not offered. Press Check now and try again."}), 409
        if state["booted"] and state["accepted"] != state["booted"]:
            return jsonify({"ok": False, "error": ON_TRIAL}), 409
        refused = live_confirm_needed(DISRUPTIVE_BUTTONS["go_back"][1], data)
        if refused:
            return refused
        event(f"Going back to {version} requested on the status page")
        if system.start_go_back(version) is False:
            return jsonify({"ok": False, "error": HELPER_FAILED}), 503
        return jsonify({"ok": True})

    @app.get("/api/camera/controls")
    def api_camera_controls():
        name, controls = system.camera_controls()
        own = system.camera_framerate()
        return jsonify({"camera": name, "controls": controls, "framerate": "auto" if own is None else str(own)})

    def set_camera_fps(fps: int | None, data) -> tuple | None:
        """This camera's own frame rate; the stream restarts only when that changes the picture. An
        answer to give instead when it was not done."""
        now = (system.pipeline_state().get("camera") or {}).get("fps")
        if fps == system.camera_framerate():
            return None
        same = fps is not None and isinstance(now, (int, float)) and now <= fps      # it runs no faster anyway
        if not same:
            refused = live_confirm_needed(DISRUPTIVE_BUTTONS["camera_framerate"][1], data)
            if refused:
                return refused
        if not system.set_camera_framerate(fps):
            return jsonify({"ok": False, "error": "No camera is streaming"}), 409
        if not same:
            system.run_actions(["pipeline"], config())
        return None

    @app.post("/api/camera/framerate")
    def api_camera_framerate():
        """This camera's own frame rate ("auto": follow the general setting). Restarts the stream."""
        data = request.get_json(silent=True)
        value = data.get("value") if isinstance(data, dict) else None
        if value == "auto":
            fps = None
        elif isinstance(value, str) and re.fullmatch(r"[0-9]{2}", value) and 24 <= int(value) <= 60:
            fps = int(value)
        else:
            return jsonify({"ok": False, "error": "Choose Automatic or 24 to 60"}), 400
        refused = set_camera_fps(fps, data)
        if refused:
            return refused
        event(f"Frame rate for this camera: {'automatic' if fps is None else f'{fps} fps'}")
        return jsonify({"ok": True})

    @app.post("/api/camera/controls")
    def api_camera_set():
        data = request.get_json(silent=True)
        data = data if isinstance(data, dict) else {}
        name, value = data.get("name"), data.get("value")
        if not isinstance(name, str) or name not in CAMERA_LABELS or isinstance(value, bool) \
                or not re.fullmatch(r"-?[0-9]{1,9}", str(value)[:20]):
            return jsonify({"ok": False, "error": "Unknown control or value"}), 400
        if not system.set_camera_control(name, int(value)):
            return jsonify({"ok": False, "error": "The camera did not take that value"}), 409
        return jsonify({"ok": True})

    @app.post("/api/camera/controls/reset")
    def api_camera_reset():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("confirm") is not True:
            return jsonify({"ok": False, "error": "Confirmation needed"}), 400
        return jsonify({"ok": bool(system.reset_camera_controls())})

    @app.post("/api/camera/preset")
    def api_camera_preset():
        data = request.get_json(silent=True)
        preset = data.get("preset") if isinstance(data, dict) else None
        if not isinstance(preset, str) or preset not in PRESET_NAMES:
            return jsonify({"ok": False, "error": "Unknown preset"}), 400
        # Dim light needs a longer exposure per frame: 30 fps allows twice the light of 60. For this
        # camera only; other cameras keep their own.
        refused = set_camera_fps(None if preset == "bright" else 30, data)
        if refused:
            return refused
        _name, controls = system.camera_controls()
        for name, value in preset_values(preset, controls).items():
            system.set_camera_control(name, value)
        event(f"Lighting preset: {PRESET_NAMES[preset]}")
        return jsonify({"ok": True})

    @app.post("/api/stream")
    def api_stream():
        """The kill switch. Off is at once, without a question, and the answer says whether the
        stream really is gone. It stays off until this is asked to turn it on, or the box restarts."""
        data = request.get_json(silent=True)
        off = data.get("off") if isinstance(data, dict) else None
        if not isinstance(off, bool):
            return jsonify({"ok": False, "error": "off must be true or false"}), 400
        try:
            system.set_stream_off(off)
        except OSError:
            return jsonify({"ok": False, "error": STILL_ON if off else HELPER_FAILED}), 503
        if not off:
            event("Stream turned on again on the status page")
            return jsonify({"ok": True})
        event("Stream turned off on the status page")
        # A stream to Twitch from the box ends here too: turning the stream on again must not put
        # you live by itself, and the drop-out must not start the Twitch backup.
        control = dict(system.twitch_control())
        control.update(manual=False, stop_backup=int(control.get("stop_backup") or 0) + 1)
        try:
            system.set_twitch_control(control)
        except OSError:
            pass                                     # no picture reaches Twitch either way
        system.run_actions(["pipeline"], config())   # lets go of the camera and the microphone
        until = monotonic() + 5
        while True:
            system.cut_stream()                      # doesn't wait for that, and works without the helper
            if not (system.path_info() or {}).get("ready"):
                return jsonify({"ok": True})
            if monotonic() > until:
                event("The stream is still running after it was turned off", "warning")
                return jsonify({"ok": False, "error": STILL_ON}), 503
            time.sleep(0.3)

    @app.post("/api/twitch")
    def api_twitch():
        data = request.get_json(silent=True)
        action = data.get("action") if isinstance(data, dict) else None
        if action not in ("start", "stop"):
            return jsonify({"ok": False, "error": "Unknown action"}), 400
        if action == "start" and system.workspace_busy() is not None:
            return jsonify({"ok": False, "error": WORKSPACE_BUSY_TEXT}), 409
        cfg = config()
        if action == "start" and not cfg.twitch_stream_key:
            return jsonify({"ok": False, "error": "Add your Twitch stream key under Settings, Twitch first."}), 409
        control = dict(system.twitch_control())
        if action == "start":
            control["manual"] = True
        else:
            control["manual"] = False
            control["stop_backup"] = int(control.get("stop_backup") or 0) + 1     # also ends a running backup
        system.set_twitch_control(control)
        event("Go live on Twitch pressed on the status page" if action == "start"
              else "Stop streaming to Twitch pressed on the status page")
        return jsonify({"ok": True})

    @app.get("/sync")
    def sync_page():
        return render_template("sync.html", theme=config().theme)

    @app.post("/api/sync/start")
    def api_sync_start():
        if system.workspace_busy() is not None:
            return jsonify({"ok": False, "error": WORKSPACE_BUSY_TEXT}), 409
        if not system.start_sync(config()):
            return jsonify({"ok": False, "error": "A test is already running, or the stream is not on."}), 409
        return jsonify({"ok": True})

    @app.get("/api/sync")
    def api_sync():
        return jsonify(system.sync_state())

    @app.post("/api/sync/apply")
    def api_sync_apply():
        s = system.sync_state()
        if s.get("state") != "done" or not isinstance(s.get("suggested_ms"), int):
            return jsonify({"ok": False, "error": "There is no measured result to use."}), 409
        refused = live_confirm_needed(DISRUPTIVE_BUTTONS["sync_apply"][1], request.get_json(silent=True))
        if refused:
            return refused
        if system.set_camera_audio_delay(s["suggested_ms"]):      # kept for the camera in use
            system.run_actions(["pipeline"], config())
            event(f"Lip-sync test: sound delay for this camera set to {s['suggested_ms']} ms "
                  f"(measured {s['offset_ms']} ms)")
            return jsonify({"ok": True})
        out = save({"audio_delay_ms": str(s["suggested_ms"])})    # no camera: the general setting
        if out.get("ok"):
            event(f"Lip-sync test: sound delay set to {s['suggested_ms']} ms (measured {s['offset_ms']} ms)")
        return jsonify(out), 200 if out.get("ok") else 400

    def overlay_used(kind: str) -> bool:
        cfg = config()
        return cfg.logo_enabled if kind == "logo" else cfg.brb_enabled

    def overlay_live(kind: str) -> tuple | None:
        """Changing a picture that is in use restarts the stream, so it asks first while you're live."""
        return live_confirm_needed(EFFECTS["pipeline"] if overlay_used(kind) else None,
                                   {"confirm_live": request.args.get("confirm_live") == "1"})

    def put_overlay(name: str, data: bytes) -> None:
        """Save a picture, then remove an older one of the same kind (brb.png and brb.jpg)."""
        folder = system.overlays_dir()
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / (name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(folder / name)
        for old in folder.glob(name.split(".")[0] + ".*"):
            if old.name != name:
                old.unlink(missing_ok=True)

    @app.post("/api/overlay/<kind>")
    def api_overlay_upload(kind: str):
        if kind not in ("logo", "brb"):
            return Response("Not found", status=404)
        # Only a request that says it carries a picture (a browser sends that only from this page)
        if request.mimetype not in ("image/png", "image/jpeg"):
            return jsonify({"ok": False, "error": "Use a PNG picture or a JPEG photo."}), 415
        if (request.content_length or 0) > OVERLAY_MAX_BYTES:       # refused before reading any of it
            return jsonify({"ok": False, "error": "The picture is over 5 MB."}), 413
        data = request.stream.read(OVERLAY_MAX_BYTES + 1)            # never more than the limit in memory
        if len(data) > OVERLAY_MAX_BYTES:
            return jsonify({"ok": False, "error": "The picture is over 5 MB."}), 413
        is_png, is_jpeg = data.startswith(b"\x89PNG\r\n\x1a\n"), data.startswith(b"\xff\xd8\xff")
        # A logo needs see-through parts, so PNG only; the card can also be a photo.
        if not (is_png or (is_jpeg and kind == "brb")):
            return jsonify({"ok": False, "error": "Use a PNG picture" + (" or a JPEG photo." if kind == "brb" else ".")}), 400
        size = image_size(data)
        if size is None:
            return jsonify({"ok": False, "error": "This picture can't be read. Save it again and try once more."}), 400
        if size[0] * size[1] > OVERLAY_MAX_PIXELS:
            return jsonify({"ok": False, "error": f"This picture is too big ({size[0]} x {size[1]} pixels)."}), 400
        refused = overlay_live(kind)
        if refused:
            return refused
        try:
            put_overlay(f"{kind}.{'png' if is_png else 'jpg'}", data)
        except OSError:
            return jsonify({"ok": False, "error": "The picture couldn't be saved. Is there space left on the box?"}), 503
        event(f"{'Logo' if kind == 'logo' else 'Be Right Back card'} uploaded on the status page")
        if overlay_used(kind):
            system.run_actions(["pipeline"], config())   # the stream picks the new picture up
        return jsonify({"ok": True, "restarts": overlay_used(kind)})

    @app.delete("/api/overlay/<kind>")
    def api_overlay_remove(kind: str):
        if kind not in ("logo", "brb"):
            return Response("Not found", status=404)
        refused = overlay_live(kind)
        if refused:
            return refused
        for old in system.overlays_dir().glob(f"{kind}.*"):
            old.unlink(missing_ok=True)
        if overlay_used(kind):
            system.run_actions(["pipeline"], config())
        return jsonify({"ok": True})

    @app.post("/api/brb")
    def api_brb():
        data = request.get_json(silent=True)
        on = data.get("on") if isinstance(data, dict) else None
        if not isinstance(on, bool):
            return jsonify({"ok": False, "error": "on must be true or false"}), 400
        if not config().brb_enabled:
            return jsonify({"ok": False, "error": "Turn on the Be right back button under Settings, Extras first."}), 409
        system.set_brb_state({"on": on})             # kept for the next stream start
        live = system.send_video_command(card_command(on))
        event("Be Right Back card shown" if on else "Be Right Back card hidden")
        return jsonify({"ok": True, "live": live})

    @app.get("/api/audio")
    def api_audio():
        """The mic level, polled a few times a second while the Live tab is open."""
        a = system.audio_state()
        if not isinstance(a.get("at"), (int, float)) or time.time() - a["at"] > 2:
            return jsonify({"peak_db": None, "rms_db": None})
        return jsonify({"peak_db": a.get("peak_db"), "rms_db": a.get("rms_db")})

    @app.get("/api/recordings")
    def api_recordings():
        disk = system.disk()
        files = [dict(f) for f in system.recordings()]
        jobs = system.workspace_queue().load()
        saved = saved_videos(jobs)
        names = {s["name"] for s in saved}
        used = {p: j["output"] for j in jobs if j.get("output") in names for p in j.get("pieces", [])}
        for f in files:
            f["saved_in"] = used.get(f["name"])
        return jsonify({"files": files, "disk": disk, "estimate": estimate(disk, config()), "saved": saved})

    # ---------- Workspace ----------

    def saved_videos(jobs: list[dict]) -> list[dict]:
        by_output = {j["output"]: j for j in jobs if j.get("output") and j.get("state") == "done"}
        out = []
        found = []
        for p in system.saved_dir().glob("*.mp4"):
            try:
                found.append((p.stat(), p))
            except OSError:                              # deleted just now
                continue
        for st, p in sorted(found, key=lambda f: f[0].st_mtime, reverse=True):
            job = by_output.get(p.name)
            s = (job or {}).get("settings") or {}
            preset = ws.PRESETS.get(s.get("preset"), {}).get("label") or ("Custom" if s else "")
            detail = "" if not s or ws.is_join(s) else f"{s['resolution']} {'HEVC' if s['codec'] == 'hevc' else 'H.264'}"
            out.append({"name": p.name, "size": st.st_size, "preset": preset, "detail": detail,
                        "seconds": round(job["trim"][1] - job["trim"][0]) if job else None})
        return out

    def streams() -> list[dict]:
        return group_streams([r for r in system.recordings() if "start_ts" in r])

    @app.post("/api/preview")
    def api_preview():
        """Start the live preview in the browser: its WebRTC offer in, the stream server's answer
        out. The page's login is the only one needed; the box logs in to the stream itself."""
        data = request.get_json(silent=True)
        offer = data.get("sdp") if isinstance(data, dict) else None
        if not isinstance(offer, str) or not offer.startswith("v=0") or len(offer) > 65536:
            return jsonify({"ok": False, "error": "Not a preview request"}), 400
        try:
            answer = webrtc_answer(config(), offer)
        except PreviewError as e:
            return jsonify({"ok": False, "error": str(e)}), 415 if e.final else 503
        r = jsonify({"ok": True, "sdp": answer})
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.get("/api/clip")
    def api_clip():
        """Watch or download part of a recording: the stream server cuts it from the recording
        files without re-encoding, and the page forwards it (same password, HTTPS)."""
        stream = next((s for s in streams() if s["id"] == request.args.get("stream")), None)
        try:
            start, end = float(request.args.get("start", "")), float(request.args.get("end", ""))
        except ValueError:
            stream = None
        if stream is None or not (0 <= start < end <= stream["seconds"] + 1) or end - start > CLIP_MAX_S:
            return jsonify({"ok": False, "error": "Choose a start and end inside the recording (at most 2 hours)."}), 400
        at = datetime.datetime.fromtimestamp(stream["start_ts"] + start).astimezone()
        query = urllib.parse.urlencode({"path": "camera", "start": at.isoformat(), "duration": f"{end - start:g}",
                                        "format": "mp4"})
        try:
            upstream = open_playback(f"{PLAYBACK}/get?{query}")
        except (OSError, ValueError):
            return jsonify({"ok": False, "error": "The recording couldn't be read for that time."}), 502

        def body():
            try:
                while True:
                    chunk = upstream.read(256 * 1024)
                    if not chunk:
                        break
                    yield chunk
            finally:
                upstream.close()
        headers = {"Cache-Control": "no-store"}
        if request.args.get("download") == "1":
            headers["Content-Disposition"] = f'attachment; filename="clip-{at.strftime("%Y-%m-%d_%H-%M-%S")}-{end - start:g}s.mp4"'
        return Response(body(), 200, headers, mimetype="video/mp4")

    @app.get("/api/workspace")
    def api_workspace():
        jobs = system.workspace_queue().load()
        found = streams()
        for s in found:
            rate = s["size"] / s["seconds"] if s["seconds"] else 0
            s["estimate"] = {k: ws.estimate_bytes({"preset": k, **v}, s["seconds"], rate) for k, v in ws.PRESETS.items()}
        return jsonify({"streams": found, "presets": ws.PRESETS, "resolutions": list(ws.RESOLUTIONS),
                        "mbps_range": ws.MBPS_RANGE, "queue": jobs, "saved": saved_videos(jobs),
                        "busy": system.workspace_busy(), "speed": system.workspace_speed()})

    @app.post("/api/workspace/jobs")
    def api_workspace_add():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"ok": False, "error": "Nothing to add"}), 400
        stream = next((s for s in streams() if s["id"] == data.get("stream_id")), None)
        if stream is None:
            return jsonify({"ok": False, "error": "That recording is gone or still being recorded."}), 400
        try:
            start, end = float(data.get("start_s")), float(data.get("end_s"))
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "Set the trim start and end."}), 400
        if start < 0 or end <= start or end > stream["seconds"] + 1:
            return jsonify({"ok": False, "error": "The trim must start before it ends and stay inside the recording."}), 400
        settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}
        settings = {k: settings[k] for k in ("preset", "resolution", "codec", "mbps") if k in settings}
        wrong = ws.validate_settings(settings)
        if wrong:
            return jsonify({"ok": False, "error": wrong}), 400
        added = system.workspace_add_job(stream, (start, min(end, stream["seconds"])), settings,
                                         data.get("delete_originals") is True)
        if not added.get("ok"):
            if added.get("error") == "gone":
                return jsonify({"ok": False, "error": "Part of that recording is gone (deleted to keep space free)."}), 400
            return jsonify({"ok": False, "error": "The box couldn't add that job."}), 500
        job = added["job"]
        # Joining never stops the stream, so it starts at once, but only when no shrink job waits:
        # those run only after the user confirmed the warning (Start queue).
        waiting = [j for j in system.workspace_queue().load() if j["state"] == "waiting"]
        if all(ws.is_join(j["settings"]) for j in waiting):
            system.start_workspace()
        return jsonify({"ok": True, "job": job})

    @app.delete("/api/workspace/jobs/<job_id>")
    def api_workspace_remove(job_id: str):
        if system.workspace_remove_job(job_id):
            return jsonify({"ok": True})
        return jsonify({"ok": False, "error": "That job is running or gone."}), 409

    @app.post("/api/workspace/start")
    def api_workspace_start():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("confirm") is not True:
            return jsonify({"ok": False, "error": "Confirmation needed"}), 400
        if update_state()["phase"] in UPDATE_BUSY_PHASES:
            return jsonify({"ok": False, "error": "Not while an update is being installed."}), 409
        if any(not ws.is_join(j["settings"]) for j in system.workspace_queue().load() if j["state"] == "waiting"):
            refused = live_confirm_needed(DISRUPTIVE_BUTTONS["workspace_start"][1], data)
            if refused:
                return refused
        event("Workspace queue started on the status page")
        system.start_workspace()
        return jsonify({"ok": True})

    @app.post("/api/workspace/cancel")
    def api_workspace_cancel():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("confirm") is not True:
            return jsonify({"ok": False, "error": "Confirmation needed"}), 400
        event("Workspace cancelled on the status page")
        system.stop_workspace()
        return jsonify({"ok": True})

    @app.get("/saved/<name>")
    def saved_file(name: str):
        if not SAVED_NAME.match(name):
            return Response("Not found", status=404)
        path = system.saved_dir() / name
        if not path.is_file():
            return Response("Not found", status=404)
        low_priority()
        return send_file(path, mimetype="video/mp4", as_attachment=True, download_name=name)

    @app.post("/api/saved/delete")
    def api_saved_delete():
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("confirm") is not True:
            return jsonify({"ok": False, "error": "Confirmation needed"}), 400
        names = data.get("names")
        if not isinstance(names, list) or not names or not all(isinstance(n, str) and SAVED_NAME.match(n) for n in names):
            return jsonify({"ok": False, "error": "Choose saved videos by name"}), 400
        deleted = system.delete_saved(names)
        if deleted is None:
            return jsonify({"ok": False, "error": HELPER_FAILED}), 503
        if deleted:
            event(f"Workspace: {deleted} saved video{'s' if deleted != 1 else ''} deleted on the status page")
        return jsonify({"ok": True, "deleted": deleted})

    @app.post("/api/recordings/delete")
    def api_recordings_delete():
        """Delete chosen recordings, or all of them; never the one being written."""
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("confirm") is not True:
            return jsonify({"ok": False, "error": "Confirmation needed"}), 400
        listed = system.recordings()
        current = {f["name"] for f in listed if f.get("current")}
        if data.get("all") is True:
            names = [f["name"] for f in listed if RECORDING_NAME.match(f["name"])]
        else:
            names = data.get("names")
            if (not isinstance(names, list) or not names
                    or not all(isinstance(n, str) and RECORDING_NAME.match(n) for n in names)):
                return jsonify({"ok": False, "error": "Choose recordings by name"}), 400
        deleted = system.delete_recordings([n for n in names if n not in current]) if set(names) - current else 0
        if deleted is None:
            return jsonify({"ok": False, "error": HELPER_FAILED}), 503
        if deleted:
            event(f"Recordings: {deleted} deleted on the status page")
        return jsonify({"ok": True, "deleted": deleted})

    @app.get("/recordings/<name>")
    def recording_file(name: str):
        # Only a recording's own name, never a path: nothing else on the drive can be fetched.
        if not RECORDING_NAME.match(name):
            return Response("Not found", status=404)
        path = system.recordings_dir() / name
        if not path.is_file():
            return Response("Not found", status=404)
        low_priority()
        return send_file(path, mimetype="video/mp4", as_attachment=True, download_name=name)

    @app.get("/api/report")
    def api_report():
        report = system.report()
        rows = [[label, show(report["day"]), show(report["week"])] for label, show in REPORT_ROWS]
        return jsonify(dict(report, rows=rows))

    def hide_secrets():
        cfg = config()
        return redactor(cfg, system.hotspot_password(cfg))

    @app.get("/api/logs")
    def api_logs():
        text = system.timeline(300) if request.args.get("view") == "timeline" else system.logs(200)
        return Response(hide_secrets()(text), mimetype="text/plain")

    @app.get("/api/logs/download")
    def api_logs_download():
        """Everything needed to look into a problem, as one text file. No passwords."""
        low_priority()
        cfg = config()
        status = summarize(cfg, system.pipeline_state(), system.config_state(), system.path_info(),
                           system.wifi_status(), system.uptime_s(), None,
                           health=health_summary(system.health_state(), time.time()), wired=system.wired_status(), outside=system.outside_readers())
        stamp = time.strftime("%Y%m%d-%H%M%S")
        span = span_of(request.args.get("span"))
        head = (
            "EZ-CAM-OS logs\n"
            f"Version: {system.version()}\n"
            f"Saved at: {time.strftime('%Y-%m-%d %H:%M:%S %Z')}\n"
            "\n== Status ==\n" + json.dumps(status, indent=2, sort_keys=True) + "\n"
            "\n== Update ==\n" + json.dumps(update_state(), indent=2, sort_keys=True) + "\n"
            "\n== Stability ==\n" + format_report(system.report()) +
            "\n== Connected devices ==\n" + system.devices_report() +
            "\n== Timeline ==\n" + system.timeline(1000) +
            f"\n== Logs: {span_title(span)} ==\n"
        )

        hide = hide_secrets()

        def body():
            yield hide(head).encode()
            yield from redact_chunks(system.log_chunks(span), hide)

        return Response(body(), mimetype="text/plain", headers={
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


def security_headers(response):
    """Browser protections on every answer: only this page's own scripts run, no other site can
    frame it, and the browser gets no camera, microphone or location access from it."""
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "media-src 'self' blob:; connect-src 'self'; "
        "frame-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response


def create_http_app(system, app):
    """Port 80: sends everything to HTTPS, except while the setup hotspot runs, when phones need
    the setup page over plain HTTP (captive-portal checks never follow HTTPS)."""
    def http_entry(environ, start_response):
        if system.hotspot_active():
            return app(environ, start_response)
        host = (environ.get("HTTP_HOST") or environ.get("SERVER_NAME") or "").split(":")[0]
        if host.startswith("["):                     # IPv6 literal with a port
            host = environ.get("HTTP_HOST", "").rsplit("]", 1)[0] + "]"
        path = urllib.parse.quote(environ.get("PATH_INFO", "/"))
        query = environ.get("QUERY_STRING")
        location = f"https://{host}{path}" + (f"?{query}" if query else "")
        # Temporary, and never remembered: after going back to a version without HTTPS, a browser
        # that remembered it would keep asking for a page that isn't there.
        start_response("307 Temporary Redirect", [("Location", location), ("Content-Length", "0"),
                                                  ("Cache-Control", "no-store")])
        return [b""]
    return http_entry
