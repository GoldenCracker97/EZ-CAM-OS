"""Power cuts and failing drives: whatever is left in the box's own files on the data partition, the
stream, the services and the page keep working."""
import json
import random

import pytest

from ezcam import camctl, live, runner, update, workspace
from ezcam.config import Config, load_saved, save_atomic, to_text
from ezcam.network import hotspot_password


def _odd(rng, depth=0):
    kinds = [None, True, 0, -1, 1e308, 10**30, "", "x", "\x00", "a\nb", "9" * 50, [], {}]
    if depth < 3 and rng.random() < 0.5:
        if rng.random() < 0.5:
            return [_odd(rng, depth + 1) for _ in range(rng.randint(0, 3))]
        keys = ["id", "jobs", "state", "settings", "trim", "pieces", "periods", "open_seen", "046d:085e", "framerate",
                "gain", "audio_delay_ms", "key", "choice", "kind", "driver", "target", "from", "output", "shrink", "preset"]
        return {rng.choice(keys): _odd(rng, depth + 1) for _ in range(rng.randint(0, 4))}
    return rng.choice(kinds)


def leftovers(names=(), n=250):
    """What a power cut or a failing drive may leave: nothing, zeros, half a file, or JSON of another shape."""
    rng = random.Random(7)
    yield from (b"", b"\0" * 300, b"{", b"[]", b"null", b"7", b'"x"', b"\xff\xfe\x00", b'{"jobs": [{"id": ')
    for _ in range(40):
        yield rng.randbytes(rng.randint(1, 80))
    for _ in range(n):
        value = _odd(rng)
        if names and rng.random() < 0.8:
            value = {name: _odd(rng) for name in names}
        yield json.dumps(value).encode()


def test_settings(tmp_path):
    p = tmp_path / "ezcam.conf"
    whole = to_text(Config(wifi_ssid="Home", web_password="secret12")).encode()
    for data in [*leftovers(), *(whole[:n] for n in range(0, len(whole), 97))]:
        p.write_bytes(data)
        cfg = load_saved(p).config
        assert load_saved_again(cfg, tmp_path) == cfg


def load_saved_again(cfg, tmp_path):
    save_atomic(tmp_path / "again.conf", to_text(cfg))
    return load_saved(tmp_path / "again.conf").config


def test_camera_picture_settings(tmp_path):
    p, key = tmp_path / "camera-controls.json", "046d:085e"
    run = lambda *a, **k: type("R", (), {"returncode": 0, "stdout": ""})()                    # noqa: E731
    for data in leftovers([key]):
        p.write_bytes(data)
        fps, delay = camctl.saved_framerate(key, p), camctl.saved_audio_delay(key, p)
        assert fps is None or isinstance(fps, int)
        assert delay is None or isinstance(delay, int)
        camctl.apply_saved("/dev/video0", key, run=run, path=p)
        camctl.update_saved(key, {"gain": 5, "framerate": 30}, p)
        assert camctl.saved_framerate(key, p) == 30


def test_a_damaged_frame_rate_or_delay_is_not_used(tmp_path):
    p = tmp_path / "camera-controls.json"
    p.write_text(json.dumps({"a": {"framerate": 10**30, "audio_delay_ms": -5}, "b": {"framerate": 30, "audio_delay_ms": 120}}))
    assert camctl.saved_framerate("a", p) is None and camctl.saved_audio_delay("a", p) is None
    assert camctl.saved_framerate("b", p) == 30 and camctl.saved_audio_delay("b", p) == 120


def test_hotspot_password(tmp_path):
    p = tmp_path / "hotspot-password"
    for data in leftovers():
        p.write_bytes(data)
        pw = hotspot_password(Config(), p)
        assert pw == "ezcamsetup" or (8 <= len(pw.encode()) <= 63 and pw.isascii() and pw.isprintable()), pw
    p.write_text("Kd7xQm2Pvn\n")
    assert hotspot_password(Config(), p) == "Kd7xQm2Pvn"


def test_times_you_were_live(tmp_path):
    p = tmp_path / "live-periods.json"
    for data in leftovers(["periods", "open_seen"]):
        p.write_bytes(data)
        t = live.LiveTracker(tmp_path / "live.json", p)
        t.update(100, Config(live_detection="twitch"), True, None)
        assert live.load_periods(p)[-1] == (100, None)


def test_kept_encoder_result(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ENCODER_CACHE", tmp_path / "cache.json")
    monkeypatch.setattr(runner, "encoder_key", lambda: "k")
    monkeypatch.setattr(runner, "probe", lambda: runner.EncoderChoice("vaapi", "iHD", True))
    for data in leftovers(["key", "choice"]):
        runner.ENCODER_KEPT.write_bytes(data)
        (tmp_path / "cache.json").unlink(missing_ok=True)
        assert runner._encoder(exists=lambda p: True, now=lambda: 1000.0).kind == "vaapi"


def test_workspace_queue(tmp_path):
    from test_workspace import FakeEnv
    stream = {"id": "2026-12-21_16-30-00-000000", "pieces": ["2026-12-21_16-30-00-000000.mp4"], "seconds": 60,
              "start_ts": 1.8e9, "size": 100}
    env = FakeEnv(tmp_path)
    (env.recordings_dir / stream["pieces"][0]).write_bytes(b"x")
    for data in leftovers(["jobs"], n=120):
        env.queue.path.parent.mkdir(parents=True, exist_ok=True)
        env.queue.path.write_bytes(data)
        workspace.remove_job(env.queue, env.sources_root, "x")
        job = workspace.add_job(env.queue, env.sources_root, env.recordings_dir, stream, (0, 60), {"preset": "join"}, False)
        workspace.run_queue(env)
        assert next(j for j in env.queue.load() if j["id"] == job["id"])["state"] == "done"


def test_going_back_note(tmp_path, monkeypatch):
    from test_update import FakeEnv as Box
    for name in ("UPDATE_STATE", "BOOT_STATE", "GOING_BACK"):
        monkeypatch.setattr(update, name, tmp_path / name)
    monkeypatch.setattr(update, "ESP_MOUNT", tmp_path / "esp-mount")
    (tmp_path / "box").mkdir()
    box = Box(tmp_path / "box")
    for data in leftovers(["target", "from"]):
        update.GOING_BACK.write_bytes(data)
        assert update.bless(box) == 0


@pytest.mark.parametrize("name", ["ezcam.conf", "queue.json", "camera-controls.json"])
def test_the_page(tmp_path, name):
    from test_web import FakeSystem

    from ezcam.web import create_app
    fake = FakeSystem(tmp_path)
    client = create_app(fake).test_client()
    places = {"ezcam.conf": fake.saved, "queue.json": fake.workspace_queue().path,
              "camera-controls.json": tmp_path / "camera-controls.json"}
    places[name].parent.mkdir(parents=True, exist_ok=True)
    for data in leftovers(["jobs"] if name == "queue.json" else (), n=60):
        places[name].write_bytes(data)
        for url in ("/", "/api/status", "/api/recordings", "/api/workspace", "/api/backup"):
            assert client.get(url).status_code in (200, 401, 429), (url, data)


def test_a_damaged_certificate_is_made_again(tmp_path):
    # Left like this by a power cut during the first start, neither the stream server nor the page ever came up again.
    import shutil
    if not shutil.which("openssl"):
        pytest.skip("needs openssl")
    from ezcam.tls import ensure_certificate, usable
    key, cert = ensure_certificate(tmp_path, "box")
    whole = key.read_bytes(), cert.read_bytes()
    assert usable(key, cert) and ensure_certificate(tmp_path, "box") and (key.read_bytes(), cert.read_bytes()) == whole
    for k, c in ((b"\0" * 100, whole[1]), (whole[0], b"garbage"), (whole[0][:300], whole[1]), (whole[1], whole[0])):
        key.write_bytes(k)
        cert.write_bytes(c)
        assert not usable(key, cert)
        ensure_certificate(tmp_path, "box")
        assert usable(key, cert)


def test_the_page_never_uses_a_damaged_certificate(tmp_path, monkeypatch):
    import shutil
    if not shutil.which("openssl"):
        pytest.skip("needs openssl")
    from ezcam.tls import usable
    from ezcam.web import __main__ as page
    made = tmp_path / "made"
    monkeypatch.setattr(page, "tls_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(page, "cert_paths", lambda: (tmp_path / "data" / "server.key", tmp_path / "data" / "server.crt"))
    monkeypatch.setattr(page, "PAGE_RUN_DIR", made)
    (tmp_path / "data").mkdir()
    for name in ("server.key", "server.crt"):
        (tmp_path / "data" / name).write_text("garbage")
    real = page.ensure_certificate

    def as_the_pages_user(directory, *a):
        if directory == tmp_path / "data":
            raise PermissionError("only root writes there")
        return real(directory, *a)
    monkeypatch.setattr(page, "ensure_certificate", as_the_pages_user)
    assert usable(*page.certificate("box"))


def test_a_damaged_hotspot_password_is_replaced(tmp_path):
    from ezcam import netwatch
    p = tmp_path / "hotspot-password"
    p.write_bytes(b"\0" * 11)
    netwatch.own_hotspot_password(Config(), p, tmp_path / "nm", run=lambda *a, **k: None, is_mount=lambda d: True)
    kept = p.read_text().strip()
    assert len(kept) == 10 and kept.isalnum() and kept in (tmp_path / "nm" / "ezcam-hotspot.nmconnection").read_text()


def test_a_download_cut_short_by_a_power_cut_is_cleared(tmp_path, monkeypatch):
    from test_update import FakeEnv as Box
    for name in ("UPDATE_STATE", "BOOT_STATE", "GOING_BACK"):
        monkeypatch.setattr(update, name, tmp_path / name)
    monkeypatch.setattr(update, "UPDATE_DIR", tmp_path / "update")
    monkeypatch.setattr(update, "ESP_MOUNT", tmp_path / "esp-mount")
    (tmp_path / "update").mkdir()
    (tmp_path / "update" / "ezcam-root-v9.raw.zst").write_bytes(b"half")
    (tmp_path / "box").mkdir()
    assert update.bless(Box(tmp_path / "box")) == 0 and not (tmp_path / "update").exists()


def test_damaged_ssh_keys_are_made_again(tmp_path):
    import shutil
    import subprocess
    from pathlib import Path
    if not shutil.which("ssh-keygen"):
        pytest.skip("needs ssh-keygen")
    script = (Path(__file__).resolve().parent.parent / "os/system/mkosi.extra/usr/lib/ezcam/ssh-host-keys").read_text()
    etc, store = tmp_path / "etc" / "ssh", tmp_path / "data" / "ssh"
    etc.mkdir(parents=True)
    script = script.replace("/etc/ssh", str(etc)).replace("/data/ssh", str(store)).replace("ssh-keygen -A", f"ssh-keygen -A -f {tmp_path}")
    run = lambda: subprocess.run(["sh", "-c", script], check=True, capture_output=True)      # noqa: E731
    run()
    first = (store / "ssh_host_ed25519_key").read_bytes()
    for p in etc.iterdir():
        p.unlink()
    run()
    assert (etc / "ssh_host_ed25519_key").read_bytes() == first                 # the same at every start
    (store / "ssh_host_ed25519_key").write_bytes(b"")
    for p in etc.iterdir():
        p.unlink()
    run()
    for folder in (etc, store):
        for p in folder.glob("ssh_host_*_key"):
            subprocess.run(["ssh-keygen", "-y", "-P", "", "-f", str(p)], check=True, capture_output=True)
