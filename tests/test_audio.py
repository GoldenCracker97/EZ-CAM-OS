import json
import socket
import time

from ezcam import control
from ezcam.audio import AudioLevels, audio_filter, mic_volume
from ezcam.config import Config, parse, to_text


# ---------- settings ----------

def test_mic_settings():
    assert (parse("").config.mic_gain_db, parse("").config.mic_muted) == (0, False)
    c = parse("mic_gain_db = -6\nmic_muted = yes").config
    assert (c.mic_gain_db, c.mic_muted) == (-6, True)
    for bad in ("mic_gain_db = 30", "mic_gain_db = loud", "mic_muted = maybe"):
        assert parse(bad).warnings, bad
    assert "mic_gain_db = 0" in to_text(Config()) and "mic_muted = false" in to_text(Config())
    from ezcam.apply import actions_for
    assert actions_for({"mic_gain_db"}) == ["mic"] and actions_for({"mic_muted"}) == ["mic"]   # live: no restart


def test_mic_volume():
    assert mic_volume(Config()) == 1.0
    assert mic_volume(Config(mic_muted=True, mic_gain_db=6)) == 0.0
    assert round(mic_volume(Config(mic_gain_db=6)), 3) == 1.995
    assert round(mic_volume(Config(mic_gain_db=-20)), 3) == 0.1


# ---------- the audio filter ----------

def test_audio_filter_has_live_control_and_level_reports():
    f = audio_filter(Config(mic_gain_db=6))
    assert f.startswith("azmq=bind_address=tcp\\\\://127.0.0.1\\\\:5555,volume@mic=volume=1.995,")
    assert "aresample=async=1000" in f
    assert "astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=Peak_level+RMS_level" in f
    assert f.endswith("ametadata=mode=print:file=udp\\\\://127.0.0.1\\\\:9995?pkt_size=64")


# ---------- live control ----------

def test_control_sends_the_volume_and_reports_failure(monkeypatch):
    sent = []

    class Sock:
        def setsockopt(self, *a):
            pass

        def connect(self, addr):
            sent.append(addr)

        def send_string(self, s):
            sent.append(s)

        def recv_string(self):
            return "0 Success"

        def close(self, linger=0):
            pass

    class Ctx:
        def socket(self, kind):
            return Sock()

    monkeypatch.setattr(control, "_context", lambda: Ctx())
    assert control.set_mic(Config(mic_muted=True)) is True
    assert sent == ["tcp://127.0.0.1:5555", "volume@mic volume 0.000"]


def test_control_without_a_running_stream_is_not_an_error(monkeypatch):
    def broken():
        raise OSError("nothing listening")
    monkeypatch.setattr(control, "_context", broken)
    assert control.set_mic(Config()) is False


# ---------- levels ----------

REPORT = ("frame:0    pts:0       pts_time:0\nlavfi.astats.Overall.Peak_level=-18.06\nlavfi.astats.Overall.RMS_level=-21.07\n"
          "frame:1    pts:4800    pts_time:0.1\nlavfi.astats.Overall.Peak_level=-inf\nlavfi.astats.Overall.RMS_level=-inf\n")


def test_levels_are_read_from_split_packets():
    a = AudioLevels()
    for part in (REPORT[:37], REPORT[37:90], REPORT[90:]):            # packets cut lines anywhere
        a.feed(part.encode(), now=10.0)
    assert a.latest(now=10.1) == {"peak_db": -18.1, "rms_db": -21.1}
    assert a.latest(now=20.0) is None                                 # no reports: no reading


def test_silence_is_tracked():
    a = AudioLevels()
    a.feed(b"lavfi.astats.Overall.Peak_level=-30.0\nlavfi.astats.Overall.RMS_level=-33.0\n", now=0.0)
    for t in range(1, 70):
        a.feed(b"lavfi.astats.Overall.Peak_level=-inf\nlavfi.astats.Overall.RMS_level=-inf\n", now=float(t))
    assert a.silent_for(now=69.0) == 69.0
