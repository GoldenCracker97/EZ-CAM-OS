import threading

from werkzeug.serving import make_server

from . import create_app, create_http_app, quiet_request_log
from .system import System
from ..config import load_saved
from ..paths import SAVED_CONFIG
from ..tls import box_addresses, ensure_certificate, tls_dir


def main() -> None:
    quiet_request_log()
    system = System()
    app = create_app(system)
    cfg = load_saved(SAVED_CONFIG).config
    key, cert = ensure_certificate(tls_dir(), cfg.hostname, box_addresses())
    # Port 80 only redirects to HTTPS (and serves the setup page while the setup hotspot runs).
    http = make_server("0.0.0.0", 80, create_http_app(system, app), threaded=True)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    https = make_server("0.0.0.0", 443, app, threaded=True, ssl_context=(str(cert), str(key)))
    https.serve_forever()


if __name__ == "__main__":
    main()
