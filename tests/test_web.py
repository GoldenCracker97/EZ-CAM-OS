import io
import base64
import struct
import html
import json
import re
import time
from pathlib import Path

import pytest

from ezcam.config import Config, load_saved, save_atomic, to_text
from ezcam.devices import Camera
from ezcam.web import create_app

WEBCAM = Camera("046d:085e@1-2", "HD Pro Webcam C920", "/dev/video2", "webcam", "1-2", "046d", "085e")


class FakeSystem:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.saved = tmp / "ezcam.conf"
        self.actions = []
        self.write_back_result = True
        self.written = []
        self.hotspot = False
        self.rebooted = False
        self.stick = "/dev/sdb1"
        self.update = {}
        self.update_checks = 0
        self.update_installs = 0
        self.health = {}

    def saved_config_path(self):
        return self.saved

    def pipeline_state(self):
        return {"camera": None, "audio": {"kind": "silent", "name": None}, "encoder": "software"}

    def config_state(self):
        return {"source": "usb", "stick_device": self.stick, "stick_label": "STICK", "warnings": []}

    def path_info(self):
        return {"ready": False, "readers": [], "bytesReceived": 0}

    def wifi_status(self):
        return {"ssid": "Home", "signal": 70}

    def uptime_s(self):
        return 5.0

    def outside_readers(self):
        return None                                  # unknown: fall back to the readers' types

    def wired_status(self):
        return getattr(self, "wired", None)

    seen = False

    def viewer_seen(self):
        return self.seen

    off = False
    cuts = 0

    def stream_off(self):
        return self.off

    def set_stream_off(self, off):
        self.off = off

    def cut_stream(self):
        self.cuts += 1
        return 1

    def health_state(self):
        return self.health

    def cameras(self):
        return [WEBCAM]

    def mics(self):
        return [("AT2020USB+", "usb-mic"), ("Cam Link 4K", "camera-audio")]

    def hotspot_active(self):
        return self.hotspot

    own_hotspot = "ezcamsetup"       # a box with no settings yet

    def hotspot_password(self, cfg):
        return cfg.setup_hotspot_password or self.own_hotspot

    def logs(self, lines):
        return "log line\n"

    def log_chunks(self, span):
        self.asked_span = span
        return iter([b"full log line 1\n", b"full log line 2\n"])

    def timeline(self, lines):
        return "2026-12-20 07:34:54    Box started: version v0.1.3\n"

    def report(self):
        return {"day": {"streamed_min": 120, "stutters": 1, "stutter_s": 20, "restarts": 0, "network_drops": 0,
                        "viewer_frames_lost": 0, "srt_packets_lost": 0, "unclean_shutdowns": 0, "automatic_changes": 0},
                "week": {"streamed_min": 600, "stutters": 3, "stutter_s": 45, "restarts": 1, "network_drops": 1,
                         "viewer_frames_lost": 2442, "srt_packets_lost": 0, "unclean_shutdowns": 0,
                         "automatic_changes": 0}}

    def camera_controls(self):
        return None, []

    def set_camera_control(self, name, value):
        return False

    def reset_camera_controls(self):
        return False

    def camera_framerate(self):
        return None

    def set_camera_framerate(self, value):
        return False

    def camera_audio_delay(self):
        return None

    def set_camera_audio_delay(self, ms):
        return False

    def twitch_control(self):
        return getattr(self, "_twitch", {"manual": False, "stop_backup": 0})

    def set_twitch_control(self, data):
        self._twitch = data

    def sync_state(self):
        return getattr(self, "sync", {})

    def start_sync(self, cfg):
        return False

    def camera_controls_path(self):
        return self.tmp / "camera-controls.json"

    def overlays_dir(self):
        d = self.tmp / "overlays"
        d.mkdir(exist_ok=True)
        return d

    def brb_state(self):
        return getattr(self, "brb", {"on": False})

    def set_brb_state(self, data):
        self.brb = data

    def send_video_command(self, command):
        return False

    def audio_state(self):
        return getattr(self, "audio", {})

    # what the root helper does on the box, done directly here
    def workspace_add_job(self, stream, trim, settings, delete_originals):
        import ezcam.workspace as ws
        try:
            return {"ok": True, "job": ws.add_job(self.workspace_queue(), self.workspace_sources(),
                                                  self.recordings_dir(), stream, trim, settings, delete_originals)}
        except FileNotFoundError:
            return {"ok": False, "error": "gone"}

    def workspace_remove_job(self, job_id):
        import ezcam.workspace as ws
        return ws.remove_job(self.workspace_queue(), self.workspace_sources(), job_id)

    def save_settings(self, text):
        from ezcam.configsource import apply_text
        return apply_text(text, self.saved)

    def save_camera_settings(self, camera, changes):
        from ezcam.camctl import update_saved
        update_saved(camera, changes, self.camera_controls_path())
        return True

    def delete_saved(self, names):
        return self._delete(self.saved_dir(), names)

    def delete_recordings(self, names):
        return self._delete(self.recordings_dir(), names)

    def _delete(self, folder, names):
        deleted = 0
        for n in names:
            try:
                (folder / n).unlink()
                deleted += 1
            except FileNotFoundError:
                pass
        return deleted

    def recordings_dir(self):
        d = self.tmp / "recordings"
        if not d.exists():
            d.mkdir()
            (d / "2026-12-20_10-00-00-000000.mp4").write_bytes(b"old")
            (d / "notes.txt").write_bytes(b"x")
        return d

    def recordings(self):
        if getattr(self, "recs", None) is not None:
            return self.recs
        return [{"name": "2026-12-20_10-10-00-000000.mp4", "start": "2026-12-20 10:10:00", "size": 1_000_000_000,
                 "start_ts": 1_797_760_200.0, "end": time.time(), "current": True},
                {"name": "2026-12-20_10-00-00-000000.mp4", "start": "2026-12-20 10:00:00", "size": 20_000_000_000,
                 "start_ts": 1_797_759_600.0, "end": 1_797_760_190.0, "current": False}]

    # ---- Workspace ----
    def workspace_queue(self):
        from ezcam.workspace import Queue
        return Queue(self.tmp / "workspace" / "queue.json")

    def workspace_sources(self):
        return self.tmp / "workspace" / "sources"

    def saved_dir(self):
        d = self.tmp / "saved"
        d.mkdir(exist_ok=True)
        return d

    def workspace_busy(self):
        return getattr(self, "busy", None)

    def live_state(self):
        return getattr(self, "live", {})

    def workspace_speed(self):
        return {}

    def start_workspace(self):
        self.workspace_started = getattr(self, "workspace_started", 0) + 1

    def stop_workspace(self):
        self.workspace_stopped = getattr(self, "workspace_stopped", 0) + 1

    def disk(self):
        return {"total": 110_000_000_000, "used": 30_000_000_000, "free": 80_000_000_000,
                "recordings": 21_000_000_000}

    def devices_report(self):
        return "USB devices:\n  1-2  0909:001c  AT2020USB+  (12 Mbit/s)\n"

    def run_actions(self, actions, cfg):
        self.actions.append(actions)

    def write_back(self, text):
        self.written.append(text)
        return None if self.stick is None else self.write_back_result

    def start_go_back(self, version):
        self.went_back_to = version
        return True

    def reboot_soon(self):
        self.rebooted = True

    def version(self):
        return "v0.1.3"

    def update_state(self):
        return {**self.update, **getattr(self, "update_boot", {})}

    def start_update_check(self):
        self.update_checks += 1

    def start_update_install(self):
        self.update_installs += 1


@pytest.fixture
def fake(tmp_path):
    return FakeSystem(tmp_path)


@pytest.fixture
def client(fake):
    return create_app(fake).test_client()


def auth(pw):
    return {"Authorization": "Basic " + base64.b64encode(f"x:{pw}".encode()).decode()}


def test_status_json(client):
    r = client.get("/api/status")
    assert r.status_code == 200 and r.json["stream_url"] == "rtsp://ezcam.local:8554/camera"


def test_cameras_list_starts_with_auto(client):
    data = client.get("/api/cameras").json
    assert data[0] == {"name": "auto", "kind": "auto"}
    assert data[1] == {"name": "HD Pro Webcam C920", "kind": "webcam"}


def test_save_settings_applies_and_never_writes_the_stick(client, fake):
    r = client.post("/api/settings", json={"camera": "HD Pro Webcam C920"})
    assert r.json["ok"] and "stick" not in r.json and fake.actions == [["pipeline"]]
    assert load_saved(fake.saved).config.camera == "HD Pro Webcam C920"
    assert fake.written == []                      # no settings (or passwords) go back onto a stick


def test_save_keeps_other_values(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", wifi_password="hunter22")))
    client.post("/api/settings", json={"video_bitrate_mbps": 20})
    c = load_saved(fake.saved).config
    assert (c.wifi_ssid, c.wifi_password, c.video_bitrate_mbps) == ("Home", "hunter22", 20)


def test_save_invalid_value_is_refused_and_nothing_changes(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", video_bitrate_mbps=20)))
    r = client.post("/api/settings", json={"video_bitrate_mbps": "lots"})
    assert r.status_code == 400 and not r.json["ok"]
    assert r.json["error"] == "Not saved. video_bitrate_mbps: must be a number from 1 to 50"
    assert load_saved(fake.saved).config.video_bitrate_mbps == 20
    assert fake.actions == [] and fake.written == []


def test_unknown_setting_rejected(client):
    assert client.post("/api/settings", json={"ssh_enabled": True}).status_code == 400


def test_password_required(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", web_password="secret")))
    r = client.get("/api/status")
    assert r.status_code == 401 and "Basic" in r.headers["WWW-Authenticate"]
    assert client.get("/api/status", headers=auth("wrong")).status_code == 401
    assert client.get("/api/status", headers=auth("secret")).status_code == 200


def test_setup_page_on_hotspot(client, fake):
    fake.hotspot = True
    r = client.get("/", headers={"Host": "10.42.0.1"})
    assert b"EZCam-Setup" in r.data and b"wifi_ssid" in r.data


def test_status_page_by_hostname(client, fake):
    fake.hotspot = True
    assert b"Stream address" in client.get("/", headers={"Host": "ezcam.local"}).data


def test_status_page_normally(client):
    r = client.get("/", headers={"Host": "192.168.1.50"})
    assert b"Stream address" in r.data and b'id="preview_video"' in r.data


def test_captive_probe_redirects(client, fake):
    fake.hotspot = True
    r = client.get("/generate_204")
    assert r.status_code == 302 and r.headers["Location"] == "http://10.42.0.1/"


def test_captive_probe_404_without_hotspot(client):
    assert client.get("/generate_204").status_code == 404


def test_setup_wifi_reboots(client, fake):
    r = client.post("/api/setup-wifi", json={"wifi_ssid": "Home", "wifi_password": "hunter22"})
    assert r.json["ok"] and fake.rebooted
    assert load_saved(fake.saved).config.wifi_ssid == "Home"


def test_setup_wifi_requires_ssid(client, fake):
    assert client.post("/api/setup-wifi", json={"wifi_ssid": ""}).status_code == 400
    assert not fake.rebooted


def test_logs(client):
    r = client.get("/api/logs")
    assert r.status_code == 200 and r.mimetype == "text/plain" and b"log line" in r.data


def test_example_download(client):
    r = client.get("/ezcam.conf.example")
    assert b"wifi_ssid" in r.data and "attachment" in r.headers.get("Content-Disposition", "")


def test_setup_wifi_does_not_switch_network_before_replying(client, fake):
    r = client.post("/api/setup-wifi", json={"wifi_ssid": "Home", "wifi_password": "hunter22"})
    assert r.json["ok"] and fake.rebooted and fake.actions == []


def test_status_includes_saved_settings(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", wifi_password="hunter22", camera="HD Pro Webcam C920",
                                           video_bitrate_mbps=20, twitch_stream_key="live_secret_1")))
    s = client.get("/api/status").json["settings"]
    expected = {"wifi_ssid": "Home", "wifi_country": "US", "hostname": "ezcam", "video_bitrate_mbps": 20,
                "audio_delay_ms": 0, "video_codec": "h264", "srt_latency_ms": 300, "protocol": "both",
                "recording": True, "recording_mode": "streaming", "recording_keep_hours": 8,
                "recording_file_minutes": 240, "recording_max_gb": 0, "mic_gain_db": 0, "mic_muted": False,
                "framerate": "auto", "camera": "HD Pro Webcam C920", "mic": "auto", "stream_encryption": False,
                "theme": "default", "web_password_set": False, "stream_password_set": False,
                "hotspot_password_default": True, "twitch_mode": "off", "twitch_key_set": True}
    assert {k: s.get(k) for k in expected} == expected
    # Passwords and keys are never sent to the page, only whether they are set.
    assert not {"wifi_password", "web_password", "stream_password", "setup_hotspot_password", "ssh_password",
                "twitch_stream_key"} & set(s)
    assert "hunter22" not in str(s) and "live_secret_1" not in str(s)


def test_control_characters_rejected(client, fake):
    r = client.post("/api/settings", json={"camera": "x\nwifi_country = ZZ"})
    assert r.status_code == 400 and not fake.saved.exists() and fake.written == []
    assert client.post("/api/setup-wifi", json={"wifi_ssid": "a\rb", "wifi_password": "hunter22"}).status_code == 400
    assert not fake.rebooted


def test_non_text_setting_values_rejected(client):
    assert client.post("/api/settings", json={"camera": {"a": 1}}).status_code == 400


def test_wifi_status_never_triggers_a_scan(monkeypatch):
    """`nmcli device wifi` rescans by default when results are >30 s old, which stalls the stream."""
    from ezcam.web import system as websystem

    seen = []

    def fake_out(args, timeout=10):
        seen.append(args)
        return "yes:Home:70\n"

    monkeypatch.setattr(websystem, "_out", fake_out)
    assert websystem.System().wifi_status() == {"ssid": "Home", "signal": 70}
    cmd = seen[0]
    assert cmd[cmd.index("--rescan") + 1] == "no"


def test_request_log_is_quiet():
    import logging

    from ezcam.web import quiet_request_log

    logging.getLogger("werkzeug").setLevel(logging.INFO)
    quiet_request_log()
    assert logging.getLogger("werkzeug").level == logging.WARNING


def test_mics_list(client):
    data = client.get("/api/mics").json
    assert data[0] == {"name": "auto", "kind": "auto"} and data[-1] == {"name": "none", "kind": "none"}
    assert {"name": "AT2020USB+", "kind": "usb-mic"} in data
    assert {"name": "Cam Link 4K", "kind": "camera-audio"} in data


def test_save_mic_setting(client, fake):
    r = client.post("/api/settings", json={"mic": "AT2020USB+"})
    assert r.json["ok"] and fake.actions == [["pipeline"]]
    assert load_saved(fake.saved).config.mic == "AT2020USB+"
    assert client.get("/api/status").json["settings"]["mic"] == "AT2020USB+"


def test_status_page_has_mic_dropdown(client):
    assert b'id="mic_select"' in client.get("/", headers={"Host": "192.168.1.50"}).data


def test_reboot_needs_confirmation(client, fake):
    assert client.post("/api/reboot", json={}).status_code == 400
    assert client.post("/api/reboot", data="confirm=true").status_code == 400   # plain form posts are refused
    assert not fake.rebooted


def test_reboot_restarts_the_box(client, fake):
    r = client.post("/api/reboot", json={"confirm": True})
    assert r.json == {"ok": True} and fake.rebooted


def test_reboot_respects_the_page_password(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", web_password="secret")))
    assert client.post("/api/reboot", json={"confirm": True}).status_code == 401
    assert not fake.rebooted


def test_status_page_has_restart_button(client):
    assert b'id="reboot"' in client.get("/", headers={"Host": "192.168.1.50"}).data


def test_status_never_returns_the_stream_password(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", stream_password="My-Stream_Pass.1")))
    body = client.get("/api/status").get_data(as_text=True)
    assert "My-Stream_Pass.1" not in body and "security_notes" in body


# ---------- self-update ----------

def test_update_state_is_reported(client, fake):
    fake.update = {"installed": "v0.1.3", "latest": "v0.1.4", "available": True, "can_install": True,
                   "reason": "", "phase": "idle", "checked_at": 1.0}
    r = client.get("/api/update").json
    assert r["latest"] == "v0.1.4" and r["can_install"] is True and r["installed"] == "v0.1.3"


def test_update_state_before_any_check_names_the_installed_version(client, fake):
    r = client.get("/api/update").json
    assert r["installed"] == "v0.1.3" and r["available"] is False and r["phase"] == "idle"
    assert fake.update_checks == 1          # the first look starts a check in the background


def test_fresh_update_state_does_not_start_another_check(client, fake):
    import time

    fake.update = {"installed": "v0.1.3", "latest": "v0.1.3", "available": False, "checked_at": time.time()}
    client.get("/api/update")
    assert fake.update_checks == 0


def test_check_now(client, fake):
    assert client.post("/api/update/check").json == {"ok": True}
    assert fake.update_checks == 1


def test_install_needs_confirmation(client, fake):
    fake.update = {"installed": "v0.1.3", "latest": "v0.1.4", "available": True, "can_install": True}
    assert client.post("/api/update/install", json={}).status_code == 400
    assert client.post("/api/update/install", data="confirm=true").status_code == 400
    assert fake.update_installs == 0


def test_install_starts_the_updater(client, fake):
    fake.update = {"installed": "v0.1.3", "latest": "v0.1.4", "available": True, "can_install": True}
    assert client.post("/api/update/install", json={"confirm": True}).json == {"ok": True}
    assert fake.update_installs == 1


def test_install_refused_when_not_possible(client, fake):
    fake.update = {"installed": "v0.1.3", "latest": "v0.1.4", "available": True, "can_install": False,
                   "reason": "This box needs one install from a USB stick before it can update itself."}
    r = client.post("/api/update/install", json={"confirm": True})
    assert r.status_code == 409 and "USB stick" in r.json["error"] and fake.update_installs == 0


def test_install_refused_while_one_is_running(client, fake):
    fake.update = {"installed": "v0.1.3", "latest": "v0.1.4", "available": True, "can_install": True,
                   "phase": "downloading"}
    assert client.post("/api/update/install", json={"confirm": True}).status_code == 409
    assert fake.update_installs == 0


def test_update_respects_the_page_password(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", web_password="secret")))
    assert client.post("/api/update/install", json={"confirm": True}).status_code == 401


def test_status_page_has_update_card_and_version(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).data
    assert b'id="update_install"' in page and b'id="update_check"' in page
    assert client.get("/api/status").json["version"] == "v0.1.3"


def test_update_state_includes_what_happened_at_startup(client, fake):
    fake.update = {"installed": "v0.1.3", "latest": "v0.1.3", "checked_at": 9e12}
    fake.update_boot = {"booted": "v0.1.3", "accepted": "v0.1.3", "failed": "v0.1.4"}
    r = client.get("/api/update").json
    assert r["failed"] == "v0.1.4" and r["accepted"] == "v0.1.3" and r["booted"] == "v0.1.3"


# ---------- log download ----------

def test_log_download_is_a_text_file_with_status_and_full_logs(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", wifi_password="hunter22", hostname="cam2",
                                           stream_password="My-Stream_Pass.1", web_password="")))
    r = client.get("/api/logs/download")
    assert r.status_code == 200 and r.mimetype == "text/plain"
    cd = r.headers["Content-Disposition"]
    assert "attachment" in cd and "ezcam-logs-cam2-" in cd and cd.rstrip('"').endswith(".txt")
    body = r.get_data(as_text=True)
    assert "EZ-CAM-OS logs" in body and "Version: v0.1.3" in body
    assert '"camera_status"' in body                    # the status summary is included
    assert "full log line" in body                      # and the whole log, not just the last lines
    assert "hunter22" not in body and "My-Stream_Pass.1" not in body


def test_log_download_respects_the_page_password(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", web_password="secret")))
    assert client.get("/api/logs/download").status_code == 401


def test_status_page_has_log_download_link(client):
    assert b'href="/api/logs/download"' in client.get("/", headers={"Host": "192.168.1.50"}).data


# ---------- every setting except SSH can be changed from the page ----------

def test_page_can_change_the_remaining_settings(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", wifi_password="hunter22")))
    r = client.post("/api/settings", json={
        "wifi_country": "de", "framerate": "25", "setup_hotspot_password": "better-hotspot",
        "web_password": "page pass", "stream_password": "Stream-Pass_1", "stream_encryption": True})
    assert r.status_code == 200 and r.json["ok"]
    c = load_saved(fake.saved).config
    assert (c.wifi_country, c.framerate, c.setup_hotspot_password) == ("DE", 25, "better-hotspot")
    assert (c.web_password, c.stream_password, c.stream_encryption) == ("page pass", "Stream-Pass_1", True)
    assert (c.wifi_ssid, c.wifi_password) == ("Home", "hunter22")


def test_framerate_can_go_back_to_automatic(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", framerate=25)))
    assert client.post("/api/settings", json={"framerate": "auto"}).json["ok"]
    assert load_saved(fake.saved).config.framerate is None


def test_encryption_can_be_turned_off_again(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", stream_encryption=True)))
    assert client.post("/api/settings", json={"stream_encryption": False}).json["ok"]
    assert load_saved(fake.saved).config.stream_encryption is False
    assert client.post("/api/settings", json={"stream_encryption": "yes"}).status_code == 400


def test_passwords_can_be_removed(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", stream_password="Stream-Pass_1")))
    assert client.post("/api/settings", json={"stream_password": ""}).json["ok"]
    assert load_saved(fake.saved).config.stream_password == ""


def test_bad_stream_password_is_refused_instead_of_leaving_the_stream_open(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", stream_password="Stream-Pass_1")))
    r = client.post("/api/settings", json={"stream_password": "has spaces in it"})
    assert r.status_code == 400 and "stream password" in r.json["error"]
    assert load_saved(fake.saved).config.stream_password == "Stream-Pass_1"


@pytest.mark.parametrize("values", [
    {"wifi_country": "Germany"}, {"framerate": "fast"}, {"framerate": "500"},
    {"setup_hotspot_password": "short"}, {"hostname": "bad name"}, {"wifi_password": "short"},
])
def test_other_bad_values_are_refused(client, fake, values):
    r = client.post("/api/settings", json=values)
    assert r.status_code == 400 and next(iter(values)) in r.json["error"]


def test_ssh_and_update_server_cannot_be_changed_from_the_page(client, fake):
    for values in ({"ssh_enabled": True}, {"ssh_password": "let-me-in-please"}, {"update_url": "http://evil.example"}):
        assert client.post("/api/settings", json=values).status_code == 400
    c = load_saved(fake.saved).config
    assert (c.ssh_enabled, c.ssh_password, c.update_url) == (False, "", "")


def test_new_page_password_is_needed_straight_away(client, fake):
    assert client.post("/api/settings", json={"web_password": "page pass"}).json["ok"]
    assert client.get("/api/status").status_code == 401
    auth = {"Authorization": "Basic " + base64.b64encode(b"ezcam:page pass").decode()}
    assert client.get("/api/status", headers=auth).status_code == 200
    assert client.post("/api/settings", json={"web_password": ""}, headers=auth).json["ok"]
    assert client.get("/api/status").status_code == 200


def test_status_tells_the_form_what_is_set_without_showing_passwords(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", wifi_country="DE", framerate=25,
                                           stream_password="Stream-Pass_1", stream_encryption=True)))
    s = client.get("/api/status").json["settings"]
    assert (s["wifi_country"], s["framerate"], s["stream_encryption"]) == ("DE", "25", True)
    assert (s["stream_password_set"], s["web_password_set"], s["hotspot_password_default"]) == (True, False, True)
    assert "Stream-Pass_1" not in client.get("/api/status").get_data(as_text=True)
    assert client.get("/api/status").json["settings"]["framerate"] == "25"
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    assert client.get("/api/status").json["settings"]["framerate"] == "auto"


def test_page_has_fields_for_the_new_settings(client):
    html = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    for name in ("wifi_country", "framerate", "setup_hotspot_password", "web_password", "stream_password",
                 "stream_encryption", "remove_web_password", "remove_stream_password"):
        assert f'name="{name}"' in html
    assert "ssh_enabled" not in html


def test_setup_page_refuses_a_wifi_password_that_cannot_work_and_does_not_restart(client, fake):
    r = client.post("/api/setup-wifi", json={"wifi_ssid": "Home", "wifi_password": "short"})
    assert r.status_code == 400 and "wifi_password" in r.json["error"]
    assert not getattr(fake, "rebooted", False) and load_saved(fake.saved).config.wifi_ssid == ""


# ---------- changes are only accepted when the page was opened by a local name ----------
# (stops another website from changing settings through the visitor's browser by pointing
# its own domain name at the box, a "DNS rebinding" attack)

@pytest.mark.parametrize("host", ["ezcam.local", "192.168.1.50", "192.168.1.50:80", "10.42.0.1", "localhost",
                                  "ezcam", "ezcam.lan", "ezcam.home.arpa", "[fe80::1]", "[fe80::1]:80"])
def test_changes_accepted_from_local_names(client, fake, host):
    r = client.post("/api/settings", json={"video_bitrate_mbps": 10}, headers={"Host": host})
    assert r.status_code == 200


@pytest.mark.parametrize("host", ["evil.example.com", "ezcam.local.evil.com", "192.168.1.50.evil.com", "a.box"])
def test_changes_refused_from_other_names(client, fake, host):
    for path, body in (("/api/settings", {"video_bitrate_mbps": 10}), ("/api/reboot", {"confirm": True}),
                       ("/api/update/install", {"confirm": True}), ("/api/setup-wifi", {"wifi_ssid": "X"})):
        r = client.post(path, json=body, headers={"Host": host})
        assert r.status_code == 403 and "ezcam.local" in r.json["error"]
    assert not fake.saved.exists() and not getattr(fake, "rebooted", False)


def test_page_says_how_to_hear_the_preview(client, fake):
    note = "For sound, press the speaker on the preview"
    assert note in client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", stream_password="Stream-Pass_1")))
    assert note in client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)   # protected preview too


# ---------- review fixes ----------

def test_setup_hotspot_page_can_save_under_any_host_name(client, fake):
    fake.hotspot = True                       # every name resolves to the box while the hotspot is up
    r = client.post("/api/setup-wifi", json={"wifi_ssid": "Home", "wifi_password": "hunter22"},
                    headers={"Host": "example.com"})
    assert r.status_code == 200 and fake.rebooted


def test_check_now_is_refused_while_an_update_is_installing(client, fake):
    fake.update = {"phase": "downloading", "percent": 40, "checked_at": 9e9}
    assert client.post("/api/update/check").status_code == 409
    assert client.get("/api/update").json["phase"] == "downloading"
    assert fake.update_checks == 0


def test_release_whose_files_are_not_ready_is_checked_again_soon(client, fake):
    from ezcam.update import NOT_READY

    fake.update = {"phase": "idle", "available": True, "can_install": False, "reason": NOT_READY,
                   "checked_at": time.time() - 700}
    client.get("/api/update")
    assert fake.update_checks == 1
    fake.update["checked_at"] = time.time() - 60
    client.get("/api/update")
    assert fake.update_checks == 1


# ---------- box health ----------

def test_status_has_box_health_when_the_watchdog_reports(client, fake):
    assert client.get("/api/status").get_json()["health"] is None
    fake.health = {"at": time.time(), "cpu_percent": 55.2, "temp_c": 44.4, "mem_used_mb": 2000, "mem_total_mb": 8000,
                   "wifi_dbm": -40, "stream": {"camera_fps": 24.0, "encode_fps": 30.0, "repeated": 30, "dropped": 0,
                                               "seconds": 5, "stutter": True, "expected_fps": 30}}
    s = client.get("/api/status").get_json()
    assert s["health"]["cpu_percent"] == 55 and s["health"]["camera_fps"] == 24.0
    assert any("stuttering" in w for w in s["warnings"])


def test_page_has_a_box_health_card(client, fake):
    page = client.get("/", headers={"Host": "192.168.1.50"}).data.decode()
    for needle in ("Box health", 'id="health_frames"', 'id="health_cpu"', 'id="health_temp"', 'id="health_mem"'):
        assert needle in page


# ---------- tabs ----------

def test_page_is_split_into_four_tabs(client, fake):
    page = client.get("/", headers={"Host": "192.168.1.50"}).data.decode()
    assert 'role="tablist"' in page
    for name in ("live", "recordings", "settings", "system"):
        assert f'id="tab-{name}"' in page and f'aria-controls="panel-{name}"' in page
        assert f'id="panel-{name}" role="tabpanel" aria-labelledby="tab-{name}"' in page
    # what lives on which tab, in page order
    order = [page.index(x) for x in (
        'id="panel-live"', 'id="camera"', 'id="stream_url"', 'id="mic_meter"', 'id="health_frames"',
        'id="panel-recordings"', 'id="recordings"', 'id="card-clip"', 'id="card-workspace"',
        'id="panel-settings"', 'id="find"', 'id="camera_select"', 'id="camera_controls"', 'id="mic_select"', 'name="video_codec"',
        'name="stream_password"', 'name="pip_camera"', 'name="recording_keep_hours"', 'name="twitch_mode"', 'name="wifi_ssid"',
        'id="security"', 'name="hostname"',
        'id="panel-system"', 'id="update_check"', 'id="reboot"', 'id="logs_box"')]
    assert order == sorted(order)


# ---------- themes ----------

def test_page_uses_the_saved_theme_and_offers_all_of_them(client, fake):
    from ezcam.config import THEMES

    page = client.get("/", headers={"Host": "192.168.1.50"}).data.decode()
    assert '<html lang="en" data-theme="default">' in page
    for key, label in THEMES.items():
        assert f'<option value="{key}"' in page and label in page
    assert client.post("/api/settings", json={"theme": "christmas"}).status_code == 200
    assert "theme = christmas" in fake.saved.read_text() and fake.actions == []
    page = client.get("/", headers={"Host": "192.168.1.50"}).data.decode()
    assert '<html lang="en" data-theme="christmas">' in page
    assert client.get("/api/status").get_json()["settings"]["theme"] == "christmas"


def test_unknown_theme_is_refused(client, fake):
    r = client.post("/api/settings", json={"theme": "neon"})
    assert r.status_code == 400 and r.get_json()["error"].startswith("Not saved.")
    assert not fake.saved.exists() or "neon" not in fake.saved.read_text()


def test_setup_page_uses_the_theme_too(client, fake):
    client.post("/api/settings", json={"theme": "purple-green"})
    fake.hotspot = True
    assert b'data-theme="purple-green"' in client.get("/", headers={"Host": "example.com"}).data


def test_stylesheet_has_every_theme():
    from pathlib import Path

    import ezcam
    from ezcam.config import THEMES

    css = (Path(ezcam.__file__).parent / "web/static/style.css").read_text()
    for key in THEMES:
        if key != "default":
            assert f':root[data-theme="{key}"]' in css


# ---------- timeline ----------

def test_changes_made_on_the_page_are_put_on_the_timeline_without_values(client, fake, caplog):
    import logging

    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", wifi_password="hunter22")))
    with caplog.at_level(logging.INFO):
        assert client.post("/api/reboot", json={"confirm": True}).json["ok"]
        assert client.post("/api/settings", json={"video_bitrate_mbps": 8, "web_password": "page pass"}).json["ok"]
    lines = [r.message for r in caplog.records]
    assert "Settings changed on the status page: video_bitrate_mbps, web_password" in lines
    assert "Restart requested on the status page" in lines
    assert not any("page pass" in m for m in lines)


def test_saving_without_a_change_adds_nothing_to_the_timeline(client, fake, caplog):
    import logging

    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", video_bitrate_mbps=8)))
    with caplog.at_level(logging.INFO):
        assert client.post("/api/settings", json={"video_bitrate_mbps": 8}).json["ok"]
    assert not any("Settings changed" in r.message for r in caplog.records)


# ---------- kept logs: timeline, time span, connected devices ----------

def test_logs_view_can_be_the_timeline(client):
    assert client.get("/api/logs").get_data(as_text=True) == "log line\n"
    r = client.get("/api/logs?view=timeline")
    assert r.mimetype == "text/plain" and "Box started: version v0.1.3" in r.get_data(as_text=True)


def test_log_download_has_devices_timeline_and_logs_in_that_order(client, fake):
    body = client.get("/api/logs/download").get_data(as_text=True)
    order = [body.index(h) for h in ("== Status ==", "== Update ==", "== Connected devices ==", "== Timeline ==",
                                     "== Logs: the last 24 hours ==")]
    assert order == sorted(order)
    assert "AT2020USB+  (12 Mbit/s)" in body and "Box started: version v0.1.3" in body
    assert body.endswith("full log line 1\nfull log line 2\n")
    assert fake.asked_span == "day"


def test_log_download_span_can_be_chosen(client, fake):
    for span, title in (("boot", "since the box started"), ("week", "the last 7 days"), ("all", "everything kept")):
        body = client.get(f"/api/logs/download?span={span}").get_data(as_text=True)
        assert f"== Logs: {title} ==" in body and fake.asked_span == span
    client.get("/api/logs/download?span=;rm").get_data()
    assert fake.asked_span == "day"


def test_page_offers_timeline_view_and_download_span(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    assert 'id="logs_view_timeline"' in page and 'id="logs_view_details"' in page
    for span in ("boot", "day", "week", "all"):
        assert f'<option value="{span}"' in page
    assert "restarts and updates" in page


# ---------- sound delay and decoding ----------

def test_sound_delay_can_be_set_from_the_page(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    r = client.post("/api/settings", json={"audio_delay_ms": "150"})
    assert r.status_code == 200 and r.json["ok"]
    assert load_saved(fake.saved).config.audio_delay_ms == 150
    assert client.get("/api/status").json["settings"]["audio_delay_ms"] == 150
    assert client.post("/api/settings", json={"audio_delay_ms": "5000"}).status_code == 400


def test_page_has_sound_delay_field_and_decoding_row(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    assert 'name="audio_delay_ms"' in page and 'id="decoding"' in page


# ---------- wired network ----------

def test_status_says_when_the_box_is_on_a_cable(client, fake):
    assert client.get("/api/status").json["network_label"].startswith("WiFi")
    fake.wired = {"name": "Wired connection 1"}
    assert client.get("/api/status").json["network_label"] == "Wired (Ethernet)"


def test_page_row_is_called_network(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    assert "<dt>Network</dt>" in page


# ---------- version in the header ----------

def test_version_is_shown_at_the_top_of_every_tab(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    header = page[page.index("<header>"):page.index("</header>")]
    assert '<span class="version" id="header_version" title="Installed version">v0.1.3</span>' in header


# ---------- stability report (v0.1.8) ----------

def test_stability_report_api_and_card(client):
    r = client.get("/api/report").json
    assert r["week"]["viewer_frames_lost"] == 2442
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    panel = page[page.index('id="panel-system"'):]
    assert 'id="report"' in panel


def test_log_download_has_the_stability_report(client):
    body = client.get("/api/logs/download").get_data(as_text=True)
    assert "== Stability ==" in body and body.index("== Stability ==") < body.index("== Connected devices ==")


def test_page_shows_the_srt_address_and_offers_hevc(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    assert 'id="srt_url"' in page and '<select name="video_codec">' in page


def test_srt_delay_and_hevc_preview_note_on_the_page(client, fake):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    assert 'name="srt_latency_ms"' in page and "the preview may not show it" in page
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    assert client.post("/api/settings", json={"srt_latency_ms": "800"}).json["ok"]
    assert client.get("/api/status").json["settings"]["srt_latency_ms"] == 800


def test_box_health_has_an_srt_link_row(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    assert 'id="health_srt"' in page


def test_protocol_choice_on_the_page(client, fake):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    assert '<select name="protocol">' in page and 'id="rtsp_block"' in page
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    assert client.post("/api/settings", json={"protocol": "srt"}).json["ok"]
    s = client.get("/api/status").json
    assert s["settings"]["protocol"] == "srt" and s["stream_url"] is None and s["srt_url"].startswith("srt://")


# ---------- backup recordings (v0.1.9) ----------

def test_recordings_api_lists_files_and_space(client, fake):
    r = client.get("/api/recordings").json
    assert r["files"][0]["name"] == "2026-12-20_10-10-00-000000.mp4" and r["files"][0]["current"] is True
    assert r["disk"] == {"total": 110_000_000_000, "used": 30_000_000_000, "free": 80_000_000_000,
                         "recordings": 21_000_000_000}


def test_a_recording_can_be_downloaded_but_nothing_else(client, fake):
    r = client.get("/recordings/2026-12-20_10-00-00-000000.mp4")
    assert r.status_code == 200 and r.data == b"old" and "attachment" in r.headers["Content-Disposition"]
    for bad in ("../ezcam.conf", "..%2Fezcam.conf", "notes.txt", "2026-12-20_10-00-00-000000.mp4.bak"):
        assert client.get(f"/recordings/{bad}").status_code == 404, bad


def test_recordings_respect_the_page_password(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", web_password="secret")))
    assert client.get("/api/recordings").status_code == 401
    assert client.get("/recordings/2026-12-20_10-00-00-000000.mp4").status_code == 401


def test_recording_settings_and_cards_on_the_page(client, fake):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    for name in ("recording", "recording_mode", "recording_keep_hours", "recording_file_minutes", "recording_max_gb"):
        assert f'name="{name}"' in page, name
    assert 'id="recordings"' in page and 'id="storage_meter"' in page
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    r = client.post("/api/settings", json={"recording_keep_hours": "12", "recording": False})
    assert r.json["ok"]
    c = load_saved(fake.saved).config
    assert (c.recording_keep_hours, c.recording) == (12, False)


# ---------- microphone on the Live tab (v0.1.9) ----------

def test_audio_level_api(client, fake):
    fake.audio = {"at": time.time(), "peak_db": -12.0, "rms_db": -18.0}
    assert client.get("/api/audio").json == {"peak_db": -12.0, "rms_db": -18.0}
    fake.audio = {"at": time.time() - 10, "peak_db": -12.0, "rms_db": -18.0}       # stale
    assert client.get("/api/audio").json == {"peak_db": None, "rms_db": None}


def test_mute_and_gain_from_the_live_tab(client, fake):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    live = page[page.index('id="panel-live"'):page.index('id="panel-recordings"')]
    assert 'id="mic_meter"' in live and 'id="mic_mute"' in live and 'id="mic_gain"' in live
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    assert client.post("/api/settings", json={"mic_muted": True}).json["ok"]
    assert load_saved(fake.saved).config.mic_muted is True and fake.actions[-1] == ["mic"]


# ---------- camera controls and lighting presets (v0.1.9) ----------

CTRLS = [{"name": "brightness", "label": "Brightness", "type": "int", "min": 0, "max": 255, "step": 1, "default": 128,
          "value": 128, "inactive": False, "menu": {}},
         {"name": "gain", "label": "Gain", "type": "int", "min": 0, "max": 255, "step": 1, "default": 0, "value": 0,
          "inactive": False, "menu": {}},
         {"name": "auto_exposure", "label": "Exposure mode", "type": "menu", "min": 0, "max": 3, "step": 1,
          "default": 3, "value": 3, "inactive": False, "menu": {"1": "Manual Mode", "3": "Aperture Priority Mode"}}]


@pytest.fixture
def cam(fake):
    fake.controls = {c["name"]: dict(c) for c in CTRLS}
    fake.set_calls = []
    fake.camera_name = "Logitech BRIO"

    def camera_controls():
        return fake.camera_name, [dict(c) for c in fake.controls.values()]

    def set_camera_control(name, value):
        fake.set_calls.append((name, value))
        if name not in fake.controls:
            return False
        fake.controls[name]["value"] = int(value)
        return True

    def reset_camera_controls():
        fake.set_calls.append(("reset", None))
        return True

    fake.camera_controls, fake.set_camera_control, fake.reset_camera_controls = (
        camera_controls, set_camera_control, reset_camera_controls)
    fake.own_fps = None

    def camera_framerate():
        return fake.own_fps

    def set_camera_framerate(value):
        fake.own_fps = value
        return True

    fake.camera_framerate, fake.set_camera_framerate = camera_framerate, set_camera_framerate
    return fake


def test_camera_controls_are_listed_and_set_live(client, cam):
    r = client.get("/api/camera/controls").json
    assert r["camera"] == "Logitech BRIO" and [c["name"] for c in r["controls"]] == ["brightness", "gain", "auto_exposure"]
    r = client.post("/api/camera/controls", json={"name": "brightness", "value": 150})
    assert r.status_code == 200 and r.json["ok"] and cam.set_calls == [("brightness", 150)]
    assert client.post("/api/camera/controls", json={"name": "led1_mode", "value": 1}).status_code == 400
    assert client.post("/api/camera/controls", json={"name": "brightness", "value": "x"}).status_code == 400


def test_camera_controls_reset_needs_confirmation(client, cam):
    assert client.post("/api/camera/controls/reset", json={}).status_code == 400
    assert client.post("/api/camera/controls/reset", json={"confirm": True}).json["ok"]
    assert cam.set_calls == [("reset", None)]


def test_lighting_preset_sets_controls_and_this_cameras_frame_rate(client, cam, caplog):
    import logging

    save_atomic(cam.saved, to_text(Config(wifi_ssid="Home")))
    with caplog.at_level(logging.INFO):
        r = client.post("/api/camera/preset", json={"preset": "night"})
    assert r.json["ok"]
    assert ("gain", 255) in cam.set_calls and ("brightness", 179) in cam.set_calls
    assert cam.own_fps == 30                                     # longer exposure per frame in the dark
    assert load_saved(cam.saved).config.framerate is None        # other cameras keep theirs
    assert ["pipeline"] in cam.actions
    assert "Lighting preset: Night" in [rec.message for rec in caplog.records]
    client.post("/api/camera/preset", json={"preset": "bright"})
    assert cam.own_fps is None
    assert client.post("/api/camera/preset", json={"preset": "disco"}).status_code == 400


def test_camera_picture_controls_are_a_settings_topic(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    settings = page[page.index('id="card-camera"'):page.index('id="card-sound"')]
    assert 'id="camera_controls"' in settings and 'data-preset="dim"' in settings and 'id="camera_reset"' in settings


# ---------- straight to Twitch (v0.1.9) ----------

def test_twitch_key_is_never_shown(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", twitch_mode="manual", twitch_stream_key="live_secret_1")))
    s = client.get("/api/status").json
    assert s["settings"]["twitch_key_set"] is True and s["settings"]["twitch_mode"] == "manual"
    assert "live_secret_1" not in client.get("/api/status").get_data(as_text=True)
    assert "live_secret_1" not in client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    assert "live_secret_1" not in client.get("/api/logs/download").get_data(as_text=True)


def test_go_live_and_stop_buttons(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", twitch_mode="manual", twitch_stream_key="live_1")))
    assert client.post("/api/twitch", json={"action": "start"}).json["ok"]
    assert fake.twitch_control() == {"manual": True, "stop_backup": 0}
    assert client.post("/api/twitch", json={"action": "stop"}).json["ok"]
    assert fake.twitch_control() == {"manual": False, "stop_backup": 1}
    assert client.post("/api/twitch", json={"action": "dance"}).status_code == 400


def test_twitch_needs_a_key_before_going_live(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", twitch_mode="manual")))
    r = client.post("/api/twitch", json={"action": "start"})
    assert r.status_code == 409 and "stream key" in r.json["error"]


def test_twitch_status_label(client, fake):
    from ezcam.status import twitch_label

    assert twitch_label(Config(), None) == "Off"
    assert twitch_label(Config(twitch_mode="backup", twitch_stream_key="k"), {"live": False}) == \
        "Ready as backup (if Streamlabs or OBS drops out)"
    assert twitch_label(Config(twitch_mode="backup", twitch_stream_key="k"), {"live": True, "reason": "backup"}) == \
        "Live from the box (backup)"
    assert twitch_label(Config(twitch_mode="manual"), {"live": False}) == "Needs a stream key"
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    assert 'id="card-twitch-live"' in page and 'name="twitch_stream_key"' in page and 'name="twitch_mode"' in page


# ---------- lip-sync test (v0.1.9) ----------

def test_sync_page_for_the_phone(client):
    r = client.get("/sync", headers={"Host": "192.168.1.50"})
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and 'id="flash"' in page and 'id="start"' in page and '/static/sync.js' in page
    assert "AudioContext" in client.get("/static/sync.js", headers={"Host": "192.168.1.50"}).get_data(as_text=True)


def test_sync_measurement_start_status_and_apply_for_this_camera(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", audio_delay_ms=100)))
    started, delays = [], []
    fake.start_sync = lambda cfg: started.append(cfg.audio_delay_ms) or True
    fake.set_camera_audio_delay = lambda ms: delays.append(ms) or True
    fake.sync = {"state": "done", "offset_ms": -120, "pairs": 6, "error": None, "current_ms": 100, "suggested_ms": 220}
    assert client.post("/api/sync/start").json["ok"] and started == [100]
    assert client.get("/api/sync").json["suggested_ms"] == 220
    assert client.post("/api/sync/apply").json["ok"]
    assert delays == [220] and ["pipeline"] in fake.actions               # kept for this camera
    assert load_saved(fake.saved).config.audio_delay_ms == 100           # the general setting is untouched


def test_sync_apply_without_a_camera_sets_the_general_delay(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", audio_delay_ms=100)))
    fake.set_camera_audio_delay = lambda ms: False
    fake.sync = {"state": "done", "offset_ms": -120, "pairs": 6, "error": None, "current_ms": 100, "suggested_ms": 220}
    assert client.post("/api/sync/apply").json["ok"]
    assert load_saved(fake.saved).config.audio_delay_ms == 220


def test_sync_cannot_start_twice(client, fake):
    fake.start_sync = lambda cfg: False
    r = client.post("/api/sync/start")
    assert r.status_code == 409


def test_nothing_to_apply_without_a_result(client, fake):
    fake.sync = {"state": "failed", "offset_ms": None, "error": "Saw 0 flashes"}
    assert client.post("/api/sync/apply").status_code == 409


# ---------- overlays and the Be Right Back card (v0.1.9) ----------

PNG = b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + struct.pack(">II", 400, 200) + b"\0" * 40


def test_upload_and_remove_the_logo_and_card(client, fake):
    over = fake.overlays_dir()
    r = client.post("/api/overlay/logo", data=PNG, content_type="image/png")
    assert r.status_code == 200 and (over / "logo.png").read_bytes() == PNG
    r = client.post("/api/overlay/brb", data=jpeg(640, 360), content_type="image/jpeg")
    assert r.status_code == 200 and (over / "brb.jpg").exists()
    assert client.post("/api/overlay/logo", data=b"<svg>", content_type="image/svg+xml").status_code == 415
    assert client.post("/api/overlay/logo", data=b"\xff\xd8\xff\xe0", content_type="image/jpeg").status_code == 400
    assert client.post("/api/overlay/nonsense", data=PNG).status_code == 404
    assert client.post("/api/overlay/brb", data=PNG + b"\0" * (6 * 1024 * 1024), content_type="image/png").status_code == 413
    assert client.delete("/api/overlay/brb").status_code == 200 and not (over / "brb.jpg").exists()


def test_brb_button_switches_live(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", brb_enabled=True)))
    sent = []
    fake.send_video_command = lambda cmd: sent.append(cmd) or True
    assert client.post("/api/brb", json={"on": True}).json["ok"]
    assert fake.brb == {"on": True} and sent == ["streamselect map 1"]
    assert client.post("/api/brb", json={"on": False}).json["ok"] and sent[-1] == "streamselect map 0"
    assert client.post("/api/brb", json={"on": "yes"}).status_code == 400


def test_brb_needs_the_setting(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    assert client.post("/api/brb", json={"on": True}).status_code == 409


def test_overlay_settings_on_the_page(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    for name in ("pip_camera", "pip_corner", "pip_size_pct", "logo_enabled", "logo_corner", "logo_size_pct",
                 "brb_enabled"):
        assert f'name="{name}"' in page, name
    assert 'id="logo_upload"' in page and 'id="brb_upload"' in page and 'id="brb_toggle"' in page


def test_recordings_api_estimates_the_recording_time(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", video_bitrate_mbps=12, recording_keep_hours=8)))
    e = client.get("/api/recordings").json["estimate"]
    assert e["available_bytes"] == 90_000_000_000 and e["hours"] == 16.4 and e["fits"] is True
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    assert 'id="storage_available"' in page and 'id="recording_estimate"' in page


def test_overlay_upload_refuses_a_huge_body_without_reading_it(client, fake):
    import io

    from ezcam.web import OVERLAY_MAX_BYTES

    body = io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"\0" * (OVERLAY_MAX_BYTES + 100))
    r = client.post("/api/overlay/logo", input_stream=body, content_type="image/png",
                    environ_overrides={"CONTENT_LENGTH": str(10**10)})
    assert r.status_code == 413
    assert body.tell() <= OVERLAY_MAX_BYTES + 1           # never read past the limit


def test_every_request_body_is_capped(client, fake):
    from ezcam.web import OVERLAY_MAX_BYTES
    r = client.post("/api/settings", data=b"{" + b" " * (OVERLAY_MAX_BYTES + 10) + b"}",
                    content_type="application/json")
    assert r.status_code == 413


# ---------- device lists for the page (v0.2.0) ----------

def test_status_lists_devices_so_the_page_can_follow_plugging(client):
    d = client.get("/api/status").get_json()["devices"]
    assert d == {"cameras": [WEBCAM.name], "mics": ["AT2020USB+", "Cam Link 4K"]}



# ---------- frame rate per camera (v0.2.0) ----------

def test_this_cameras_frame_rate_is_listed_and_saved(client, cam):
    assert client.get("/api/camera/controls").json["framerate"] == "auto"
    r = client.post("/api/camera/framerate", json={"value": "30"})
    assert r.json["ok"] and cam.own_fps == 30 and ["pipeline"] in cam.actions
    assert client.get("/api/camera/controls").json["framerate"] == "30"
    assert client.post("/api/camera/framerate", json={"value": "auto"}).json["ok"] and cam.own_fps is None
    for bad in ("7", "x", "", None, True):
        assert client.post("/api/camera/framerate", json={"value": bad}).status_code == 400


def test_wifi_band_can_be_saved_from_the_page(client, fake):
    assert client.get("/api/status").get_json()["settings"]["wifi_band"] == "auto"
    r = client.post("/api/settings", json={"wifi_band": "5"})
    assert r.get_json()["ok"] and load_saved(fake.saved).config.wifi_band == "5"


# ---------- going back to an older version (v0.2.0) ----------

def test_go_back_needs_confirmation_and_a_listed_version(client, fake):
    fake.update = {"installed": "v0.1.3", "phase": "idle", "previous": "v0.1.2", "older": ["v0.1.2", "v0.1.1"],
                   "booted": "v0.1.3", "accepted": "v0.1.3"}
    fake.go_back_calls = []
    fake.start_go_back = lambda v: fake.go_back_calls.append(v)
    assert client.post("/api/update/go-back", json={"version": "v0.1.2"}).status_code == 400
    assert client.post("/api/update/go-back", json={"version": "v0.0.1", "confirm": True}).status_code == 409
    assert client.post("/api/update/go-back", json={"version": "v0.1.1", "confirm": True}).json["ok"]
    assert fake.go_back_calls == ["v0.1.1"]
    fake.update["phase"] = "downloading"
    assert client.post("/api/update/go-back", json={"version": "v0.1.2", "confirm": True}).status_code == 409



# ---------- desktop page: four tabs, a Save per card (v0.2.0) ----------

SETTING_INPUTS = ["wifi_ssid", "wifi_password", "wifi_country", "wifi_band", "hostname", "theme", "video_codec",
                  "video_bitrate_mbps", "framerate", "protocol", "srt_latency_ms", "audio_delay_ms",
                  "pip_camera", "pip_corner", "pip_size_pct", "logo_enabled", "logo_corner", "logo_size_pct",
                  "brb_enabled", "twitch_mode", "twitch_stream_key", "twitch_bitrate_mbps",
                  "twitch_backup_minutes", "twitch_server", "recording", "recording_mode",
                  "recording_keep_hours", "recording_file_minutes", "recording_max_gb", "web_password",
                  "stream_password", "stream_encryption", "setup_hotspot_password"]


def test_desktop_page_has_every_setting_once(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).data.decode()
    assert 'data-view="desktop"' in page and 'href="/?view=phone"' in page
    for name in SETTING_INPUTS:
        assert page.count(f'name="{name}"') == 1, name


def test_one_save_bar_for_every_topic(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).data.decode()
    assert page.count('id="savebar"') == 1 and 'type="submit"' not in page
    body = html.unescape(page[page.index("<body"):page.index(">", page.index("<body"))])
    effects = json.loads(re.search(r'data-effects="(\{.*?\})"', body).group(1))
    assert effects["video_bitrate_mbps"] == "pipeline" and effects["wifi_ssid"] == "network" and effects["hostname"] == "hostname"
    assert effects["stream_password"] == "stream" and "theme" not in effects and "recording_max_gb" not in effects


def test_places_named_in_messages_exist(client):
    """Every "under Settings, X" and "see Settings, X" names a topic; no message names an old place."""
    from ezcam.web import CARD_TITLES, TAB_CARDS
    topics = {CARD_TITLES[c] for c in TAB_CARDS["settings"]}
    root = Path(__file__).resolve().parent.parent / "src/ezcam"
    for f in [*root.rglob("*.py"), *root.rglob("*.html"), *root.rglob("*.js")]:
        text = f.read_text()
        for m in re.finditer(r"\bSettings, ([A-Z][A-Za-z ]+?)(?=[.,;<\"']| first| on the| to change)", text):
            if "Creator Dashboard" not in text[max(0, m.start() - 60):m.start()] and "In Streamlabs" not in text[max(0, m.start() - 60):m.start()] \
                    and "in Streamlabs" not in text[max(0, m.start() - 60):m.start()]:
                assert m.group(1) in topics, f"{f.name}: Settings, {m.group(1)}"
        assert not re.search(r"\b(Camera, (Video|Extras|Picture)|System, (Passwords|WiFi|Twitch|Box|When live))\b", text), f.name


def test_setup_checklist_follows_the_box(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    ask = lambda: client.get("/api/status", headers={"Host": "192.168.1.50"}).get_json()["setup"]  # noqa: E731
    assert ask() == {"camera": False, "network": True, "viewer": False, "password": False}
    fake.seen = True
    fake.pipeline_state = lambda: {"camera": {"name": "Cam"}, "audio": {}}
    assert ask() == {"camera": True, "network": True, "viewer": True, "password": False}


# ---------- phone page, chosen by device (v0.2.0) ----------

IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1"
MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Safari/605.1.15"
IPAD = "Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1"
PIXEL = "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"
TAB_ANDROID = "Mozilla/5.0 (Linux; Android 15; SM-X710) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"


def test_page_view_is_automatic_unless_picked_by_hand():
    from ezcam.web import page_view
    assert page_view(IPHONE) == ("phone", False) and page_view(PIXEL) == ("phone", False)
    assert page_view(IPAD) == ("desktop", False) and page_view(TAB_ANDROID) == ("desktop", False)
    assert page_view(IPHONE, "desktop") == ("desktop", True) and page_view(IPAD, "phone") == ("phone", True)
    assert page_view(IPHONE, "phone") == ("phone", False)                  # that is what it gets anyway
    assert page_view(IPHONE, "garbage") == ("phone", False) and page_view("") == ("desktop", False)
    assert page_view(MAC, None, "phone") == ("phone", False)               # a phone that says it is a computer
    assert page_view(MAC, "desktop", "phone") == ("desktop", True) and page_view(MAC, None, "x") == ("desktop", False)


def test_phone_gets_the_phone_page_with_every_setting_once(client):
    page = client.get("/", headers={"Host": "192.168.1.50", "User-Agent": IPHONE}).data.decode()
    assert 'data-view="phone"' in page and 'href="/?view=desktop"' in page
    for name in SETTING_INPUTS:
        assert page.count(f'name="{name}"') == 1, name
    for tab in ("live", "recordings", "settings", "system"):
        assert f'id="tab-{tab}"' in page and f'id="panel-{tab}"' in page


def test_a_view_picked_by_hand_lasts_for_that_page_and_can_be_switched_back(client):
    ask = lambda path, agent: client.get(path, headers={"Host": "192.168.1.50", "User-Agent": agent})  # noqa: E731
    page = ask("/?view=desktop", IPHONE).get_data(as_text=True)
    assert 'data-view="desktop"' in page and "You picked the desktop page" in page and '<a href="/">Switch back</a>' in page
    r = ask("/", IPHONE)                                                    # the next visit is automatic again
    assert 'data-view="phone"' in r.get_data(as_text=True) and "Switch back" not in r.get_data(as_text=True)
    assert "Set-Cookie" not in r.headers and r.headers["Cache-Control"] == "no-cache"
    page = ask("/?view=phone", MAC).get_data(as_text=True)
    assert 'data-view="phone"' in page and "You picked the phone page" in page
    assert "Switch back" not in ask("/", MAC).get_data(as_text=True)
    # A phone that says it is a computer: its desktop link remembers that, so it can switch back too.
    page = ask("/?device=phone", MAC).get_data(as_text=True)
    assert 'data-view="phone"' in page and "Switch back" not in page and 'href="/?view=desktop&amp;device=phone"' in page
    assert "Switch back" in ask("/?view=desktop&device=phone", MAC).get_data(as_text=True)


def test_a_choice_remembered_by_an_older_version_is_dropped(client):
    client.set_cookie("ezcam_view", "desktop", domain="192.168.1.50")
    r = client.get("/", headers={"Host": "192.168.1.50", "User-Agent": IPHONE})
    assert 'data-view="phone"' in r.get_data(as_text=True)
    assert "ezcam_view=;" in r.headers["Set-Cookie"] and "Max-Age=0" in r.headers["Set-Cookie"]


# ---------- deleting recordings from the page (v0.2.3) ----------

def make_recordings(fake):
    d = fake.recordings_dir()
    for n in ("2026-12-20_10-00-00-000000.mp4", "2026-12-20_10-10-00-000000.mp4", "2026-12-20_10-20-00-000000.mp4"):
        (d / n).write_bytes(b"x")
    fake.recordings = lambda: [{"name": n, "current": n.endswith("20-00-000000.mp4")}
                               for n in sorted(p.name for p in d.iterdir() if p.suffix == ".mp4")]
    return d


def test_a_recording_can_be_deleted_but_not_the_one_being_written(client, fake):
    d = make_recordings(fake)
    assert client.post("/api/recordings/delete", json={"names": ["2026-12-20_10-00-00-000000.mp4"]}).status_code == 400
    r = client.post("/api/recordings/delete", json={"names": ["2026-12-20_10-00-00-000000.mp4"], "confirm": True})
    assert r.json == {"ok": True, "deleted": 1}
    assert not (d / "2026-12-20_10-00-00-000000.mp4").exists()
    r = client.post("/api/recordings/delete", json={"names": ["2026-12-20_10-20-00-000000.mp4"], "confirm": True})
    assert r.json["deleted"] == 0 and (d / "2026-12-20_10-20-00-000000.mp4").exists()


def test_delete_all_keeps_the_one_being_written(client, fake):
    d = make_recordings(fake)
    r = client.post("/api/recordings/delete", json={"all": True, "confirm": True})
    assert r.json["deleted"] == 2 and [p.name for p in d.glob("*.mp4")] == ["2026-12-20_10-20-00-000000.mp4"]


def test_delete_takes_only_recording_names(client, fake):
    d = make_recordings(fake)
    (fake.tmp / "ezcam.conf.keep").write_text("x")
    for bad in (["../ezcam.conf.keep"], ["ezcam.conf"], "2026-12-20_10-00-00-000000.mp4", [7]):
        assert client.post("/api/recordings/delete", json={"names": bad, "confirm": True}).status_code == 400
    assert (fake.tmp / "ezcam.conf.keep").exists() and len(list(d.glob("*.mp4"))) == 3


# ---------- another website can't send changes through the visitor's browser (v0.2.4) ----------

PNG = b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + b"\0\0\0\x40\0\0\0\x20" + bytes(9)      # 64 x 32 pixels


@pytest.mark.parametrize("path,kw", [
    ("/api/overlay/logo", {"data": PNG, "content_type": "text/plain"}),
    ("/api/update/check", {}),
    ("/api/sync/start", {}),
    ("/api/settings", {"json": {"video_bitrate_mbps": 10}}),
])
def test_changes_from_another_website_are_refused(client, fake, path, kw):
    r = client.post(path, headers={"Host": "ezcam.local", "Origin": "https://evil.example.com"}, **kw)
    assert r.status_code == 403
    assert not (fake.overlays_dir() / "logo.png").exists() and not fake.saved.exists()


def test_the_boxs_own_page_can_still_change_things(client, fake):
    for origin in ("http://ezcam.local", "http://192.168.1.50", None):
        headers = {"Host": "192.168.1.50" if origin and "192" in origin else "ezcam.local"}
        if origin:
            headers["Origin"] = origin
        assert client.post("/api/settings", json={"video_bitrate_mbps": 10}, headers=headers).status_code == 200


def test_a_picture_upload_must_say_it_is_a_picture(client, fake):
    r = client.post("/api/overlay/logo", data=PNG, content_type="text/plain", headers={"Host": "ezcam.local"})
    assert r.status_code == 415 and not (fake.overlays_dir() / "logo.png").exists()
    r = client.post("/api/overlay/logo", data=PNG, content_type="image/png", headers={"Host": "ezcam.local"})
    assert r.status_code == 200


# ---------- Workspace (v0.2.5) ----------

WS_STREAM = "2026-12-21_16-00-00-000000"


def _ws(fake):
    rec = fake.recordings_dir()
    t0 = time.mktime((2026, 12, 21, 16, 0, 0, 0, 0, -1))
    names = [f"2026-12-21_16-{m:02d}-00-000000.mp4" for m in (0, 10)]
    for n in names:
        (rec / n).write_bytes(b"x" * 1000)
    fake.recs = [{"name": names[1], "start": "2026-12-21 16:10:00", "size": 1000, "start_ts": t0 + 600,
                  "end": t0 + 1200, "current": False},
                 {"name": names[0], "start": "2026-12-21 16:00:00", "size": 1000, "start_ts": t0,
                  "end": t0 + 600, "current": False}]
    return names


def _add(client, **over):
    body = {"stream_id": WS_STREAM, "start_s": 0, "end_s": 1200, "delete_originals": False,
            "settings": {"preset": "archive", "resolution": "720p30", "codec": "hevc", "mbps": 2.5}}
    body.update(over)
    return client.post("/api/workspace/jobs", json=body)


def test_workspace_lists_streams_and_presets(client, fake):
    _ws(fake)
    data = client.get("/api/workspace").json
    assert [s["id"] for s in data["streams"]] == [WS_STREAM] and data["streams"][0]["seconds"] == 1200
    assert data["presets"]["smaller"]["mbps"] == 6 and data["queue"] == [] and data["busy"] is None


def test_add_job_rejects_bad_trim(client, fake):
    _ws(fake)
    for start, end in ((600, 600), (700, 600), (0, 1300), (-5, 600)):
        r = _add(client, start_s=start, end_s=end)
        assert r.status_code == 400 and r.json["error"], (start, end)
    assert client.get("/api/workspace").json["queue"] == []
    r = _add(client, settings={"preset": "custom", "resolution": "720p30", "codec": "hevc", "mbps": 50})
    assert r.status_code == 400 and "Mbps" in r.json["error"]
    assert _add(client, stream_id="nope").status_code == 400


def test_add_and_remove_job(client, fake):
    _ws(fake)
    r = _add(client)
    assert r.json["ok"] and r.json["job"]["state"] == "waiting"
    assert not getattr(fake, "workspace_started", 0)            # a shrink job waits for Start
    job_id = r.json["job"]["id"]
    assert client.delete(f"/api/workspace/jobs/{job_id}").json["ok"]
    assert client.get("/api/workspace").json["queue"] == []


def test_join_only_jobs_start_at_once_unless_a_shrink_job_waits(client, fake):
    _ws(fake)
    assert _add(client, settings={"preset": "join"}).json["ok"]
    assert fake.workspace_started == 1
    _add(client)                                                # a shrink job now waits
    _add(client, settings={"preset": "join"})
    assert fake.workspace_started == 1                          # never runs a shrink job without Start


def test_start_needs_confirmation(client, fake):
    _ws(fake)
    _add(client)
    assert client.post("/api/workspace/start", json={}).status_code == 400
    assert client.post("/api/workspace/start", json={"confirm": True}).json["ok"] and fake.workspace_started == 1
    assert client.post("/api/workspace/cancel", json={"confirm": True}).json["ok"] and fake.workspace_stopped == 1


def test_start_refused_while_update_installs(client, fake):
    _ws(fake)
    _add(client)
    fake.update = {"phase": "downloading"}
    r = client.post("/api/workspace/start", json={"confirm": True})
    assert r.status_code == 409 and not getattr(fake, "workspace_started", 0)


def test_update_and_sync_refused_while_busy(client, fake):
    fake.busy = {"job": "j1", "n": 1, "total": 1, "percent": 40, "left_s": 3000}
    fake.update = {"latest": "v0.2.6", "available": True, "can_install": True}
    for path, body in (("/api/update/install", {"confirm": True}), ("/api/sync/start", {}),
                       ("/api/twitch", {"action": "start"})):
        r = client.post(path, json=body)
        assert r.status_code == 409 and r.json["error"] == "Not while the workspace is shrinking videos", path
    assert fake.update_installs == 0
    assert client.get("/api/status").json["workspace"]["percent"] == 40


def test_saved_download_and_delete_only_saved_names(client, fake):
    (fake.saved_dir() / "2026-12-21_1600-1620_archive.mp4").write_bytes(b"video")
    assert client.get("/saved/2026-12-21_1600-1620_archive.mp4").data == b"video"
    assert client.get("/saved/..%2Fezcam.conf").status_code == 404
    assert client.get("/saved/missing.mp4").status_code == 404
    assert client.post("/api/saved/delete", json={"names": ["2026-12-21_1600-1620_archive.mp4"]}).status_code == 400
    r = client.post("/api/saved/delete", json={"names": ["2026-12-21_1600-1620_archive.mp4"], "confirm": True})
    assert r.json["deleted"] == 1 and not list(fake.saved_dir().iterdir())


def test_recordings_flag_pieces_in_saved_videos(client, fake):
    names = _ws(fake)
    job = _add(client).json["job"]
    q = fake.workspace_queue()
    jobs = q.load()
    jobs[0].update(state="done", output="2026-12-21_1600-1620_archive.mp4")
    q.save(jobs)
    (fake.saved_dir() / "2026-12-21_1600-1620_archive.mp4").write_bytes(b"v")
    data = client.get("/api/recordings").json
    flags = {f["name"]: f.get("saved_in") for f in data["files"]}
    assert flags[names[0]] == "2026-12-21_1600-1620_archive.mp4"
    assert data["saved"][0]["name"] == "2026-12-21_1600-1620_archive.mp4" and data["saved"][0]["preset"] == "Archive"
    assert job["id"]


def test_workspace_with_the_recordings_on_desktop_not_on_phone(client):
    desk = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    assert 'id="card-workspace"' in desk and 'id="card-saved"' in desk
    phone = client.get("/", headers={"Host": "192.168.1.50", "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)"}).get_data(as_text=True)
    assert 'id="card-workspace"' not in phone


def test_banner_element_on_every_page(client):
    for ua in ("Mozilla/5.0 (X11; Linux x86_64)", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)"):
        page = client.get("/", headers={"Host": "192.168.1.50", "User-Agent": ua}).get_data(as_text=True)
        assert 'id="busy"' in page and 'id="busy_cancel"' in page


# ---------- live detection settings (v0.2.5) ----------

def test_live_secrets_never_reach_the_page(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", live_detection="twitch", twitch_channel="chan",
                                           twitch_client_id="cid123", twitch_client_secret="SuperSecret123",
                                           streamlabs_token="TokSecret.456")))
    r = client.get("/api/status")
    text = r.get_data(as_text=True)
    assert "SuperSecret123" not in text and "TokSecret.456" not in text
    s = r.json["settings"]
    assert s["twitch_client_secret_set"] is True and s["streamlabs_token_set"] is True
    assert s["live_detection"] == "twitch" and s["twitch_channel"] == "chan" and s["live_keep_days"] == 7
    log = client.get("/api/logs/download").get_data(as_text=True)
    assert "SuperSecret123" not in log and "TokSecret.456" not in log


def test_live_settings_can_be_saved_from_the_page(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    r = client.post("/api/settings", json={"live_detection": "streamlabs", "streamlabs_token": "tok-1",
                                           "live_record_only": False, "live_keep_days": "14"})
    assert r.json["ok"], r.json
    c = load_saved(fake.saved).config
    assert (c.live_detection, c.streamlabs_token, c.live_record_only, c.live_keep_days) == ("streamlabs", "tok-1", False, 14)
    assert fake.actions == []                       # none of these restart anything


# ---------- When live card and LIVE badges (v0.2.5) ----------

def test_when_live_card_shows_the_required_twitch_notes(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    assert 'name="live_detection"' in page and 'id="live_badge"' in page
    assert "Twitch is checked about once a minute, so the first minute of a stream may not be recorded." in page


def test_status_reports_live(client, fake):
    fake.live = {"on": True, "since": time.time() - 4325, "source": "twitch", "problem": None}
    assert client.get("/api/status").json["live"]["on"] is False      # detection is off: a stale file means nothing
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", live_detection="twitch", twitch_channel="c",
                                           twitch_client_id="i", twitch_client_secret="s")))
    live = client.get("/api/status").json["live"]
    assert live["on"] is True and live["source"] == "twitch" and 4320 <= live["live_for_s"] <= 4335
    fake.live = {"on": False, "since": None, "source": "twitch", "problem": "Can't reach Twitch"}
    live = client.get("/api/status").json["live"]
    assert live["on"] is False and live["problem"] == "Can't reach Twitch" and live["live_for_s"] is None


def test_streamlabs_computer_is_the_one_watching(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", live_detection="streamlabs", streamlabs_token="t")))
    fake.outside_readers = lambda: [{"kind": "rtsp", "address": "192.168.1.20"}]
    assert client.get("/api/status").json["live"]["streamlabs_computer"] == "192.168.1.20"
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", live_detection="streamlabs", streamlabs_token="t",
                                           streamlabs_address="10.0.0.5")))
    assert client.get("/api/status").json["live"]["streamlabs_computer"] == "10.0.0.5"


# ---------- ⚠ icons and the live confirmation (v0.2.5) ----------

from html.parser import HTMLParser  # noqa: E402

from ezcam.apply import disruption  # noqa: E402
from ezcam.config import KEYS  # noqa: E402


class LabelIcons(HTMLParser):
    """For each named setting field: whether its label holds a ⚠ icon."""

    def __init__(self):
        super().__init__()
        self.labels, self.fields = [], {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "label":
            self.labels.append({"warn": False, "names": []})
        elif tag == "span" and "warn" in (a.get("class") or "").split() and self.labels:
            self.labels[-1]["warn"] = True
        elif tag in ("input", "select", "textarea") and a.get("name") in KEYS and self.labels:
            self.labels[-1]["names"].append(a["name"])

    def handle_endtag(self, tag):
        if tag == "label" and self.labels:
            lab = self.labels.pop()
            for n in lab["names"]:
                self.fields[n] = lab["warn"]


def test_every_disruptive_setting_has_an_icon(client):
    for ua in ("Mozilla/5.0 (X11; Linux x86_64)", IPHONE):
        p = LabelIcons()
        p.feed(client.get("/", headers={"Host": "192.168.1.50", "User-Agent": ua}).get_data(as_text=True))
        assert len(p.fields) > 20
        wrong = {n: has for n, has in p.fields.items() if has != (disruption(n) is not None)}
        assert wrong == {}, wrong


def test_disruptive_buttons_and_selects_have_icons(client):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    for key in ("reboot", "update", "go_back", "workspace_start", "camera_framerate", "camera", "mic"):
        assert f'id="warn-{key}"' in page, key
    assert 'role="tooltip"' in page


def _live(fake, **over):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", live_detection="twitch", twitch_channel="c",
                                           twitch_client_id="i", twitch_client_secret="s", **over)))
    fake.live = {"on": True, "since": time.time() - 60, "source": "twitch", "problem": None}


def test_disruptive_save_refused_while_live_without_confirm(client, fake):
    _live(fake)
    r = client.post("/api/settings", json={"video_bitrate_mbps": "20"})
    assert r.status_code == 409 and r.json["error"] == "Live now: confirm first"
    assert r.json["confirm"] == "restart the stream (a few seconds without picture)"
    assert load_saved(fake.saved).config.video_bitrate_mbps == 12 and fake.actions == []
    _ws(fake)
    _add(client)                                       # a shrink job waits: starting it stops the stream
    for path, body in (("/api/reboot", {"confirm": True}), ("/api/workspace/start", {"confirm": True})):
        r = client.post(path, json=body)
        assert r.status_code == 409 and r.json["confirm"], path
    assert not fake.rebooted


def test_confirmed_save_goes_through_while_live(client, fake):
    _live(fake)
    r = client.post("/api/settings", json={"video_bitrate_mbps": "20", "confirm_live": True})
    assert r.json["ok"] and load_saved(fake.saved).config.video_bitrate_mbps == 20
    assert client.post("/api/reboot", json={"confirm": True, "confirm_live": True}).json["ok"] and fake.rebooted


def test_no_confirmation_needed_when_not_live_or_switched_off(client, fake):
    _live(fake)
    assert client.post("/api/settings", json={"mic_gain_db": "3"}).json["ok"]          # not disruptive
    _live(fake, live_confirm=False)
    assert client.post("/api/settings", json={"video_bitrate_mbps": "15"}).json["ok"]   # switch off
    _live(fake)
    fake.live = {"on": False, "since": None, "source": "twitch", "problem": None}
    assert client.post("/api/settings", json={"video_bitrate_mbps": "16"}).json["ok"]   # not live


def test_every_id_on_the_page_is_unique(client):
    import re as _re
    from collections import Counter
    for ua in ("Mozilla/5.0 (X11; Linux x86_64)", IPHONE):
        page = client.get("/", headers={"Host": "192.168.1.50", "User-Agent": ua}).get_data(as_text=True)
        dupes = {k: n for k, n in Counter(_re.findall(r'\sid="([^"]+)"', page)).items() if n > 1}
        assert dupes == {}, dupes


# ---------- Make one for me, and Copy address with the password inside (v0.2.5) ----------

def test_make_a_stream_password(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    assert client.post("/api/stream-password/generate", json={}).status_code == 400       # needs confirmation
    r = client.post("/api/stream-password/generate", json={"confirm": True})
    assert r.json["ok"] and "password" not in r.json
    pw = load_saved(fake.saved).config.stream_password
    assert len(pw) == 20 and pw.isalnum() and pw.isascii()
    assert ["stream"] == [a for a in fake.actions[-1] if a == "stream"]                  # the stream server picks it up
    r2 = client.post("/api/stream-password/generate", json={"confirm": True})
    assert load_saved(fake.saved).config.stream_password != pw


def test_copy_address_has_the_real_password_converted(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", hostname="studio", stream_password="cat@home#1",
                                           stream_encryption=True)))
    r = client.get("/api/stream-address")
    assert r.headers["Cache-Control"] == "no-store"
    assert r.json["rtsp"] == "rtsps://ezcam:cat%40home%231@studio.local:8322/camera"
    assert r.json["srt"] == ("srt://studio.local:8890?streamid=read:camera:ezcam:cat%40home%231"
                             "&passphrase=cat%40home%231")
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    assert client.get("/api/stream-address").json["rtsp"] == "rtsp://ezcam.local:8554/camera"


def test_copy_address_needs_the_page_password(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", web_password="pagepw", stream_password="cat@home#1")))
    assert client.get("/api/stream-address").status_code == 401
    assert "cat" in client.get("/api/stream-address", headers=auth("pagepw")).json["rtsp"]


def test_add_job_for_a_recording_deleted_meanwhile_explains(client, fake):
    names = _ws(fake)
    (fake.recordings_dir() / names[1]).unlink()            # the clean-up got there first
    r = _add(client)
    assert r.status_code == 400 and "gone" in r.json["error"]
    assert client.get("/api/workspace").json["queue"] == []
    assert not any((fake.workspace_sources()).glob("*/*.mp4")) if fake.workspace_sources().exists() else True


# ---------- HTTPS (v0.2.6) ----------

def test_http_redirects_to_https(fake):
    from ezcam.web import create_app, create_http_app
    http = create_http_app(fake, create_app(fake))
    from werkzeug.test import Client
    r = Client(http).get("/recordings?x=1", headers={"Host": "192.168.1.50"})
    assert r.status_code == 307 and r.headers["Location"] == "https://192.168.1.50/recordings?x=1"


def test_hotspot_setup_stays_on_http(fake):
    from werkzeug.test import Client
    from ezcam.web import create_app, create_http_app
    fake.hotspot = True
    c = Client(create_http_app(fake, create_app(fake)))
    r = c.get("/", headers={"Host": "10.42.0.1"})
    assert r.status_code == 200 and b"setup" in r.data.lower()
    r = c.post("/api/setup-wifi", json={"wifi_ssid": "Home", "wifi_password": "secret123"}, headers={"Host": "10.42.0.1"})
    assert r.status_code == 200


def test_the_page_sets_no_cookies(client):
    for path in ("/", "/?view=phone", "/api/status"):
        assert "Set-Cookie" not in client.get(path, headers={"Host": "192.168.1.50"}).headers


# ---------- browser security headers (v0.2.6) ----------

def test_security_headers_on_every_response(client):
    for path in ("/", "/api/status", "/static/app.js"):
        r = client.get(path, headers={"Host": "192.168.1.50"})
        csp = r.headers.get("Content-Security-Policy", "")
        assert "default-src 'self'" in csp and "img-src 'self' data:" in csp, path
        assert "frame-src 'none'" in csp and "frame-ancestors 'none'" in csp, path
        assert "script-src 'self'" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0], path
        assert r.headers["X-Frame-Options"] == "DENY" and r.headers["X-Content-Type-Options"] == "nosniff"
        assert r.headers["Referrer-Policy"] == "no-referrer"
        assert r.headers["Permissions-Policy"] == "camera=(), microphone=(), geolocation=()"
        assert "Strict-Transport-Security" not in r.headers


def test_no_inline_scripts_in_templates():
    import re as _re
    from pathlib import Path as _P
    root = _P(__file__).resolve().parent.parent / "src" / "ezcam" / "web" / "templates"
    for t in root.rglob("*.html"):
        text = t.read_text()
        assert not _re.search(r"<script(?![^>]*\bsrc=)[^>]*>", text), t.name
        assert not _re.search(r"\son[a-z]+=", text), t.name


# ---------- wrong-password lockout (v0.2.6) ----------

def test_lockout_after_five_wrong_passwords(fake):
    from ezcam.web import PasswordGuard, create_app
    clock = [1000.0]
    app = create_app(fake, guard=PasswordGuard(clock=lambda: clock[0]))
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", web_password="right-one")))
    c = app.test_client()
    me = {"REMOTE_ADDR": "192.168.1.20"}
    for n in range(5):
        assert c.get("/api/status", headers=auth(f"wrong{n}"), environ_base=me).status_code == 401
    r = c.get("/api/status", headers=auth("wrong"), environ_base=me)
    assert r.status_code == 429 and r.get_data(as_text=True) == "Too many wrong passwords. Try again in 5 minutes."
    assert c.get("/api/status", headers=auth("right-one"), environ_base=me).status_code == 429   # even the right one
    assert c.get("/api/status", headers=auth("right-one"), environ_base={"REMOTE_ADDR": "192.168.1.21"}).status_code == 200
    clock[0] += 301
    assert c.get("/api/status", headers=auth("right-one"), environ_base=me).status_code == 200


def test_correct_password_resets_the_count(fake):
    from ezcam.web import PasswordGuard, create_app
    app = create_app(fake, guard=PasswordGuard(clock=lambda: 0.0))
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", web_password="right-one")))
    c = app.test_client()
    for n in range(4):
        c.get("/api/status", headers=auth(f"wrong{n}"))
    assert c.get("/api/status", headers=auth("right-one")).status_code == 200
    for n in range(4):
        assert c.get("/api/status", headers=auth(f"wrong{n}")).status_code == 401
    assert c.get("/api/status").status_code == 401                  # no password at all isn't a wrong one


def test_lockout_logged_once(fake, monkeypatch):
    import ezcam.web as web
    lines = []
    monkeypatch.setattr(web, "event", lambda line, level="info": lines.append(line))
    app = web.create_app(fake, guard=web.PasswordGuard(clock=lambda: 0.0))
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", web_password="right-one")))
    c = app.test_client()
    for n in range(8):
        c.get("/api/status", headers=auth(f"wrong{n}"))
    assert [l for l in lines if "wrong page passwords" in l] == \
        ["Status page: 5 wrong page passwords from 127.0.0.1; blocked for 5 minutes"]


# ---------- nudge to set a page password (v0.2.6) ----------

NUDGE = "Anyone on your network can change this box's settings."


def test_nudge_shown_without_page_password(client, fake):
    page = client.get("/", headers={"Host": "192.168.1.50"}).get_data(as_text=True)
    assert NUDGE in page and 'href="#settings/passwords"' in page and 'id="nudge_later"' in page
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", web_password="pagepw")))
    page = client.get("/", headers={"Host": "192.168.1.50", **auth("pagepw")}).get_data(as_text=True)
    assert NUDGE not in page


# ---------- the setup hotspot's password on the page (v0.2.6) ----------

def test_status_shows_the_setup_wifi_password(client, fake):
    fake.own_hotspot = "Kd7xQm2Pvn"
    s = client.get("/api/status", headers={"Host": "192.168.1.50"}).get_json()["settings"]
    assert s["hotspot_password"] == "Kd7xQm2Pvn" and s["hotspot_password_default"] is False


def test_old_default_still_warns_and_can_be_replaced(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", setup_hotspot_password="ezcamsetup")))
    s = client.get("/api/status", headers={"Host": "192.168.1.50"}).get_json()
    assert s["settings"]["hotspot_password_default"] is True
    assert any("default password" in n for n in s["security_notes"])
    assert client.post("/api/hotspot-password/generate", json={}, headers={"Host": "192.168.1.50"}).status_code == 400
    r = client.post("/api/hotspot-password/generate", json={"confirm": True}, headers={"Host": "192.168.1.50"})
    assert r.status_code == 200
    new = load_saved(fake.saved).config.setup_hotspot_password
    assert len(new) == 10 and new != "ezcamsetup"


# ---------- clips from recordings (v0.2.6) ----------

def _stream(fake, start_ts=1_766_311_200.0, seconds=600):
    fake.recs = [{"name": "2025-12-21_10-00-00-000000.mp4", "start": "2025-12-21 10:00:00", "start_ts": start_ts,
                  "end": start_ts + seconds, "size": 1000, "current": False, "live": False}]
    return {"id": "2025-12-21_10-00-00-000000", "start_ts": start_ts, "seconds": seconds}


def test_clip_forwards_the_time_range(client, fake, monkeypatch):
    import ezcam.web as web
    s = _stream(fake)
    seen = {}

    class Upstream:
        status = 200
        headers = {"Content-Type": "video/mp4"}
        def read(self, n=-1):
            data, self._d = getattr(self, "_d", b"MP4DATA"), b""
            return data
        def close(self): pass

    def opener(url, timeout=0):
        seen["url"] = url
        return Upstream()
    monkeypatch.setattr(web, "open_playback", opener)
    r = client.get(f"/api/clip?stream={s['id']}&start=60&end=180&download=1", headers={"Host": "192.168.1.50"})
    assert r.status_code == 200 and r.data == b"MP4DATA" and r.headers["Content-Type"] == "video/mp4"
    from urllib.parse import parse_qs, urlparse
    u = urlparse(seen["url"])
    q = parse_qs(u.query)
    assert u.netloc == "127.0.0.1:9996" and u.path == "/get" and q["path"] == ["camera"] and q["format"] == ["mp4"]
    import datetime as dt
    assert dt.datetime.fromisoformat(q["start"][0]).timestamp() == s["start_ts"] + 60 and q["duration"] == ["120"]
    assert 'attachment; filename="clip-' in r.headers["Content-Disposition"]


def test_clip_rejects_bad_ranges(client, fake):
    s = _stream(fake)
    for qs in (f"stream={s['id']}&start=200&end=100", f"stream={s['id']}&start=-5&end=10",
               f"stream={s['id']}&start=0&end=9999", "stream=nope&start=0&end=10", f"stream={s['id']}&start=a&end=10",
               f"stream={s['id']}&start=0&end=7201"):
        assert client.get("/api/clip?" + qs, headers={"Host": "192.168.1.50"}).status_code == 400, qs


# ---------- backup and restore, without passwords (v0.2.6) ----------

def _upload(client, data, **form):
    return client.post("/api/restore", data={"backup": (io.BytesIO(data), "b.zip"), **form},
                       content_type="multipart/form-data", headers={"Host": "192.168.1.50"})


def test_backup_download_has_no_passwords(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", wifi_password="wifi-secret-1", hostname="studio",
                                           stream_password="stream-secret-1")))
    r = client.get("/api/backup", headers={"Host": "192.168.1.50"})
    assert r.status_code == 200 and r.headers["Content-Type"] == "application/zip"
    assert 'filename="ezcam-backup-studio-' in r.headers["Content-Disposition"]
    assert b"wifi-secret-1" not in r.data and b"stream-secret-1" not in r.data


def test_restore_previews_then_applies_and_keeps_passwords(client, fake):
    from ezcam.backup import make_backup
    other = fake.tmp / "other"
    other.mkdir()
    (other / "ezcam.conf").write_text(to_text(Config(wifi_ssid="Home", hostname="kitchen", video_bitrate_mbps=20,
                                                     wifi_password="old-box-wifi")))
    (other / "ov").mkdir()
    (other / "ov" / "logo.png").write_bytes(b"\\x89PNGlogo")
    data = make_backup(other / "ezcam.conf", other / "none.json", other / "ov", version="v0.2.6")
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", wifi_password="this-box-wifi", stream_password="keep-me-123")))
    r = _upload(client, data)
    assert r.status_code == 200
    preview = r.get_json()
    assert set(preview["changes"]) == {"hostname", "video_bitrate_mbps"} and "logo" in " ".join(preview["files"])
    assert load_saved(fake.saved).config.hostname == "ezcam"                 # nothing changed yet
    r = _upload(client, data, confirm="1")
    assert r.status_code == 200 and r.get_json()["ok"]
    c = load_saved(fake.saved).config
    assert (c.hostname, c.video_bitrate_mbps) == ("kitchen", 20)
    assert (c.wifi_password, c.stream_password) == ("this-box-wifi", "keep-me-123")   # the box's own
    assert (fake.overlays_dir() / "logo.png").read_bytes() == b"\\x89PNGlogo"


def test_restore_refuses_a_bad_file(client, fake):
    before = fake.saved.read_text() if fake.saved.exists() else None
    r = _upload(client, b"not a zip", confirm="1")
    assert r.status_code == 400 and "isn't an EZCam backup" in r.get_json()["error"]
    assert (fake.saved.read_text() if fake.saved.exists() else None) == before


# ---------- the recording light (v0.2.7) ----------

def test_status_has_the_recording_light_and_warns_when_nothing_is_recorded(tmp_path, monkeypatch):
    import ezcam.web as web
    fake = FakeSystem(tmp_path)
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    fake.path_info = lambda: {"ready": True, "readers": [], "bytesReceived": 1}
    fake.outside_readers = lambda: []
    (tmp_path / "recordings").mkdir()                            # no recording yet
    clock = [1000.0]
    monkeypatch.setattr(web, "monotonic", lambda: clock[0])
    c = create_app(fake).test_client()
    ask = lambda: c.get("/api/status", headers={"Host": "192.168.1.50"}).get_json()  # noqa: E731
    s = ask()
    assert s["recording_now"] == {"on": False, "for_s": None, "problem": False,
                                  "text": "Not recording. Starts when Streamlabs or OBS connects."}
    fake.outside_readers = lambda: [{"kind": "rtsp", "address": "192.168.1.20"}]
    assert "Starting" in ask()["recording_now"]["text"]
    clock[0] += 91
    s = ask()
    assert s["recording_now"]["problem"] and any("although it should be" in w for w in s["warnings"])
    start = time.time() - 125
    (fake.recordings_dir() / (time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(start)) + "-000000.mp4")).write_bytes(b"x")
    s = ask()
    assert s["recording_now"]["on"] and 123 <= s["recording_now"]["for_s"] <= 130 and not s["recording_now"]["problem"]
    assert not any("although it should be" in w for w in s["warnings"])


def test_the_light_is_in_the_header_and_on_the_live_tab_of_both_pages(client):
    for view, agent in (("desktop", "Mozilla/5.0 (X11; Linux x86_64)"), ("phone", "Mozilla/5.0 (iPhone; Mobile/15E148)")):
        page = client.get("/", headers={"Host": "192.168.1.50", "User-Agent": agent}).get_data(as_text=True)
        assert f'data-view="{view}"' in page
        header = page[page.index("<header>"):page.index("</header>")]
        assert header.index('id="header_version"') < header.index('id="rec_badge"') < header.index('id="live"')
        assert page.count('id="rec_line"') == 1 and page.index('id="panel-live"') < page.index('id="rec_line"') < page.index('id="panel-recordings"')


# ---------- odd requests never crash the page (v0.2.8) ----------

ODD = [None, True, 0, -1, 1e308, 10**30, "", "x", "\x00", "a\nb", "../../etc/passwd", "9" * 5000, [], [1], {}, {"a": 1}]


def test_no_request_crashes_the_page(tmp_path):
    fake = FakeSystem(tmp_path)
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    app = create_app(fake)
    app.config["PROPAGATE_EXCEPTIONS"] = False                   # answer 500 like on the box
    c, crashed = app.test_client(), set()
    keys = ("confirm", "version", "value", "name", "names", "preset", "id", "off", "on", "action", "sdp", "pieces", "trim", "settings", "stream")
    for rule in app.url_map.iter_rules():
        path = re.sub(r"<[^>]+>", "x", rule.rule)
        if "GET" in rule.methods and rule.endpoint != "static":
            for q in ("", "?stream=%00&start=nan&end=1e999", "?span=x&start=-1", "?view[]=1&device=%F0%9F%98%80"):
                if c.get(path + q, headers={"Host": "192.168.1.50"}).status_code == 500:
                    crashed.add(f"GET {path}{q}")
        if "POST" in rule.methods and path != "/api/stream":     # that one waits for a stream to end
            for body in ODD + [{k: v} for k in keys for v in ODD] + [{"confirm": True, k: v} for k in keys[1:] for v in ODD]:
                if c.post(path, json=body, headers={"Host": "192.168.1.50"}).status_code == 500:
                    crashed.add(f"POST {path} {str(body)[:60]}")
    assert not crashed, sorted(crashed)[:5]


def test_go_back_needs_a_version_that_is_offered(client, fake):
    fake.update = {"previous": None, "older": [], "booted": "v0.2.7", "accepted": "v0.2.7", "phase": "idle"}
    r = client.post("/api/update/go-back", json={"confirm": True}, headers={"Host": "192.168.1.50"})
    assert r.status_code == 409 and "not offered" in r.get_json()["error"]


# ---------- v0.3.0 bug hunt ----------

def test_an_update_that_was_killed_does_not_stay_on_the_page(client, fake):
    fake.update.update(phase="downloading", percent=40, pid=2 ** 22 + 12345, can_install=True, available=True)
    u = client.get("/api/update").get_json()
    assert u["phase"] == "error" and "try again" in u["message"]


def test_the_page_checks_itself_for_the_hang_protection(monkeypatch):
    import io
    import urllib.error

    from ezcam.web import __main__ as page

    def answer(outcome):
        def opener(*a, **k):
            if isinstance(outcome, Exception):
                raise outcome
            return io.BytesIO(b"ok")
        monkeypatch.setattr(page.urllib.request, "urlopen", opener)
        return page.answers()
    assert answer(None) is True
    assert answer(urllib.error.HTTPError("u", 401, "Password required", {}, None)) is True
    assert answer(TimeoutError()) is False and answer(page.http.client.BadStatusLine("?")) is False
    pings = []
    monkeypatch.setattr(page, "ping", lambda: pings.append(1))

    def nap(s):
        raise SystemExit
    monkeypatch.setattr(page.time, "sleep", nap)
    for works in (True, False):
        with pytest.raises(SystemExit):
            page.keep_alive(check=lambda: works)
    assert pings == [1]


def test_bitrate_is_steady_with_two_pages_open(client, fake, monkeypatch):
    # A phone and a computer ask milliseconds apart: the number jumped between 0 and nonsense.
    import ezcam.web as web
    t, received = [100.0], [0]
    monkeypatch.setattr(web, "monotonic", lambda: t[0])
    fake.path_info = lambda: {"ready": True, "readers": [], "bytesReceived": received[0]}
    seen = []
    for step in range(40):                                  # 12 Mbit/s, read in lumps of a tenth of a second
        t[0] += 0.5
        received[0] += 750_000
        seen.append(client.get("/api/status").json["bitrate_mbps"])
        t[0] += 0.001
        seen.append(client.get("/api/status").json["bitrate_mbps"])
    assert all(v == pytest.approx(12, abs=0.2) for v in seen[8:]), seen
    received[0] = 10                                        # the stream server restarted
    assert client.get("/api/status").json["bitrate_mbps"] is None


def test_the_box_is_asked_once_for_many_pages(monkeypatch):
    # Every open page asks every 2 s; each question started programs the stream needs the processor for.
    from ezcam.web import system as sysmod
    calls, t = [], [100.0]
    monkeypatch.setattr(sysmod, "_out", lambda args, timeout=10: calls.append(args) or "wlp1s0:wifi:connected:ezcam-wifi\n")
    monkeypatch.setattr(sysmod.time, "monotonic", lambda: t[0])
    s = sysmod.System()
    for _ in range(3):
        s.wifi_status(), s.wired_status(), s.hotspot_active()
    assert len(calls) == 2                                  # the WiFi list, and the devices
    t[0] += 4
    s.wifi_status(), s.wired_status(), s.hotspot_active()
    assert len(calls) == 4


def test_a_page_password_works_however_the_browser_writes_it(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", web_password="Grüße 1")))
    for encoding in ("utf-8", "latin-1"):
        raw = base64.b64encode("x:Grüße 1".encode(encoding)).decode()
        assert client.get("/api/status", headers={"Authorization": "Basic " + raw}).status_code == 200, encoding
    r = client.get("/api/status")
    assert r.status_code == 401 and 'charset="UTF-8"' in r.headers["WWW-Authenticate"]
    assert client.get("/api/status", headers=auth("Gr??e 1")).status_code == 401


def test_a_hidden_frame_on_another_website_cannot_change_anything(client, fake):
    # Such a frame sends "Origin: null", which was let through; newer browsers also say where the request comes from.
    body = {"json": {"video_bitrate_mbps": 10}}
    for site, code in (("cross-site", 403), ("same-site", 403), ("same-origin", 200), ("none", 200), (None, 200)):
        headers = {"Host": "ezcam.local", "Origin": "null"}
        if site:
            headers["Sec-Fetch-Site"] = site
        assert client.post("/api/settings", headers=headers, **body).status_code == code, site


def png(w, h, more=b""):
    import struct
    import zlib
    chunk = lambda kind, d: struct.pack(">I", len(d)) + kind + d + struct.pack(">I", zlib.crc32(kind + d))      # noqa: E731
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + more + chunk(b"IEND", b""))


def jpeg(w, h):
    import struct
    return b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0" + struct.pack(">HBHHB", 11, 8, h, w, 1) + b"\x01\x11\x00\xff\xd9"


def _put(client, kind, data, mime="image/png", **kw):
    return client.post(f"/api/overlay/{kind}", data=data, content_type=mime, headers={"Host": "ezcam.local"}, **kw)


def test_pictures_that_unpack_to_gigabytes_are_refused(client, fake):
    # 30000 x 30000 pixels fit into a small PNG, but take 3.6 GB when the stream opens them.
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", logo_enabled=True, brb_enabled=True)))
    assert _put(client, "logo", png(400, 300)).status_code == 200
    for kind, data, mime in (("logo", png(30000, 30000), "image/png"), ("brb", jpeg(30000, 30000), "image/jpeg"),
                             ("logo", png(0, 10), "image/png"), ("brb", b"\xff\xd8\xff" + b"x" * 50, "image/jpeg")):
        r = _put(client, kind, data, mime)
        assert r.status_code == 400 and "picture" in r.json["error"], kind
    assert (fake.overlays_dir() / "logo.png").read_bytes() == png(400, 300)      # the one in use is still there
    assert _put(client, "brb", jpeg(1920, 1080), "image/jpeg").status_code == 200


def test_the_picture_in_use_survives_a_failed_upload(client, fake, monkeypatch):
    assert _put(client, "brb", png(400, 300)).status_code == 200

    def full(self, data):
        raise OSError("No space left on device")
    monkeypatch.setattr(Path, "write_bytes", full)
    r = _put(client, "brb", jpeg(100, 100), "image/jpeg")
    assert r.status_code == 503 and "space" in r.json["error"]
    assert (fake.overlays_dir() / "brb.png").exists()


def test_the_stream_restarts_only_for_a_picture_in_use(client, fake):
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    _put(client, "logo", png(400, 300))
    client.delete("/api/overlay/logo", headers={"Host": "ezcam.local"})
    assert fake.actions == []                              # the logo is switched off
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", logo_enabled=True)))
    _put(client, "logo", png(400, 300))
    assert fake.actions == [["pipeline"]]


def test_pictures_and_presets_ask_first_while_live(client, fake):
    _live(fake, logo_enabled=True)
    r = _put(client, "logo", png(400, 300))
    assert r.status_code == 409 and r.json["confirm"] and not (fake.overlays_dir() / "logo.png").exists()
    assert _put(client, "logo", png(400, 300), query_string={"confirm_live": "1"}).status_code == 200
    r = client.delete("/api/overlay/logo", headers={"Host": "ezcam.local"})
    assert r.status_code == 409 and (fake.overlays_dir() / "logo.png").exists()
    assert client.delete("/api/overlay/logo?confirm_live=1", headers={"Host": "ezcam.local"}).status_code == 200
    assert client.post("/api/camera/preset", json={"preset": "night"}).status_code == 409


def test_a_preset_restarts_the_stream_only_for_another_frame_rate(client, cam):
    save_atomic(cam.saved, to_text(Config(wifi_ssid="Home")))
    assert client.post("/api/camera/preset", json={"preset": "bright"}).json["ok"] and cam.actions == []
    assert client.post("/api/camera/preset", json={"preset": "night"}).json["ok"] and cam.actions == [["pipeline"]]
    assert client.post("/api/camera/preset", json={"preset": "dim"}).json["ok"] and cam.actions == [["pipeline"]]
    assert client.post("/api/camera/framerate", json={"value": "30"}).json["ok"] and cam.actions == [["pipeline"]]
    assert client.post("/api/camera/preset", json={"preset": "bright"}).json["ok"] and len(cam.actions) == 2


def test_a_restored_card_replaces_the_one_in_use(client, fake):
    from ezcam.backup import make_backup
    other = fake.tmp / "other"
    (other / "ov").mkdir(parents=True)
    (other / "ezcam.conf").write_text(to_text(Config(wifi_ssid="Home", brb_enabled=True)))
    (other / "ov" / "brb.jpg").write_bytes(jpeg(640, 360))
    data = make_backup(other / "ezcam.conf", other / "none.json", other / "ov", version="v0.3.0")
    assert _put(client, "brb", png(400, 300)).status_code == 200
    assert _upload(client, data, confirm="1").get_json()["ok"]
    assert [p.name for p in fake.overlays_dir().glob("brb.*")] == ["brb.jpg"]


def test_big_downloads_go_in_big_pieces_at_low_priority(client, fake, monkeypatch):
    import ezcam.web as web
    low = []
    monkeypatch.setattr(web, "low_priority", lambda: low.append(1))
    d = fake.recordings_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-12-20_10-00-00-000000.mp4").write_bytes(b"x" * 1_000_000)
    r = client.get("/recordings/2026-12-20_10-00-00-000000.mp4")
    assert r.status_code == 200 and len(r.data) == 1_000_000 and low == [1]
    from ezcam.web.serving import big_pieces
    got = []
    big_pieces(lambda env, start: got.append(env["wsgi.file_wrapper"](open(d / "2026-12-20_10-00-00-000000.mp4", "rb"), 8192)))({}, None)
    assert len(next(iter(got[0]))) == 262144


def test_saves_from_two_devices_at_the_same_moment_are_both_kept(client, fake):
    import threading
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    real = fake.save_settings

    def slow(text):
        time.sleep(0.05)                                    # the helper takes a moment
        return real(text)
    fake.save_settings = slow
    app = client.application
    changes = [{"audio_delay_ms": 110}, {"recording_keep_hours": 12}, {"mic_gain_db": 4}, {"theme": "christmas"}]
    threads = [threading.Thread(target=lambda c=c: app.test_client().post("/api/settings", json=c)) for c in changes]
    [t.start() for t in threads]
    [t.join() for t in threads]
    cfg = load_saved(fake.saved).config
    assert (cfg.audio_delay_ms, cfg.recording_keep_hours, cfg.mic_gain_db, cfg.theme) == (110, 12, 4, "christmas")


def test_a_phones_keyboard_leaves_names_and_keys_as_they_are_typed():
    # An iPhone makes the first letter a capital, "corrects" words and bends quotes: a WiFi name typed on the
    # setup page was then another one, and the box could not join.
    from pathlib import Path

    import ezcam.web
    folder = Path(ezcam.web.__file__).parent / "templates"
    seen = 0
    for page in folder.rglob("*.html"):
        for field in re.findall(r"<input[^>]*>", page.read_text()):
            kind = re.search(r'type="(\w+)"', field)
            if (kind and kind.group(1) not in ("text", "password")) or 'inputmode="numeric"' in field:
                continue
            seen += 1
            for needed in ('autocapitalize="none"', 'autocorrect="off"', 'spellcheck="false"'):
                assert needed in field, (page.name, field)
    assert seen >= 15


def test_an_answer_from_during_the_trial_is_not_kept(client, fake):
    # After going back a version the page said "still being checked, try again in a few minutes" for six hours.
    from ezcam.update import ON_TRIAL
    fake.update = {"phase": "idle", "available": True, "can_install": False, "reason": ON_TRIAL, "checked_at": time.time(),
                   "latest": "v9.9.9", "booted": "v1", "accepted": None}
    client.get("/api/update")
    assert fake.update_checks == 0                               # it is on trial
    fake.update["accepted"] = "v1"
    client.get("/api/update")
    assert fake.update_checks == 1                               # accepted: look again now


def test_a_stream_stopped_on_purpose_is_never_a_missing_signal(client, fake, monkeypatch):
    # The Workspace stops the stream service, whose last note then stays as it was: the page said "No camera signal"
    # for as long as the videos were shrinking, and that a corner camera was missing.
    stale = {"status": "starting", "updated_at": 1.0, "encoder": "vaapi", "encoder_driver": "iHD", "camera": {
        "id": "x", "name": "Logitech BRIO", "kind": "webcam", "width": 1920, "height": 1080, "fps": 60.0}}
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", pip_camera="HD Pro Webcam C920")))
    monkeypatch.setattr(fake, "path_info", lambda: {"ready": False})
    for off, busy, state, want in (
            (False, {"job": "a"}, stale, "workspace"), (True, None, stale, "off"), (False, None, stale, "no_signal"),
            (False, {"job": "a"}, {"status": "off", "camera": None}, "workspace"),     # the stop button was released meanwhile
            (False, None, {"status": "no_camera", "camera": None}, "no_camera")):
        monkeypatch.setattr(fake, "pipeline_state", lambda _s=state: dict(_s))
        monkeypatch.setattr(fake, "stream_off", lambda _o=off: _o)
        monkeypatch.setattr(fake, "workspace_busy", lambda _b=busy: _b)
        s = client.get("/api/status").get_json()
        assert s["camera_status"] == want, (off, busy, state)
        assert any("corner" in w for w in s["warnings"]) is (want == "no_signal")
    # For the second it takes to stop, there still is a picture.
    monkeypatch.setattr(fake, "path_info", lambda: {"ready": True})
    monkeypatch.setattr(fake, "workspace_busy", lambda: {"job": "a"})
    assert client.get("/api/status").get_json()["camera_status"] == "streaming"
