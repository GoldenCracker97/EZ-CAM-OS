import logging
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


def test_start_puts_the_journal_on_the_data_partition(tmp_path, caplog):
    box = Box(tmp_path)
    with caplog.at_level(logging.INFO):
        assert logstore.start("v1.2.3", **box.kw()) == 0
    store, target = box.data / "logs" / "journal", box.var / MID
    assert store.is_dir() and target.is_dir()
    assert box.ran == [["mount", "--bind", str(store), str(target)]]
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
    # The journal lets go of the data partition before the folder is unmounted.
    # First everything said so far is written out; then the journal lets go of the data partition.
    assert box.ran[:3] == [["journalctl", "--sync"], ["journalctl", "--relinquish-var"],
                           ["umount", str(box.var / MID)]]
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


def test_a_missing_machine_id_never_stops_the_start(tmp_path, caplog):
    box = Box(tmp_path)
    box.mid_file.write_text("")
    with caplog.at_level(logging.INFO):
        assert logstore.start("v1.2.3", **box.kw()) == 0
    assert box.ran == []
    assert messages(caplog)[-1] == "Logs are not being kept across restarts: this box has no machine ID."


def test_stop_without_a_store_does_nothing(tmp_path):
    box = Box(tmp_path, data_mounted=False)
    assert logstore.stop(**box.kw()) == 0
    assert box.ran == []
