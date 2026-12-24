"""Knowing when you're live: from Twitch's API or from Streamlabs Desktop's remote control.

Both checkers answer (live, problem): live is True or False, or None when the box can't tell;
problem is a plain sentence for the page, or None. While the box can't tell, everything behaves
as if live detection were off.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import wsclient
from .paths import RUN_DIR, SAVED_CONFIG
from .state import read_json, write_json_atomic

log = logging.getLogger("ezcam.live")
LIVE_STATE = RUN_DIR / "live.json"
LIVE_PERIODS = SAVED_CONFIG.parent / "live-periods.json"
PERIODS_KEEP_S = 90 * 86400
TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
TWITCH_STREAMS_URL = "https://api.twitch.tv/helix/streams?user_login="
TWITCH_KEYS = "Twitch didn't accept the client ID or secret"
TWITCH_UNREACHABLE = "Can't reach Twitch"
STREAMLABS_PORT = 59650
LIVE_STATUSES = ("live", "reconnecting")   # a WiFi blip on the streaming PC doesn't end a live period
DROP_GRACE_S = 300                         # Streamlabs gone quiet: still live for 5 minutes


def urllib_http(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, {}
    except ValueError:
        return 200, {}


class TwitchLive:
    def __init__(self, client_id: str, client_secret: str, channel: str, http=urllib_http, interval_s: float = 60):
        self.client_id, self.client_secret, self.channel = client_id, client_secret, channel
        self.http, self.interval_s = http, interval_s
        self.token, self.token_until = None, 0.0
        self.last_at, self.last = None, (None, None)

    def _get_token(self, now: float) -> str | None:
        body = urllib.parse.urlencode({"client_id": self.client_id, "client_secret": self.client_secret,
                                       "grant_type": "client_credentials"}).encode()
        status, data = self.http("POST", TWITCH_TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"}, body)
        if status != 200 or not data.get("access_token"):
            return None
        self.token = data["access_token"]
        self.token_until = now + max(60, int(data.get("expires_in") or 3600) - 60)
        return self.token

    def _ask(self) -> tuple[int, dict]:
        headers = {"Client-Id": self.client_id, "Authorization": f"Bearer {self.token}"}
        return self.http("GET", TWITCH_STREAMS_URL + urllib.parse.quote(self.channel), headers, None)

    def check(self, now: float) -> tuple[bool | None, str | None]:
        if self.last_at is not None and now - self.last_at < self.interval_s:
            return self.last
        self.last_at = now
        self.last = self._check(now)
        return self.last

    def _check(self, now: float) -> tuple[bool | None, str | None]:
        if not self.channel:
            return None, "No Twitch channel set"
        if not self.client_id or not self.client_secret:
            return None, TWITCH_KEYS
        try:
            if self.token is None or now >= self.token_until:
                if self._get_token(now) is None:
                    return None, TWITCH_KEYS
            status, data = self._ask()
            if status == 401:                       # the token was withdrawn: get a new one, once
                if self._get_token(now) is None:
                    return None, TWITCH_KEYS
                status, data = self._ask()
            if status in (401, 403):
                return None, TWITCH_KEYS
            if status != 200:
                return None, TWITCH_UNREACHABLE
            return bool(data.get("data")), None
        except OSError:
            return None, TWITCH_UNREACHABLE


class StreamlabsLive:
    """Follows Streamlabs Desktop's streaming status over its remote control (a websocket)."""

    def __init__(self, address_fn, token: str, connect=wsclient.connect, clock=time.monotonic):
        self.address_fn, self.token, self.connect, self.clock = address_fn, token, connect, clock
        self.status: str | None = None
        self.connected = False
        self.refused = False
        self.lost_at: float | None = None
        self.address: str | None = None
        self.stopped = threading.Event()
        self.thread: threading.Thread | None = None

    def state(self, now: float) -> tuple[bool | None, str | None]:
        """now is ignored: a lost connection is timed with this checker's own clock."""
        now = self.clock()
        if self.refused:
            return None, "Streamlabs refused the token"
        if self.connected and self.status is not None:
            return self.status in LIVE_STATUSES, None
        if not self.connected and self.status in LIVE_STATUSES and self.lost_at is not None \
                and now - self.lost_at <= DROP_GRACE_S:
            return True, None
        if self.address is None and self.address_fn() is None:
            return None, "Waiting for Streamlabs to connect to the stream"
        if not self.connected and (self.lost_at is not None or self.address is not None):
            return None, f"Streamlabs isn't answering at {self.address or self.address_fn()} (is Remote Control on?)"
        return None, None

    def _send(self, ws, msg_id: int, method: str, resource: str, args=None) -> None:
        params = {"resource": resource}
        if args is not None:
            params["args"] = args
        ws.send_text(json.dumps({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params}))

    def _session(self, ws) -> None:
        """One connection: authenticate, read the status, follow its changes until it closes."""
        self.address = self.address or self.address_fn()
        self._send(ws, 1, "auth", "TcpServerService", [self.token])
        try:
            while not self.stopped.is_set():
                raw = ws.recv_text(30)
                if raw is None:
                    continue
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("id") == 1:
                    if "error" in msg:
                        self.refused = True
                        return
                    self.refused, self.connected = False, True
                    self._send(ws, 2, "getModel", "StreamingService")
                    self._send(ws, 3, "streamingStatusChange", "StreamingService")
                    continue
                result = msg.get("result")
                if msg.get("id") == 2 and isinstance(result, dict) and result.get("streamingStatus"):
                    self.status = str(result["streamingStatus"])
                elif isinstance(result, dict) and result.get("_type") == "EVENT" and \
                        str(result.get("resourceId", "")).endswith("streamingStatusChange"):
                    self.status = str(result.get("data"))
        except ConnectionError:
            pass
        finally:
            if self.connected:
                self.lost_at = self.clock()
            self.connected = False

    def _run(self) -> None:
        while not self.stopped.is_set():
            try:
                self._follow()
            except Exception:                        # noqa: BLE001 - whatever came: try again, never stop following
                log.exception("Following Streamlabs failed; trying again")
                self.stopped.wait(30)

    def _follow(self) -> None:
        wait = 5.0
        while not self.stopped.is_set():
            address = self.address_fn()
            self.address = address
            if address is None:
                self.stopped.wait(5)
                continue
            try:
                ws = self.connect(address, STREAMLABS_PORT, "/api/websocket", 10)
            except OSError:
                if self.lost_at is None:
                    self.lost_at = self.clock() - DROP_GRACE_S - 1    # never connected: no grace
                self.stopped.wait(wait)
                wait = min(60.0, wait * 2)
                continue
            wait = 5.0
            try:
                self._session(ws)
            finally:
                ws.close()
            if self.refused:
                self.stopped.wait(60)
            else:
                self.stopped.wait(wait)

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stopped.set()


# ---------- live status and live periods ----------

def load_periods(path) -> list[tuple[float, float | None]]:
    """The kept times you were live; whatever is damaged is left out."""
    found = read_json(path, {}).get("periods")
    return [(p[0], p[1]) for p in (found if isinstance(found, list) else [])
            if isinstance(p, list) and len(p) == 2 and isinstance(p[0], (int, float))
            and (p[1] is None or isinstance(p[1], (int, float)))]


def _dur(seconds: float) -> str:
    h, m = divmod(round(seconds / 60), 60)
    return f"{h} h {m:02d} m" if h else f"{m} m"


class LiveTracker:
    """Keeps /run/ezcam/live.json for the page and /data/live-periods.json for recordings, and
    says on the timeline when you go live, stops, or detection has a problem (once each)."""

    def __init__(self, state_path=None, periods_path=None):
        self.state_path = state_path or LIVE_STATE
        self.periods_path = periods_path or LIVE_PERIODS
        self.on, self.since, self.known = False, None, None
        self.problem = None
        self.source = "off"
        self.seen_written = None              # when open_seen last reached the drive
        periods = self._periods()
        if periods and periods[-1][1] is None:          # the box restarted while you were live
            seen = read_json(self.periods_path, {}).get("open_seen")
            periods[-1][1] = seen if isinstance(seen, (int, float)) else periods[-1][0]
            self._save_periods(periods, None)

    def _save_periods(self, periods: list, open_seen) -> None:
        write_json_atomic(self.periods_path, {"periods": periods, "open_seen": open_seen})

    def _save_if_needed(self, periods: list, before: list, now: float) -> None:
        """The periods live on the SSD: write when they change, and refresh open_seen (how long an
        open period has lasted, for a restart) about once a minute."""
        if periods != before:
            self._save_periods(periods, now if self.on else None)
            self.seen_written = now if self.on else None
        elif self.on and (self.seen_written is None or now - self.seen_written >= 60):
            self._save_periods(periods, now)
            self.seen_written = now

    def _periods(self) -> list:
        return [list(p) for p in load_periods(self.periods_path)]

    def _write_state(self) -> None:
        write_json_atomic(self.state_path, {"on": self.on, "since": self.since, "source": self.source,
                                            "problem": self.problem})

    def live_now(self) -> bool | None:
        return self.known

    def update(self, now: float, cfg, live: bool | None, problem: str | None) -> list[tuple[str, str]]:
        lines: list[tuple[str, str]] = []
        source = cfg.live_detection
        if source == "off":
            live, problem = None, None
        if source != self.source:
            self.problem = None
        self.source = source
        periods = self._periods()
        before = [list(p) for p in periods]
        if live is None:
            self.known = None
            if problem and problem != self.problem:
                lines.append((f"Live detection problem: {problem}", "warning"))
            self.problem = problem
            if source == "off" and self.on:              # switched off mid-stream: end the period here
                if periods and periods[-1][1] is None:
                    periods[-1][1] = now
                self.on, self.since = False, None
            self._prune(periods, now)
            self._save_if_needed(periods, before, now)
            self._write_state()
            return lines
        self.problem = None
        self.known = live
        if live and not self.on:
            self.on, self.since = True, now
            periods.append([now, None])
            lines.append((f"Live on {'Twitch' if source == 'twitch' else 'Streamlabs'}", "info"))
        elif not live and self.on:
            if periods and periods[-1][1] is None:
                periods[-1][1] = now
            lines.append((f"No longer live ({_dur(now - self.since)})", "info"))
            self.on, self.since = False, None
        self._prune(periods, now)
        self._save_if_needed(periods, before, now)
        self._write_state()
        return lines

    @staticmethod
    def _prune(periods: list, now: float) -> None:
        periods[:] = [p for p in periods if (p[1] if p[1] is not None else now) >= now - PERIODS_KEEP_S]


class TwitchThread:
    """Runs TwitchLive in its own thread, so a slow answer from Twitch never holds up the
    watchdog's stall check. state(now) gives the last answer."""

    def __init__(self, client_id: str, client_secret: str, channel: str, twitch=None):
        self.twitch = twitch or TwitchLive(client_id, client_secret, channel)
        self.answer: tuple[bool | None, str | None] = (None, None)
        self.stopped = threading.Event()

    def _run(self) -> None:
        while not self.stopped.is_set():
            try:
                self.answer = self.twitch.check(time.monotonic())
            except Exception:                        # noqa: BLE001 - an odd answer must not end the checking
                log.exception("Asking Twitch failed; trying again")
                self.answer = None, TWITCH_UNREACHABLE
            self.stopped.wait(5)

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self) -> None:
        self.stopped.set()

    def state(self, now: float) -> tuple[bool | None, str | None]:
        return self.answer
