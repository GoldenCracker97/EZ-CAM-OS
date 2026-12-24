#!/usr/bin/env python3
"""Try the current source on a real booted box, without building an image first.

    tests/vm/dev.py              boot, copy the source in, run the USB plug test
    tests/vm/dev.py --keep       the same, and leave the VM running for more (see --run)
    tests/vm/dev.py --run CMD    copy the source into the running VM again and run CMD there as root
    tests/vm/dev.py --look CMD   only run CMD there: nothing is copied or restarted
    tests/vm/dev.py --stop       stop it
    tests/vm/dev.py --break [WAYS]   break the running VM on purpose (tests/vm/break_it.py) and see it mend itself
    tests/vm/dev.py --power-cut N    pull its plug N times while it writes, and check what is left
    tests/vm/dev.py --damage         damage its data partition, pull its plug, and see it mend itself at the next start
    tests/vm/dev.py --plug IMAGE     plug a USB stick (an image file) into the running VM
    tests/vm/dev.py --sticks         settings sticks in every format, and one with two partitions, as from a Mac

It starts from the newest image built here (build/payload, made by scripts/build.sh), so changes to
the package list or the kernel need a new build. The box's system can be changed while it runs: the
changes are gone after a restart. Needs QEMU, OVMF, mtools, dosfstools, zstd and paramiko.
"""
import argparse
import io
import json
import logging
import os
import random
import re
import shlex
import signal
import socket
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import paramiko

logging.getLogger("paramiko").setLevel(logging.CRITICAL)          # it reports every try while the VM still boots

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from ezcam.installer import sfdisk_script  # noqa: E402

WORK = Path(os.environ.get("EZCAM_VM", "/tmp/ezcam-vm"))
PORTS = int(os.environ.get("EZCAM_VM_PORTS", "28000"))         # the page is at +443 and SSH at +22: for a second VM
PAYLOAD = ROOT / "build/payload"
CONF = ROOT / "tests/vm/ezcam-test.conf"
KVM = os.access("/dev/kvm", os.W_OK)
SLOW = 1 if KVM else 4
SERVICES = ("ezcam-actions ezcam-web ezcam-netwatch ezcam-watchdog mediamtx ezcam-pipeline").split()


def run(*cmd, **kw):
    return subprocess.run([str(c) for c in cmd], check=True, **kw)


def make_disk(release: tuple[str, Path, Path] | None = None) -> None:
    """The disk as the installer leaves it, from the built image; or from the files of a release
    (its version, system image and boot file)."""
    boot, base = WORK / "esp.raw", WORK / "base.raw"
    system = PAYLOAD / "root.raw.zst"
    run("zstd", "-dqf", PAYLOAD / "esp.raw.zst", "-o", boot)
    names = subprocess.run(["mdir", "-b", "-i", boot, "::/EFI/Linux"], capture_output=True, text=True).stdout
    version = re.search(r"ezcam_(.+)\.efi", names, re.I).group(1)
    if release:
        run("mdel", "-i", boot, f"::/EFI/Linux/ezcam_{version}.efi")
        version, system, boot_file = release
        run("mcopy", "-i", boot, boot_file, f"::/EFI/Linux/ezcam_{version}.efi")
    with open(base, "wb") as f:
        f.truncate(12 * 1024**3)
    run("sfdisk", "-q", base, input=sfdisk_script(version).encode(), stdout=subprocess.DEVNULL)
    table = json.loads(subprocess.run(["sfdisk", "-J", base], capture_output=True, check=True).stdout)["partitiontable"]
    at = [p["start"] * 512 for p in table["partitions"]]
    for source, offset in ((boot, at[0]), (None, at[1])):
        with open(base, "r+b") as f:
            f.seek(offset)
            if source:
                f.write(source.read_bytes())
            else:
                p = subprocess.Popen(["zstd", "-dqc", system], stdout=subprocess.PIPE)
                while chunk := p.stdout.read(1 << 22):
                    f.write(chunk)
    size = table["partitions"][3]["size"] * 512 // 1024
    run("mke2fs", "-q", "-F", "-t", "ext4", "-L", "ezcam-data", "-E", f"offset={at[3]}", base, f"{size}k",
        stderr=subprocess.DEVNULL)
    boot.unlink()
    (WORK / "made-from").write_text(version)


def start(release: tuple[str, Path, Path] | None = None) -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    built = (PAYLOAD / "root.raw.zst").stat().st_mtime
    if release or not (WORK / "made-from").exists() or (WORK / "made-from").stat().st_mtime < built:
        make_disk(release)
    print(f"==> Booting {(WORK / 'made-from').read_text()}{'' if KVM else ' (no KVM here: this takes a few minutes)'}", flush=True)
    (WORK / "disk.qcow2").unlink(missing_ok=True)
    run("qemu-img", "create", "-q", "-f", "qcow2", "-b", WORK / "base.raw", "-F", "raw", WORK / "disk.qcow2")
    (WORK / "cfg.img").unlink(missing_ok=True)
    run("mkfs.vfat", "-C", WORK / "cfg.img", "32768", stdout=subprocess.DEVNULL)
    run("mcopy", "-i", WORK / "cfg.img", CONF, "::EZCAM.CONF")
    (WORK / "vars.fd").write_bytes(Path("/usr/share/OVMF/OVMF_VARS_4M.fd").read_bytes())
    power_on()


def power_on() -> None:
    accel = ["-accel", "kvm", "-cpu", "host"] if KVM else ["-accel", "tcg,thread=multi", "-cpu", "max"]
    vm = subprocess.Popen(
        ["qemu-system-x86_64", "-name", "ezcam-dev", "-machine", "q35", "-m", "2048", "-smp", "4", *accel,
         "-uuid", "5b1c6e7a-2f43-4d0e-9a51-3c8e2d7f6a10", "-display", "none",
         "-drive", "if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd",
         "-drive", f"if=pflash,format=raw,file={WORK / 'vars.fd'}",
         "-drive", f"file={WORK / 'disk.qcow2'},if=virtio,format=qcow2", "-device", "qemu-xhci",
         "-drive", f"file={WORK / 'cfg.img'},if=none,id=stick,format=raw", "-device", "usb-storage,drive=stick",
         "-nic", "user,model=virtio-net-pci,"
                 f"hostfwd=tcp:127.0.0.1:{PORTS + 443}-:443,hostfwd=tcp:127.0.0.1:{PORTS + 22}-:22",
         "-qmp", f"unix:{WORK / 'qmp'},server=on,wait=off",
         "-serial", f"file:{WORK / 'boot.log'}"], start_new_session=True)
    (WORK / "pid").write_text(str(vm.pid))


def plug(image: Path) -> None:
    """Plug a USB stick (this image file) into the running VM."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.connect(str(WORK / "qmp"))
        talk = s.makefile("rw")
        talk.readline()
        name = f"stick{int(time.time())}"
        for command, arguments in (
                ("qmp_capabilities", {}),
                ("blockdev-add", {"node-name": name, "driver": "raw", "file": {"driver": "file", "filename": str(image.resolve())}}),
                ("device_add", {"driver": "usb-storage", "drive": name, "id": "usb-" + name, "removable": True})):
            talk.write(json.dumps({"execute": command, "arguments": arguments}) + "\n")
            talk.flush()
            while "event" in (answer := json.loads(talk.readline())):
                pass
            if "error" in answer:
                sys.exit(f"{command}: {answer['error']}")


def two_partitions(ssh) -> int:
    """A stick with an empty EFI partition first and the settings on the second, plugged into the running box."""
    image = WORK / "two.img"
    image.unlink(missing_ok=True)
    with open(image, "wb") as f:
        f.truncate(80 << 20)
    run("sfdisk", "-q", image, input=b"label: gpt\nstart=2048, size=40960, type=uefi\nstart=45056, size=98304\n", stdout=subprocess.DEVNULL)
    for start, size, name in ((2048, 40960, "EFI"), (45056, 98304, "STICK")):
        run("mkfs.vfat", "--offset", start, "-n", name, image, size // 2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    run("mcopy", "-i", f"{image}@@{45056 * 512}", "-", "::EZCAM.CONF", input=b"mic_gain_db = 7\n")
    plug(image)
    return root(ssh, """python3 -c '
import subprocess, sys, time
from pathlib import Path
from ezcam.config import load_saved
for _ in range(60):
    time.sleep(2)
    if load_saved(Path("/data/ezcam.conf")).config.mic_gain_db == 7: break
else: sys.exit("FAIL a stick with two partitions: its settings were not read")
time.sleep(5)
print("ok   a stick with two partitions: the settings on the second one are read")
print(subprocess.run("journalctl -t ezcam-event -n 6 -o cat --no-pager", shell=True, capture_output=True, text=True).stdout)'""")


def stop(how=signal.SIGTERM) -> None:
    try:
        pid = int((WORK / "pid").read_text())
        if b"ezcam-dev" in Path(f"/proc/{pid}/cmdline").read_bytes():      # really ours
            os.kill(pid, how)
    except (OSError, ValueError):
        pass
    (WORK / "pid").unlink(missing_ok=True)


def crashed() -> bool:
    """The emulator itself ended (seen once: a crash while it started). Says nothing about the box."""
    try:
        state = Path(f"/proc/{int((WORK / 'pid').read_text())}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, ValueError):
        return (WORK / "pid").exists()
    return state == "Z"


def connect(patience_s: float) -> paramiko.SSHClient:
    password = re.search(r"^ssh_password *= *(\S+)", CONF.read_text(), re.M).group(1)
    end = time.time() + patience_s
    while True:
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            ssh.connect("127.0.0.1", PORTS + 22, "ezcam", password, timeout=20, banner_timeout=60, auth_timeout=60,
                        look_for_keys=False, allow_agent=False)
            ssh.password = password
            return ssh
        except (OSError, paramiko.SSHException) as e:
            ssh.close()
            if crashed():
                print("     (QEMU itself crashed; starting the VM again)", flush=True)
                power_on()
                end = time.time() + 240 * SLOW
            if time.time() > end:
                sys.exit(f"The VM can't be reached ({e}). Its log: {WORK / 'boot.log'}")
            time.sleep(3)


def root(ssh, command: str, data: bytes = b"") -> int:
    """Run a command as root and show its output as it comes."""
    out = ssh.get_transport().open_session()
    out.set_combine_stderr(True)
    out.exec_command(f"sudo -S -p '' sh -c {shlex.quote(command)}")
    out.sendall(ssh.password.encode() + b"\n" + data)
    out.shutdown_write()
    rest = b""
    while chunk := out.recv(65536):
        *lines, rest = (rest + chunk).split(b"\n")
        for line in lines:
            if b"unable to resolve host" not in line:
                print(line.decode(errors="replace"), flush=True)
    if rest:
        print(rest.decode(errors="replace"), flush=True)
    return out.recv_exit_status()


def copy_source(ssh, source: Path = ROOT) -> None:
    """The Python code, the units, the udev rules, the stream server if it is another version, and the tests for the VM."""
    server = ROOT / "os/system/mkosi.extra/usr/local/bin/mediamtx"
    version = server.with_name("mediamtx.version")
    if version.exists() and root(ssh, "cat - | cmp -s - /usr/local/bin/mediamtx.version", version.read_bytes()):
        root(ssh, "cat > /usr/local/bin/mediamtx.new && chmod 755 /usr/local/bin/mediamtx.new && "
                  "mv /usr/local/bin/mediamtx.new /usr/local/bin/mediamtx", server.read_bytes())
        root(ssh, "cat > /usr/local/bin/mediamtx.version", version.read_bytes())
        print(f"==> with the stream server {version.read_text().strip()}", flush=True)
    buf = io.BytesIO()
    clean = lambda t: None if "__pycache__" in t.name or t.name.endswith(("mediamtx", "build.json")) else t
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.add(source / "src/ezcam", "usr/lib/python3/dist-packages/ezcam", filter=clean)
        for part in ("usr/lib/systemd/system", "usr/lib/udev/rules.d", "usr/lib/ezcam"):
            tar.add(source / "os/system/mkosi.extra" / part, part, filter=clean)
        for script in ("usb_plug.py", "break_it.py", "power_cut.py", "wifi_test.py", "sticks.py", "soak.py", "twitch_test.py"):
            tar.add(ROOT / "tests/vm" / script, f"run/{script}")
    if root(ssh, "tar -xzf - -C / --no-same-owner && systemctl daemon-reload && udevadm control --reload && "
                 f"systemctl restart {' '.join(SERVICES)}", buf.getvalue()):
        sys.exit("The source could not be copied into the VM")
    print(f"==> The box now runs the source from {source}", flush=True)


def power_cuts(times: int) -> int:
    """Pull the plug while the box writes settings, logs and a recording; see what is left at the next start."""
    wrong = 0
    for n in range(times):
        ssh = connect(240 * SLOW)
        copy_source(ssh)
        root(ssh, "nohup python3 /run/power_cut.py write >/dev/null 2>&1 & sleep 2")
        ssh.close()
        time.sleep(random.uniform(5, 15) * SLOW ** 0.5)
        print(f"==> Power cut {n + 1} of {times}", flush=True)
        stop(signal.SIGKILL)
        time.sleep(1)
        power_on()
        ssh = connect(240 * SLOW)
        root(ssh, "cat > /run/power_cut.py", (ROOT / "tests/vm/power_cut.py").read_bytes())
        wrong += root(ssh, "python3 /run/power_cut.py look")
        ssh.close()
    return wrong


def damaged_data() -> int:
    """Overwrite the data partition's tables of used blocks under the running box, and pull the plug. A quick
    check at the start can't see that; the system notices it while it runs, goes on, and mends it at the
    start after that, with nobody at a keyboard."""
    look = """d=$(readlink -f /dev/disk/by-partlabel/ezcam-data)
dumpe2fs -h $d 2>/dev/null | grep "Filesystem state"; journalctl -b -k -o cat --no-pager | grep -c "EXT4-fs error"
journalctl -b -u "systemd-fsck@*" -o cat --no-pager | grep -v "^St\\|^Fin" | head -12 | cut -c1-160
findmnt -n -o TARGET,OPTIONS /data | cut -c1-60; grep -c = /data/ezcam.conf"""
    ssh = connect(60)
    root(ssh, """d=$(readlink -f /dev/disk/by-partlabel/ezcam-data); sync
for b in $(dumpe2fs $d 2>/dev/null | grep -oE "[Bb]lock bitmap at [0-9]+" | grep -oE "[0-9]+$" | head -8); do dd if=/dev/urandom of=$d bs=4096 seek=$b count=1 conv=notrunc,fsync status=none; done
grep -c = /data/ezcam.conf""")
    for start_ in ("the first start after the damage", "the start after that"):
        stop(signal.SIGKILL)
        time.sleep(1)
        power_on()
        ssh = connect(240 * SLOW)
        time.sleep(30)
        print(f"-- {start_}:", flush=True)
        root(ssh, look)
        root(ssh, "for n in $(seq 40); do head -c 3000000 /dev/urandom > /data/fill$n; done; sync; rm /data/fill*; sync")     # so that every table is looked at
    return root(ssh, """d=$(readlink -f /dev/disk/by-partlabel/ezcam-data); touch /data/written && rm /data/written && grep -q "wifi_ssid = ." /data/ezcam.conf || { echo "FAIL the data partition is not usable"; exit 1; }
n=$(journalctl -b -k -o cat --no-pager | grep -c "EXT4-fs error"); s=$(dumpe2fs -h $d 2>/dev/null | grep "Filesystem state")
[ "$n" = 0 ] && echo "$s" | grep -q "clean$" && echo "ok   the box mended its data partition by itself, and kept the settings" || { echo "FAIL still damaged: $n errors, $s"; exit 1; }""")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--run")
    ap.add_argument("--look", metavar="CMD")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--break", dest="ways", nargs="*")
    ap.add_argument("--power-cut", type=int, metavar="N")
    ap.add_argument("--damage", action="store_true")
    ap.add_argument("--plug", type=Path, metavar="IMAGE")
    ap.add_argument("--sticks", action="store_true")
    ap.add_argument("--source", type=Path, default=ROOT, help="another checkout, to see whether an old version had a bug")
    a = ap.parse_args()
    if a.stop:
        stop()
        return 0
    if a.plug:
        plug(a.plug)
        return 0
    if a.look:
        return root(connect(60), a.look)
    if a.damage:
        return damaged_data()
    if a.power_cut:
        if not (WORK / "pid").exists():
            start()
        return power_cuts(a.power_cut)
    if a.sticks:
        ssh = connect(60)
        copy_source(ssh)
        return root(ssh, "python3 /run/sticks.py") + two_partitions(ssh)
    if a.ways is not None:
        a.run = f"SLOW={1 if KVM else 4} python3 /run/break_it.py {' '.join(a.ways)}"
    if not a.run:
        stop()
        start()
    ssh = connect(60 if a.run else 240 * SLOW)
    try:
        copy_source(ssh, a.source.resolve())
        if a.run:
            return root(ssh, a.run)
        root(ssh, """python3 -c '
import time
from ezcam.status import fetch_path_info
end = time.time() + 240
while time.time() < end and not (fetch_path_info() or {}).get("ready"): time.sleep(2)
'""")
        return root(ssh, f"SLOW={1 if KVM else 2} python3 /run/usb_plug.py")
    finally:
        ssh.close()
        if not (a.keep or a.run):
            stop()


if __name__ == "__main__":
    sys.exit(main())
