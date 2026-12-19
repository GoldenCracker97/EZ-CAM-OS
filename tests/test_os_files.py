import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYS = ROOT / "os" / "system"
EXTRA = SYS / "mkosi.extra"
UNITS = EXTRA / "usr/lib/systemd/system"
NAMES = ["mediamtx", "ezcam-config", "ezcam-config-scan", "ezcam-pipeline", "ezcam-watchdog",
         "ezcam-netwatch", "ezcam-web"]


def test_all_units_exist():
    for n in NAMES:
        assert (UNITS / f"{n}.service").exists(), n


def test_restarting_units_never_hit_start_limit():
    for f in UNITS.glob("*.service"):
        t = f.read_text()
        assert "Restart=always" not in t or "StartLimitIntervalSec=0" in t, f.name


def test_pipeline_backoff():
    t = (UNITS / "ezcam-pipeline.service").read_text()
    assert "RestartSec=2" in t and "RestartMaxDelaySec=10" in t and "Requires=mediamtx.service" in t


def test_unit_modules_exist():
    for f in UNITS.glob("*.service"):
        for mod in re.findall(r"python3 -m ezcam\.(\w+)", f.read_text()):
            assert (ROOT / "src/ezcam" / f"{mod}.py").exists() or (ROOT / "src/ezcam" / mod / "__main__.py").exists(), mod


def test_config_runs_before_network():
    t = (UNITS / "ezcam-config.service").read_text()
    assert "Before=" in t and "NetworkManager.service" in t and "configsvc boot" in t


def test_preset_enables_services():
    t = (EXTRA / "usr/lib/systemd/system-preset/90-ezcam.preset").read_text()
    for n in ["mediamtx", "ezcam-config", "ezcam-pipeline", "ezcam-watchdog", "ezcam-netwatch", "ezcam-web"]:
        assert f"enable {n}.service" in t
    assert "disable ssh.service" in t


def test_mediamtx_config():
    y = (EXTRA / "etc/mediamtx.yml").read_text()
    assert "rtspAddress: :8554" in y and "apiAddress: 127.0.0.1:9997" in y and "webrtcAddress: :8889" in y
    assert re.search(r"paths:\s*\n\s+camera:\s*\n\s+source: publisher", y)
    assert "rtmp: false" in y and "hls: false" in y and "srt: false" in y


def test_mediamtx_publish_only_from_box():
    y = (EXTRA / "etc/mediamtx.yml").read_text()
    publish_block = y.split("- action: publish")[0].rsplit("- user:", 1)[1]
    assert '127.0.0.1' in publish_block


def test_fstab_data_partition():
    assert "PARTLABEL=ezcam-data /data ext4" in (EXTRA / "etc/fstab").read_text()


def test_kernel_cmdline():
    t = (SYS / "mkosi.conf").read_text()
    assert "root=PARTLABEL=ezcam-root" in t and "systemd.volatile=overlay" in t


def test_repart_labels():
    esp = (SYS / "mkosi.repart/00-esp.conf").read_text()
    root = (SYS / "mkosi.repart/10-root.conf").read_text()
    assert "Label=ezcam-esp" in esp and "SizeMinBytes=512M" in esp and "SizeMaxBytes=512M" in esp
    assert "Label=ezcam-root" in root and "Format=erofs" in root


def test_udev_rules():
    t = (EXTRA / "usr/lib/udev/rules.d/90-ezcam.rules").read_text()
    assert "ezcam-config-scan.service" in t and "video4linux" in t and 'ATTRS{type}=="SD"' in t


def test_captive_dns():
    assert "address=/#/10.42.0.1" in (EXTRA / "etc/NetworkManager/dnsmasq-shared.d/captive.conf").read_text()


def test_mediamtx_version_pinned():
    t = (ROOT / "os/mediamtx.version").read_text()
    assert re.search(r"^version=v1\.\d+\.\d+$", t, re.M) and re.search(r"^sha256=[0-9a-f]{64}$", t, re.M)


def test_mediamtx_runs_in_its_own_runtime_dir():
    t = (UNITS / "mediamtx.service").read_text()
    assert "RuntimeDirectory=mediamtx" in t and "WorkingDirectory=/run/mediamtx" in t


def test_ssh_keys_restored_before_sshd_config_test():
    lines = [l.strip() for l in (UNITS / "ssh.service.d/ezcam.conf").read_text().splitlines()
             if l.strip().startswith("ExecStartPre=")]
    assert lines == ["ExecStartPre=", "ExecStartPre=/usr/lib/ezcam/ssh-host-keys", "ExecStartPre=/usr/sbin/sshd -t"]
