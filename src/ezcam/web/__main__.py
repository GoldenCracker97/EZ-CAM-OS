import http.client
import os
import ssl
import threading
import time
import urllib.error
import urllib.request

from werkzeug.serving import make_server

from . import create_app, create_http_app, quiet_request_log
from .serving import make_https_server
from .system import System
from ..alive import ping
from ..config import load_saved
from ..paths import PAGE_RUN_DIR, SAVED_CONFIG
from ..tls import box_addresses, cert_paths, ensure_certificate, tls_dir, usable


def certificate(hostname: str) -> tuple:
    """The box's certificate, made by the stream server (root). This user can't write it: if it is
    missing or out of date, the old one is used, and with none at all a temporary one for this run."""
    try:
        return ensure_certificate(tls_dir(), hostname, box_addresses())
    except (RuntimeError, OSError):
        key, cert = cert_paths()
        if usable(key, cert):
            return key, cert
        return ensure_certificate(PAGE_RUN_DIR / "tls", hostname, box_addresses())


def answers(url: str = "https://127.0.0.1/static/style.css", timeout: float = 10) -> bool:
    """The page answers, asked the way a browser would. Any answer counts, a password prompt too."""
    try:
        with urllib.request.urlopen(url, timeout=timeout, context=ssl._create_unverified_context()) as answer:
            answer.read()
        return True
    except urllib.error.HTTPError:
        return True
    except (OSError, http.client.HTTPException):
        return False


def keep_alive(check=answers, every_s: float = 20) -> None:
    """Tells systemd that the page works only when it does: one that hangs is restarted (WatchdogSec)."""
    while True:
        if check():
            ping()
        time.sleep(every_s)


def main() -> None:
    quiet_request_log()
    system = System()
    app = create_app(system)
    cfg = load_saved(SAVED_CONFIG).config
    key, cert = certificate(cfg.hostname)
    # Port 80 only redirects to HTTPS (and serves the setup page while the setup hotspot runs).
    http = make_server("0.0.0.0", 80, create_http_app(system, app), threaded=True)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    https = make_https_server("0.0.0.0", 443, app, cert, key)
    if os.environ.get("NOTIFY_SOCKET"):
        threading.Thread(target=keep_alive, daemon=True).start()
    https.serve_forever()


if __name__ == "__main__":
    main()
