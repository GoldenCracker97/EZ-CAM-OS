from . import create_app, quiet_request_log
from .system import System

if __name__ == "__main__":
    quiet_request_log()
    create_app(System()).run(host="0.0.0.0", port=80, threaded=True)
