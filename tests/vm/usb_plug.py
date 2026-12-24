#!/usr/bin/env python3
"""Runs inside the test VM, as root: plugs pretend USB microphones and a webcam in and out while the
box streams, and checks that the stream restarts only when it has to.

The devices are real to Linux. The kernel's USB-over-network driver (vhci-hcd) gets a connection to
this program, which answers like a USB microphone (with sound at a real one's pace) or a webcam.
Unplugging a spare webcam cut the stream on a real box twice although the unit tests passed; this
goes the whole way through the kernel, udev and systemd.
"""
import os
import queue
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

VHCI = Path("/sys/devices/platform/vhci_hcd.0")
SUBMIT, UNLINK, SUBMITTED, UNLINKED = 1, 2, 3, 4      # USB/IP messages
STALL, GONE = -32, -104                               # "I don't know that", and "taken back"
FULL_SPEED, HIGH_SPEED = 2, 3
failed = False


def sh(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True).stdout


def d(*values):
    """A USB descriptor: its length goes in front."""
    body = b"".join(v if isinstance(v, bytes) else bytes([v]) for v in values)
    return bytes([len(body) + 1]) + body


def le(value, size=2):
    return value.to_bytes(size, "little")


def config(*parts, interfaces):
    body = b"".join(parts)
    return struct.pack("<BBHBBBBB", 9, 2, 9 + len(body), interfaces, 1, 0, 0x80, 50) + body


MICROPHONE = config(                                                    # USB audio 1.0: 48 kHz, 16 bit, stereo
    d(4, 0, 0, 0, 1, 1, 0, 0),
    d(0x24, 1, le(0x100), le(9 + 12 + 9), 1, 1), d(0x24, 2, 1, le(0x201), 0, 2, le(3), 0, 0), d(0x24, 3, 2, le(0x101), 0, 1, 0),
    d(4, 1, 0, 0, 1, 2, 0, 0), d(4, 1, 1, 1, 1, 2, 0, 0),
    d(0x24, 1, 2, 1, le(1)), d(0x24, 2, 1, 2, 2, 16, 1, le(48000, 3)),
    d(5, 0x81, 0x05, le(192), 1, 0, 0), d(0x25, 1, 0, 0, le(0)), interfaces=2)
WEBCAM = config(                                                        # USB video 1.0: 640x360 JPEG at 30 fps
    d(11, 0, 2, 0x0E, 3, 0, 0), d(4, 0, 0, 0, 0x0E, 1, 0, 0),
    d(0x24, 1, le(0x100), le(13 + 18 + 9), le(6000000, 4), 1, 1),
    d(0x24, 2, 1, le(0x201), 0, 0, le(0), le(0), le(0), 3, le(0, 3)), d(0x24, 3, 2, le(0x101), 0, 1, 0),
    d(4, 1, 0, 1, 0x0E, 2, 0, 0),
    d(0x24, 1, 1, le(14 + 11 + 30), 0x82, 0, 2, 0, 0, 0, 1, 0), d(0x24, 6, 1, 1, 0, 1, 0, 0, 0, 0),
    d(0x24, 7, 1, 0, le(640), le(360), le(10**6, 4), le(10**8, 4), le(460800, 4), le(333333, 4), 1, le(333333, 4)),
    d(5, 0x82, 2, le(512), 0), interfaces=2)


class Device:
    """One pretend USB device: `plug` connects it to a socket of the kernel's virtual hub."""

    def __init__(self, product, vendor, descriptors, port, speed):
        self.product, self.vendor, self.config, self.port, self.speed = product, vendor, descriptors, port, speed

    def plug(self):
        ours, kernels = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        self.link, self.lock, self.sound = ours, threading.Lock(), queue.Queue()
        self.waiting = set()                                           # sound asked for and not delivered yet
        for work in (self.answer, self.play):
            threading.Thread(target=work, daemon=True).start()
        (VHCI / "attach").write_text(f"{self.port} {kernels.fileno()} {self.port + 1} {self.speed}")
        kernels.close()

    def unplug(self):
        (VHCI / "detach").write_text(str(self.port))

    def read(self, n):
        data = b""
        while len(data) < n:
            more = self.link.recv(n - len(data))
            if not more:
                raise OSError("unplugged")
            data += more
        return data

    def reply(self, seq, status, data=b"", length=None, packets=b""):
        head = struct.pack(">5I5i8x", SUBMITTED, seq, 0, 0, 0, status, len(data) if length is None else length, 0,
                           len(packets) // 16, 0)
        with self.lock:
            if packets and seq not in self.waiting:
                return                                                 # the kernel took it back meanwhile
            self.waiting.discard(seq)
            self.link.sendall(head + data + packets)

    def answer(self):
        try:
            while True:
                kind, seq, _dev, incoming, ep, _flags, size, _start, count, _every, setup = struct.unpack(">5I5i8s", self.read(48))
                if kind == UNLINK:
                    with self.lock:
                        there = (_flags & 0xFFFFFFFF) in self.waiting
                        self.waiting.discard(_flags & 0xFFFFFFFF)
                        self.link.sendall(struct.pack(">5Ii24x", UNLINKED, seq, 0, 0, 0, GONE if there else 0))
                    continue
                sent = self.read(size) if not incoming and size else b""
                if ep == 1 and count > 0:                              # sound, a millisecond in each packet
                    self.read(16 * count)
                    self.waiting.add(seq)
                    self.sound.put((seq, count))
                elif ep == 0:
                    data = self.control(*struct.unpack("<BBHHH", setup))
                    if data is None:
                        self.reply(seq, STALL)
                    else:
                        self.reply(seq, 0, data[:size] if incoming else b"", None if incoming else len(sent))
                # anything else (video) stays unanswered: nobody should stream from the spare webcam
        except (OSError, struct.error):
            self.sound.put(None)

    def play(self):
        due = time.monotonic()
        while (job := self.sound.get()) is not None:
            seq, count = job
            due = max(due + count / 1000, time.monotonic() - 0.05)
            time.sleep(max(0, due - time.monotonic()))
            noise = b"\x10\x00\xf0\xff" * 48 * count                      # quiet, but not silence
            try:
                self.reply(seq, 0, noise, packets=b"".join(struct.pack(">4I", 192 * i, 192, 192, 0) for i in range(count)))
            except OSError:
                return

    def control(self, kind, request, value, index, _length):
        if kind == 0x80 and request == 6:
            what, which = value >> 8, value & 255
            if what == 1:
                misc = (0xEF, 2, 1) if self.config is WEBCAM else (0, 0, 0)
                return struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x200, *misc, 64, self.vendor, 1, 0x100, 1, 2, 0, 1)
            if what == 2:
                return self.config
            if what == 3:
                return d(3, le(0x409)) if which == 0 else d(3, {1: "Test", 2: self.product}.get(which, "?").encode("utf-16-le"))
            return None
        if kind & 0x60 == 0:
            return b"\0\0" if kind & 0x80 else b""                       # status, address, configuration, interface
        if self.config is MICROPHONE:
            return le(48000, 3) if kind & 0x80 else b""
        if value >> 8 == 1 and index & 255 == 1:                       # which picture it would send
            return struct.pack("<HBBI10xII", 0, 1, 1, 333333, 460800, 512) if kind & 0x80 else b""
        return None


def starts():
    return [line.split(": ", 1)[1] for line in sh("journalctl", "-t", "ezcam-event", "-o", "short", "--no-pager").splitlines()
            if "Stream starting" in line]


def step(name, act, restarts, says="", wait=14):
    """Do something, wait, and compare how often the stream started again."""
    global failed
    before = len(starts())
    act()
    end = time.time() + wait * float(os.environ.get("SLOW", "1"))
    while time.time() < end:
        time.sleep(1)
        if restarts and len(starts()) > before and time.time() > end - wait / 2:
            break
    new = starts()[before:]
    ok = len(new) == restarts and all(says in line for line in new)
    failed |= not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name}: {len(new)} restarts{' (' + new[-1] + ')' if new else ''}", flush=True)
    if not ok:
        print(sh("journalctl", "-u", "ezcam-replug.service", "-n", "8", "-o", "cat", "--no-pager"))


def main():
    subprocess.run(["modprobe", "vhci-hcd"], check=True)
    for port in range(3):                               # left by an earlier run
        try:
            (VHCI / "detach").write_text(str(port))
        except OSError:
            pass
    time.sleep(3)
    # The one in use has the last socket: the others sort before it, as they did on the real box.
    mine = Device("Studio Mic", 0x1209, MICROPHONE, 2, FULL_SPEED)
    other = Device("Another Mic", 0x120A, MICROPHONE, 1, FULL_SPEED)
    spare = Device("Spare Webcam", 0x120B, WEBCAM, 0, HIGH_SPEED)
    step("a microphone is plugged in and used", mine.plug, 1, "Studio Mic")
    step("a spare webcam is plugged in", spare.plug, 0)
    seen = "Spare Webcam" in sh("sh", "-c", "cat /sys/class/video4linux/*/name")
    print(f"{'ok  ' if seen else 'FAIL'} the box really sees the spare webcam", flush=True)
    step("the spare webcam is unplugged", spare.unplug, 0)
    step("a second microphone is plugged in", other.plug, 0)
    heard = "Another Mic" in Path("/proc/asound/cards").read_text()
    print(f"{'ok  ' if heard else 'FAIL'} the box really sees the second microphone", flush=True)
    step("the second microphone is unplugged", other.unplug, 0)
    step("the microphone in use is unplugged", mine.unplug, 1, "sound: none")
    step("and plugged in again", mine.plug, 1, "Studio Mic")
    mine.unplug()
    return 0 if seen and heard and not failed else 1


if __name__ == "__main__":
    sys.exit(main())
