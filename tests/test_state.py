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
