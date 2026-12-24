import stat

from helpers import read

from ezcam.config import Config
from ezcam.network import (
    HotspotController,
    apply_network,
    count_stations,
    parse_connected,
    parse_hotspot_active,
    parse_wifi_status,
    render_hotspot_keyfile,
    render_wifi_keyfile,
    wifi_interface,
)


def recorder(calls):
    def run(args, **kw):
        calls.append(args)

        class R:
            returncode = 0
            stdout = ""

        return R()

    return run


def test_wifi_keyfile():
    k = render_wifi_keyfile(Config(wifi_ssid="Home", wifi_password="hunter22"))
    assert "id=ezcam-wifi" in k and "ssid=72;111;109;101;\n" in k and "psk=hunter22\n" in k
    assert "autoconnect-retries=0" in k and "key-mgmt=wpa-psk" in k and "mode=infrastructure" in k


def test_keyfile_escapes_awkward_values():
    k = render_wifi_keyfile(Config(wifi_ssid=" My Net ", wifi_password="back\\slash pw "))
    assert "ssid=32;77;121;32;78;101;116;32;\n" in k
    assert "psk=back\\\\slash pw\\s\n" in k


def test_open_network_has_no_security_section():
    assert "[wifi-security]" not in render_wifi_keyfile(Config(wifi_ssid="Cafe"))


def test_hotspot_keyfile():
    k = render_hotspot_keyfile(Config())
    assert "ssid=EZCam-Setup" in k and "psk=ezcamsetup" in k and "mode=ap" in k
    assert "address1=10.42.0.1/24" in k and "method=shared" in k and "autoconnect=false" in k


def test_apply_network_writes_0600_and_runs(tmp_path):
    calls = []
    apply_network(Config(wifi_ssid="Home", wifi_password="hunter22", wifi_country="GB", hostname="cam"),
                  run=recorder(calls), nm_dir=tmp_path)
    for name in ("ezcam-wifi.nmconnection", "ezcam-hotspot.nmconnection"):
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600
    assert ["hostnamectl", "set-hostname", "cam"] in calls
    assert ["iw", "reg", "set", "GB"] in calls
    assert ["nmcli", "connection", "reload"] in calls
    assert calls[-1] == ["nmcli", "--wait", "0", "connection", "up", "ezcam-wifi"]


def test_apply_network_no_ssid_removes_wifi(tmp_path):
    (tmp_path / "ezcam-wifi.nmconnection").write_text("old")
    calls = []
    apply_network(Config(), run=recorder(calls), nm_dir=tmp_path)
    assert not (tmp_path / "ezcam-wifi.nmconnection").exists()
    assert (tmp_path / "ezcam-hotspot.nmconnection").exists()
    assert not any("up" in c for c in calls)


DEVICES = "wlp1s0:wifi:connected:ezcam-wifi\nenp2s0:ethernet:unavailable:\nlo:loopback:connected (externally):lo\n"


def test_parse_connected():
    assert parse_connected(DEVICES)
    assert not parse_connected("wlp1s0:wifi:connected:ezcam-hotspot\nlo:loopback:connected (externally):lo\n")
    assert parse_connected("enp2s0:ethernet:connected:Wired connection 1\nwlp1s0:wifi:connected:ezcam-hotspot\n")
    assert not parse_connected("wlp1s0:wifi:connecting (configuring):ezcam-wifi\n")


def test_parse_hotspot_active():
    assert parse_hotspot_active("wlp1s0:wifi:connected:ezcam-hotspot\n")
    assert not parse_hotspot_active(DEVICES)


def test_wifi_interface():
    assert wifi_interface(DEVICES) == "wlp1s0"
    assert wifi_interface("lo:loopback:connected:lo\n") is None


def test_parse_wifi_status():
    assert parse_wifi_status("no:Other:40\nyes:Home:72\n") == {"ssid": "Home", "signal": 72}
    assert parse_wifi_status("yes:My\\:Net:55\n") == {"ssid": "My:Net", "signal": 55}
    assert parse_wifi_status("no:Other:40\n") is None


def test_count_stations():
    assert count_stations(read("iw_station_dump.txt")) == 2
    assert count_stations("") == 0


def test_hotspot_after_grace():
    h = HotspotController()
    assert h.decide(0, False, False, True, 0) == "none"
    assert h.decide(89, False, False, True, 0) == "none"
    assert h.decide(90, False, False, True, 0) == "start_hotspot"


def test_hotspot_immediately_without_wifi_config():
    assert HotspotController().decide(0, False, False, False, 0) == "start_hotspot"


def test_connected_stops_hotspot():
    assert HotspotController().decide(0, True, True, True, 0) == "stop_hotspot"


def test_connected_resets_grace():
    h = HotspotController()
    h.decide(0, False, False, True, 0)
    h.decide(80, True, False, True, 0)
    assert h.decide(160, False, False, True, 0) == "none"
    assert h.decide(170, False, False, True, 0) == "start_hotspot"


def test_retry_cycle():
    h = HotspotController()
    h.decide(0, False, False, True, 0)
    assert h.decide(90, False, False, True, 0) == "start_hotspot"
    assert h.decide(200, False, True, True, 0) == "none"
    assert h.decide(270, False, True, True, 0) == "stop_hotspot"
    assert h.decide(300, False, False, True, 0) == "none"
    assert h.decide(315, False, False, True, 0) == "start_hotspot"


def test_never_drop_hotspot_with_client():
    h = HotspotController()
    h.decide(0, False, False, True, 0)
    h.decide(90, False, False, True, 0)
    assert h.decide(270, False, True, True, 1) == "none"
    assert h.decide(1090, False, True, True, 1) == "none"
    # once the phone leaves, wait a full period before trying WiFi again
    assert h.decide(1100, False, True, True, 0) == "none"
    assert h.decide(1280, False, True, True, 0) == "stop_hotspot"


def test_no_wifi_config_never_cycles():
    h = HotspotController()
    assert h.decide(0, False, False, False, 0) == "start_hotspot"
    assert h.decide(10_000, False, True, False, 0) == "none"


def test_failed_hotspot_start_is_retried_slowly():
    h = HotspotController()
    assert h.decide(0, False, False, False, 0) == "start_hotspot"
    assert h.decide(5, False, False, False, 0) == "none"
    assert h.decide(30, False, False, False, 0) == "start_hotspot"


def test_apply_network_skips_nmcli_when_networkmanager_not_running(tmp_path):
    calls = []

    def run(args, **kw):
        calls.append(args)

        class R:
            returncode = 3 if args[:2] == ["systemctl", "is-active"] else 0
            stdout = ""

        return R()

    apply_network(Config(wifi_ssid="Home", wifi_password="hunter22"), run=run, nm_dir=tmp_path)
    assert not any(c[0] == "nmcli" for c in calls)
    assert (tmp_path / "ezcam-wifi.nmconnection").exists()
    assert ["hostnamectl", "set-hostname", "ezcam"] in calls


def test_hotspot_dropped_by_new_config_gives_wifi_a_full_try():
    h = HotspotController()
    h.decide(0, False, False, True, 0)
    assert h.decide(90, False, False, True, 0) == "start_hotspot"
    assert h.decide(145, False, True, True, 0) == "none"
    # a new config switched the radio to WiFi; give it the full try window
    assert h.decide(150, False, False, True, 0) == "none"
    assert h.decide(190, False, False, True, 0) == "none"
    assert h.decide(195, False, False, True, 0) == "start_hotspot"


def test_hostname_change_does_not_reactivate_wifi(tmp_path):
    cfg = Config(wifi_ssid="Home", wifi_password="hunter22")
    apply_network(cfg, run=recorder([]), nm_dir=tmp_path)
    calls = []
    apply_network(Config(wifi_ssid="Home", wifi_password="hunter22", hostname="cam2"),
                  run=recorder(calls), nm_dir=tmp_path)
    assert ["hostnamectl", "set-hostname", "cam2"] in calls and ["nmcli", "connection", "reload"] in calls
    assert not any(c[:1] == ["nmcli"] and "up" in c for c in calls)


def test_wifi_change_reactivates_wifi(tmp_path):
    apply_network(Config(wifi_ssid="Home", wifi_password="hunter22"), run=recorder([]), nm_dir=tmp_path)
    calls = []
    apply_network(Config(wifi_ssid="Home", wifi_password="newpass99"), run=recorder(calls), nm_dir=tmp_path)
    assert calls[-1] == ["nmcli", "--wait", "0", "connection", "up", "ezcam-wifi"]


def test_sync_connections_reloads_and_connects_idle_wifi():
    from ezcam.network import sync_connections

    calls = []
    sync_connections("wlp1s0:wifi:disconnected:\nlo:loopback:connected (externally):lo\n", True, run=recorder(calls))
    assert calls == [["nmcli", "connection", "reload"], ["nmcli", "--wait", "0", "connection", "up", "ezcam-wifi"]]


def test_sync_connections_leaves_a_working_link_alone():
    from ezcam.network import sync_connections

    for devices in (DEVICES, "wlp1s0:wifi:connecting (configuring):ezcam-wifi\n"):
        calls = []
        sync_connections(devices, True, run=recorder(calls))
        assert calls == [["nmcli", "connection", "reload"]]
    calls = []
    sync_connections("wlp1s0:wifi:disconnected:\n", False, run=recorder(calls))
    assert calls == [["nmcli", "connection", "reload"]]


# ---------- timeline ----------

def test_link_event_only_on_a_change():
    from ezcam.netwatch import link_event

    assert link_event(None, True) == ("Network connected", "info")
    assert link_event(None, False) is None            # nothing to report at start-up
    assert link_event(True, True) is None and link_event(False, False) is None
    assert link_event(True, False) == ("Network connection lost", "warning")
    assert link_event(False, True) == ("Network connected", "info")


def test_wired_connection_is_found():
    from ezcam.network import parse_wired

    text = ("wlp1s0:wifi:connected:ezcam-wifi\n"
            "enp2s0:ethernet:connected:Wired connection 1\n"
            "lo:loopback:connected (externally):lo\n")
    assert parse_wired(text) == {"name": "Wired connection 1"}
    assert parse_wired("enp2s0:ethernet:unavailable:\nwlp1s0:wifi:connected:ezcam-wifi\n") is None


def test_wifi_band_choice():
    assert "band=a\n" in render_wifi_keyfile(Config(wifi_ssid="Home", wifi_band="5"))
    assert "band=bg\n" in render_wifi_keyfile(Config(wifi_ssid="Home", wifi_band="2.4"))
    assert "band=" not in render_wifi_keyfile(Config(wifi_ssid="Home"))


# ---------- WPA3 (v0.2.5) ----------

def test_wpa3_uses_sae_and_allows_any_password_length():
    from ezcam.config import Config, parse
    from ezcam.network import render_wifi_keyfile
    assert "key-mgmt=wpa-psk" in render_wifi_keyfile(Config(wifi_ssid="Home", wifi_password="longenough"))
    k = render_wifi_keyfile(Config(wifi_ssid="Home", wifi_password="hi", wifi_security="wpa3"))
    assert "key-mgmt=sae\n" in k and "psk=hi\n" in k
    assert parse("wifi_ssid = Home\nwifi_security = WPA3\nwifi_password = hi\n").warnings == []    # no 8-63 rule for WPA3
    assert any("8-63" in w for w in parse("wifi_ssid = Home\nwifi_password = hi\n").warnings)   # WPA2 still warns
    assert parse("wifi_security = wep\n").config.wifi_security == "auto"


def test_wifi_security_reconnects_the_wifi():
    from ezcam.apply import NETWORK_KEYS, disruption
    assert "wifi_security" in NETWORK_KEYS and disruption("wifi_security").startswith("Saving this reconnects")


# ---------- each box's own setup-hotspot password (v0.2.6) ----------

from ezcam.config import EASY_ALPHABET, make_password  # noqa: E402
from ezcam.network import hotspot_password, make_hotspot_password  # noqa: E402


def test_a_box_makes_its_own_hotspot_password_once(tmp_path):
    f = tmp_path / "hotspot-password"
    assert hotspot_password(Config(), f) == "ezcamsetup" and not f.exists()      # none yet: the shared one
    pw = make_hotspot_password(Config(), f)
    assert len(pw) == 10 and set(pw) <= set(EASY_ALPHABET) and f.read_text().strip() == pw
    assert oct(f.stat().st_mode)[-3:] == "640"
    assert hotspot_password(Config(), f) == pw                       # kept on the next start
    assert hotspot_password(Config(setup_hotspot_password="MyOwnPass1"), f) == "MyOwnPass1"   # a setting wins
    assert "psk=" + pw in render_hotspot_keyfile(Config(), pw)


def test_make_password_uses_no_look_alikes():
    for _ in range(50):
        pw = make_password(20)
        assert len(pw) == 20 and not set(pw) & set("0O1lI")


# ---------- v0.3.0 bug hunt ----------

def test_any_wifi_name_is_written_so_networkmanager_reads_it_back():
    # As text, NetworkManager reads "12;34;" as two bytes and drops backslashes before semicolons.
    from ezcam.network import render_wifi_keyfile
    for name in ("Home", "12;34;", "a\\;b", " lead and trail ", "Café 漢字 😀", "tab\there"):
        line = next(l for l in render_wifi_keyfile(Config(wifi_ssid=name)).splitlines() if l.startswith("ssid="))
        numbers = line.removeprefix("ssid=").rstrip(";").split(";")
        assert bytes(int(n) for n in numbers).decode() == name


def test_nmcli_lines_with_colons_and_backslashes():
    from ezcam.network import _split_terse
    assert _split_terse(r"yes:My\:WiFi:80") == ["yes", "My:WiFi", "80"]
    assert _split_terse(r"yes:ends in backslash\\:80") == ["yes", "ends in backslash\\", "80"]
    assert _split_terse(r"a\\\:b::") == ["a\\:b", "", ""]


def test_a_phone_that_stays_on_the_hotspot_does_not_keep_the_box_offline():
    # Phones rejoin networks they know: after a power cut one sat on the hotspot, and the box never looked for the router again.
    for configured in (True, False):
        c = HotspotController()
        c.decide(0, False, False, configured, 0)
        c.decide(100, False, False, configured, 0)
        c.decide(105, False, True, configured, 0)
        assert all(c.decide(t, False, True, configured, 1) == "none" for t in range(110, 1000, 5))     # 15 minutes in peace
        # Without a WiFi to try there is no reason to send anybody away.
        assert c.decide(1015, False, True, configured, 1) == ("stop_hotspot" if configured else "none")
        if configured:
            assert c.decide(1020, False, False, True, 0) == "none"                                   # looks for the WiFi,
            assert c.decide(1070, False, False, True, 0) == "start_hotspot"                          # and comes back
            assert c.decide(1080, False, True, True, 1) == "none"                                    # for another 15 minutes
            assert c.decide(1900, False, True, True, 1) == "none"
