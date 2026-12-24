"""Fixed paths and URLs used on the box."""
from pathlib import Path

SAVED_CONFIG = Path("/data/ezcam.conf")
LOG_DIR = Path("/data/logs")
RUN_DIR = Path("/run/ezcam")
PAGE_RUN_DIR = Path("/run/ezcam-page")     # the only state folder the status page's user may write
PIPELINE_STATE = RUN_DIR / "pipeline.json"
CONFIG_STATE = RUN_DIR / "config.json"
ENCODER_CACHE = RUN_DIR / "encoder.json"
HWDECODE_STATE = RUN_DIR / "hwdecode.json"
FPS_LIMIT = RUN_DIR / "fps_limit.json"
HEVC_SLOW = RUN_DIR / "hevc_slow.json"     # HEVC could not keep up: H.264 until a settings change
NO_VIDEO = RUN_DIR / "no-video"             # the camera gives no picture; its restarts are kept off the timeline
HEALTH_STATE = RUN_DIR / "health.json"
AUDIO_STATE = RUN_DIR / "audio.json"
OVERLAYS_DIR = Path("/data/overlays")       # the logo and Be Right Back card uploaded on the page
BRB_STATE = PAGE_RUN_DIR / "brb.json"           # whether the Be Right Back card is showing
EXTRAS_STATE = RUN_DIR / "extras.json"
TWITCH_CONTROL = PAGE_RUN_DIR / "twitch.json"   # the page's Go live / Stop buttons
STREAM_OFF = PAGE_RUN_DIR / "stream-off.json"   # the kill switch (see killswitch.py)
USB_MOUNT_DIR = RUN_DIR / "usb"
MEDIAMTX_CONFIG = RUN_DIR / "mediamtx.yml"
MEDIAMTX_API = "http://127.0.0.1:9997"
RTSP_PUBLISH_URL = "rtsp://127.0.0.1:8554/camera"
RENDER_NODE = "/dev/dri/renderD128"
NM_RUNTIME_DIR = Path("/run/NetworkManager/system-connections")
# The graphics-chip check's hardware result, kept between starts (keyed: version, kernel, chip)
ENCODER_KEPT = SAVED_CONFIG.parent / "encoder.json"
# Left by whoever restarts the stream on purpose (a settings change), so the stream's failure
# guards don't count that restart as a quick failure.
RESTART_ASKED = RUN_DIR / "restart-asked.json"
DEVICES_IN_USE = RUN_DIR / "devices-in-use.json"   # which camera and microphone the last stream used
# The Workspace (shrink and join recordings): its queue and protected pieces, the saved videos,
# and the mark that the stream is stopped for a job.
WORKSPACE_DIR = SAVED_CONFIG.parent / "workspace"
SAVED_DIR = SAVED_CONFIG.parent / "saved"
VIEWER_SEEN = SAVED_CONFIG.parent / "viewer-seen"   # Streamlabs or OBS has opened the stream at least once
WORKSPACE_BUSY = RUN_DIR / "workspace-busy.json"
