from ezcam.apply import actions_for, run_actions
from ezcam.config import Config


def recorder(calls):
    def run(args, **kw):
        calls.append((args, kw))

        class R:
            returncode = 0

        return R()

    return run


def test_actions_for():
    assert actions_for({"hostname", "camera"}) == ["network", "pipeline"]
    assert actions_for({"web_password"}) == []
    assert actions_for({"ssh_enabled", "wifi_ssid", "framerate"}) == ["network", "pipeline", "ssh"]


def test_pipeline_action_restarts_service():
    calls = []
    run_actions(["pipeline"], Config(), run=recorder(calls))
    assert ["systemctl", "--no-block", "restart", "ezcam-pipeline.service"] in [c[0] for c in calls]


def test_ssh_disabled_stops():
    calls = []
    run_actions(["ssh"], Config(), run=recorder(calls))
    assert [c[0] for c in calls] == [["systemctl", "--no-block", "restart", "ezcam-firewall.service"], ["systemctl", "--no-block", "stop", "ssh.service"]]


def test_ssh_enabled_sets_password_and_starts():
    calls = []
    run_actions(["ssh"], Config(ssh_enabled=True, ssh_password="longenough"), run=recorder(calls))
    assert calls[0][0] == ["systemctl", "--no-block", "restart", "ezcam-firewall.service"]                     # port 22 is let in first
    assert calls[1][0] == ["chpasswd"] and calls[1][1]["input"] == "ezcam:longenough\n"
    assert calls[2][0] == ["systemctl", "--no-block", "start", "ssh.service"]  # never wait: boot ordering would deadlock


def test_mic_change_restarts_the_stream():
    assert actions_for({"mic"}) == ["pipeline"]


def test_stream_security_change_restarts_server_and_stream():
    assert actions_for({"stream_password"}) == ["stream", "pipeline"]
    assert actions_for({"stream_encryption", "camera"}) == ["stream", "pipeline"]


def test_stream_action_restarts_mediamtx_only_if_running():
    calls = []
    run_actions(["stream"], Config(), run=recorder(calls))
    assert [c[0] for c in calls] == [["systemctl", "--no-block", "restart", "ezcam-firewall.service"], ["systemctl", "--no-block", "try-restart", "mediamtx.service"]]


def test_theme_change_restarts_nothing():
    assert actions_for({"theme"}) == []


def test_a_settings_change_undoes_a_lowered_frame_rate(tmp_path, monkeypatch):
    from ezcam import apply
    from ezcam.config import Config

    limit = tmp_path / "fps_limit.json"
    limit.write_text('{"limit": 30, "from": 60}')
    monkeypatch.setattr(apply, "FPS_LIMIT", limit)
    apply.run_actions(["pipeline"], Config(), run=lambda *a, **k: None)
    assert not limit.exists()


def test_a_settings_change_tries_hevc_again(tmp_path, monkeypatch):
    from ezcam import apply
    flag = tmp_path / "hevc_slow.json"
    flag.write_text("{}")
    monkeypatch.setattr(apply, "HEVC_SLOW", flag)
    monkeypatch.setattr(apply, "FPS_LIMIT", tmp_path / "fps_limit.json")
    apply.run_actions(["pipeline"], Config(), run=lambda *a, **k: None)
    assert not flag.exists()


def test_a_wifi_band_change_applies_the_network():
    assert "network" in actions_for({"wifi_band"})


def test_settings_that_restart_the_stream_say_it_was_on_purpose(tmp_path, monkeypatch):
    from ezcam import apply
    marker = tmp_path / "asked.json"
    monkeypatch.setattr(apply, "RESTART_ASKED", marker)
    monkeypatch.setattr(apply, "FPS_LIMIT", tmp_path / "f.json")
    monkeypatch.setattr(apply, "HEVC_SLOW", tmp_path / "h.json")
    apply.run_actions(["mic"], Config(), run=lambda *a, **k: None)
    assert not marker.exists()
    for actions in (["pipeline"], ["stream"]):
        apply.run_actions(actions, Config(), run=lambda *a, **k: None)
        assert marker.exists()
        marker.unlink()


# ---------- what each setting disrupts: the ⚠ icons and the live confirmation (v0.2.5) ----------

from ezcam.apply import DISRUPTIVE_BUTTONS, disruption, disruption_effect  # noqa: E402


def test_icon_notes_match_the_design():
    assert disruption("video_bitrate_mbps").startswith("Saving this restarts the stream.")
    assert disruption("camera").startswith("Saving this restarts the stream.")
    assert disruption("hostname").endswith("The box's name is part of the stream address, so update the address in Streamlabs or OBS.")
    assert disruption("wifi_ssid").startswith("Saving this reconnects the box's WiFi.")
    assert disruption("srt_latency_ms").startswith("Saving this restarts the stream server.")
    assert disruption("stream_password").endswith("so update it in Streamlabs or OBS.")
    for quiet in ("mic_gain_db", "mic_muted", "twitch_mode", "theme", "web_password", "setup_hotspot_password",
                  "live_detection", "recording_max_gb", "recording", "recording_mode", "recording_keep_hours",
                  "recording_file_minutes"):
        assert disruption(quiet) is None, quiet
    assert disruption_effect("video_bitrate_mbps") == "restart the stream (a few seconds without picture)"
    assert DISRUPTIVE_BUTTONS["reboot"][1] == "restart the box (about 30 seconds without a stream)"
    assert set(DISRUPTIVE_BUTTONS) >= {"reboot", "update", "go_back", "workspace_start", "sync_apply", "camera_framerate"}


def test_port_changes_reload_the_firewall():
    from ezcam.apply import run_actions
    for actions in (["stream", "pipeline"], ["ssh"]):
        calls = []
        run_actions(actions, Config(), run=lambda a, **k: calls.append(a))
        assert ["systemctl", "--no-block", "restart", "ezcam-firewall.service"] in calls
    calls = []
    run_actions(["pipeline"], Config(), run=lambda a, **k: calls.append(a))
    assert ["systemctl", "--no-block", "restart", "ezcam-firewall.service"] not in calls


def test_stream_or_name_changes_announce_the_box_again(tmp_path, monkeypatch):
    import ezcam.discovery
    f = tmp_path / "svc"
    monkeypatch.setattr(ezcam.discovery, "SERVICE_FILE", f)
    run_actions(["pipeline"], Config(), run=lambda a, **k: None)
    assert not f.exists()
    run_actions(["stream"], Config(stream_password="Pw-1234567890", stream_encryption=True), run=lambda a, **k: None)
    assert "<port>8322</port>" in f.read_text()
