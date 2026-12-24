import json
import threading
from pathlib import Path

from ezcam import actions
from ezcam.actions import Env, handle, request, serve_once


def env(tmp_path, calls):
    rec = tmp_path / "recordings"
    rec.mkdir(exist_ok=True)
    return Env(run=lambda args, **k: calls.append(args), recordings_dir=rec,
               saved_config=tmp_path / "ezcam.conf", current_recordings=lambda: set(),
               workspace=None)


def test_helper_refuses_anything_off_the_list(tmp_path, monkeypatch):
    calls, lines = [], []
    monkeypatch.setattr(actions, "event", lambda line, level="info": lines.append(line))
    e = env(tmp_path, calls)
    (tmp_path / "secret").write_text("x")
    bad = [
        {"action": "rm_rf", "args": {}},
        {"action": "reboot", "args": {"now": True}},                          # extra argument
        {"action": "go_back", "args": {"version": "v0.2.5; reboot"}},
        {"action": "go_back", "args": {"version": "../../etc"}},
        {"action": "run_actions", "args": {"actions": ["network", "format_disk"]}},
        {"action": "run_actions", "args": {"actions": "network"}},
        {"action": "delete_recordings", "args": {"names": ["../secret"]}},
        {"action": "delete_recordings", "args": {"names": ["2026-12-21_10-00-00-000000.mp4/../../secret"]}},
        {"action": "workspace_remove", "args": {"id": "../x"}},
        "not even a dict",
    ]
    for req in bad:
        assert handle(req, e)["ok"] is False, req
    assert calls == [] and (tmp_path / "secret").exists()
    assert len([l for l in lines if l.startswith("Helper refused")]) == len(bad)


def test_helper_runs_listed_actions(tmp_path):
    calls = []
    e = env(tmp_path, calls)
    assert handle({"action": "reboot", "args": {}}, e)["ok"]
    assert handle({"action": "update_check", "args": {}}, e)["ok"]
    assert handle({"action": "update_install", "args": {}}, e)["ok"]
    assert handle({"action": "go_back", "args": {"version": "v0.2.5"}}, e)["ok"]
    assert handle({"action": "workspace_start", "args": {}}, e)["ok"]
    assert handle({"action": "workspace_stop", "args": {}}, e)["ok"]
    assert calls == [["systemd-run", "--on-active=3", "--timer-property=AccuracySec=100ms", "systemctl", "reboot"],
                     ["systemctl", "--no-block", "start", "ezcam-update-check.service"],
                     ["systemctl", "--no-block", "start", "ezcam-update.service"],
                     ["systemctl", "--no-block", "start", "ezcam-go-back@v0.2.5.service"],
                     ["systemctl", "--no-block", "start", "ezcam-workspace.service"],
                     ["systemctl", "--no-block", "stop", "ezcam-workspace.service"]]


def test_helper_runs_setting_actions_with_the_saved_settings(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(actions, "run_actions", lambda acts, cfg, run: seen.append((acts, cfg.hostname)))
    e = env(tmp_path, [])
    e.saved_config.write_text("wifi_ssid = Home\nhostname = studio\n")
    assert handle({"action": "run_actions", "args": {"actions": ["pipeline", "stream"]}}, e)["ok"]
    assert seen == [(["pipeline", "stream"], "studio")]          # never settings sent by the page


def test_helper_deletes_recordings_by_name_but_not_the_current_one(tmp_path):
    e = env(tmp_path, [])
    a, b = "2026-12-21_10-00-00-000000.mp4", "2026-12-21_14-00-00-000000.mp4"
    for n in (a, b):
        (e.recordings_dir / n).write_bytes(b"x")
    e.current_recordings = lambda: {b}
    r = handle({"action": "delete_recordings", "args": {"names": [a, b]}}, e)
    assert r == {"ok": True, "deleted": 1} and not (e.recordings_dir / a).exists() and (e.recordings_dir / b).exists()


def test_client_and_server_over_the_socket(tmp_path):
    calls = []
    sock = tmp_path / "a.sock"
    server = actions.make_server(sock)
    t = threading.Thread(target=serve_once, args=(server, env(tmp_path, calls)))
    t.start()
    assert request("update_check", path=sock) == {"ok": True}
    t.join(5)
    server.close()
    assert calls == [["systemctl", "--no-block", "start", "ezcam-update-check.service"]]


def test_client_without_the_helper_says_so(tmp_path):
    r = request("reboot", path=tmp_path / "missing.sock")
    assert r["ok"] is False and "helper" in r["error"]


def test_a_correction_on_the_page_ends_the_warning_about_it(tmp_path):
    # From a settings stick, or from a box without settings; they stayed on the page until the box restarted.
    from ezcam.config import Config, parse, to_text
    state = tmp_path / "config.json"
    stick = ("framerate = 99\nvideo_bitrate_mbps = lots\nstream_password = short\nwifi_password = 123\nnonsense\n")
    about_stick = parse(stick, box=Config()).warnings
    assert len(about_stick) == 6                                    # with "wifi_ssid is not set"
    fresh = "No settings yet: plug in a USB stick or SD card with ezcam.conf on it"
    drive = "The data partition could not be opened"
    state.write_text(json.dumps({"source": "default", "warnings": [drive, fresh, *about_stick]}))
    e = env(tmp_path, [])
    e.config_state = state

    def save(**changes):
        text = to_text(Config(**changes))
        assert handle({"action": "save_settings", "args": {"text": text}}, e)["ok"]
        return json.loads(state.read_text())
    s = save(framerate=30)
    assert not any(w.startswith("framerate") or w == fresh for w in s["warnings"]) and s["source"] == "saved"
    assert drive in s["warnings"] and any(w.startswith("video_bitrate_mbps") for w in s["warnings"])
    assert any(w.startswith("wifi_ssid is not set") for w in s["warnings"])
    s = save(framerate=30, video_bitrate_mbps=9, wifi_ssid="Home", wifi_password="hunter2222", stream_password="long-enough-1")
    assert [w for w in s["warnings"] if w != drive] == [w for w in about_stick if w.startswith("line ")]
    state.unlink()
    assert handle({"action": "save_settings", "args": {"text": to_text(Config())}}, e)["ok"]        # nothing noted: nothing to do
