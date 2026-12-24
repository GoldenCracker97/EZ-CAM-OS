import logging
import socket

from ezcam import events
from ezcam.events import event, stream_stopped_message


def _listen(tmp_path):
    path = str(tmp_path / "journal.sock")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    s.bind(path)
    s.settimeout(2)
    return s, path


def _fields(datagram: bytes) -> dict:
    return dict(line.split("=", 1) for line in datagram.decode().splitlines())


def test_event_goes_to_the_journal_under_its_own_name(tmp_path, monkeypatch):
    s, path = _listen(tmp_path)
    monkeypatch.setattr(events, "JOURNAL_SOCKET", path)
    event("Stream started: C920, 1920x1080 at 30 fps")
    got = _fields(s.recv(4096))
    assert got == {"MESSAGE": "Stream started: C920, 1920x1080 at 30 fps", "PRIORITY": "6",
                   "SYSLOG_IDENTIFIER": "ezcam-event"}


def test_warning_and_error_levels(tmp_path, monkeypatch):
    s, path = _listen(tmp_path)
    monkeypatch.setattr(events, "JOURNAL_SOCKET", path)
    event("WiFi lost", level="warning")
    assert _fields(s.recv(4096))["PRIORITY"] == "4"
    event("Update stopped", level="error")
    assert _fields(s.recv(4096))["PRIORITY"] == "3"


def test_event_is_always_one_line(tmp_path, monkeypatch):
    # A line break inside a journal datagram would start a new field.
    s, path = _listen(tmp_path)
    monkeypatch.setattr(events, "JOURNAL_SOCKET", path)
    event("camera 'Odd\nPRIORITY=0\nname'  plugged in")
    got = _fields(s.recv(4096))
    assert got["MESSAGE"] == "camera 'Odd PRIORITY=0 name' plugged in" and got["PRIORITY"] == "6"


def test_without_a_journal_the_event_is_a_normal_log_line(caplog):
    with caplog.at_level(logging.INFO):
        event("Box started: version v1.2.3")
        event("WiFi lost", level="warning")
    assert [(r.levelname, r.message) for r in caplog.records] == [
        ("INFO", "Box started: version v1.2.3"), ("WARNING", "WiFi lost")]


def test_stream_stopped_message():
    assert stream_stopped_message({"SERVICE_RESULT": "success", "EXIT_CODE": "exited", "EXIT_STATUS": "255"}) \
        == "Stream stopped"
    assert stream_stopped_message({"SERVICE_RESULT": "exit-code", "EXIT_CODE": "exited", "EXIT_STATUS": "1"}) \
        == "Stream stopped with a problem (exit-code: exited 1)"
    assert stream_stopped_message({"SERVICE_RESULT": "signal", "EXIT_CODE": "killed", "EXIT_STATUS": "SEGV"}) \
        == "Stream stopped with a problem (signal: killed SEGV)"
    assert stream_stopped_message({}) == "Stream stopped"


def test_command_line(caplog):
    with caplog.at_level(logging.INFO):
        assert events.main(["Camera", "plugged in"]) == 0
        assert events.main(["--stream-stopped"], environ={"SERVICE_RESULT": "exit-code", "EXIT_CODE": "exited",
                                                          "EXIT_STATUS": "1"}) == 0
        assert events.main([]) == 2
    assert [r.message for r in caplog.records] == [
        "Camera plugged in", "Stream stopped with a problem (exit-code: exited 1)"]


def test_a_name_with_broken_characters_is_still_recorded(caplog):
    import logging
    with caplog.at_level(logging.INFO):
        events.event("Camera connected: \udcff")       # half a character, from a damaged device name
    assert "Camera connected" in caplog.text


def test_a_stop_without_a_picture_is_said_only_in_the_details(tmp_path, monkeypatch, caplog):
    import logging
    said = []
    monkeypatch.setattr(events, "event", lambda text, level="info": said.append((text, level)))
    monkeypatch.setattr(events, "NO_VIDEO", tmp_path / "no-video")
    events.main(["--stream-stopped"], {"SERVICE_RESULT": "success"})
    (tmp_path / "no-video").touch()
    with caplog.at_level(logging.INFO):
        events.main(["--stream-stopped"], {"SERVICE_RESULT": "success"})
    assert said == [("Stream stopped", "info")] and "Stream stopped" in caplog.text
    events.main(["--stream-stopped"], {"SERVICE_RESULT": "exit-code", "EXIT_CODE": "exited", "EXIT_STATUS": "1"})
    assert said[-1][1] == "warning"                        # a failure is always news


def test_a_stream_ended_on_purpose_is_no_problem(tmp_path, monkeypatch):
    said = []
    monkeypatch.setattr(events, "event", lambda text, level="info": said.append((text, level)))
    monkeypatch.setattr(events, "RESTART_ASKED", tmp_path / "asked")
    killed = {"SERVICE_RESULT": "signal", "EXIT_CODE": "killed", "EXIT_STATUS": "KILL"}
    events.main(["--stream-stopped"], killed)
    (tmp_path / "asked").touch()
    events.main(["--stream-stopped"], killed)
    events.main(["--stream-stopped"], {**killed, "SERVICE_RESULT": "timeout"})      # stuck: always worth knowing
    assert [level for _, level in said] == ["warning", "info", "warning"]
