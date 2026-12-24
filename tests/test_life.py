"""Some hours of a few pretend boxes' lives (tests/life.py). More of them: tests/check-all.sh."""
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("seed, rounds", [
    (1, 12), (2, 12), (3, 12),
    (802, 4),        # the stream server hangs: the last number before the restart was held against the box
])
def test_a_box_does_what_its_settings_say_whatever_happens_to_it(seed, rounds):
    done = subprocess.run([sys.executable, str(Path(__file__).with_name("life.py")), str(seed), str(rounds)],
                          capture_output=True, text=True, timeout=240)
    assert done.returncode == 0, done.stdout[-6000:] + done.stderr[-2000:]
