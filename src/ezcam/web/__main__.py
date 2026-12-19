from . import create_app
from .system import System

if __name__ == "__main__":
    create_app(System()).run(host="0.0.0.0", port=80, threaded=True)
