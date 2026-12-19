import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "split_image", Path(__file__).resolve().parent.parent / "scripts" / "split_image.py")
split_image = importlib.util.module_from_spec(spec)
spec.loader.exec_module(split_image)

SFDISK = {"partitiontable": {"label": "gpt", "sectorsize": 512, "partitions": [
    {"node": "img.raw1", "start": 2048, "size": 1048576, "type": "C12A7328-F81F-11D2-BA4B-00A0C93EC93B", "name": "ezcam-esp"},
    {"node": "img.raw2", "start": 1050624, "size": 2000000, "type": "4F68BCE3-E8CD-4DB1-96E7-FBCAF984B709", "name": "ezcam-root"},
]}}


def test_partitions_by_name():
    parts = split_image.partitions_by_name(SFDISK)
    assert parts == {"ezcam-esp": (2048 * 512, 1048576 * 512), "ezcam-root": (1050624 * 512, 2000000 * 512)}


def test_extract(tmp_path):
    img = tmp_path / "img.raw"
    data = bytearray(4096)
    data[1024:1536] = b"E" * 512
    data[2048:3072] = b"R" * 1024
    img.write_bytes(bytes(data))
    out = tmp_path / "out"
    split_image.extract(img, {"ezcam-esp": (1024, 512), "ezcam-root": (2048, 1024)}, out)
    assert (out / "esp.raw").read_bytes() == b"E" * 512
    assert (out / "root.raw").read_bytes() == b"R" * 1024


def test_root_too_big_rejected(tmp_path):
    import pytest

    with pytest.raises(SystemExit):
        split_image.check_sizes({"ezcam-esp": (0, 512 << 20), "ezcam-root": (0, 5 << 30)})
    split_image.check_sizes({"ezcam-esp": (0, 512 << 20), "ezcam-root": (0, 2 << 30)})
