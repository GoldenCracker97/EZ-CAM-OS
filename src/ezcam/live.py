"""Knowing when she is live: from Twitch's API or from Streamlabs Desktop's remote control.

Both checkers answer (live, problem): live is True or False, or None when the box can't tell;
problem is a plain sentence for the page, or None. While the box can't tell, everything behaves
as if live detection were off.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import wsclient

TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
TWITCH_STREAMS_URL = "https://api.twitch.tv/helix/streams?user_login="
TWITCH_KEYS = "Twitch didn't accept the client ID or secret"
TWITCH_UNREACHABLE = "Can't reach Twitch"
STREAMLABS_PORT = 59650
LIVE_STATUSES = ("live", "reconnecting")   # a WiFi blip on her side doesn't end a live period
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
