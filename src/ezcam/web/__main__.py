import os
import threading

from werkzeug.serving import make_server

from . import create_app, create_http_app, quiet_request_log
from .system import System
from ..config import load_saved
from ..paths import SAVED_CONFIG
from ..paths import RUN_DIR
from ..tls import box_addresses, cert_paths, ensure_certificate, tls_dir


def certificate(hostname: str) -> tuple:
    """The box's certificate, made by the stream server (root). This user can't write it: if it is
    missing or out of date, the old one is used, and with none at all a temporary one for this run."""
    try:
        return ensure_certificate(tls_dir(), hostname, box_addresses())
    except (RuntimeError, OSError):
        key, cert = cert_paths()
        if os.access(key, os.R_OK) and os.access(cert, os.R_OK):
            return key, cert
        return ensure_certificate(RUN_DIR / "tls-web", hostname, box_addresses())


def main() -> None:
    quiet_request_log()
    system = System()
    app = create_app(system)
    cfg = load_saved(SAVED_CONFIG).config
    key, cert = certificate(cfg.hostname)
    # Port 80 only redirects to HTTPS (and serves the setup page while the setup hotspot runs).
    http = make_server("0.0.0.0", 80, create_http_app(system, app), threaded=True)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    https = make_server("0.0.0.0", 443, app, threaded=True, ssl_context=(str(cert), str(key)))
    https.serve_forever()


if __name__ == "__main__":
    main()
