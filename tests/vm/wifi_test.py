#!/usr/bin/env python3
"""Runs inside the test VM, as root: a pretend WiFi for the box, with a router and a phone.

The kernel's simulated radios (mac80211_hwsim) are real to Linux: one stays with the box, one goes
to a "router" and one to a "phone", each in a network of its own. So the box really joins, loses and
finds a WiFi through NetworkManager, whatever its name and password, and a phone really uses the
setup hotspot. The VM's network cable is pulled while that is tested, so its answers come at the end.

    wifi_test.py [names]      names: only joining, not the hotspot
"""
import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SLOW = int(os.environ.get("SLOW", "1"))
WORK = Path("/run/wifi-test")
failed = []
running = {}                                     # network namespace -> its programs


def sh(*cmd, timeout=60, data=None):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, input=data)
        return (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return "timed out"


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'} {name}{'' if ok else ': ' + str(detail)[:900]}", flush=True)
    if not ok:
        failed.append(name)


def wait(what, limit):
    t0 = time.monotonic()
    while time.monotonic() - t0 < limit:
        if what():
            return time.monotonic() - t0
        time.sleep(1)
    return None


def said(since):
    return sh("journalctl", "-t", "ezcam-event", "--since", f"@{since:.0f}", "-o", "cat", "--no-pager").splitlines()


def radios():
    """The box keeps the first radio; the others move into networks of their own."""
    sh("modprobe", "mac80211_hwsim", "radios=3")
    time.sleep(2)
    found = sorted((p.name for p in Path("/sys/class/net").iterdir() if (p / "phy80211").exists()),
                   key=lambda n: (Path("/sys/class/net") / n / "phy80211").resolve().name)
    if len(found) < 3:
        sys.exit(f"No pretend radios here: {found} {sh('modprobe', 'mac80211_hwsim', 'radios=3')}")
    for name, dev in (("router", found[1]), ("phone", found[2])):
        phy = (Path("/sys/class/net") / dev / "phy80211").resolve().name
        sh("nmcli", "device", "set", dev, "managed", "no")
        sh("ip", "netns", "add", name)
        sh("iw", "phy", phy, "set", "netns", "name", name)
        sh("ip", "netns", "exec", name, "ip", "link", "set", "lo", "up")
    return found


def inside(where, *cmd, **kw):
    return sh("ip", "netns", "exec", where, *cmd, **kw)


def start(where, *cmd):
    log = open(WORK / f"{where}-{Path(cmd[0]).name}.log", "ab")
    running.setdefault(where, []).append(subprocess.Popen(["ip", "netns", "exec", where, *cmd], stdout=log, stderr=log))


def end(where):
    for p in running.pop(where, []):
        p.terminate()
        p.wait()


def router(dev, name, password, wpa3=False):
    """The house's WiFi: an access point with DHCP."""
    end("router")
    ssid = name.encode().hex()
    keys = ('key_mgmt=SAE\n  proto=RSN\n  pairwise=CCMP\n  group=CCMP\n  ieee80211w=2\n  sae_password="%s"' % password if wpa3 else
            "key_mgmt=NONE" if not password else f"key_mgmt=WPA-PSK\n  proto=RSN\n  pairwise=CCMP\n  psk={psk(name, password)}")
    (WORK / "router.conf").write_text(f"ctrl_interface=/run/wifi-test/ctl-router\nnetwork={{\n  ssid={ssid}\n  mode=2\n  frequency=2437\n  {keys}\n}}\n")
    start("router", "wpa_supplicant", "-i", dev, "-c", str(WORK / "router.conf"))
    log = WORK / "router-wpa_supplicant.log"
    if wait(lambda: "AP-ENABLED" in log.read_text(errors="replace").rsplit("Successfully initialized", 1)[-1], 10 * SLOW) is None:
        print("     the pretend router did not start: " + (WORK / "router-wpa_supplicant.log").read_text(errors="replace")[-400:], flush=True)
    inside("router", "ip", "address", "replace", "10.77.0.1/24", "dev", dev)
    start("router", "dnsmasq", "--no-daemon", "--conf-file=/dev/null", "--port=0", f"--interface={dev}", "--dhcp-authoritative",
          f"--dhcp-leasefile={WORK}/leases", "--dhcp-range=10.77.0.50,10.77.0.99,1h")


def psk(name, password):
    """WPA2's key from name and password, worked out as the standard says (any characters)."""
    import hashlib
    return hashlib.pbkdf2_hmac("sha1", password.encode(), name.encode(), 4096, 32).hex()


def ask(path, data=None, host="127.0.0.1", where=None):
    if where:                                            # as a phone would, from its own network
        args = ["curl", "-sk", "-m", "20", "-o", "-", "-w", "\n%{http_code} %{redirect_url}", *(["-H", "Content-Type: application/json", "-d", json.dumps(data)] if data else []), f"http://{host}{path}"]
        return inside(where, *args) if Path("/usr/bin/curl").exists() else inside(where, "python3", "-c", CURL, f"http://{host}{path}", json.dumps(data) if data else "")
    req = urllib.request.Request(f"https://{host}{path}", data=None if data is None else json.dumps(data).encode(),
                                 headers={"Content-Type": "application/json"} if data is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=60, context=ssl._create_unverified_context()) as r:
            return r.read().decode()
    except urllib.error.HTTPError as e:
        return e.read().decode()


CURL = """
import sys, urllib.request, urllib.error
class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a): return None
o = urllib.request.build_opener(Stay)
r = urllib.request.Request(sys.argv[1], data=sys.argv[2].encode() or None, headers={"Content-Type": "application/json"})
try: a = o.open(r, timeout=20)
except urllib.error.HTTPError as e: a = e
print(a.read().decode(errors="replace")); print(a.status, a.headers.get("Location") or "")
"""


def on_wifi(dev, name=None):
    """An address from the router; with a name, also that it is this WiFi (iw writes odd letters as \\xNN)."""
    said_name = re.search(r"SSID: (.*)", sh("iw", "dev", dev, "link"))
    if name is not None and (said_name is None or said_name.group(1).encode("latin-1", "replace").decode("unicode_escape").encode("latin-1") != name.encode()):
        return False
    return "10.77.0." in sh("ip", "-4", "address", "show", "dev", dev)


def joins(dev, router_dev, name, password, wpa3=False):
    router(router_dev, name, password, wpa3)
    label = f"“{name}” with “{password}”{' (WPA3)' if wpa3 else ''}"
    answer = json.loads(ask("/api/settings", {"wifi_ssid": name, "wifi_password": password, "wifi_security": "wpa3" if wpa3 else "auto"}))
    took = wait(lambda: on_wifi(dev, name), 45 * SLOW) if answer.get("ok") else None
    check(f"the box joins {label}" + (f" after {took:.0f} s" if took else ""), took is not None,
          (answer, sh("nmcli", "-t", "device"), sh("journalctl", "-u", "NetworkManager", "-u", "wpa_supplicant", "-n", "12", "-o", "cat", "--no-pager")))
    return took is not None


def main():
    WORK.mkdir(exist_ok=True)
    box, router_dev, phone_dev = radios()
    nic = next(p.name for p in Path("/sys/class/net").iterdir() if (p / "device").exists() and not (p / "phy80211").exists())
    try:
        # Names and passwords as people have them, and worse.
        for name, password, wpa3 in (("Home", "hunter2222", False), ("Oat & Meal's 5G!", "pass word #1; \"x\" \\", False), ("12;34;", "grüße-aus-köln", False),
                                     ("Café 漢字 😀", " leading and trailing ", False), ("back\\slash;semi", "f" * 63, False), ("Newer", "short", True),
                                     ("Open House", "", False), ("Home", "hunter2222", False)):
            joins(box, router_dev, name, password, wpa3)
        if "names" in sys.argv:                          # only the names, passwords and kinds of WiFi
            return 1 if failed else 0
        status = json.loads(ask("/api/status"))
        check("the page names the WiFi", (status.get("wifi") or {}).get("ssid") == "Home" or status["network_label"].startswith("Wired"), status.get("network_label"))

        # The house's WiFi goes away (the cable is pulled first: with it the box is on a network).
        password = status["settings"]["hotspot_password"]
        t0 = time.time()
        sh("ip", "link", "set", nic, "down")
        time.sleep(5)
        end("router")
        took = wait(lambda: any("starting the EZCam-Setup hotspot" in x for x in said(t0)) and "ezcam-hotspot" in sh("nmcli", "-t", "device"), 200)
        check("no WiFi: the setup hotspot starts" + (f" after {took:.0f} s" if took else ""), took is not None and took > 60, said(t0))
        hotspot = took is not None

        # A phone joins it and gets the setup page by itself.
        (WORK / "phone.conf").write_text("ctrl_interface=/run/wifi-test/ctl-phone\nnetwork={\n  ssid=\"EZCam-Setup\"\n  key_mgmt=WPA-PSK\n"
                                         f"  psk={psk('EZCam-Setup', password)}\n}}\n")
        start("phone", "wpa_supplicant", "-i", phone_dev, "-c", str(WORK / "phone.conf"))
        took = wait(lambda: "Connected to" in inside("phone", "iw", "dev", phone_dev, "link"), 40 * SLOW)
        check("a phone joins the hotspot with the password the page showed", took is not None, (WORK / "phone-wpa_supplicant.log").read_text()[-600:])
        inside("phone", "ip", "address", "replace", "10.42.0.77/24", "dev", phone_dev)
        time.sleep(3)
        portal = ask("/generate_204", host="10.42.0.1", where="phone")
        check("the phone is led to the setup page", "302" in portal and "http://10.42.0.1/" in portal, portal)
        page = ask("/", host="10.42.0.1", where="phone")
        check("and gets it", "Connect to your WiFi" in page, page[-300:])
        others = ask("/api/setup-wifi", {"wifi_ssid": "Next door", "wifi_password": "short"}, host="10.42.0.1", where="phone")
        check("a hint for a password that can't work", "ok" in others, others)
        time.sleep(190)
        check("the hotspot stays while the phone is on it", "ezcam-hotspot" in sh("nmcli", "-t", "device"), said(t0))
        saved = ask("/api/setup-wifi", {"wifi_ssid": "Home", "wifi_password": "hunter2222"}, host="10.42.0.1", where="phone")
        check("the phone sets the WiFi, and the box wants to restart", '"ok": true' in saved.replace('":t', '": t') and "reboot" in sh("systemctl", "list-timers", "--all", "--no-pager") + sh("systemctl", "list-units", "run-*", "--all", "--no-pager"), saved)
        for unit in sh("systemctl", "list-units", "run-*.timer", "--all", "--no-legend", "--plain").splitlines():
            sh("systemctl", "stop", unit.split()[0])               # not now: this program would end with it
        end("phone")

        # Back to normal without any help: the WiFi returns, nobody is on the hotspot.
        router(router_dev, "Home", "hunter2222")
        took = wait(lambda: on_wifi(box), 400) if hotspot else None
        check("the WiFi is back: the box returns to it by itself" + (f" after {took:.0f} s" if took else ""), took is not None, said(t0))
        check("and says so", wait(lambda: any("Network connected" in x for x in said(t0)), 30) is not None, said(t0))
    finally:
        sh("ip", "link", "set", nic, "up")
        end("phone")
        end("router")
    print("FAILED: " + "; ".join(failed) if failed else "The pretend WiFi works in every way tried.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
