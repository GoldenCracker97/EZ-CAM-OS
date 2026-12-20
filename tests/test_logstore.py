import logging
import os
from types import SimpleNamespace

from ezcam import logstore

MID = "0123456789abcdef0123456789abcdef"


class Box:
    """A fake box: folders in a temp dir and a record of every command."""

    def __init__(self, tmp_path, data_mounted=True, fail=()):
        self.data = tmp_path / "data"
        self.data.mkdir()
        self.var = tmp_path / "var-log-journal"
        self.mid_file = tmp_path / "machine-id"
        self.mid_file.write_text(MID + "\n")
        self.data_mounted = data_mounted
        self.fail = fail
        self.ran = []

    def run(self, args, **kw):
        self.ran.append(args)
        return SimpleNamespace(returncode=1 if args[0] in self.fail else 0, stderr=b"it failed", stdout=b"")

    def kw(self):
        return dict(log_dir=self.data / "logs", var_journal=self.var, machine_id_file=self.mid_file,
                    is_mount=lambda p: self.data_mounted, run=self.run)


def messages(caplog):
    return [r.message for r in caplog.records]


def test_start_puts_the_whole_journal_folder_on_the_data_partition(tmp_path, caplog):
    # The whole folder, not one machine's: logs stay readable even if the machine ID ever changes.
    box = Box(tmp_path)
    with caplog.at_level(logging.INFO):
        assert logstore.start("v1.2.3", **box.kw()) == 0
    store = box.data / "logs" / "journal"
    assert store.is_dir() and box.var.is_dir()
    assert box.ran == [["mount", "--bind", str(store), str(box.var)]]
    assert messages(caplog) == ["Box started: version v1.2.3"]
    assert (box.data / "logs" / "running").exists()


def test_start_says_when_the_last_shutdown_was_not_clean(tmp_path, caplog):
    box = Box(tmp_path)
    logstore.start("v1.2.3", **box.kw())          # ... and then the power is cut
    with caplog.at_level(logging.INFO):
        logstore.start("v1.2.3", **box.kw())
    assert messages(caplog) == [
        "Box started: version v1.2.3. The last shutdown was not clean (power cut or crash), "
        "so the last few seconds of logs before it may be missing."]


def test_clean_stop_then_start_says_nothing_about_the_shutdown(tmp_path, caplog):
    box = Box(tmp_path)
    logstore.start("v1.2.3", **box.kw())
    box.ran.clear()
    with caplog.at_level(logging.INFO):
        assert logstore.stop(**box.kw()) == 0
        assert not (box.data / "logs" / "running").exists()
        logstore.start("v1.2.4", **box.kw())
    # First everything said so far is written out; then the journal lets go of the data partition.
    assert box.ran[:3] == [["journalctl", "--sync"], ["journalctl", "--relinquish-var"], ["umount", str(box.var)]]
    assert messages(caplog) == ["Box shutting down", "Box started: version v1.2.4"]


def test_without_the_data_partition_logs_stay_in_memory_and_the_start_goes_on(tmp_path, caplog):
    box = Box(tmp_path, data_mounted=False)
    with caplog.at_level(logging.INFO):
        assert logstore.start("v1.2.3", **box.kw()) == 0
    assert box.ran == [] and not (box.data / "logs").exists()
    assert messages(caplog) == [
        "Box started: version v1.2.3",
        "Logs are not being kept across restarts: the data partition is not available."]
    assert caplog.records[-1].levelname == "WARNING"


def test_a_failed_mount_never_stops_the_start(tmp_path, caplog):
    box = Box(tmp_path, fail=("mount",))
    with caplog.at_level(logging.INFO):
        assert logstore.start("v1.2.3", **box.kw()) == 0
    assert messages(caplog)[-1] == "Logs are not being kept across restarts: it failed"


def test_folders_of_other_machine_ids_are_pruned_to_the_newest_few(tmp_path):
    # Only the running machine's folder is trimmed by the journal itself.
    box = Box(tmp_path)
    store = box.data / "logs" / "journal"
    for i in range(6):
        d = store / f"{i:032x}"
        d.mkdir(parents=True)
        os.utime(d, (1000 + i, 1000 + i))
    (store / MID).mkdir()
    os.utime(store / MID, (1, 1))                  # the running one is kept however old
    logstore.start("v1.2.3", **box.kw())
    left = sorted(p.name for p in store.iterdir())
    assert left == sorted([MID] + [f"{i:032x}" for i in (3, 4, 5)])


def test_stop_without_the_data_partition_does_nothing(tmp_path):
    box = Box(tmp_path, data_mounted=False)
    assert logstore.stop(**box.kw()) == 0
    assert box.ran == []


def test_data_partition_errors_and_low_space_go_on_the_timeline(tmp_path, caplog):
    box = Box(tmp_path)
    ext4 = tmp_path / "sys-fs-ext4" / "sda4"
    ext4.mkdir(parents=True)
    (ext4 / "errors_count").write_text("3\n")
    with caplog.at_level(logging.INFO):
        logstore.disk_health(ext4_dir=tmp_path / "sys-fs-ext4",
                             mounts="/dev/sda4 /data ext4 rw,relatime 0 0\n", usage=lambda p: (100, 95, 5))
    assert messages(caplog) == ["The data partition has recorded 3 errors since it was made; settings and logs "
                                "are kept there",
                                "The data partition is nearly full (5% free)"]
    caplog.clear()
    (ext4 / "errors_count").write_text("0\n")
    with caplog.at_level(logging.INFO):
        logstore.disk_health(ext4_dir=tmp_path / "sys-fs-ext4",
                             mounts="/dev/sda4 /data ext4 rw 0 0\n", usage=lambda p: (100, 40, 60))
    assert messages(caplog) == []
