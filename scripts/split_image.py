#!/usr/bin/env python3
"""Cut the ESP and root partitions out of the mkosi disk image.

Usage: split_image.py <disk image> <output dir>
Writes esp.raw and root.raw, which the installer copies onto the Beelink.
"""
import json
import subprocess
import sys
from pathlib import Path

NAMES = {"ezcam-esp": "esp.raw", "ezcam-root": "root.raw"}
MAX_SIZES = {"ezcam-esp": 512 << 20, "ezcam-root": 4 << 30}  # must fit the installer's partitions


def partitions_by_name(sfdisk: dict) -> dict:
    table = sfdisk["partitiontable"]
    sector = table.get("sectorsize", 512)
    return {p["name"]: (p["start"] * sector, p["size"] * sector)
            for p in table["partitions"] if p.get("name") in NAMES}


def check_sizes(parts: dict) -> None:
    for name, limit in MAX_SIZES.items():
        if name not in parts:
            sys.exit(f"partition {name} missing from image")
        if parts[name][1] > limit:
            sys.exit(f"partition {name} is {parts[name][1]} bytes, more than {limit}")


def extract(image: Path, parts: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with open(image, "rb") as src:
        for name, (start, size) in parts.items():
            src.seek(start)
            with open(out / NAMES[name], "wb") as dst:
                left = size
                while left:
                    chunk = src.read(min(left, 8 << 20))
                    if not chunk:
                        sys.exit(f"image ended early while reading {name}")
                    dst.write(chunk)
                    left -= len(chunk)


def main() -> None:
    image, out = Path(sys.argv[1]), Path(sys.argv[2])
    info = json.loads(subprocess.run(["sfdisk", "-J", str(image)], capture_output=True, text=True, check=True).stdout)
    parts = partitions_by_name(info)
    check_sizes(parts)
    extract(image, parts, out)
    for name, (_, size) in parts.items():
        print(f"{NAMES[name]}: {size // (1 << 20)} MiB")


if __name__ == "__main__":
    main()
