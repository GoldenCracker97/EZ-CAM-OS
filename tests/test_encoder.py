import subprocess

from ezcam.encoder import EncoderChoice, from_dict, probe, to_dict


def fake(ok_drivers, mjpeg_ok=True):
    calls = []

    def run(args, **kw):
        calls.append((args, kw))
        driver = (kw.get("env") or {}).get("LIBVA_DRIVER_NAME")
        if "-hwaccel" in args:
            rc = 0 if (mjpeg_ok and driver in ok_drivers) else 1
        elif "h264_vaapi" in args:
            rc = 0 if driver in ok_drivers else 1
        else:
            rc = 0  # software helper commands (making the test JPEG)
        return subprocess.CompletedProcess(args, rc, b"", b"")

    run.calls = calls
    return run


def yes(_):
    return True


def test_no_render_node_is_software():
    assert probe(run=fake(set()), exists=lambda p: False) == EncoderChoice("software", None, False)


def test_ihd_works():
    c = probe(run=fake({"iHD"}), exists=yes)
    assert (c.kind, c.driver, c.mjpeg_hw_decode) == ("vaapi", "iHD", True)


def test_falls_back_to_i965():
    assert probe(run=fake({"i965"}), exists=yes).driver == "i965"


def test_all_fail_is_software():
    assert probe(run=fake(set()), exists=yes).kind == "software"


def test_mjpeg_decode_failure_keeps_vaapi_encode():
    c = probe(run=fake({"iHD"}, mjpeg_ok=False), exists=yes)
    assert c.kind == "vaapi" and c.mjpeg_hw_decode is False


def test_timeout_is_failure():
    def run(args, **kw):
        raise subprocess.TimeoutExpired(args, 20)

    assert probe(run=run, exists=yes).kind == "software"


def test_round_trip_dict():
    c = EncoderChoice("vaapi", "iHD", True)
    assert from_dict(to_dict(c)) == c


def test_probe_uses_the_same_encoder_options_as_the_stream():
    run = fake({"iHD"})
    probe(run=run, exists=yes)
    encode = next(args for args, kw in run.calls if "h264_vaapi" in args)
    for opt, val in (("-rc_mode", "CBR"), ("-profile:v", "high"), ("-bf", "0")):
        assert encode[encode.index(opt) + 1] == val


# ---------- why hardware JPEG decoding is off ----------

def test_decode_report_says_why_each_check_failed():
    from ezcam.encoder import mjpeg_decode_report

    def run(args, **kw):
        if "-hwaccel" not in args:
            return subprocess.CompletedProcess(args, 0, b"", b"")              # making the test pictures
        assert kw["env"]["LIBVA_DRIVER_NAME"] == "iHD"
        if "scale_vaapi=format=nv12" in args:
            return subprocess.CompletedProcess(args, 0, b"", b"")
        return subprocess.CompletedProcess(args, 1, b"", b"first line\n[AVHWFramesContext] No support for 4:4:4\n")

    lines = mjpeg_decode_report("iHD", run=run)
    assert lines == [
        "Hardware JPEG decode, 4:4:4 test picture: failed ([AVHWFramesContext] No support for 4:4:4)",
        "Hardware JPEG decode, 4:2:2 picture as webcams send, then convert and encode: works",
    ]


def test_decode_report_survives_a_hang_and_a_missing_program():
    from ezcam.encoder import mjpeg_decode_report

    def hang(args, **kw):
        if "-hwaccel" in args:
            raise subprocess.TimeoutExpired(args, 20)
        return subprocess.CompletedProcess(args, 0, b"", b"")

    assert all(line.endswith("failed (no answer in 20 s)") for line in mjpeg_decode_report("iHD", run=hang))

    def missing(args, **kw):
        raise OSError("ffmpeg not found")

    assert all("failed (ffmpeg not found)" in line for line in mjpeg_decode_report("iHD", run=missing))


def test_decode_report_tests_what_the_stream_would_run():
    from ezcam.encoder import mjpeg_decode_report

    seen = []

    def run(args, **kw):
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, b"", b"")

    mjpeg_decode_report("iHD", run=run)
    chain = [a for a in seen if "scale_vaapi=format=nv12" in a][0]
    for part in ("-hwaccel", "vaapi", "-hwaccel_output_format", "h264_vaapi"):
        assert part in chain
    make422 = [a for a in seen if "yuvj422p" in a]
    assert len(make422) == 1


# ---------- the start-up check tests what webcams really send ----------

def test_probe_decodes_a_422_picture_through_the_streams_own_steps():
    # Seen on a NUC (UHD 600): a 4:4:4 JPEG fails to decode in hardware while a 4:2:2 one,
    # which is what webcams send, decodes, converts and encodes fine. Checking with 4:4:4
    # turned hardware decoding off for no reason and left the processor at 98%.
    run = fake({"iHD"})
    probe(run=run, exists=yes)
    make = next(args for args, kw in run.calls if "-hwaccel" not in args and "h264_vaapi" not in args)
    assert make[make.index("-pix_fmt") + 1] == "yuvj422p"
    decode = next(args for args, kw in run.calls if "-hwaccel" in args)
    assert decode[decode.index("-hwaccel_output_format") + 1] == "vaapi"
    assert decode[decode.index("-vf") + 1] == "scale_vaapi=format=nv12"       # as pipeline.py converts
    assert "h264_vaapi" in decode and decode[-3:] == ["-f", "null", "-"]


# ---------- AMD graphics ----------

def test_amd_graphics_is_tried_after_intel():
    from ezcam.encoder import DRIVERS

    assert DRIVERS == ("iHD", "i965", "radeonsi")
    c = probe(run=fake({"radeonsi"}), exists=yes)
    assert (c.kind, c.driver) == ("vaapi", "radeonsi")


# ---------- HEVC (v0.1.8) ----------

def fake_hevc(hevc_ok):
    def run(args, **kw):
        if "hevc_vaapi" in args:
            rc = 0 if hevc_ok else 1
        else:
            rc = 0
        return subprocess.CompletedProcess(args, rc, b"", b"")
    return run


def test_probe_finds_out_whether_hevc_can_be_encoded():
    assert probe(run=fake_hevc(True), exists=yes).hevc is True
    assert probe(run=fake_hevc(False), exists=yes).hevc is False
    assert probe(run=fake(set()), exists=yes).hevc is False


def test_hevc_encoder_options():
    from ezcam.encoder import vaapi_encoder_args

    a = vaapi_encoder_args("12M", "60", codec="hevc")
    assert a[a.index("-c:v") + 1] == "hevc_vaapi" and a[a.index("-profile:v") + 1] == "main"
    assert vaapi_encoder_args("12M", "60")[1] == "h264_vaapi"


def test_old_cached_choice_without_hevc_still_loads():
    assert from_dict({"kind": "vaapi", "driver": "iHD", "mjpeg_hw_decode": True}).hevc is False
