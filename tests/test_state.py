from ezcam.state import read_json, write_json_atomic


def test_write_then_read(tmp_path):
    p = tmp_path / "sub" / "s.json"
    write_json_atomic(p, {"a": 1})
    assert read_json(p, {}) == {"a": 1}


def test_read_missing_returns_default(tmp_path):
    assert read_json(tmp_path / "nope.json", {"d": 1}) == {"d": 1}


def test_read_corrupt_returns_default(tmp_path):
    p = tmp_path / "s.json"
    p.write_text("{not json")
    assert read_json(p, {"d": 2}) == {"d": 2}


# ---------- v0.3.0 bug hunt ----------

def test_writers_at_the_same_moment_never_leave_half_a_file(tmp_path):
    # They shared one temporary file: one could put the other's half-written one in place.
    import threading

    from ezcam.state import write_bytes_atomic
    path, whole, bad = tmp_path / "ezcam.conf", {bytes([65 + i]) * (200_000 * (i + 1)) for i in range(4)}, []
    write_bytes_atomic(path, b"A" * 200_000)
    stop = threading.Event()

    def write(data):
        for _ in range(40):
            try:
                write_bytes_atomic(path, data, mode=0o640)
            except OSError as e:
                bad.append(repr(e))

    def read():
        while not stop.is_set():
            if path.read_bytes() not in whole:
                bad.append("half a file")
    reader = threading.Thread(target=read)
    reader.start()
    writers = [threading.Thread(target=write, args=(d,)) for d in whole]
    [w.start() for w in writers]
    [w.join() for w in writers]
    stop.set()
    reader.join()
    assert not bad, bad[:3]
    assert [p.name for p in tmp_path.iterdir()] == ["ezcam.conf"]
