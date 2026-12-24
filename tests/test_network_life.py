"""The network watcher on a pretend NetworkManager, with a router, a cable and a phone that come and go at random.
Left alone for a while, the box must be on the network if there is one it can use, else offer its hotspot."""
import random
from types import SimpleNamespace

import pytest

from ezcam import netwatch
from ezcam.config import Config
from ezcam.network import HOTSPOT_ID, WIFI_ID


class Net:
    def __init__(self, rnd):
        self.rnd, self.now = rnd, 0.0
        self.router = self.right_password = self.phone_here = True
        self.cable = self.phone_on = self.stopped = False
        self.configured = True
        self.wifi, self.until = None, 0.0                 # None, "trying", WIFI_ID or HOTSPOT_ID
        self.deaf = 0
        self.hotspot_s = 0.0

    # ---------- what the box sees and does ----------
    def out(self, args):
        if self.stopped or self.deaf:
            self.deaf = max(0, self.deaf - 1)
            return ""
        if args[0] == "iw":
            return "Station 9e:aa:bb:cc:dd:ee (on wlp1s0)\n" if self.phone_on else ""
        state = {None: "disconnected:", "trying": f"connecting (configuring):{WIFI_ID}"}.get(self.wifi, f"connected:{self.wifi}")
        cable = "connected:Wired connection 1" if self.cable else "unavailable:"
        return f"wlp1s0:wifi:{state}\nenp2s0:ethernet:{cable}\nlo:loopback:connected (externally):lo\n"

    def run(self, args, **_k):
        if args[0] == "nmcli" and not self.stopped:
            if "up" in args and args[-1] == HOTSPOT_ID:
                self.wifi = HOTSPOT_ID
            elif "up" in args and args[-1] == WIFI_ID and self.configured:
                self.wifi, self.until = "trying", self.now + 6
            elif "down" in args and self.wifi == args[-1]:
                self.wifi, self.until = None, self.now + 3

    def tick(self, seconds):
        self.now += seconds
        good = self.router and self.right_password and self.configured
        if self.wifi == WIFI_ID and not (self.router and self.configured):
            self.wifi, self.until = None, self.now + 5
        elif self.wifi == "trying" and self.now >= self.until:
            self.wifi, self.until = (WIFI_ID, 0.0) if good else (None, self.now + 10)
        elif self.wifi is None and self.now >= self.until and self.configured and not self.stopped:
            self.wifi, self.until = "trying", self.now + (6 if good else 20)              # NetworkManager tries by itself
        up = self.wifi == HOTSPOT_ID
        self.phone_on = self.phone_here and (up and (self.phone_on or self.rnd.random() < 0.3))
        self.hotspot_s += seconds * up

    @property
    def online(self):
        return self.cable or self.wifi == WIFI_ID


@pytest.fixture
def box(monkeypatch):
    monkeypatch.setattr(netwatch, "own_hotspot_password", lambda *a, **k: None)
    said = []
    monkeypatch.setattr(netwatch, "event", lambda text, level="info": said.append(text))

    def make(seed):
        net = Net(random.Random(seed))
        watch = netwatch.NetWatch(out=net.out, run=net.run, clock=lambda: net.now)

        configs = {on: SimpleNamespace(config=Config(wifi_ssid="Home" if on else "", wifi_password="long enough")) for on in (True, False)}
        monkeypatch.setattr(netwatch, "load_saved", lambda _path: configs[net.configured])

        def go(seconds):
            for _ in range(int(seconds / 5)):
                watch.step()
                net.tick(5)
        net.go, net.said, net.box = go, said, watch
        return net
    return make


@pytest.mark.parametrize("seed", range(30))
def test_the_box_finds_its_network_again_or_offers_its_own(box, seed):
    net = box(seed)
    for n in range(12):
        for _ in range(net.rnd.randint(1, 4)):
            what = net.rnd.choice(["router", "router", "cable", "right_password", "phone_here", "configured", "stopped", "deaf", "watcher"])
            if what == "deaf":
                net.deaf = 5
            elif what == "watcher":
                net.box.__init__(out=net.out, run=net.run, clock=lambda: net.now)
            else:
                setattr(net, what, not getattr(net, what))
            net.go(net.rnd.choice([5, 20, 60, 200, 400]))
        net.stopped = False                                  # systemd starts NetworkManager again
        net.go(25 * 60)
        state = f"round {n}: router {net.router}, password right {net.right_password}, set up {net.configured}, cable {net.cable}, phone {net.phone_here}"
        if net.cable or (net.router and net.right_password and net.configured):
            assert net.online, state
            assert net.wifi != HOTSPOT_ID, state             # and the hotspot is off
        elif not net.online:                                     # (a link that works outlives a changed password)
            net.hotspot_s, lines = 0.0, len(net.said)
            net.go(1200)
            assert net.hotspot_s > 700, f"{state}: hotspot only {net.hotspot_s:.0f} of 1200 s"
            assert len(net.said) - lines < 16, net.said[lines:]
