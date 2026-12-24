import json

from ezcam.live import StreamlabsLive, TwitchLive


class FakeHttp:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, dict(headers)))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


TOKEN = (200, {"access_token": "tok1", "expires_in": 3600})


def test_twitch_live_and_offline():
    http = FakeHttp([TOKEN, (200, {"data": [{"type": "live"}]}), (200, {"data": []})])
    t = TwitchLive("cid", "sec", "chan", http=http)
    assert t.check(0) == (True, None)
    assert t.check(61) == (False, None)
    method, url, headers = http.calls[1]
    assert url == "https://api.twitch.tv/helix/streams?user_login=chan"
    assert headers["Client-Id"] == "cid" and headers["Authorization"] == "Bearer tok1"
    assert http.calls[0][0] == "POST" and http.calls[0][1].startswith("https://id.twitch.tv/oauth2/token")


def test_twitch_checks_once_a_minute():
    http = FakeHttp([TOKEN, (200, {"data": []})])
    t = TwitchLive("cid", "sec", "chan", http=http)
    assert t.check(0) == (False, None) and t.check(30) == (False, None) and len(http.calls) == 2


def test_twitch_reuses_token_and_renews_once_on_401():
    http = FakeHttp([TOKEN, (200, {"data": []}), (401, {}), (200, {"access_token": "tok2", "expires_in": 3600}),
                     (200, {"data": [{}]})])
    t = TwitchLive("cid", "sec", "chan", http=http)
    t.check(0)
    assert t.check(61) == (True, None)
    assert [c[0] for c in http.calls] == ["POST", "GET", "GET", "POST", "GET"]
    assert http.calls[-1][2]["Authorization"] == "Bearer tok2"


def test_twitch_bad_keys_and_unreachable():
    assert TwitchLive("cid", "bad", "chan", http=FakeHttp([(403, {})])).check(0) == \
        (None, "Twitch didn't accept the client ID or secret")
    assert TwitchLive("cid", "sec", "chan", http=FakeHttp([OSError("no route")])).check(0) == (None, "Can't reach Twitch")
    assert TwitchLive("cid", "sec", "", http=FakeHttp([])).check(0) == (None, "No Twitch channel set")


class FakeWs:
    """Answers with scripted messages; `observe` runs before each one is handed over."""

    def __init__(self, messages, observe=None):
        self.messages, self.sent, self.observe = list(messages), [], observe

    def send_text(self, s):
        self.sent.append(json.loads(s))

    def recv_text(self, timeout):
        if self.observe:
            self.observe()
        if not self.messages:
            raise ConnectionError("closed")
        m = self.messages.pop(0)
        return m if isinstance(m, str) else json.dumps(m)

    def close(self):
        pass


def ev(status):
    return {"jsonrpc": "2.0", "result": {"_type": "EVENT", "resourceId": "StreamingService.streamingStatusChange",
                                         "data": status}}


def _session(messages, clock):
    sl = StreamlabsLive(lambda: "192.168.1.20", "tok", connect=None, clock=lambda: clock[0])
    seen = []
    ws = FakeWs(messages, observe=lambda: seen.append(sl.state(clock[0])[0]))
    sl._session(ws)
    return sl, ws, seen


def test_streamlabs_follows_status_changes():
    clock = [100.0]
    sl, ws, seen = _session([{"jsonrpc": "2.0", "id": 1, "result": True},
                             {"jsonrpc": "2.0", "id": 2, "result": {"streamingStatus": "offline"}},
                             {"jsonrpc": "2.0", "id": 3, "result": {}},
                             ev("live"), ev("ending"), ev("offline")], clock)
    assert ws.sent[0] == {"jsonrpc": "2.0", "id": 1, "method": "auth",
                          "params": {"resource": "TcpServerService", "args": ["tok"]}}
    assert ws.sent[1]["method"] == "getModel" and ws.sent[2]["method"] == "streamingStatusChange"
    # states seen before each message: unknown until the model answers, then offline, live, ending, offline
    assert seen == [None, None, False, False, True, False, False]


def test_streamlabs_reconnecting_counts_as_live():
    clock = [0.0]
    sl, _, seen = _session([{"id": 1, "result": True}, {"id": 2, "result": {"streamingStatus": "reconnecting"}}], clock)
    assert seen[-1] is True


def test_streamlabs_refused_token():
    clock = [0.0]
    sl, ws, _ = _session([{"id": 1, "error": {"code": -32600, "message": "Invalid token"}}], clock)
    assert sl.state(0) == (None, "Streamlabs refused the token") and len(ws.sent) == 1


def test_dropped_connection_keeps_live_for_five_minutes():
    clock = [1000.0]
    sl, _, _ = _session([{"id": 1, "result": True}, {"id": 2, "result": {"streamingStatus": "live"}}], clock)
    clock[0] = 1000.0 + 299
    assert sl.state(0) == (True, None)
    clock[0] = 1000.0 + 301
    assert sl.state(0) == (None, "Streamlabs isn't answering at 192.168.1.20 (is Remote Control on?)")


def test_streamlabs_waits_for_an_address():
    sl = StreamlabsLive(lambda: None, "tok", connect=None, clock=lambda: 0.0)
    assert sl.state(0) == (None, "Waiting for Streamlabs to connect to the stream")


# ---------- the tracker: live.json, live periods, timeline lines (Task 3) ----------

from ezcam import live  # noqa: E402
from ezcam.config import Config  # noqa: E402
from ezcam.live import LiveTracker, load_periods  # noqa: E402
from ezcam.state import read_json  # noqa: E402

TW = Config(live_detection="twitch", twitch_channel="chan", twitch_client_id="c", twitch_client_secret="s")


def test_tracker_lines_and_periods(tmp_path):
    t = LiveTracker(tmp_path / "live.json", tmp_path / "periods.json")
    assert t.update(100, TW, False, None) == []
    assert t.update(160, TW, True, None) == [("Live on Twitch", "info")]
    assert read_json(tmp_path / "live.json", {}) == {"on": True, "since": 160, "source": "twitch", "problem": None}
    assert t.live_now() is True
    assert t.update(4480, TW, False, None) == [("No longer live (1 h 12 m)", "info")]
    assert load_periods(tmp_path / "periods.json") == [(160, 4480)]


def test_problem_logged_once_and_behaves_as_off(tmp_path):
    t = LiveTracker(tmp_path / "live.json", tmp_path / "periods.json")
    lines = []
    for now in (0, 60, 120):
        lines += t.update(now, TW, None, "Can't reach Twitch")
    assert lines == [("Live detection problem: Can't reach Twitch", "warning")]
    assert t.live_now() is None
    assert read_json(tmp_path / "live.json", {})["problem"] == "Can't reach Twitch"


def test_detection_off_means_unknown(tmp_path):
    t = LiveTracker(tmp_path / "live.json", tmp_path / "periods.json")
    assert t.update(0, Config(), True, None) == [] and t.live_now() is None


def test_open_period_closed_after_restart(tmp_path):
    t = LiveTracker(tmp_path / "live.json", tmp_path / "periods.json")
    t.update(100, TW, True, None)
    assert load_periods(tmp_path / "periods.json") == [(100, None)]
    LiveTracker(tmp_path / "live.json", tmp_path / "periods.json")      # the box restarted
    assert load_periods(tmp_path / "periods.json") == [(100, 100)]


def test_old_periods_are_dropped(tmp_path):
    t = LiveTracker(tmp_path / "live.json", tmp_path / "periods.json")
    t.update(0, TW, True, None)
    t.update(100, TW, False, None)
    day = 86400
    t.update(91 * day, TW, True, None)
    assert load_periods(tmp_path / "periods.json") == [(91 * day, None)]


def test_periods_file_is_written_rarely(tmp_path, monkeypatch):
    t = LiveTracker(tmp_path / "live.json", tmp_path / "periods.json")
    writes = []
    real = live.write_json_atomic
    monkeypatch.setattr(live, "write_json_atomic", lambda p, d: (writes.append(p), real(p, d)))
    for now in range(0, 300, 2):                     # a watchdog pass every 2 s for 5 minutes, live all along
        t.update(now, TW, True, None)
    period_writes = [p for p in writes if p == tmp_path / "periods.json"]
    assert len(period_writes) <= 6, len(period_writes)     # the start, then about once a minute (it's on the SSD)


# ---------- v0.3.0 bug hunt ----------

def test_five_minutes_grace_works_in_the_running_watchdog(tmp_path):
    # The watchdog asks with the clock's time, the connection's loss was kept in seconds since power-on:
    # the grace never applied, and a WiFi blip of the streaming PC ended "live".
    import time

    from ezcam.live import StreamlabsLive
    from ezcam.watchdog import LiveWatch
    sl = StreamlabsLive(lambda: "192.168.1.20", "tok")
    sl.start = lambda: None
    sl.status, sl.connected, sl.lost_at, sl.address = "live", False, sl.clock() - 60, "192.168.1.20"
    w = LiveWatch(tracker=LiveTracker(tmp_path / "live.json", tmp_path / "p.json"), make_streamlabs=lambda address, token: sl)
    cfg = Config(live_detection="streamlabs", streamlabs_token="tok")
    assert w.update(time.time(), cfg, [])[0] is True
    sl.lost_at = sl.clock() - 301
    assert w.update(time.time(), cfg, [])[0] is None


def test_an_odd_answer_never_ends_the_twitch_check(monkeypatch):
    # Any error of a kind nobody thought of ended the checking thread: "live" then stood still for good.
    import http.client
    answers = [http.client.IncompleteRead(b""), AttributeError("list has no get"), None]

    class Odd:
        def check(self, now):
            a = answers.pop(0)
            if a:
                raise a
            return True, None
    t = live.TwitchThread("c", "s", "chan", twitch=Odd())
    seen = []

    class Stop:
        def is_set(self):
            return not answers

        def wait(self, s):
            seen.append(t.answer)
    t.stopped = Stop()
    t._run()
    assert seen == [(None, live.TWITCH_UNREACHABLE), (None, live.TWITCH_UNREACHABLE), (True, None)]


def test_an_odd_answer_never_ends_the_streamlabs_connection():
    naps = []

    class Ws:
        def __init__(self):
            self.says = ["[1, 2]", "7", "null"]            # JSON, but not objects

        def send_text(self, text):
            pass

        def recv_text(self, timeout):
            if not self.says:
                raise ConnectionError("closed")
            return self.says.pop(0)

        def close(self):
            pass
    calls = []

    def connect(address, *a):
        calls.append(address)
        if len(calls) == 1:
            raise UnicodeError("label empty or too long")
        return Ws()
    sl = live.StreamlabsLive(lambda: "a..b", "tok", connect=connect)

    class Stop:
        def is_set(self):
            return len(naps) >= 3

        def wait(self, s):
            naps.append(s)
    sl.stopped = Stop()
    sl._run()
    assert len(naps) == 3 and len(calls) >= 2


def test_damaged_live_periods_do_not_stop_the_watchdog(tmp_path):
    for text in ('{"periods": [1, "x", [5], [1, 2], [3, "y"], null]}', '{"periods": {"a": 1}}', '{"periods": 7}', "[]", "", "{"):
        (tmp_path / "p.json").write_text(text)
        t = LiveTracker(tmp_path / "live.json", tmp_path / "p.json")
        t.update(100, TW, True, None)
        assert load_periods(tmp_path / "p.json")[-1] == (100, None), text


def test_a_streaming_pc_that_vanished_is_noticed():
    # Asleep or crashed while live, it says no goodbye. Nobody spoke on this connection for hours in the best of
    # times, so the box believed "live" for good. The network layer now asks, and gives up after a minute.
    import socket
    import threading

    from ezcam import wsclient
    server = socket.create_server(("127.0.0.1", 0))

    def answer():
        c, _ = server.accept()
        key = c.recv(4096).split(b"Sec-WebSocket-Key: ")[1].split(b"\r\n")[0]
        accept = wsclient.base64.b64encode(wsclient.hashlib.sha1(key + wsclient.GUID.encode()).digest())
        c.sendall(b"HTTP/1.1 101 Switching Protocols\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n")
        c.recv(1)
    threading.Thread(target=answer, daemon=True).start()
    ws = wsclient.connect("127.0.0.1", server.getsockname()[1], "/", 5)
    option = lambda level, name: ws.sock.getsockopt(level, name)                  # noqa: E731
    assert option(socket.SOL_SOCKET, socket.SO_KEEPALIVE) == 1
    waits = option(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE) + option(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL) * option(socket.IPPROTO_TCP, socket.TCP_KEEPCNT)
    assert waits <= 60
    ws.sock.close()


def test_a_connection_that_died_ends_the_session():
    from ezcam import wsclient

    class Dead:
        """What the system says: first that the other side doesn't answer any more, then the end."""
        says = [TimeoutError(110, "Connection timed out"), b""]

        def settimeout(self, s):
            pass

        def recv(self, n):
            said = self.says.pop(0)
            if isinstance(said, Exception):
                raise said
            return said
    ws = wsclient.WebSocket(Dead())
    assert ws.recv_text(30) is None
    try:
        ws.recv_text(30)
        raise AssertionError("still thinks it is connected")
    except ConnectionError:
        pass
