from ezcam.watchdog import StallDetector


def test_no_restart_during_grace():
    d = StallDetector()
    assert not d.update(0, True, 0)
    assert not d.update(14, True, 0)


def test_restart_after_stall():
    d = StallDetector()
    d.update(0, True, 0)
    d.update(5, True, 100)
    assert not d.update(15, True, 100)
    assert d.update(16, True, 100)


def test_none_bytes_counts_as_stalled():
    d = StallDetector()
    d.update(0, True, None)
    assert d.update(16, True, None)


def test_flowing_never_restarts():
    d = StallDetector()
    assert not any(d.update(t, True, t * 1000) for t in range(0, 100, 2))


def test_no_camera_never_restarts():
    d = StallDetector()
    assert not any(d.update(t, False, 0) for t in range(0, 100, 2))


def test_camera_appearing_starts_grace():
    d = StallDetector()
    d.update(0, False, 0)
    d.update(50, True, 0)
    assert not d.update(64, True, 0)
    assert d.update(66, True, 0)


def test_resets_after_restart():
    d = StallDetector()
    d.update(0, True, 0)
    assert d.update(16, True, 0)
    assert not d.update(18, True, 0)
    assert not d.update(30, True, 0)
    assert d.update(32, True, 0)


def test_counter_reset_after_pipeline_restart_counts_as_progress():
    d = StallDetector()
    for t in range(0, 62, 2):
        d.update(t, True, t * 100_000)          # healthy, counter reaches 6,000,000
    for i, t in enumerate(range(62, 120, 2)):   # new publisher: counter restarts from 0 and grows
        assert not d.update(t, True, i * 100_000), t
