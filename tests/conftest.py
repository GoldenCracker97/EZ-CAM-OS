import pytest


@pytest.fixture(autouse=True)
def _no_real_box_files(tmp_path, monkeypatch):
    """Tests never touch the real box folders (/run/ezcam, /data, /etc/avahi) or the machine's own
    journal: state left there by one test (a 'Workspace busy' mark, say) would change what later
    tests, or this machine, do, and on a machine with a journal (GitHub's runners) the timeline
    lines the tests check would go there instead."""
    import ezcam.apply
    import ezcam.events
    import ezcam.discovery
    import ezcam.runner
    import ezcam.workspace
    box = tmp_path / "_box"
    monkeypatch.setattr(ezcam.events, "JOURNAL_SOCKET", str(box / "no-journal.socket"))
    monkeypatch.setattr(ezcam.discovery, "SERVICE_FILE", box / "avahi" / "ezcam.service")
    monkeypatch.setattr(ezcam.apply, "RESTART_ASKED", box / "restart-asked.json")
    for name in ("RESTART_ASKED", "EXTRAS_STATE", "HWDECODE_STATE", "ENCODER_KEPT", "ENCODER_CACHE", "FPS_LIMIT"):
        if hasattr(ezcam.runner, name):
            monkeypatch.setattr(ezcam.runner, name, box / name.lower())
    monkeypatch.setattr(ezcam.workspace, "WORKSPACE_BUSY", box / "workspace-busy.json")
