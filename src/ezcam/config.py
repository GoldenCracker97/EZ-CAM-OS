"""Parse, validate and render ezcam.conf.

A config file must never stop the box from working: anything invalid falls
back to its default and produces a warning instead.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from pathlib import Path

from .state import write_bytes_atomic


@dataclass(frozen=True)
class Config:
    wifi_ssid: str = ""
    wifi_password: str = ""
    wifi_country: str = "US"
    wifi_security: str = "auto"  # auto (WPA2, and WPA2/WPA3 mixed networks) or wpa3 (WPA3-only networks)
    wifi_band: str = "auto"  # auto, 2.4 or 5 (GHz): force one band, e.g. 5 GHz for speed or 2.4 for range
    hostname: str = "ezcam"
    video_bitrate_mbps: int = 12
    audio_delay_ms: int = 0
    mic_gain_db: int = 0  # -20 to +20 dB, changed live
    mic_muted: bool = False  # changed live
    recording: bool = True  # keep the stream on the box's drive as a backup
    recording_mode: str = "streaming"  # streaming: while Streamlabs or OBS is connected; always
    recording_keep_hours: int = 8  # oldest recordings are deleted after this
    recording_file_minutes: int = 240  # each recording file covers this long (a new one also starts at each stream restart)
    recording_max_gb: int = 0  # 0: no cap other than keeping a tenth of the partition free
    twitch_mode: str = "off"  # straight to Twitch: off, manual, backup or always
    twitch_stream_key: str = ""  # never shown on the page
    twitch_server: str = "rtmps://live.twitch.tv/app"
    twitch_bitrate_mbps: int = 6
    twitch_backup_minutes: int = 10  # backup stops after this long
    pip_camera: str = ""  # a second camera in a corner: its name, or empty for none
    pip_corner: str = "bottom-right"
    pip_size_pct: int = 25  # its width, as a share of the picture's
    logo_enabled: bool = False  # the logo uploaded on the page, in a corner
    logo_corner: str = "top-right"
    logo_size_pct: int = 12
    brb_enabled: bool = False  # a Be right back button on the Live tab
    protocol: str = "both"  # what viewers can use: both, rtsp or srt
    srt_latency_ms: int = 300  # time SRT has to resend lost packets; more rides out longer WiFi dips
    video_codec: str = "h264"  # h264, or hevc (H.265): a better picture at the same bitrate  # holds the sound back to line it up with the picture
    camera: str = "auto"
    mic: str = "auto"  # auto, none, or a microphone name
    framerate: int | None = None  # None means auto
    setup_hotspot_password: str = ""   # empty: the box's own, made at first start (network.hotspot_password)
    web_password: str = ""
    stream_password: str = ""
    stream_encryption: bool = False
    theme: str = "default"  # the look of the status page, one of THEMES
    ssh_enabled: bool = False
    ssh_password: str = ""
    live_detection: str = "off"  # how the box learns you're live: off, twitch or streamlabs
    twitch_channel: str = ""  # the Twitch channel to check (live_detection = twitch)
    twitch_client_id: str = ""  # from a free app at dev.twitch.tv
    twitch_client_secret: str = ""  # never shown on the page
    streamlabs_token: str = ""  # Streamlabs Settings > Remote Control; never shown on the page
    streamlabs_address: str = ""  # Streamlabs' computer; empty = the computer watching the stream
    live_record_only: bool = True  # while detection works: record only while you're live
    live_badge: bool = True  # a LIVE badge with a timer on every page
    live_confirm: bool = True  # ask "You're live. Are you sure?" before anything that disrupts the stream
    live_backup_guard: bool = True  # the Twitch backup only takes over if you were live
    live_keep_days: int = 7  # recordings made while live are kept this many days
    update_url: str = ""  # for testing: another server speaking the GitHub releases API
    test_camera: bool = False  # for testing: load the kernel's virtual test camera


# The looks the status page can have (style.css has the colours), with the name shown in its settings.
THEMES = {
    "default": "Default (light or dark, like your device)",
    "christmas": "Christmas",
    "purple-green": "Purple and green",
    "orange-black": "Orange and black",
}


@dataclass
class ParseResult:
    config: Config
    warnings: list[str] = field(default_factory=list)
    # The settings the file actually fills in (a value, understood). A settings stick changes only
    # these; empty or commented-out lines leave the box's own setting as it is.
    present: set[str] = field(default_factory=set)


KEYS = [f.name for f in fields(Config)]
# What the status page may never change, whoever asks: SSH, and the settings for testing.
OWNER_ONLY_KEYS = {"ssh_enabled", "ssh_password", "update_url", "test_camera"}
STICK_ONLY_KEYS = {"remove_web_password"}     # instructions for the box, not settings it keeps
VERBATIM_KEYS = {
    "wifi_ssid",
    "wifi_password",
    "setup_hotspot_password",
    "web_password",
    "stream_password",
    "ssh_password",
    "twitch_client_secret",
    "streamlabs_token",
}
_HOSTNAME_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
_INLINE_COMMENT_RE = re.compile(r"\s+#.*$")
# The stream server (MediaMTX) only takes these in a password.
STREAM_PASSWORD_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789!$()*+.;<=>[]^_-,@#&")


EASY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"   # no look-alikes (0 O 1 l I)
OLD_HOTSPOT_DEFAULT = "ezcamsetup"    # what every box used before v0.2.6


def make_password(n: int = 10) -> str:
    import secrets
    return "".join(secrets.choice(EASY_ALPHABET) for _ in range(n))


def stream_password_problem(v: str) -> str | None:
    """What is wrong with a stream password, in plain words, or None."""
    if " " in v:
        return "Spaces can't be used in the stream password"
    bad = next((c for c in v if c not in STREAM_PASSWORD_CHARS), None)
    if bad is not None:
        return f"The character “{bad}” can't be used in the stream password"
    if not 8 <= len(v) <= 64:
        return "The stream password needs at least 8 characters (64 at most)"
    return None
_QUOTED_RE = re.compile(r'^"(.*)"\s*(#.*)?$')
_TRUE = {"true", "yes", "on", "1"}
_FALSE = {"false", "no", "off", "0"}


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1]
    return value


def _wifi_password_length_ok(pw: str) -> bool:
    return 8 <= len(pw.encode()) <= 63               # WiFi counts bytes: an "ä" is two


def _valid_wifi_password(pw: str) -> bool:
    if pw == "":
        return True
    if len(pw) == 64 and all(c in "0123456789abcdefABCDEF" for c in pw):
        return True
    return _wifi_password_length_ok(pw)


def split_lines(text: str) -> list[str]:
    """The lines of a settings file. Not str.splitlines(), which also breaks at characters that can
    stand inside a password or a WiFi name."""
    return re.split(r"\r\n|\r|\n", text)


def _whole(v: str, low: int, high: int) -> int | None:
    """A whole number from low to high, or None. (Very long ones make int() itself fail.)"""
    n = int(v) if v.isascii() and v.isdigit() and len(v) <= 9 else None
    return n if n is not None and low <= n <= high else None


def parse(text: str, box: Config | None = None) -> ParseResult:
    """box: what the box has already, when `text` is from a settings stick, which changes only what
    it fills in."""
    raw: dict[str, str] = {}
    warnings: list[str] = []
    for n, line in enumerate(split_lines(text), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in stripped:
            warnings.append(f"line {n} not understood (expected 'name = value')")
            continue
        key, value = stripped.split("=", 1)
        key = key.strip().lower()
        if key not in KEYS and key not in STICK_ONLY_KEYS:
            warnings.append(f"Unknown setting '{key}' on line {n} was ignored")
            continue
        if key in VERBATIM_KEYS:
            value = _unquote(value.strip())
        elif m := _QUOTED_RE.match(value.strip()):
            value = m.group(1)  # a quoted value is taken whole, "#" included
        else:
            value = _unquote(_INLINE_COMMENT_RE.sub("", value).strip())
        if key in raw:
            warnings.append(f"{key} is set more than once; using the last one (line {n})")
        raw[key] = value

    values: dict[str, object] = {}
    defaults = Config()

    def bad(key: str, why: str) -> None:
        warnings.append(f"{key}: {why}; " + ("the box keeps the setting it has" if box else
                                             f"using default '{_render_value(key, getattr(defaults, key))}'"))

    ssid = raw.get("wifi_ssid", "")
    values["wifi_ssid"] = ssid
    if not ssid and box and box.wifi_ssid:
        pass                                         # the box has its WiFi already
    elif not ssid:
        warnings.append("wifi_ssid is not set; the box will start the EZCam-Setup hotspot")
    elif len(ssid.encode()) > 32:
        warnings.append("wifi_ssid is longer than 32 bytes; WiFi may not connect")

    if "wifi_password" in raw:
        pw = raw["wifi_password"]
        values["wifi_password"] = pw
        wpa3 = (raw.get("wifi_security") or (box.wifi_security if box else "")).strip().lower() == "wpa3"
        if not wpa3 and not _valid_wifi_password(pw):
            warnings.append("wifi_password should be 8-63 characters; WiFi may not connect")

    if "wifi_country" in raw:
        v = raw["wifi_country"]
        if len(v) == 2 and v.isascii() and v.isalpha():
            values["wifi_country"] = v.upper()
        else:
            bad("wifi_country", "must be a 2-letter country code")

    if "wifi_band" in raw:
        v = raw["wifi_band"].strip().lower().replace(" ", "").removesuffix("ghz")
        if v in ("auto", "2.4", "5"):
            values["wifi_band"] = v
        else:
            bad("wifi_band", "must be auto, 2.4 or 5")

    if "hostname" in raw:
        v = raw["hostname"].lower()
        if _HOSTNAME_RE.match(v):
            values["hostname"] = v
        else:
            bad("hostname", "may only use letters, numbers and dashes")

    if "video_bitrate_mbps" in raw:
        try:
            v = float(raw["video_bitrate_mbps"])
        except ValueError:
            v = -1
        if 1 <= v <= 50:
            values["video_bitrate_mbps"] = int(round(v))
        else:
            bad("video_bitrate_mbps", "must be a number from 1 to 50")

    if "audio_delay_ms" in raw:
        ms = _whole(raw["audio_delay_ms"], 0, 2000)
        if ms is not None:
            values["audio_delay_ms"] = ms
        else:
            bad("audio_delay_ms", "must be a whole number of milliseconds from 0 to 2000")

    if "mic_gain_db" in raw:
        v = raw["mic_gain_db"].strip()
        if re.fullmatch(r"[+-]?\d{1,2}", v) and -20 <= int(v) <= 20:
            values["mic_gain_db"] = int(v)
        else:
            bad("mic_gain_db", "must be a whole number of dB from -20 to 20")
    if "mic_muted" in raw:
        v = raw["mic_muted"].lower()
        if v in _TRUE | _FALSE:
            values["mic_muted"] = v in _TRUE
        else:
            bad("mic_muted", "must be true or false")

    if "recording" in raw:
        v = raw["recording"].lower()
        if v in _TRUE | _FALSE:
            values["recording"] = v in _TRUE
        else:
            bad("recording", "must be true or false")
    if "recording_mode" in raw:
        v = raw["recording_mode"].strip().lower()
        if v in ("streaming", "always"):
            values["recording_mode"] = v
        else:
            bad("recording_mode", "must be streaming or always")
    for key, low, high, unit in (("recording_keep_hours", 1, 168, "hours"), ("recording_file_minutes", 1, 240, "minutes"),
                                 ("recording_max_gb", 0, 2000, "GB")):
        if key in raw:
            number = _whole(raw[key], low, high)
            if number is not None:
                values[key] = number
            else:
                bad(key, f"must be a whole number of {unit} from {low} to {high}")

    if "twitch_mode" in raw:
        v = raw["twitch_mode"].strip().lower()
        if v in ("off", "manual", "backup", "always"):
            values["twitch_mode"] = v
        else:
            bad("twitch_mode", "must be off, manual, backup or always")
    if "twitch_stream_key" in raw:
        v = raw["twitch_stream_key"]
        if re.fullmatch(r"[A-Za-z0-9_.?=&-]{0,200}", v):
            values["twitch_stream_key"] = v
        else:
            bad("twitch_stream_key", "has characters a Twitch stream key never has")
    if raw.get("twitch_server"):
        v = raw["twitch_server"].strip()
        if re.fullmatch(r"rtmps?://[A-Za-z0-9.:/_-]+", v):
            values["twitch_server"] = v
        else:
            bad("twitch_server", "must start with rtmp:// or rtmps://")
    for key, low, high, unit in (("twitch_bitrate_mbps", 1, 10, "Mbps"), ("twitch_backup_minutes", 1, 120, "minutes")):
        if key in raw:
            number = _whole(raw[key], low, high)
            if number is not None:
                values[key] = number
            else:
                bad(key, f"must be a whole number of {unit} from {low} to {high}")

    if "pip_camera" in raw:
        values["pip_camera"] = raw["pip_camera"].strip()
    for key in ("pip_corner", "logo_corner"):
        if key in raw:
            v = raw[key].strip().lower().replace(" ", "-")
            if v in ("top-left", "top-right", "bottom-left", "bottom-right"):
                values[key] = v
            else:
                bad(key, "must be top-left, top-right, bottom-left or bottom-right")
    for key, low, high in (("pip_size_pct", 10, 50), ("logo_size_pct", 3, 40)):
        if key in raw:
            number = _whole(raw[key], low, high)
            if number is not None:
                values[key] = number
            else:
                bad(key, f"must be a whole number (percent) from {low} to {high}")
    for key in ("logo_enabled", "brb_enabled"):
        if key in raw:
            v = raw[key].lower()
            if v in _TRUE | _FALSE:
                values[key] = v in _TRUE
            else:
                bad(key, "must be true or false")

    if "protocol" in raw:
        v = raw["protocol"].strip().lower()
        v = {"both": "both", "rtsp and srt": "both", "srt and rtsp": "both", "rtsp": "rtsp", "srt": "srt"}.get(v)
        if v:
            values["protocol"] = v
        else:
            bad("protocol", "must be both, rtsp or srt")

    if "srt_latency_ms" in raw:
        ms = _whole(raw["srt_latency_ms"], 120, 2000)
        if ms is not None:
            values["srt_latency_ms"] = ms
        else:
            bad("srt_latency_ms", "must be a whole number of milliseconds from 120 to 2000")

    if "video_codec" in raw:
        v = raw["video_codec"].strip().lower().replace(".", "")
        v = {"h264": "h264", "avc": "h264", "hevc": "hevc", "h265": "hevc"}.get(v)
        if v:
            values["video_codec"] = v
        else:
            bad("video_codec", "must be h264 or hevc")

    if "camera" in raw:
        v = raw["camera"]
        if not v:
            bad("camera", "is empty")
        else:
            values["camera"] = "auto" if v.lower() == "auto" else v

    if "mic" in raw:
        v = raw["mic"]
        if not v:
            bad("mic", "is empty")
        else:
            values["mic"] = v.lower() if v.lower() in ("auto", "none") else v

    if "theme" in raw:
        v = "-".join(raw["theme"].lower().replace("_", " ").replace("-", " ").split())
        if v in THEMES:
            values["theme"] = v
        else:
            bad("theme", "must be one of " + ", ".join(THEMES))

    if "live_detection" in raw:
        v = raw["live_detection"].strip().lower()
        if v in ("off", "twitch", "streamlabs"):
            values["live_detection"] = v
        else:
            bad("live_detection", "must be off, twitch or streamlabs")
    for key, pattern, why in (("twitch_channel", r"[A-Za-z0-9_]{0,25}", "must be a Twitch channel name (letters, numbers, _)"),
                              ("twitch_client_id", r"[A-Za-z0-9]{0,64}", "must be the Client ID from dev.twitch.tv"),
                              ("twitch_client_secret", r"[A-Za-z0-9]{0,64}", "must be the Client Secret from dev.twitch.tv"),
                              ("streamlabs_token", r"[A-Za-z0-9._-]{0,200}", "must be the token from Streamlabs' Remote Control"),
                              ("streamlabs_address", r"[A-Za-z0-9.:-]{0,253}", "must be a computer name or IP address")):
        if key in raw:
            v = raw[key].strip()
            if re.fullmatch(pattern, v):
                values[key] = v
            else:
                bad(key, why)
    for key in ("live_record_only", "live_badge", "live_confirm", "live_backup_guard"):
        if key in raw:
            v = raw[key].lower()
            if v in _TRUE | _FALSE:
                values[key] = v in _TRUE
            else:
                bad(key, "must be true or false")
    if "live_keep_days" in raw:
        days = _whole(raw["live_keep_days"], 1, 90)
        if days is not None:
            values["live_keep_days"] = days
        else:
            bad("live_keep_days", "must be a whole number of days from 1 to 90")

    if "wifi_security" in raw:
        v = raw["wifi_security"].strip().lower()
        if v in ("auto", "wpa3"):
            values["wifi_security"] = v
        else:
            bad("wifi_security", "must be auto or wpa3")

    if "framerate" in raw:
        v = raw["framerate"]
        if v.lower() == "auto":
            values["framerate"] = None
        elif _whole(v, 1, 60) is not None:
            values["framerate"] = _whole(v, 1, 60)
        else:
            bad("framerate", "must be 'auto' or a number from 1 to 60")

    if "setup_hotspot_password" in raw:
        v = raw["setup_hotspot_password"]
        if v == "" or _wifi_password_length_ok(v):  # empty: the box's own (made after its first settings)
            values["setup_hotspot_password"] = v
        else:
            bad("setup_hotspot_password", "must be 8-63 characters")

    if "web_password" in raw:
        values["web_password"] = raw["web_password"]

    if raw.get("stream_password"):
        v = raw["stream_password"]
        wrong = stream_password_problem(v)
        if wrong is None:
            values["stream_password"] = v
        else:
            warnings.append(f"{wrong}; " + ("the stream keeps the password it has" if box and box.stream_password else
                                            "it was ignored, so the stream has NO password"))

    if "stream_encryption" in raw:
        v = raw["stream_encryption"].lower()
        if v in _TRUE:
            values["stream_encryption"] = True
        elif v in _FALSE:
            values["stream_encryption"] = False
        else:
            bad("stream_encryption", "must be true or false")

    if "ssh_password" in raw:
        values["ssh_password"] = raw["ssh_password"]

    if "ssh_enabled" in raw:
        v = raw["ssh_enabled"].lower()
        if v in _TRUE:
            values["ssh_enabled"] = True
        elif v in _FALSE:
            values["ssh_enabled"] = False
        else:
            bad("ssh_enabled", "must be true or false")

    if "test_camera" in raw:
        v = raw["test_camera"].lower()
        if v in _TRUE | _FALSE:
            values["test_camera"] = v in _TRUE
        else:
            bad("test_camera", "must be true or false")

    if raw.get("update_url"):
        v = raw["update_url"]
        if re.match(r"^https?://[^\s]+$", v):
            values["update_url"] = v
        else:
            bad("update_url", "must start with http:// or https://")

    if values.get("ssh_enabled") and len(str(values.get("ssh_password") or (box.ssh_password if box else ""))) < 8:
        warnings.append("ssh_password must be at least 8 characters to enable SSH; SSH stays off")
        values["ssh_enabled"] = False

    present = {k for k in values if raw.get(k, "") != ""}
    # remove_web_password = yes: a forgotten page password can be cleared from a stick.
    remove = raw.get("remove_web_password", "").strip().lower()
    if remove in ("yes", "true"):
        values["web_password"] = ""
        present.add("web_password")
    elif remove not in ("", "no", "false"):
        warnings.append("remove_web_password: must be yes or no; the page password was kept")
    return ParseResult(Config(**values), warnings, present)


def read_text_file(path: Path) -> str:
    data = Path(path).read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):  # UTF-16 ("Unicode" in old Notepad)
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _render_value(key: str, value: object) -> str:
    if key == "framerate":
        return "auto" if value is None else str(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    s = str(value)
    if s and (s != s.strip() or s.startswith('"')):
        return f'"{s}"'
    if key not in VERBATIM_KEYS and "#" in s:  # would otherwise be read back as a comment
        return f'"{s}"'
    return s


def to_text(cfg: Config) -> str:
    v = {k: _render_value(k, getattr(cfg, k)) for k in KEYS}

    def line(key: str) -> str:
        return f"{key} = {v[key]}".rstrip() if not v[key] else f"{key} = {v[key]}"

    return (
        "# EZ-CAM-OS settings. Save this file as ezcam.conf on any USB stick.\n"
        "# Passwords and the WiFi name are used exactly as written.\n"
        "\n"
        "# Required\n"
        f"{line('wifi_ssid')}\n"
        f"{line('wifi_password')}\n"
        "\n"
        "# Optional (defaults shown)\n"
        f"{line('wifi_country')}\n"
        "# auto (WPA2, or WPA2/WPA3 mixed: most networks) or wpa3 (WPA3-only networks; any password length)\n"
        f"{line('wifi_security')}\n"
        "# auto, 2.4 or 5 (GHz): auto lets the box pick; 5 is faster, 2.4 reaches further\n"
        f"{line('wifi_band')}\n"
        f"{line('hostname')}\n"
        f"{line('video_bitrate_mbps')}\n"
        "# h264, or hevc (H.265): a better picture at the same bitrate; Streamlabs or OBS must be able to play it\n"
        f"{line('video_codec')}\n"
        "# auto = Cam Link if present, else first webcam;\n"
        "# or a camera name as shown on the status page\n"
        f"{line('camera')}\n"
        "# auto = USB mic if present, else the webcam's mic; none = silent;\n"
        "# or a microphone name as shown on the status page\n"
        f"{line('mic')}\n"
        "# microphone gain in dB (-20 to 20) and mute: both change live, without a restart\n"
        f"{line('mic_gain_db')}\n"
        f"{line('mic_muted')}\n"
        "# auto = use whatever the camera reports\n"
        f"{line('framerate')}\n"
        "# holds the sound back by this many milliseconds (0 to 2000) when it is ahead of the picture\n"
        f"{line('audio_delay_ms')}\n"
        "# the setup hotspot's password; empty = this box's own (written on the stick and the status page)\n"
        f"{line('setup_hotspot_password')}\n"
        "# empty = no password on the status page\n"
        f"{line('web_password')}\n"
        "# empty = anyone on your network can watch the stream;\n"
        "# 8 to 64 letters, numbers and symbols, no spaces (the viewer user name is ezcam)\n"
        f"{line('stream_password')}\n"
        "# backup recording on the box's drive: true or false\n"
        f"{line('recording')}\n"
        "# streaming = while Streamlabs or OBS is connected, and 5 minutes longer (spares the drive); always\n"
        f"{line('recording_mode')}\n"
        "# hours to keep (1 to 168), minutes per file (1 to 240), space cap in GB (0 = none)\n"
        f"{line('recording_keep_hours')}\n"
        f"{line('recording_file_minutes')}\n"
        f"{line('recording_max_gb')}\n"
        "# a second camera in a corner (its name; empty = none), where (top-left, top-right, bottom-left,\n"
        "# bottom-right) and how wide (10 to 50 percent of the picture)\n"
        f"{line('pip_camera')}\n"
        f"{line('pip_corner')}\n"
        f"{line('pip_size_pct')}\n"
        "# the logo uploaded on the status page, in a corner, 3 to 40 percent wide\n"
        f"{line('logo_enabled')}\n"
        f"{line('logo_corner')}\n"
        f"{line('logo_size_pct')}\n"
        "# a Be right back button on the Live tab (switches to a card without restarting the stream)\n"
        f"{line('brb_enabled')}\n"
        "# straight to Twitch from the box: off, manual (button on the page), backup (when Streamlabs or OBS\n"
        "# drops out after streaming a while, for twitch_backup_minutes at most) or always\n"
        f"{line('twitch_mode')}\n"
        f"{line('twitch_stream_key')}\n"
        f"{line('twitch_server')}\n"
        f"{line('twitch_bitrate_mbps')}\n"
        f"{line('twitch_backup_minutes')}\n"
        "# what Streamlabs or OBS can use: both, rtsp or srt (the other port is then closed)\n"
        f"{line('protocol')}\n"
        "# SRT: how long lost packets may be resent, 120 to 2000 ms; raise it if SRT viewers lose packets\n"
        f"{line('srt_latency_ms')}\n"
        "# true = encrypt the stream on your network (the address changes to rtsps://...:8322)\n"
        f"{line('stream_encryption')}\n"
        "# knowing when you're live: off, twitch (checked about once a minute, so up to a minute late) or\n"
        "# streamlabs (instant; Streamlabs Settings > Remote Control > Allow third party connections)\n"
        f"{line('live_detection')}\n"
        f"{line('twitch_channel')}\n"
        f"{line('twitch_client_id')}\n"
        f"{line('twitch_client_secret')}\n"
        f"{line('streamlabs_token')}\n"
        "# Streamlabs' computer: empty = the computer watching the stream\n"
        f"{line('streamlabs_address')}\n"
        "# while you're live: record only then, LIVE badge, ask before disruptive changes, backup only if live\n"
        f"{line('live_record_only')}\n"
        f"{line('live_badge')}\n"
        f"{line('live_confirm')}\n"
        f"{line('live_backup_guard')}\n"
        "# days to keep recordings made while live (1 to 90)\n"
        f"{line('live_keep_days')}\n"
        "# look of the status page: " + ", ".join(list(THEMES)[:-1]) + " or " + list(THEMES)[-1] + "\n"
        f"{line('theme')}\n"
        f"{line('ssh_enabled')}\n"
        "# needed (8+ characters) when ssh_enabled = true; user name is ezcam\n"
        f"{line('ssh_password')}\n"
    ) + (f"# for testing: another server to get updates from\n{line('update_url')}\n" if cfg.update_url else "") + (
        f"# for testing: the kernel's virtual test camera\n{line('test_camera')}\n" if cfg.test_camera else "")


def changed_keys(old: Config, new: Config) -> set[str]:
    return {k for k in KEYS if getattr(old, k) != getattr(new, k)}


def save_atomic(path: Path, text: str) -> None:
    # It holds the passwords: root writes it, the status page (group ezcam-data) reads it.
    write_bytes_atomic(Path(path), text.encode("utf-8"), mode=0o640)


def load_saved(path: Path) -> ParseResult:
    path = Path(path)
    if not path.exists():
        return ParseResult(Config(), [])
    try:
        return parse(read_text_file(path))
    except OSError as e:
        return ParseResult(Config(), [f"Saved settings could not be read ({e}); using defaults"])


BLANK_TEXT = (
    "# EZCam settings\n"
    "# 1. Fill in your WiFi below.\n"
    "# 2. Save this file as ezcam.conf on a USB stick or SD card.\n"
    "# 3. Plug it into the box. Everything else is set on the status page: https://ezcam.local\n"
    "\n"
    "wifi_ssid =\n"
    "wifi_password =\n"
    "\n"
    "# Optional: remove the # to use a line.\n"
    "# hostname = ezcam\n"
    "# web_password =\n"
    "# remove_web_password = yes\n"
)


def blank_text() -> str:
    """The blank settings file: only what gets the box online. Every other setting can still be
    written in by hand (docs/settings.md lists them), but is easier on the status page. Parsed,
    it fills in nothing (see ParseResult.present)."""
    return BLANK_TEXT
