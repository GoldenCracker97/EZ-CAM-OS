"""Failures found in v0.2.6's pre-release review: each test is one way the box could have let its
owner down."""
import dataclasses
import http.client
import io
import json
import re
import socket
import ssl
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

import pytest
from test_web import FakeSystem, auth

from ezcam import actions
from ezcam.actions import Env, handle
from ezcam.backup import BackupError, make_backup, merge_backup, read_backup
from ezcam.config import Config, load_saved, parse, save_atomic, to_text
from ezcam.firewall import render_rules
from ezcam.network import hotspot_password, make_hotspot_password
from ezcam.tls import ensure_certificate
from ezcam.web import PasswordGuard, create_app

SYSTEM = Path(__file__).resolve().parent.parent / "os/system/mkosi.extra/usr/lib"


def unit(name):
    return (SYSTEM / "systemd/system" / name).read_text()


# ---------- the HTTPS server ----------

@pytest.fixture
def https(tmp_path):
    from ezcam.web.serving import make_https_server
    key, cert = ensure_certificate(tmp_path / "tls", "studio", [])
    app = create_app(FakeSystem(tmp_path))
    srv = make_https_server("127.0.0.1", 0, app, cert, key, handshake_s=2)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()


def _get(srv, path="/api/status", timeout=3):
    return urllib.request.urlopen(f"https://127.0.0.1:{srv.server_port}{path}", timeout=timeout,
                                  context=ssl._create_unverified_context())


def test_silent_connections_do_not_freeze_the_page(https):
    quiet = [socket.create_connection(("127.0.0.1", https.server_port)) for _ in range(5)]
    time.sleep(0.2)
    started = time.monotonic()
    assert _get(https).status == 200 and time.monotonic() - started < 2
    for s in quiet:                                   # and they are let go of, not kept forever
        s.settimeout(5)
        assert s.recv(1) == b""


def test_silent_connections_to_port_80_are_let_go_too(tmp_path):
    # Phones on the setup hotspot connect and vanish: each kept a thread of the page for good.
    from ezcam.web import create_http_app
    from ezcam.web.serving import make_http_server
    fake = FakeSystem(tmp_path)
    srv = make_http_server("127.0.0.1", 0, create_http_app(fake, create_app(fake)), idle_s=0.5)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with socket.create_connection(("127.0.0.1", srv.server_port), 5) as quiet:
        assert quiet.recv(1) == b""
    with socket.create_connection(("127.0.0.1", srv.server_port), 5) as half:
        half.sendall(b"GET / HTTP/1.1\r\nHost: 192.168")
        assert half.recv(1) == b""
    with socket.create_connection(("127.0.0.1", srv.server_port), 5) as good:
        good.sendall(b"GET / HTTP/1.1\r\nHost: 192.168.1.50\r\n\r\n")
        assert b"https://192.168.1.50/" in good.recv(4000)
    srv.shutdown()


def test_plain_http_and_garbage_on_the_https_port_are_survived(https):
    for junk in (b"GET / HTTP/1.1\r\n\r\n", b"\x00\xff" * 40):
        with socket.create_connection(("127.0.0.1", https.server_port)) as s:
            s.sendall(junk)
    assert _get(https).status == 200


def test_a_visitor_who_leaves_in_the_middle_of_an_answer_is_no_error(tmp_path, caplog):
    # Each one left an error of 20 lines in the log: a phone that drops off WiFi, a download that is cancelled.
    from flask import Flask

    from ezcam.web.serving import make_https_server
    app = Flask("test")
    app.route("/big")(lambda: b"x" * 30_000_000)

    def odd():
        yield b"x" * 100
        raise ValueError("a fault of our own")
    app.route("/broken")(odd)
    srv = make_https_server("127.0.0.1", 0, app, *reversed(ensure_certificate(tmp_path / "tls", "studio", [])))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    context = ssl._create_unverified_context()

    def errors():
        return [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    for politely in (False, True):
        for _ in range(3):
            s = context.wrap_socket(socket.create_connection(("127.0.0.1", srv.server_port)))
            s.sendall(b"GET /big HTTP/1.1\r\nHost: x\r\n\r\n")
            s.recv(1000)
            if politely:
                s.settimeout(0.2)
                try:
                    s.unwrap()
                except (OSError, ValueError):
                    pass
            s.close()
    time.sleep(1)
    assert errors() == []
    try:
        _get(srv, "/broken").read()
    except (OSError, http.client.HTTPException):
        pass
    time.sleep(0.3)
    assert any("a fault of our own" in m for m in errors())                   # ours are still told
    srv.shutdown()


# ---------- the lockout ----------

def test_an_open_tab_with_the_old_password_never_locks_its_address(tmp_path):
    fake = FakeSystem(tmp_path)
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", web_password="new-one")))
    c = create_app(fake, guard=PasswordGuard(clock=lambda: 0.0)).test_client()
    for _ in range(50):
        assert c.get("/api/status", headers=auth("old-one")).status_code == 401
    assert c.get("/api/status", headers=auth("new-one")).status_code == 200


# ---------- backup and restore ----------

def _box(tmp_path, name="box", **settings):
    d = tmp_path / name
    d.mkdir()
    save_atomic(d / "ezcam.conf", to_text(Config(**settings)))
    return d


@pytest.mark.parametrize("settings", [
    {}, {"wifi_ssid": "Home"},
    {"wifi_ssid": "Home", "ssh_enabled": True, "ssh_password": "longenough1"},
    {"wifi_ssid": "Home", "stream_password": "abcdefgh12", "stream_encryption": True, "twitch_mode": "manual",
     "twitch_stream_key": "live_1", "live_detection": "twitch", "twitch_client_id": "a", "twitch_client_secret": "b",
     "twitch_channel": "c", "pip_camera": "USB Camera #2", "wifi_security": "wpa3", "framerate": 25},
])
def test_every_box_can_restore_its_own_backup(tmp_path, settings):
    d = _box(tmp_path, **settings)
    current = load_saved(d / "ezcam.conf").config
    b = read_backup(make_backup(d / "ezcam.conf", d / "none", d / "none", version="v"))
    assert merge_backup(b.settings_text, current) == current


def test_restore_never_changes_what_the_page_may_not():
    current = Config(wifi_ssid="Home", wifi_password="home-wifi-1", hostname="studio")
    text = ("wifi_ssid = Elsewhere\nhostname = kitchen\nupdate_url = http://evil.example\nssh_enabled = true\n"
            "ssh_password = attacker-1\ntest_camera = true\nweb_password = attacker-2\n")
    merged = merge_backup(text, current)
    assert merged == dataclasses.replace(current, hostname="kitchen")


def test_restore_keeps_settings_the_backup_does_not_know():
    current = Config(wifi_ssid="Home", recording_keep_hours=48, pip_camera="Second")
    assert merge_backup("hostname = kitchen\npip_camera =\n", current) == dataclasses.replace(
        current, hostname="kitchen", pip_camera="")
    with pytest.raises(BackupError, match="video_bitrate_mbps"):
        merge_backup("video_bitrate_mbps = 999\n", current)


def test_restore_accepts_a_backup_with_large_pictures(tmp_path):
    fake = FakeSystem(tmp_path)
    d = _box(tmp_path, wifi_ssid="Home")
    (d / "ov").mkdir()
    import os
    for n in ("logo.png", "brb.png"):
        (d / "ov" / n).write_bytes(os.urandom(4_500_000))
    data = make_backup(d / "ezcam.conf", d / "none", d / "ov", version="v")
    r = create_app(fake).test_client().post("/api/restore", data={"backup": (io.BytesIO(data), "b.zip")},
                                            content_type="multipart/form-data", headers={"Host": "192.168.1.50"})
    assert r.status_code == 200, r.get_data(as_text=True)


# ---------- the page's limited user ----------

def test_the_page_can_only_write_its_own_two_folders():
    web = unit("ezcam-web.service")
    assert "ReadWritePaths=-/data/overlays -/run/ezcam-page\n" in web
    perms = (SYSTEM / "tmpfiles.d/ezcam-data.conf").read_text()
    writable = [l.split()[1] for l in perms.splitlines() if l and l[0] in "dzZ" and re.match(r"\d*7[67]\d|\d*66\d", l.split()[2])]
    assert writable == ["/run/ezcam-page", "/data/overlays"]


def test_the_page_may_use_the_graphics_chip_for_the_lip_sync_test():
    assert "SupplementaryGroups=video render systemd-journal\n" in unit("ezcam-web.service")


def test_page_state_lives_in_the_pages_own_folder():
    from ezcam import paths, sync
    for p in (paths.BRB_STATE, paths.TWITCH_CONTROL, sync.SYNC_STATE, sync.SYNC_DIR):
        assert paths.PAGE_RUN_DIR in p.parents
    assert str(paths.PAGE_RUN_DIR) == "/run/ezcam-page"


def _env(tmp_path, calls=None):
    calls = [] if calls is None else calls
    for d in ("recordings", "saved"):
        (tmp_path / d).mkdir(exist_ok=True)
    return Env(run=lambda args, **k: calls.append(args), recordings_dir=tmp_path / "recordings",
               saved_dir=tmp_path / "saved", camera_store=tmp_path / "camera-controls.json",
               saved_config=tmp_path / "ezcam.conf", current_recordings=lambda: set())


def test_helper_saves_settings_but_keeps_what_the_page_may_not_change(tmp_path):
    e = _env(tmp_path)
    save_atomic(e.saved_config, to_text(Config(wifi_ssid="Home", update_url="http://mine", ssh_enabled=True,
                                               ssh_password="owner-pass-1")))
    asked = Config(wifi_ssid="Home", hostname="studio", update_url="http://evil", ssh_password="attacker-1",
                   ssh_enabled=True, test_camera=True)
    r = handle({"action": "save_settings", "args": {"text": to_text(asked)}}, e)
    assert r["ok"] and r["changed"] == ["hostname"]
    c = load_saved(e.saved_config).config
    assert (c.hostname, c.update_url, c.ssh_password, c.test_camera) == ("studio", "http://mine", "owner-pass-1", False)
    assert handle({"action": "run_actions", "args": {"actions": ["ssh"]}}, e)["ok"] is False


def test_helper_keeps_camera_settings_and_deletes_saved_videos(tmp_path):
    e = _env(tmp_path)
    ask = lambda **a: handle({"action": "camera_settings", "args": a}, e)  # noqa: E731
    assert ask(camera="046d:085e", changes={"brightness": 140, "framerate": 30})["ok"]
    assert ask(camera="046d:085e", changes={"framerate": None})["ok"]
    assert json.loads(e.camera_store.read_text()) == {"046d:085e": {"brightness": 140}}
    assert ask(camera="046d:085e", changes={})["ok"] and json.loads(e.camera_store.read_text()) == {}
    for bad in ({"camera": "../x", "changes": {"a": 1}}, {"camera": "046d:085e", "changes": {"a b": 1}},
                {"camera": "046d:085e", "changes": {"a": "1"}}, {"camera": "046d:085e", "changes": {"a": True}}):
        assert ask(**bad)["ok"] is False, bad
    name = "2026-12-20_1000-1009_archive.mp4"
    (e.saved_dir / name).write_bytes(b"x")
    assert handle({"action": "delete_saved", "args": {"names": [name]}}, e) == {"ok": True, "deleted": 1}
    assert handle({"action": "delete_saved", "args": {"names": ["../ezcam.conf"]}}, e)["ok"] is False


def test_helper_takes_a_week_of_one_minute_files(tmp_path):
    names = [f"2026-12-{d:02d}_{h:02d}-{m:02d}-00-000000.mp4" for d in range(1, 8) for h in range(24) for m in range(60)]
    e = _env(tmp_path)
    (e.recordings_dir / names[-1]).write_bytes(b"x")
    sock = tmp_path / "a.sock"
    server = actions.make_server(sock)
    t = threading.Thread(target=actions.serve_once, args=(server, e))
    t.start()
    assert actions.request("delete_recordings", path=sock, names=names) == {"ok": True, "deleted": 1}
    t.join(5)
    server.close()


def test_a_missing_helper_is_said_not_hidden(tmp_path, monkeypatch):
    import ezcam.web.system as system
    lines = []
    monkeypatch.setattr(system, "event", lambda line, level="info": lines.append((level, line)))
    monkeypatch.setattr(system, "helper", lambda action, **a: {"ok": False, "error": "The box's helper isn't answering"})
    assert system.System().run_actions(["pipeline"], Config()) is False
    assert lines and lines[0][0] == "error" and "run_actions" in lines[0][1]

    fake = FakeSystem(tmp_path)
    fake.run_actions = lambda a, c: False
    fake.delete_recordings = lambda names: None
    c = create_app(fake).test_client()
    r = c.post("/api/settings", json={"video_bitrate_mbps": 9})
    assert r.json["ok"] and any("restart the box" in w.lower() for w in r.json["warnings"])
    r = c.post("/api/recordings/delete", json={"names": ["2026-12-20_10-00-00-000000.mp4"], "confirm": True})
    assert r.status_code == 503 and r.json["ok"] is False


# ---------- the setup hotspot's password ----------

def test_the_shared_hotspot_password_stays_until_the_own_one_can_be_seen(tmp_path):
    """Phone setup with a mistyped WiFi password: the hotspot must come back with the password its
    owner already knows."""
    f = tmp_path / "hotspot-password"
    (tmp_path / "ezcam.conf").write_text("wifi_ssid = Hoem\n")
    assert hotspot_password(Config(wifi_ssid="Hoem"), f) == "ezcamsetup" and not f.exists()
    own = make_hotspot_password(Config(), f)                 # written on a stick, or joined a network
    assert len(own) == 10 and own != "ezcamsetup" and hotspot_password(Config(), f) == own
    assert make_hotspot_password(Config(), f) == own         # kept
    assert make_hotspot_password(Config(setup_hotspot_password="MyOwnPass1"), tmp_path / "x") == "MyOwnPass1"
    assert not (tmp_path / "x").exists()


def test_joining_a_network_gives_the_box_its_own_hotspot_password(tmp_path, monkeypatch):
    from ezcam import netwatch
    f, nm, calls = tmp_path / "hotspot-password", tmp_path / "nm", []
    nm.mkdir()
    go = lambda cfg, mounted=True: netwatch.own_hotspot_password(  # noqa: E731
        cfg, f, nm, run=lambda a, **k: calls.append(a), is_mount=lambda p: mounted)
    go(Config(), mounted=False)
    assert not f.exists()                                    # nowhere to keep it
    go(Config())
    keyfile = next(nm.glob("*.nmconnection")).read_text()
    assert f"psk={f.read_text().strip()}" in keyfile and ["nmcli", "connection", "reload"] in calls
    calls.clear()
    go(Config())
    assert calls == []                                       # only once


# ---------- staying up ----------

def test_firewall_lets_multicast_membership_through_and_never_hits_a_start_limit():
    assert "ip protocol igmp accept" in render_rules(Config(), hotspot=False)
    assert "StartLimitIntervalSec=0\n" in unit("ezcam-firewall.service").split("[Service]")[0]


def test_a_failed_permission_fix_does_not_stop_the_settings_service():
    assert "ExecStartPre=-/usr/bin/systemd-tmpfiles --create /usr/lib/tmpfiles.d/ezcam-data.conf\n" in \
        unit("ezcam-config.service")


def test_the_stream_starts_even_if_the_stream_server_needs_a_second_try():
    pipeline = unit("ezcam-pipeline.service")
    assert "Requires=" not in pipeline
    assert "Wants=mediamtx.service\n" in pipeline and "PartOf=mediamtx.service\n" in pipeline


def test_http_redirect_is_not_remembered_by_browsers(tmp_path):
    from werkzeug.test import Client

    from ezcam.web import create_http_app
    fake = FakeSystem(tmp_path)
    r = Client(create_http_app(fake, create_app(fake))).get("/", headers={"Host": "ezcam.local"})
    assert r.status_code == 307 and r.headers["Cache-Control"] == "no-store"


def test_a_leftover_temporary_file_never_blocks_a_save(tmp_path):
    p = tmp_path / "ezcam.conf"
    tmp = tmp_path / "ezcam.conf.tmp"
    tmp.write_text("half")
    inode = tmp.stat().st_ino
    keep = open(tmp)                                         # keeps the inode number from being reused
    save_atomic(p, "wifi_ssid = Home\n")
    keep.close()
    assert p.read_text() == "wifi_ssid = Home\n" and p.stat().st_ino != inode


def test_installer_finishes_when_the_hotspot_password_cannot_be_read(tmp_path):
    from ezcam.installer import ensure_box_hotspot_password

    class Broken:
        def mount(self, dev, d, ro): return False
        def unmount(self, d): raise AssertionError("never mounted")
    assert ensure_box_hotspot_password("/dev/sda4", Broken(), tmp_path / "mnt") == ""


def test_a_program_that_hangs_does_not_take_the_page_with_it():
    # NetworkManager frozen: every question to it took ten seconds, one after the other, so the page never answered.
    from ezcam.web import system
    clock = [0.0]
    kept = system.Fresh(3, clock=lambda: clock[0])
    asked = []

    def hangs():
        asked.append(clock[0])
        clock[0] += 4
        return ""
    while clock[0] < 100:
        kept.get("wifi", hangs)
        clock[0] += 0.5
    assert len(asked) == 5                                       # waits 4 s, then 20 s without asking again
    quick = system.Fresh(3, clock=lambda: clock[0])
    seen = []
    for _ in range(20):
        quick.get("wifi", lambda: seen.append(clock[0]))
        clock[0] += 1
    assert len(seen) == 7                                        # one that answers is asked every 3 s, as before
