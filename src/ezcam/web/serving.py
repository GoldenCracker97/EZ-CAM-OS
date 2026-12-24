"""The status page's HTTPS server.

Werkzeug's own HTTPS support does the TLS handshake while accepting a connection, in its one
accept loop: a phone that connects and then drops off WiFi would freeze the page for everyone.
Here the handshake happens in the connection's own thread, with a time limit.
"""
from __future__ import annotations

import os
import socket
import ssl
import sys
import threading

from werkzeug.serving import ThreadedWSGIServer
from werkzeug.wsgi import FileWrapper

HANDSHAKE_S = 10
PIECE = 256 * 1024


def big_pieces(app):
    """Send files 256 KB at a time instead of 8 KB: half the processor time for a recording."""
    def wsgi(environ, start_response):
        environ["wsgi.file_wrapper"] = lambda file, buffer_size=PIECE: FileWrapper(file, PIECE)
        return app(environ, start_response)
    return wsgi


def low_priority() -> None:
    """For a big download: its connection (which has a thread of its own) gives way to the stream."""
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
    except OSError:
        pass


class HttpsServer(ThreadedWSGIServer):
    handshake_s: float = HANDSHAKE_S

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(self.handshake_s)
            # Notice clients that vanished without closing, so their threads don't pile up.
            request.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            request.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 60)
            tls = self.ssl_context.wrap_socket(request, server_side=True)
            tls.settimeout(None)                      # a paused download may take its time
        except OSError:                               # silent, not TLS, or gone (ssl.SSLError is one too)
            self.shutdown_request(request)
            return
        super().process_request_thread(tls, client_address)

    def log(self, type, message, *args):
        """Our own errors go to the log. A visitor who leaves in the middle of an answer is none:
        over an encrypted connection each one (a phone out of WiFi's reach) left 20 lines there."""
        if not isinstance(sys.exc_info()[1], (ssl.SSLError, ConnectionError)):
            super().log(type, message, *args)


class HttpServer(ThreadedWSGIServer):
    """Port 80: only the way to HTTPS, and the setup page while the setup hotspot runs."""

    idle_s: float = 30

    def process_request_thread(self, request, client_address):
        request.settimeout(self.idle_s)               # a phone that connects and vanishes is let go
        super().process_request_thread(request, client_address)


def make_http_server(host: str, port: int, app, idle_s: float = 30) -> HttpServer:
    server = HttpServer(host, port, app)
    server.idle_s = idle_s
    return server


def make_https_server(host: str, port: int, app, cert, key, handshake_s: float = HANDSHAKE_S) -> HttpsServer:
    server = HttpsServer(host, port, big_pieces(app))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(cert), str(key))
    server.ssl_context = context                      # also tells the requests that they came over https
    server.handshake_s = handshake_s
    return server
