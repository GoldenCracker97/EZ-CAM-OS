import pytest


@pytest.fixture(autouse=True)
def no_system_journal(monkeypatch, tmp_path):
    """Timeline events must never reach the journal of the machine running the tests."""
    from ezcam import events

    monkeypatch.setattr(events, "JOURNAL_SOCKET", str(tmp_path / "no-journal-here"))


@pytest.fixture(autouse=True)
def no_real_run_dir(monkeypatch, tmp_path):
    """The stream runner's state files must never land in the real /run (CI is not root)."""
    from ezcam import runner

    monkeypatch.setattr(runner, "HWDECODE_STATE", tmp_path / "hwdecode.json")
    monkeypatch.setattr(runner, "EXTRAS_STATE", tmp_path / "extras.json")
    monkeypatch.setattr(runner, "BRB_STATE", tmp_path / "brb.json")
    monkeypatch.setattr(runner, "FPS_LIMIT", tmp_path / "fps_limit.json")
    monkeypatch.setattr(runner, "HEVC_SLOW", tmp_path / "hevc_slow.json")
    monkeypatch.setattr(runner, "ENCODER_KEPT", tmp_path / "encoder-kept.json")
    monkeypatch.setattr(runner, "RESTART_ASKED", tmp_path / "restart-asked.json")
    monkeypatch.setattr(runner, "DEVICES_IN_USE", tmp_path / "devices-in-use.json")
    monkeypatch.setattr(runner, "NO_VIDEO", tmp_path / "no-video")
    monkeypatch.setattr(runner, "MEDIAMTX_CONFIG", tmp_path / "mediamtx.yml")
    monkeypatch.setattr(runner, "server_answers", lambda: True)
    from ezcam import apply
    monkeypatch.setattr(apply, "RESTART_ASKED", tmp_path / "restart-asked.json")


@pytest.fixture(autouse=True)
def no_real_workspace_mark(monkeypatch, tmp_path):
    """The Workspace's busy mark must never be read from or written to the real /run."""
    from ezcam import workspace

    monkeypatch.setattr(workspace, "WORKSPACE_BUSY", tmp_path / "workspace-busy.json")


@pytest.fixture(autouse=True)
def no_real_live_files(monkeypatch, tmp_path):
    """Live status and live periods stay in the test's own folder."""
    from ezcam import live

    monkeypatch.setattr(live, "LIVE_STATE", tmp_path / "live.json")
    monkeypatch.setattr(live, "LIVE_PERIODS", tmp_path / "live-periods.json")


@pytest.fixture(autouse=True)
def no_real_avahi_file(monkeypatch, tmp_path):
    """The network announcement must never be written to the real /etc/avahi."""
    from ezcam import discovery

    monkeypatch.setattr(discovery, "SERVICE_FILE", tmp_path / "avahi" / "ezcam.service")
