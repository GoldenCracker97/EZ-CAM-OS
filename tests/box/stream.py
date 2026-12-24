#!/usr/bin/env python3
"""Runs in the container with the box's own FFmpeg: what differs between FFmpeg versions, on the real
stream server. Prints ok or FAIL for each check.

- FFmpeg stops at once when asked. Version 7 only looked every 5 seconds with our old settings, which
  version 6 on the development machine never showed.
- Recording settings change while a viewer watches, and the viewer keeps the stream.
- Straight to Twitch, the lip-sync test and the Workspace: picture and sound. Version 7.1 drops all the sound
  when it copies a live stream, so the first two never worked on the box until this was checked here.
- Mute, gain and the Be Right Back card change the running stream.
"""
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from ezcam import mediamtx, watchdog  # noqa: E402
from ezcam.config import Config  # noqa: E402
from ezcam.devices import AudioSource  # noqa: E402
from ezcam.encoder import SOFTWARE  # noqa: E402
from ezcam.modes import Mode  # noqa: E402
from ezcam.pipeline import build_ffmpeg_command  # noqa: E402

failed = False


def check(name, ok, detail=""):
    global failed
    failed |= not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name}{': ' + str(detail) if detail != '' else ''}", flush=True)


def our_command(url, **more):
    """The box's real command, with a test picture and tone in place of the camera and microphone."""
    cmd = build_ffmpeg_command("/dev/video0", Mode("YUYV", 640, 360, 30.0), False, AudioSource("silent", None), SOFTWARE, 2, url=url, **more)
    at = cmd.index("-i") + 1
    start = max(i for i in range(at) if cmd[i] == "-f")
    return cmd[:start] + ["-re", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30"] + cmd[at + 1:]


def probe(url, *args):
    """What a viewer gets in six seconds: the kinds of tracks, frames of video, and seconds between keyframes."""
    out = subprocess.run(["ffprobe", "-loglevel", "error", *args, "-read_intervals", "%+6", "-show_entries",
                          "packet=codec_type,pts_time,flags", "-of", "csv=p=0", url], capture_output=True, text=True, timeout=40)
    rows = [line.split(",") for line in out.stdout.splitlines()]
    video = [r for r in rows if r[0] == "video"]
    keys = [float(r[1]) for r in video if "K" in r[2]]
    return {"kinds": sorted({r[0] for r in rows}), "frames": len(video),
            "between_keys": max((round(b - a, 1) for a, b in zip(keys, keys[1:])), default=None), "said": out.stderr[-300:]}


def twitch(tmp):
    """Straight to Twitch, with another stream server in Twitch's place."""
    from ezcam.twitch import build_twitch_command
    (tmp / "twitch.yml").write_text("logLevel: warn\nrtsp: false\nhls: false\nwebrtc: false\nsrt: false\nmoq: false\n"
                                    "rtmp: true\nrtmpAddress: 127.0.0.1:1935\npaths:\n  all_others:\n")
    server = subprocess.Popen([ROOT / "os/system/mkosi.extra/usr/local/bin/mediamtx", tmp / "twitch.yml"], cwd=tmp)
    time.sleep(1)
    cfg = Config(twitch_server="rtmp://127.0.0.1/app", twitch_stream_key="live_123_abc", twitch_bitrate_mbps=3)
    sender = subprocess.Popen(build_twitch_command(cfg, SOFTWARE, 30), stderr=subprocess.PIPE, text=True)
    try:
        time.sleep(6)
        got = probe("rtmp://127.0.0.1/app/live_123_abc")
        check("straight to Twitch: picture and sound arrive, with a keyframe every 2 s",
              got["kinds"] == ["audio", "video"] and got["frames"] > 100 and got["between_keys"] == 2.0, got)
        server.terminate()                          # Twitch goes away
        server.wait()
        gone = time.monotonic()
        try:
            sender.wait(20)
        except subprocess.TimeoutExpired:
            pass
        check("and the box notices when Twitch goes away", sender.poll() is not None, f"{time.monotonic() - gone:.0f} s")
    finally:
        sender.kill()
        server.kill()


def levels(seconds=2):
    """Brightness (0 to 255) and loudness (dB) of what a viewer gets now."""
    time.sleep(2)                                        # a new viewer starts with the second before
    out = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-rtsp_transport", "tcp", "-i", "rtsp://127.0.0.1:8554/camera", "-t", str(seconds),
                          "-vf", "signalstats,metadata=mode=print:key=lavfi.signalstats.YAVG", "-af", "volumedetect", "-f", "null", "-"],
                         capture_output=True, text=True, timeout=40).stderr
    bright = [float(line.split("=")[-1]) for line in out.splitlines() if "YAVG=" in line]
    loud = [line.split("mean_volume:")[1].split()[0] for line in out.splitlines() if "mean_volume:" in line]
    return sum(bright) / len(bright) if bright else None, float(loud[-1]) if loud else None


def controls(tmp):
    """Mute, gain and the Be Right Back card change the running stream."""
    from ezcam.audio import CONTROL_PORT, audio_filter
    from ezcam.control import mic_command, send, set_mic
    from ezcam.graph import DEFAULT_BRB, VIDEO_CONTROL_PORT, Extras
    command = our_command("rtsp://127.0.0.1:8554/camera", audio_filter=audio_filter(Config()), extras=Extras(brb_path=str(DEFAULT_BRB)))
    command = ["color=white:size=640x360:rate=30" if c.startswith("testsrc") else "sine=frequency=500:sample_rate=48000,aformat=channel_layouts=stereo"
               if c.startswith("anullsrc") else c for c in command]
    stream = subprocess.Popen(command, stderr=open(tmp / "controls.log", "w"))
    try:
        set_mic(Config(mic_muted=True))                          # pressed while it starts: often nobody listens yet
        watch, end = watchdog.ControlsWatch(), time.time() + 15
        while not watch.taken and time.time() < end:
            watch.update(1, True, {CONTROL_PORT: mic_command(Config(mic_muted=True))})
            time.sleep(0.5)
        early = levels()
        check("a Mute pressed while the stream starts arrives", early[1] is not None and early[1] < -80, early)
        set_mic(Config())
        time.sleep(1)
        start = levels()
        check("the stream with its controls runs", None not in start and start[0] > 200, start if None not in start else (tmp / "controls.log").read_text()[-500:])
        sent = set_mic(Config(mic_muted=True))
        muted = levels()
        check("Mute silences the running stream", sent and muted[1] is not None and muted[1] < -80, muted)
        sent = set_mic(Config(mic_gain_db=6))
        louder = levels()
        check("and more gain makes it louder", sent and abs(louder[1] - start[1] - 6) < 1.5, (start, louder))
        sent = send(VIDEO_CONTROL_PORT, "streamselect map 1")
        card = levels()
        check("the Be Right Back card covers the picture", sent and card[0] < start[0] - 40, card)
        sent = send(VIDEO_CONTROL_PORT, "streamselect map 0")
        check("and goes away again", sent and abs(levels()[0] - start[0]) < 5)
    finally:
        stream.kill()
        stream.wait()


def falling_behind():
    """A stream in step is never called late. One that the box can't keep up with is, and by the right amount."""
    from ezcam.health import ProgressListener
    for slow in (False, True):
        command = our_command("rtsp://127.0.0.1:8554/camera")
        if slow:
            command[command.index("-vf") + 1] += ",nlmeans=s=3:p=7:r=25"            # far too much work for any processor
        listener, reporter, guard = ProgressListener(), watchdog.HealthReporter(), watchdog.LagGuard()
        stream, noticed, most, end = subprocess.Popen(command, stderr=subprocess.DEVNULL), None, 0.0, time.monotonic() + (60 if slow else 30)
        try:
            while time.monotonic() < end and noticed is None:
                reporter.step(time.monotonic(), listener.wait(2), 30.0, stream=slow)
                most = max(most, reporter.behind or 0)
                if guard.feed(time.monotonic(), reporter.monitor.latest, reporter.behind, 30.0):
                    noticed = reporter.monitor.latest["encode_fps"]
        finally:
            stream.kill()
            stream.wait()
            listener.close()
        if slow:
            check("a stream that the box can't keep up with is noticed", noticed is not None and most >= 8, f"{most:.0f} s behind at {noticed} of 30 fps")
        else:
            check("a stream in step is never called late", noticed is None and most < 1, f"{most:.1f} s at most in half a minute")


def workspace(tmp):
    """The Workspace joins and trims real recordings: picture and sound all the way through."""
    from ezcam import workspace as ws
    earlier = set(tmp.rglob("20*.mp4"))
    for _ in range(2):
        watchdog._api_set_record(True)
        time.sleep(9)
        watchdog._api_set_record(False)
        time.sleep(1)
    pieces = sorted(set(tmp.rglob("20*.mp4")) - earlier)
    length = [ws.RealEnv.seconds_of(None, p) for p in pieces]
    pieces, total = [p for p, s in zip(pieces, length) if s], sum(s or 0 for s in length)
    (tmp / "list.txt").write_text("".join(f"file '{p}'\n" for p in pieces))
    job = {"settings": {"preset": "join"}, "trim": [1.0, total - 1.0]}
    code, said = ws.RealEnv.run_ffmpeg(None, ws.build_command(job, tmp / "list.txt", tmp / "joined.mp4", 360), lambda percent: None)
    got = {}
    for kind in ("v", "a"):
        times = [float(x) for x in subprocess.run(["ffprobe", "-loglevel", "error", "-select_streams", kind, "-show_entries", "packet=pts_time", "-of",
                                                   "csv=p=0", str(tmp / "joined.mp4")], capture_output=True, text=True).stdout.replace(",", "").split()]
        got[kind] = (len(times), round(max(times) - min(times), 1)) if times else None
    check(f"the Workspace joins {len(pieces)} recordings ({total:.0f} s), picture and sound", code == 0 and len(pieces) > 1 and all(got.values())
          and all(abs(seconds - (total - 2)) < 2 for _, seconds in got.values()), (got, said))


def lip_sync(tmp):
    """The lip-sync test, with a pretend phone: a flash every second, and a beep 120 ms after it."""
    from ezcam import sync
    command = our_command("rtsp://127.0.0.1:8554/camera")
    flashes = "color=black:size=640x360:rate=30,drawbox=color=white:t=fill:enable='lt(mod(t,1),0.1)'"
    beeps = "aevalsrc='if(between(mod(t,1),0.12,0.22),sin(2*PI*1000*t),0)':s=48000:c=stereo"
    command = [flashes if c.startswith("testsrc") else beeps if c.startswith("anullsrc") else c for c in command]
    phone = subprocess.Popen(command, stderr=open(tmp / "phone.log", "w"))
    try:
        time.sleep(3)
        got = sync.run_measurement(Config(), SOFTWARE, tmp / "sync", tmp / "sync.json", current_ms=200)
        check("the lip-sync test sees the flashes, hears the beeps and measures 120 ms",
              got["offset_ms"] is not None and abs(got["offset_ms"] - 120) <= 25 and got["pairs"] >= 10, got)
    finally:
        phone.kill()
        phone.wait()


def main():
    tmp = Path(tempfile.mkdtemp())
    os.path.ismount = lambda p: True                     # the data partition
    watchdog.event = lambda *a: None
    cfg = Config(recording=False)
    (tmp / "server.yml").write_text(mediamtx.render_config(cfg, "k", "c", data_ok=True).replace("/data/recordings", str(tmp)))
    server = subprocess.Popen([ROOT / "os/system/mkosi.extra/usr/local/bin/mediamtx", tmp / "server.yml"], cwd=tmp,
                              stdout=open(tmp / "server.log", "w"), stderr=subprocess.STDOUT)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", 9997), 0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    camera = None
    try:
        took = []
        for after in (2.0, 3.1, 4.3):
            camera = subprocess.Popen(our_command("rtsp://127.0.0.1:8554/camera"), stderr=open(tmp / "camera.log", "a"))
            time.sleep(after)
            if camera.poll() is not None:
                check("the box's command runs with this FFmpeg", False, (tmp / "camera.log").read_text()[-600:])
                return 1
            asked = time.monotonic()
            camera.terminate()
            camera.wait(20)
            took.append(round(time.monotonic() - asked, 1))
        check("the stream stops within a second when asked", max(took) < 1.0, f"{took} s")

        camera = subprocess.Popen(our_command("rtsp://127.0.0.1:8554/camera"), stderr=open(tmp / "camera.log", "a"))
        time.sleep(4)
        viewer = subprocess.Popen(["ffmpeg", "-nostdin", "-loglevel", "error", "-rtsp_transport", "tcp", "-i",
                                   "rtsp://127.0.0.1:8554/camera", "-t", "14", "-map", "0:v", "-f", "null", "-", "-progress", tmp / "seen"])
        time.sleep(2)
        control = watchdog.RecordingControl(watchdog._api_get_camera_config, watchdog._api_set_record)
        for name, cfg, want in (("on", Config(), True), ("shorter files", Config(recording_file_minutes=5), True),
                                ("always", Config(recording_mode="always"), True), ("off", Config(recording=False), False)):
            sent = mediamtx.apply_recording(cfg)
            control.update(time.monotonic(), cfg, True, True)
            time.sleep(1.5)
            state = watchdog._api_get_camera_config() or {}
            check(f"recording {name}, without a restart", sent and state.get("record") is want, state.get("recordSegmentDuration"))
        viewer.wait(30)
        frames = [int(l.split("=")[1]) for l in (tmp / "seen").read_text().split() if l.startswith("frame=")][-1]
        check("the viewer kept the stream all the while", viewer.returncode == 0 and frames > 360, f"{frames} of about 420 frames")
        check("recordings were made", len(list(tmp.rglob("*.mp4"))) >= 2)
        srt = probe(mediamtx.srt_url(cfg, "127.0.0.1")) if hasattr(mediamtx, "srt_url") else None
        if srt:
            check("a viewer over SRT gets picture and sound", srt["kinds"] == ["audio", "video"] and srt["frames"] > 100, srt)
        twitch(tmp)
        workspace(tmp)
        camera.terminate()
        camera.wait(20)
        controls(tmp)
        falling_behind()
        lip_sync(tmp)
    finally:
        for p in (camera, server):
            if p and p.poll() is None:
                p.terminate()
                p.wait(20)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
