import pytest


@pytest.fixture(autouse=True)
def no_system_journal(monkeypatch, tmp_path):
    """Timeline events must never reach the journal of the machine running the tests."""
    from ezcam import events

    monkeypatch.setattr(events, "JOURNAL_SOCKET", str(tmp_path / "no-journal-here"))
