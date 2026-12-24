"""The setup-hotspot service's loop, with NetworkManager pretended."""
import pytest

from ezcam import netwatch
from ezcam.config import Config, to_text

LO = "lo:loopback:connected (externally):lo\n"
HOME = LO + "wlp1s0:wifi:connected:ezcam-wifi\n"
SEARCHING = LO + "wlp1s0:wifi:disconnected:\n"
HOTSPOT = LO + "wlp1s0:wifi:connected:ezcam-hotspot\n"
CABLE_OUT = LO + "enp2s0:ethernet:unavailable:\n"


class Box:
    def __init__(self):
        self.devices, self.t, self.runs, self.events = HOME, 1000.0, [], []

    def out(self, args):
        return self.devices if args[:1] == ["nmcli"] else ""

    def run(self, args, **kw):
        self.runs.append(args)

    def started_hotspot(self):
        return sum(1 for a in self.runs if a[:1] == ["nmcli"] and a[-2:] == ["up", "ezcam-hotspot"])


@pytest.fixture
def box(tmp_path, monkeypatch):
    b = Box()
    (tmp_path / "ezcam.conf").write_text(to_text(Config(wifi_ssid="Home", wifi_password="12345678")))
    monkeypatch.setattr(netwatch, "SAVED_CONFIG", tmp_path / "ezcam.conf")
    monkeypatch.setattr(netwatch, "own_hotspot_password", lambda cfg: None)
    monkeypatch.setattr(netwatch, "event", lambda text, level="info": b.events.append((text, level)))
    b.watch = netwatch.NetWatch(out=b.out, run=b.run, clock=lambda: b.t)
    return b


def passes(box, n, devices=None):
    if devices is not None:
        box.devices = devices
    for _ in range(n):
        box.watch.step()
        box.t += 5


def test_no_answer_from_networkmanager_is_not_a_lost_network(box):
    # A busy box: nmcli gave nothing for a while. The hotspot took the radio from a working link.
    passes(box, 2)
    passes(box, 40, "")
    passes(box, 1, HOME)
    assert box.started_hotspot() == 0
    assert [e for e, _ in box.events] == ["Network connected"]


def test_a_lost_network_brings_the_hotspot_after_a_while_and_back(box):
    passes(box, 2)
    passes(box, 17, SEARCHING)
    assert box.started_hotspot() == 0
    passes(box, 3)
    assert box.started_hotspot() == 1
    passes(box, 1, HOTSPOT)
    passes(box, 1, HOME)
    said = [e for e, _ in box.events]
    assert said[0] == "Network connected" and "Network connection lost" in said and said[-1] == "Network connected"


def test_a_box_without_wifi_says_so_once_and_leaves_it(box):
    # An unplugged cable on a box with no WiFi: a line on the timeline every 30 seconds, for ever.
    passes(box, 200, CABLE_OUT)
    assert box.started_hotspot() == 0
    assert len([e for e, _ in box.events if "no WiFi" in e]) == 1


def test_firewall_follows_the_hotspot(box):
    firewall = ["systemctl", "--no-block", "restart", "ezcam-firewall.service"]
    passes(box, 3)
    before = box.runs.count(firewall)
    passes(box, 3, HOTSPOT)
    assert box.runs.count(firewall) == before + 1
