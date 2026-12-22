from types import SimpleNamespace

from ezcam.config import Config
from ezcam.firewall import apply_rules, render_rules


def _ports(text, proto):
    import re
    found = set()
    for m in re.finditer(rf"{proto} dport (\{{[^}}]*\}}|\d+) accept", text):
        found |= {int(p) for p in re.findall(r"\d+", m.group(1))}
    return found


def test_default_drop_and_basics():
    t = render_rules(Config(), hotspot=False)
    assert "policy drop;" in t and 'iif "lo" accept' in t and "ct state established,related accept" in t
    assert "icmp" in t and "ipv6-icmp" in t
    assert {80, 443} <= _ports(t, "tcp") and {5353, 68, 546} <= _ports(t, "udp")
    assert t.startswith("table inet ezcam\ndelete table inet ezcam\n")      # replaced in one go


def test_ports_follow_settings():
    plain = render_rules(Config(), hotspot=False)
    assert 8554 in _ports(plain, "tcp") and 8322 not in _ports(plain, "tcp")
    assert {8000, 8001, 8890, 8189} <= _ports(plain, "udp") and 8889 not in _ports(plain, "tcp")   # only the page asks there
    assert 22 not in _ports(plain, "tcp") and 67 not in _ports(plain, "udp")
    enc = render_rules(Config(stream_password="Pw-1234567890", stream_encryption=True), hotspot=False)
    assert 8322 in _ports(enc, "tcp") and 8554 not in _ports(enc, "tcp") and {8004, 8005} <= _ports(enc, "udp")
    rtsp_only = render_rules(Config(protocol="rtsp"), hotspot=False)
    assert 8890 not in _ports(rtsp_only, "udp")
    srt_only = render_rules(Config(protocol="srt"), hotspot=False)
    assert 8554 not in _ports(srt_only, "tcp") and 8890 in _ports(srt_only, "udp")
    ssh = render_rules(Config(ssh_enabled=True, ssh_password="longenough1"), hotspot=False)
    assert 22 in _ports(ssh, "tcp")
    hot = render_rules(Config(), hotspot=True)
    assert 67 in _ports(hot, "udp") and 53 in _ports(hot, "udp") and 53 in _ports(hot, "tcp")


def test_failed_render_keeps_old_rules(tmp_path):
    calls = []

    def run(args, **k):
        calls.append(args)
        return SimpleNamespace(returncode=1 if "-c" in args else 0, stdout="", stderr="syntax error")

    assert apply_rules("broken", run=run, path=tmp_path / "f.nft") is False
    assert calls == [["nft", "-c", "-f", str(tmp_path / "f.nft")]]          # checked, never loaded


def test_good_rules_are_checked_then_loaded(tmp_path):
    calls = []
    run = lambda args, **k: (calls.append(args), SimpleNamespace(returncode=0, stdout="", stderr=""))[1]
    assert apply_rules(render_rules(Config(), hotspot=False), run=run, path=tmp_path / "f.nft") is True
    assert calls == [["nft", "-c", "-f", str(tmp_path / "f.nft")], ["nft", "-f", str(tmp_path / "f.nft")]]
