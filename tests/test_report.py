import re

import json

from ezcam.report import build_report, format_report

NOW = 1_800_000_000.0
DAY = 86400


def entry(seconds_ago, message):
    return json.dumps({"__REALTIME_TIMESTAMP": str(int((NOW - seconds_ago) * 1e6)), "MESSAGE": message})


TIMELINE = "\n".join([
    entry(3 * DAY, "Box started: version v0.1.7. The last shutdown was not clean (power cut or crash), so ..."),
    entry(3 * DAY - 60, "Stream stopped with a problem (exit-code: exited 1)"),
    entry(2 * DAY, "Network connection lost"),
    entry(5000, "Stutter: 51 frames repeated, 0 dropped in 5s (camera delivered 49.3 of 60 fps), CPU 95%"),
    entry(4980, "Stream is smooth again: the stutter lasted about 20s (60 frames repeated, 0 dropped)"),
    entry(3000, "No video for over 20s; restarting the stream"),
    entry(2000, "A viewer's network fell behind: 2442 frames were dropped for that viewer in the last minute. The stream itself was fine"),
    entry(1000, "The box could not keep up at 60 fps (CPU 97%); lowering the frame rate to 30 fps until the next restart"),
    entry(8 * DAY, "Network connection lost"),                     # older than a week: not counted
    "not json",
])
HEALTH = "\n".join([entry(m * 60, "Health: camera 30 of 30 fps, 0 repeated and 0 dropped in 5 s; CPU 25%")
                    for m in range(1, 121)] +                      # 2 hours streamed today
                   [entry(2 * DAY + m * 60, "Health: camera 30 of 30 fps, ...") for m in range(60)] +
                   [entry(m * 60 + 30, "Health: no stream; memory 300 of 7091 MB") for m in range(30)])


def test_report_counts_each_window():
    r = build_report(TIMELINE, HEALTH, NOW)
    assert r["day"] == {"streamed_min": 120, "stutters": 1, "stutter_s": 20, "restarts": 1, "network_drops": 0,
                        "viewer_frames_lost": 2442, "srt_packets_lost": 0, "unclean_shutdowns": 0, "automatic_changes": 1}
    assert r["week"] == {"streamed_min": 180, "stutters": 1, "stutter_s": 20, "restarts": 2, "network_drops": 1,
                         "viewer_frames_lost": 2442, "srt_packets_lost": 0, "unclean_shutdowns": 1, "automatic_changes": 1}


def test_empty_report():
    r = build_report("", "", NOW)
    assert r["day"]["streamed_min"] == 0 and r["week"]["restarts"] == 0


def test_report_as_text_for_the_log_download():
    import re

    text = format_report(build_report(TIMELINE, HEALTH, NOW))
    assert re.search(r"^\s+Last 24 hours\s+Last 7 days$", text, re.M)
    assert re.search(r"^Streaming time\s+2 h 0 min\s+3 h 0 min$", text, re.M)
    assert re.search(r"^Stutter\s+1 \(20 s, 0\.3%\)\s+1 \(20 s, 0\.2%\)$", text, re.M)
    assert re.search(r"^Frames lost by viewers\s+2442\s+2442$", text, re.M)


def test_srt_late_packets_are_counted():
    tl = "\n".join([entry(100, "An SRT viewer lost 7 packets that could not be resent in time (300 ms allowed, 120 ms round trip). Raise ..."),
                    entry(200, "An SRT viewer lost 3 packets that could not be resent in time (300 ms allowed, 90 ms round trip). Raise ...")])
    assert build_report(tl, "", NOW)["day"]["srt_packets_lost"] == 10


def test_the_table_keeps_its_columns_apart():
    # From a real box: "Stutter   6 (275 s, 0.5%)22 (510 s, 0.2%)".
    from ezcam.report import ROWS
    empty = build_report("", "", NOW)
    label = next(label for label, _ in ROWS if label == "Stutter")
    text = format_report({"day": {**empty["day"], "stutters": 123, "stutter_s": 27500, "stream_s": 86400},
                          "week": {**empty["week"], "stutters": 2200, "stutter_s": 51000, "stream_s": 604800}})
    row = next(line for line in text.splitlines() if line.startswith(label))
    assert re.search(r"%\)  +\d", row), row
    assert len({len(line) for line in text.splitlines()}) == 1
