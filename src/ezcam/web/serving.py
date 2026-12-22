"""The status page's HTTPS server.

Werkzeug's own HTTPS support does the TLS handshake while accepting a connection, in its one
accept loop: a phone that connects and then drops off WiFi would freeze the page for everyone.
Here the handshake happens in the connection's own thread, with a time limit.
"""
from __future__ import annotations

import socket
import ssl

from werkzeug.serving import ThreadedWSGIServer

HANDSHAKE_S = 10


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


def make_https_server(host: str, port: int, app, cert, key, handshake_s: float = HANDSHAKE_S) -> HttpsServer:
    server = HttpsServer(host, port, app)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(cert), str(key))
    server.ssl_context = context                      # also tells the requests that they came over https
    server.handshake_s = handshake_s
    return server
