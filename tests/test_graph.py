import struct

from ezcam.graph import Extras, build_video_graph, corner_xy, png_size
from ezcam.modes import Mode


def test_png_size(tmp_path):
    p = tmp_path / "logo.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + struct.pack(">II", 400, 200) + b"\0" * 20)
    assert png_size(p) == (400, 200)
    (tmp_path / "x.jpg").write_bytes(b"\xff\xd8\xff\xe0")
    assert png_size(tmp_path / "x.jpg") is None and png_size(tmp_path / "missing.png") is None


def test_corners_keep_a_small_margin():
    assert corner_xy("top-left", 1920, 1080, 480, 270) == (38, 38)
    assert corner_xy("bottom-right", 1920, 1080, 480, 270) == (1402, 772)


def test_nothing_extra_is_a_plain_chain():
    g = build_video_graph(["scale_vaapi=format=nv12"], True, 1920, 1080, Extras())
    assert g == "[0:v]scale_vaapi=format=nv12[m0];[m0]null[vout]"


def test_graphics_chip_graph_with_every_extra():
    ex = Extras(pip_dev="/dev/video2", pip_mode=Mode("MJPG", 1280, 720, 30.0), pip_hw_decode=True,
                logo_path="/data/overlays/logo.png", logo_size=(400, 200), brb_path="/x/brb.png", brb_on=True)
    g = build_video_graph(["scale_vaapi=format=nv12"], True, 1920, 1080, ex)
    assert "[2:v]scale_vaapi=w=480:h=270:format=nv12,metadata=mode=add:key=ezcam.pip" in g and "overlay_vaapi=x=1402:y=772" in g
    assert "[3:v]scale=230:114,format=rgba,loop=loop=-1:size=1,hwupload[logo]" in g
    assert "[4:v]scale=1920:1080,format=nv12,loop=loop=-1:size=1,hwupload[card]" in g
    assert "streamselect=inputs=2:map=1[sel]" in g and g.endswith("zmq=bind_address=tcp\\\\://127.0.0.1\\\\:5556[vout]")


def test_processor_graph_ends_in_yuv420p():
    g = build_video_graph(["yadif=mode=0"], False, 1280, 720, Extras(brb_path="/x/brb.png"))
    assert g.startswith("[0:v]yadif=mode=0[m0]") and "[2:v]scale=1280:720,format=yuv420p,loop" in g
    assert g.endswith(",format=yuv420p[vout]")


# ---------- pictures are repeated before the upload (v0.2.0) ----------

def test_pictures_keep_their_own_clock():
    # FFmpeg starts every input at 0 by itself; shifting a picture to the wall clock made the
    # card wait forever (seen in the VM test).
    from ezcam.graph import extra_inputs
    ex = Extras(logo_path="/data/overlays/logo.png", logo_size=(300, 300), brb_path="/usr/share/brb.png")
    assert "-itsoffset" not in extra_inputs(ex, 60.0, {})


def test_pictures_are_repeated_in_plain_memory_then_uploaded():
    # From a real box: a logo repeated after its upload to the graphics chip never produced video.
    ex = Extras(logo_path="/data/overlays/logo.png", logo_size=(300, 300), brb_path="/usr/share/brb.png")
    g = build_video_graph(["scale_vaapi=format=nv12"], True, 1920, 1080, ex)
    assert "format=rgba,loop=loop=-1:size=1,hwupload[logo]" in g
    assert "format=nv12,loop=loop=-1:size=1,hwupload[card]" in g


# ---------- the second camera is counted (v0.2.0) ----------

def test_the_second_camera_reports_each_frame():
    from ezcam.graph import PIP_FRAMES_PORT
    ex = Extras(pip_dev="/dev/video4", pip_mode=Mode("MJPG", 1280, 720, 30.0), pip_hw_decode=True,
                logo_path="/data/overlays/logo.png", logo_size=(300, 300))
    g = build_video_graph(["scale_vaapi=format=nv12"], True, 1920, 1080, ex)
    pip_branch = next(p for p in g.split(";") if p.endswith("[pip]"))
    assert ("metadata=mode=add:key=ezcam.pip:value=1,metadata=mode=print:key=ezcam.pip:"
            f"file=udp\\\\://127.0.0.1\\\\:{PIP_FRAMES_PORT}?pkt_size=64") in pip_branch
    assert g.count("ezcam.pip") == 2                       # only on the second camera


def test_the_logo_ends_with_the_camera_so_the_stream_stops_at_once():
    # FFmpeg 7.1 (the box's): with an endlessly repeated logo the stream ignored the stop request
    # and was killed 8 s later at every restart. Ending the overlay with the camera fixes it.
    ex = Extras(logo_path="/data/overlays/logo.png", logo_size=(300, 300))
    for vaapi in (True, False):
        g = build_video_graph(["scale_vaapi=format=nv12"] if vaapi else ["null"], vaapi, 1920, 1080, ex)
        overlay = next(p for p in g.split(";") if "[logo]" in p and "overlay" in p)
        assert ":shortest=1" in overlay
    pip = Extras(pip_dev="/dev/video4", pip_mode=Mode("MJPG", 1280, 720, 30.0))
    g = build_video_graph(["null"], False, 1920, 1080, pip)
    assert "shortest" not in g            # an unplugged second camera must not end the stream


def test_a_very_tall_logo_stays_inside_the_picture():
    # 100x2000 pixels at 12% width would be 4600 pixels high: the graphics chip refused it and the stream stopped.
    import re
    for size in ((100, 2000), (50, 3000), (3000, 40), (500, 500)):
        for corner in ("top-left", "bottom-right"):
            g = build_video_graph(["format=nv12", "hwupload"], True, 1920, 1080,
                                  Extras(logo_path="/l.png", logo_size=size, logo_corner=corner, logo_size_pct=12))
            w, h = map(int, re.search(r"\[2:v\]scale=(\d+):(\d+)", g).groups())
            x, y = map(int, re.search(r"overlay_vaapi=x=(-?\d+):y=(-?\d+):shortest", g).groups())
            assert x >= 0 and y >= 0 and x + w <= 1920 and y + h <= 1080, (size, w, h, x, y)
            if size == (100, 2000):
                assert abs(w / h - 0.05) < 0.01                 # its shape is kept
