import io
import json
import zipfile

import pytest

from ezcam.backup import SECRET_KEYS, BackupError, make_backup, read_backup
from ezcam.config import Config, parse, to_text

SECRETS = dict(wifi_password="wifi-secret-1", web_password="page-secret-1", stream_password="stream-secret-1",
               ssh_password="ssh-secret-11", setup_hotspot_password="hotspot-secret-1",
               twitch_stream_key="live_123_twitchkey", twitch_client_secret="clientsecret123",
               streamlabs_token="slobs-token-123")


def _box(tmp_path):
    conf = tmp_path / "ezcam.conf"
    conf.write_text(to_text(Config(wifi_ssid="Home", hostname="studio", video_bitrate_mbps=20, **SECRETS)))
    controls = tmp_path / "camera-controls.json"
    controls.write_text(json.dumps({"BRIO": {"brightness": 140}}))
    ov = tmp_path / "overlays"
    ov.mkdir()
    (ov / "logo.png").write_bytes(b"\x89PNGlogo")
    (ov / "brb.jpg").write_bytes(b"\xff\xd8brb")
    return conf, controls, ov


def test_backup_has_no_secrets(tmp_path):
    data = make_backup(*_box(tmp_path), version="v0.2.6")
    blob = b"".join(zipfile.ZipFile(io.BytesIO(data)).read(n) for n in zipfile.ZipFile(io.BytesIO(data)).namelist())
    for value in SECRETS.values():
        assert value.encode() not in blob, value
    assert set(SECRET_KEYS) == set(SECRETS)


def test_backup_round_trip(tmp_path):
    data = make_backup(*_box(tmp_path), version="v0.2.6")
    b = read_backup(data)
    cfg = parse(b.settings_text).config
    assert (cfg.hostname, cfg.video_bitrate_mbps, cfg.wifi_ssid) == ("studio", 20, "Home")
    assert b.camera_controls == {"BRIO": {"brightness": 140}}
    assert b.overlays == {"logo.png": b"\x89PNGlogo", "brb.jpg": b"\xff\xd8brb"}
    assert b.info["version"] == "v0.2.6"


def _zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    return buf.getvalue()


def test_restore_refuses_bad_files():
    info = json.dumps({"kind": "ezcam-backup", "format": 1, "version": "v0.2.6"})
    for data, words in ((b"not a zip", "isn't an EZCam backup"),
                        (_zip({"ezcam.conf": "wifi_ssid = Home\n"}), "isn't an EZCam backup"),
                        (_zip({"backup.json": info}), "has no settings"),
                        (_zip({"backup.json": info, "ezcam.conf": "video_bitrate_mbps = 999\n"}), "video_bitrate_mbps"),
                        (_zip({"backup.json": info, "ezcam.conf": "x=1\n", "overlays/../../evil.sh": "x"}), "isn't an EZCam backup")):
        with pytest.raises(BackupError) as e:
            read_backup(data)
        assert words in str(e.value), (words, str(e.value))
    # settings a newer box knows are ignored, not refused
    b = read_backup(_zip({"backup.json": info, "ezcam.conf": "wifi_ssid = Home\nfuture_setting = 1\n"}))
    assert parse(b.settings_text).config.wifi_ssid == "Home"


def test_damaged_and_locked_zip_files_are_refused_in_words():
    # A half-copied file gave the page an error 500 instead of an answer.
    info = json.dumps({"kind": "ezcam-backup", "format": 1, "version": "v0.2.6"})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("backup.json", info)
        z.writestr("ezcam.conf", to_text(Config(wifi_ssid="Home")))
    good = bytearray(buf.getvalue())
    for at in range(0, len(good), 7):
        bad = bytearray(good)
        bad[at] ^= 0xFF
        try:
            read_backup(bytes(bad))
        except BackupError:
            pass
    locked = bytearray(good)
    for sig, off in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):             # the "encrypted" flag of every entry
        i = locked.find(sig)
        while i >= 0:
            locked[i + off] |= 1
            i = locked.find(sig, i + 4)
    with pytest.raises(BackupError):
        read_backup(bytes(locked))
    with pytest.raises(BackupError):
        read_backup(_zip({"backup.json": "[" * 200000, "ezcam.conf": "x=1"}))
