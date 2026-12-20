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
