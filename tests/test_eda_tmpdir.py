from pathlib import Path

from changepilot.eda_cli import _default_tmpdir


def test_default_tmpdir_stays_beside_repo():
    p = _default_tmpdir()
    assert p.name == ".tmp"
    assert p.parent.name == "changepilot"


def test_default_tmpdir_can_be_overridden(monkeypatch, tmp_path):
    monkeypatch.setenv("CHANGEPILOT_TMPDIR", str(tmp_path))
    assert _default_tmpdir() == tmp_path