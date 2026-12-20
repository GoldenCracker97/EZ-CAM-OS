#!/usr/bin/env python3
"""List what was merged, for release notes (used by the monthly refresh).

Reads `git log --first-parent --format='%s%x1f%b%x1e'` on stdin and prints one "- title" line
per change. A pull request's merge commit says "Merge pull request #N from ..." with the pull
request's title on its next line: the title is what readers want.
"""
import sys

for record in sys.stdin.read().split("\x1e"):
    subject, _, body = record.strip("\n").partition("\x1f")
    if not subject.strip():
        continue
    title = subject.strip()
    if title.startswith("Merge pull request"):
        title = next((line.strip() for line in body.splitlines() if line.strip()), title)
    print(f"- {title}")
