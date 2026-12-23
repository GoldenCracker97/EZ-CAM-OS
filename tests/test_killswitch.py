"""The kill switch: off at once, off for good until pressed again or the box restarts."""
import io
import json

import pytest

from ezcam import killswitch, runner
from ezcam.config import Config, save_atomic, to_text
from ezcam.paths import PAGE_RUN_DIR, STREAM_OFF
from ezcam.web import create_app
from test_web import FakeSystem, auth

HOST = {"Host": "192.168.1.50"}


@pytest.fixture
def mark(tmp_path, monkeypatch):
    monkeypatch.setattr(killswitch, "STREAM_OFF", tmp_path / "stream-off.json")
    return tmp_path / "stream-off.json"


@pytest.fixture
def page(tmp_path):
    fake = FakeSystem(tmp_path)
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home")))
    fake.control = {"manual": True, "stop_backup": 2}
    fake.twitch_control = lambda: fake.control
    fake.set_twitch_control = lambda d: setattr(fake, "control", d)
    fake.ready = [True, False]                          # the stream, as the stream server reports it
    fake.path_info = lambda: {"ready": fake.ready.pop(0) if len(fake.ready) > 1 else fake.ready[0]}
    return fake, create_app(fake).test_client()


def test_the_mark_is_in_memory_so_a_restart_of_the_box_clears_it():
    assert STREAM_OFF.parent == PAGE_RUN_DIR and str(STREAM_OFF).startswith("/run/")


def test_on_and_off(mark):
    assert not killswitch.is_off()
    killswitch.set_off(True)
    killswitch.set_off(True)
    assert killswitch.is_off()
    killswitch.set_off(False)
    killswitch.set_off(False)
    assert not killswitch.is_off()


def test_cut_disconnects_only_what_sends_video():
    lists = {"rtspsessions": None, "rtspssessions": [{"id": "cam", "state": "publish"}, {"id": "obs", "state": "read"},
                                                     {"id": "idle", "state": "idle"}]}
    kicked = []

    def opener(req, timeout):
        url = req if isinstance(req, str) else req.full_url
        if "/kick/" in url:
            assert req.get_method() == "POST"
            kicked.append(url.split("/v3/")[1])
            return io.BytesIO(b"")
        items = lists[url.split("/")[-2]]
        if items is None:
            raise OSError("404: switched off")
        return io.BytesIO(json.dumps({"items": items}).encode())
    assert killswitch.cut("http://x", opener) == 1 and kicked == ["rtspssessions/kick/cam"]

    def dead(req, timeout):
        raise OSError("not answering")
    assert killswitch.cut("http://x", dead) == 0


def test_the_stream_service_leaves_the_camera_alone_while_off(mark, tmp_path, monkeypatch):
    """Whoever restarts the service: a settings change, the watchdog, a finished workspace job."""
    killswitch.set_off(True)
    written, said, waits = [], [], []
    monkeypatch.setattr(runner, "restart_was_asked", lambda: True)
    monkeypatch.setattr(runner, "write_json_atomic", lambda p, d: written.append(d["status"]))
    monkeypatch.setattr(runner, "event", lambda text, *a: said.append(text))
    monkeypatch.setattr(runner, "workspace_busy", lambda: {"job": "x"} if not waits else None)
    monkeypatch.setattr(runner, "list_cameras", lambda: pytest.fail("looked for a camera"))
    monkeypatch.setattr(runner, "load_saved", lambda p: (_ for _ in ()).throw(KeyboardInterrupt))   # past the wait

    def sleep(s):
        waits.append(s)
        assert s <= 1                                   # turning it on again is noticed at once
        if len(waits) == 5:
            killswitch.set_off(False)
    monkeypatch.setattr(runner.time, "sleep", sleep)
    with pytest.raises(KeyboardInterrupt):
        runner.main()
    assert len(waits) == 5 and written == ["off"] and len(said) == 1 and "off" in said[0].lower()


def test_off_stops_everything_and_says_so_only_when_it_is_gone(page, caplog):
    fake, c = page
    with caplog.at_level("INFO"):
        r = c.post("/api/stream", json={"off": True}, headers=HOST)
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    assert fake.off and fake.cuts >= 2 and ["pipeline"] in fake.actions
    assert fake.control == {"manual": False, "stop_backup": 3}       # Twitch from the box ends, its backup doesn't start
    assert "Stream turned off on the status page" in [x.message for x in caplog.records]
    fake.pipeline_state = lambda: {"status": "starting", "camera": {"name": "Cam"}, "audio": {}}      # not caught up yet
    s = c.get("/api/status", headers=HOST).get_json()
    assert s["stream_off"] and s["camera_status"] == "off" and s["camera_label"] == "Stream stopped"
    assert not s["recording_now"]["problem"]
    fake.control = {"manual": False, "stop_backup": 3}
    assert c.post("/api/stream", json={"off": False}, headers=HOST).get_json() == {"ok": True}
    assert not fake.off and fake.control["manual"] is False          # on again, but not live on Twitch by itself


def test_off_works_without_the_root_helper(page):
    fake, c = page
    fake.run_actions = lambda actions, cfg: False
    assert c.post("/api/stream", json={"off": True}, headers=HOST).get_json() == {"ok": True} and fake.cuts


def test_a_stream_that_does_not_stop_is_never_called_stopped(page, monkeypatch):
    import ezcam.web as web
    fake, c = page
    fake.ready = [True]
    clock = [0.0]
    monkeypatch.setattr(web, "monotonic", lambda: clock[0])
    monkeypatch.setattr(web.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    r = c.post("/api/stream", json={"off": True}, headers=HOST)
    assert r.status_code == 503 and "still running" in r.get_json()["error"] and fake.off
    s = c.get("/api/status", headers=HOST).get_json()
    assert s["camera_status"] == "streaming" and s["stream_off"]     # the page shows what is really going on


def test_the_mark_that_cannot_be_written_is_an_error(page):
    fake, c = page

    def full(off):
        raise OSError("no space")
    fake.set_stream_off = full
    r = c.post("/api/stream", json={"off": True}, headers=HOST)
    assert r.status_code == 503 and "still running" in r.get_json()["error"]


def test_only_the_page_can_press_it(tmp_path):
    fake = FakeSystem(tmp_path)
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", web_password="pagepw")))
    c = create_app(fake).test_client()
    assert c.post("/api/stream", json={"off": True}, headers=HOST).status_code == 401
    login = {**HOST, **auth("pagepw")}
    for bad in ({}, {"off": "true"}, {"off": 1}, ["off"]):
        assert c.post("/api/stream", json=bad, headers=login).status_code == 400
    assert c.post("/api/stream", data="off=true", headers=login).status_code == 400          # a form on another web page
    assert c.post("/api/stream", json={"off": True}, headers={**login, "Host": "evil.example.com"}).status_code == 403
    assert not fake.off


def test_being_live_does_not_slow_it_down(page):
    fake, c = page
    save_atomic(fake.saved, to_text(Config(wifi_ssid="Home", live_detection="twitch", twitch_channel="c",
                                           twitch_client_id="i", twitch_client_secret="s")))
    fake.live = {"on": True, "since": 1.0, "source": "twitch", "problem": None}
    assert c.post("/api/stream", json={"off": True}, headers=HOST).get_json() == {"ok": True}    # no question first


def test_the_button_is_on_every_tab_and_explains_itself(client_pages):
    desktop, phone = client_pages
    header = desktop[desktop.index("<header>"):desktop.index("</header>")]
    assert 'id="kill"' in header and "until you press the button again or the box restarts" in header
    assert phone.index('id="panel-live"') < phone.index('id="ph_kill"') < phone.index('id="panel-recordings"')


@pytest.fixture
def client_pages(tmp_path):
    out = []
    for agent in ("Mozilla/5.0 (X11; Linux x86_64)", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148"):
        c = create_app(FakeSystem(tmp_path)).test_client()
        out.append(c.get("/", headers={**HOST, "User-Agent": agent}).get_data(as_text=True))
    assert 'data-view="desktop"' in out[0] and 'data-view="phone"' in out[1]
    return out
