"""A small websocket client (RFC 6455), enough to follow Streamlabs Desktop's remote control.

Text frames, ping/pong and close; no extensions, no TLS (Streamlabs listens on the local network
in plain ws://). Python's standard library has no websocket client, and this keeps the image free
of one more package.
"""
from __future__ import annotations

import base64
import hashlib
import os
import socket
import struct

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WebSocket:
    def __init__(self, sock: socket.socket, leftover: bytes = b""):
        self.sock = sock
        self.buf = leftover

    def _read(self, n: int, first: bool = False) -> bytes:
        while len(self.buf) < n:
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                if first and not self.buf:
                    raise
                raise ConnectionError("timed out in the middle of a message")
            if not chunk:
                raise ConnectionError("closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send(self, opcode: int, payload: bytes) -> None:
        head = bytes([0x80 | opcode])
        n = len(payload)
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack("!H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack("!Q", n)
        mask = os.urandom(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def send_text(self, text: str) -> None:
        self._send(0x1, text.encode("utf-8"))

    def recv_text(self, timeout: float) -> str | None:
        """The next text message, or None if nothing arrives within `timeout` seconds."""
        self.sock.settimeout(timeout)
        parts: list[bytes] = []
        while True:
            try:
                b0, b1 = self._read(2, first=not parts)
            except socket.timeout:
                return None
            opcode, n = b0 & 0x0F, b1 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read(8))[0]
            mask = self._read(4) if b1 & 0x80 else b""
            data = self._read(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if opcode == 0x8:
                raise ConnectionError("closed by the other side")
            if opcode == 0x9:
                self._send(0xA, data)
                continue
            if opcode == 0xA:
                continue
            parts.append(data)
            if b0 & 0x80:
                return b"".join(parts).decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self._send(0x8, b"")
        except OSError:
            pass
        self.sock.close()


def connect(host: str, port: int, path: str, timeout: float = 10) -> WebSocket:
    sock = socket.create_connection((host, port), timeout=timeout)
    # Hours can pass without a word. A computer that went to sleep or crashed says no goodbye: the
    # system asks after 30 s of silence, and ends the connection when nothing answers within a minute.
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for option, value in ((socket.TCP_KEEPIDLE, 30), (socket.TCP_KEEPINTVL, 10), (socket.TCP_KEEPCNT, 3)):
        sock.setsockopt(socket.IPPROTO_TCP, option, value)
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    reply = b""
    while b"\r\n\r\n" not in reply:
        chunk = sock.recv(4096)
        if not chunk:
            sock.close()
            raise ConnectionError("closed during the handshake")
        reply += chunk
    head, leftover = reply.split(b"\r\n\r\n", 1)
    lines = head.decode("latin-1").split("\r\n")
    accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
    fields = {l.split(":", 1)[0].strip().lower(): l.split(":", 1)[1].strip() for l in lines[1:] if ":" in l}
    if " 101 " not in lines[0] + " " or fields.get("sec-websocket-accept") != accept:
        sock.close()
        raise ConnectionError("not a websocket server")
    return WebSocket(sock, leftover)
