import base64
import hashlib
import socket
import struct
import threading

from ezcam.wsclient import connect

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _server(seen):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)

    def run():
        conn, _ = srv.accept()
        req = b""
        while b"\r\n\r\n" not in req:
            req += conn.recv(1024)
        key = [l.split(b":", 1)[1].strip() for l in req.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
        accept = base64.b64encode(hashlib.sha1(key + GUID.encode()).digest())
        seen["path"] = req.split(b" ")[1].decode()
        conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
        conn.sendall(b"\x89\x02hi")                         # ping: the client must answer with a pong
        conn.sendall(b"\x81\x05hello")                      # a text frame
        for _ in range(2):                                  # the pong, then the client's text frame
            head = conn.recv(2)
            n = head[1] & 0x7F
            mask = conn.recv(4)
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(conn.recv(n)))
            seen.setdefault("frames", []).append((head[0] & 0x0F, head[1] & 0x80, data))
        conn.sendall(b"\x81" + struct.pack("B", len(seen["frames"][-1][2])) + seen["frames"][-1][2])
        conn.sendall(b"\x88\x00")                           # close
        conn.close()
        srv.close()

    threading.Thread(target=run, daemon=True).start()
    return srv.getsockname()[1]


def test_wsclient_round_trip():
    seen = {}
    port = _server(seen)
    ws = connect("127.0.0.1", port, "/api/websocket", timeout=5)
    assert ws.recv_text(5) == "hello"                       # the ping before it was answered on the way
    ws.send_text("abc")
    assert ws.recv_text(5) == "abc"
    assert seen["path"] == "/api/websocket"
    assert seen["frames"][0] == (0xA, 0x80, b"hi")          # pong with the ping's data, masked
    assert seen["frames"][1] == (0x1, 0x80, b"abc")         # client frames are always masked
    try:
        ws.recv_text(5)
        raise AssertionError("a close must end the connection")
    except ConnectionError:
        pass
