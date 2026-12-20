#!/usr/bin/env python3
"""Print the next patch version after a release tag: v0.1.7 -> v0.1.8 (used by the monthly refresh)."""
import re
import sys

m = re.match(r"^v(\d+)\.(\d+)\.(\d+)", sys.argv[1] if len(sys.argv) > 1 else "")
if not m:
    sys.exit("usage: next_version.py vX.Y.Z")
major, minor, patch = map(int, m.groups())
print(f"v{major}.{minor}.{patch + 1}")
