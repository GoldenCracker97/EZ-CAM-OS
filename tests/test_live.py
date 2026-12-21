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
    assert sl.state(1000 + 299) == (True, None)
    assert sl.state(1000 + 301) == (None, "Streamlabs isn't answering at 192.168.1.20 (is Remote Control on?)")


def test_streamlabs_waits_for_an_address():
    sl = StreamlabsLive(lambda: None, "tok", connect=None, clock=lambda: 0.0)
    assert sl.state(0) == (None, "Waiting for Streamlabs to connect to the stream")
