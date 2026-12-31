import json
from pathlib import Path

import pytest

from changepilot.combo import execute_changeset, parse_changeset, render_changeset_md, split_clauses
from changepilot.locks import LockSet


def _fake_project(tmp_path: Path) -> Path:
    proj = tmp_path / "Demo.eprj3"
    proj.mkdir()
    (proj / "Demo.eprj3").write_text("{}", encoding="utf-8")
    (proj / "note.txt").write_text("v1", encoding="utf-8")
    return proj


def test_split_clauses_handles_semicolon_newline_and_numbering():
    text = "1) 把 R7 改成 1.5kΩ 0603 C22843；2) 给 U6 加一颗 10uF 0805 去耦电容 C20\n把 R10 改成 4.7kΩ 0603"
    clauses = split_clauses(text)
    assert len(clauses) == 3
    assert clauses[0] == "把 R7 改成 1.5kΩ 0603 C22843"
    assert clauses[1].startswith("给 U6 加")
    assert clauses[2] == "把 R10 改成 4.7kΩ 0603"


def test_parse_changeset_parses_multiple_intents_and_lcsc():
    reqs, infos = parse_changeset("把 R7 改成 1.5kΩ 0603 C22843；给 U6 加一颗 10uF 0805 去耦电容 C20 (C1713)")
    assert [r.intent for r in reqs] == ["set_value", "add_decoupling"]
    assert reqs[0].target == "R7" and reqs[0].lcsc == "C22843"
    assert reqs[1].lcsc == "C1713" and reqs[1].near == "U6" and reqs[1].designator == "C20"
    assert len(infos) == 2


def test_parse_changeset_rejects_empty_text():
    with pytest.raises(ValueError):
        parse_changeset("  ;; ")


def test_execute_changeset_applies_all_steps_and_writes_report(tmp_path, monkeypatch):
    proj = _fake_project(tmp_path)
    out = tmp_path / "run"
    calls = []

    def fake_execute(cli, project_path, request, locks, *, run_dir=None, **kw):
        calls.append(request.raw_text)
        rd = Path(run_dir)
        rd.mkdir(parents=True, exist_ok=True)
        (proj / "note.txt").write_text("changed:" + request.raw_text, encoding="utf-8")
        return {
            "status": "applied",
            "verification_passed": True,
            "failed_checks": [],
            "plan_id": "P-1",
            "run_dir": str(rd),
            "eco": None,
            "before_summary": {"components": 3},
            "after_summary": {"components": 3},
            "error": None,
        }

    monkeypatch.setattr("changepilot.combo.execute_change", fake_execute)
    reqs, infos = parse_changeset("把 R1 改成 4.7kΩ 0603；把 R2 改成 10kΩ 0603")
    res = execute_changeset(type("C", (), {})(), proj, reqs, LockSet(), run_dir=out, llm_infos=infos)

    assert res["status"] == "applied"
    assert res["rollback"] == {"performed": False}
    assert [s["status"] for s in res["steps"]] == ["applied", "applied"]
    assert len(calls) == 2
    assert (out / "changeset.json").is_file()
    md = (out / "CHANGESET.md").read_text(encoding="utf-8")
    assert "组合改版变更单" in md and "已应用" in md
    assert res["manifest_diff"]["modified"] == ["note.txt"]
    assert not (out / "snapshot_changeset_before").exists()


def test_execute_changeset_rolls_back_everything_when_a_later_step_fails(tmp_path, monkeypatch):
    proj = _fake_project(tmp_path)
    out = tmp_path / "run"

    def fake_execute(cli, project_path, request, locks, *, run_dir=None, **kw):
        rd = Path(run_dir)
        rd.mkdir(parents=True, exist_ok=True)
        idx = len(list((out / "steps").iterdir())) if (out / "steps").exists() else 0
        if request.target == "R2":
            return {
                "status": "rolled_back",
                "verification_passed": False,
                "failed_checks": ["erc_clean"],
                "run_dir": str(rd),
                "error": "verification_failed",
            }
        (proj / "note.txt").write_text("changed-by-step1", encoding="utf-8")
        return {
            "status": "applied",
            "verification_passed": True,
            "failed_checks": [],
            "run_dir": str(rd),
            "before_summary": {},
            "after_summary": {},
        }

    monkeypatch.setattr("changepilot.combo.execute_change", fake_execute)
    reqs, infos = parse_changeset("把 R1 改成 4.7kΩ 0603；把 R2 改成 10kΩ 0603")
    res = execute_changeset(type("C", (), {})(), proj, reqs, LockSet(), run_dir=out, llm_infos=infos)

    assert res["status"] == "rolled_back"
    rb = res["rollback"]
    assert rb["performed"] is True and rb["failed_step"] == 2 and rb["restored_identical"] is True
    # 第 1 步的真实写入被外层快照整组回滚
    assert (proj / "note.txt").read_text(encoding="utf-8") == "v1"
    assert res["steps"][0]["status"] == "applied" and res["steps"][1]["status"] == "rolled_back"
    md = render_changeset_md(res)
    assert "已整体回滚" in md and "failed_step" in md


def test_execute_changeset_fault_step_injection_rolls_back(tmp_path, monkeypatch):
    proj = _fake_project(tmp_path)
    out = tmp_path / "run"

    def fake_execute(cli, project_path, request, locks, *, run_dir=None, **kw):
        rd = Path(run_dir)
        rd.mkdir(parents=True, exist_ok=True)
        (proj / "note.txt").write_text("changed", encoding="utf-8")
        return {"status": "applied", "verification_passed": True, "failed_checks": [], "run_dir": str(rd), "before_summary": {}, "after_summary": {}}

    monkeypatch.setattr("changepilot.combo.execute_change", fake_execute)
    reqs, infos = parse_changeset("把 R1 改成 4.7kΩ 0603；把 R2 改成 10kΩ 0603；把 R3 改成 10kΩ 0603")
    res = execute_changeset(type("C", (), {})(), proj, reqs, LockSet(), run_dir=out, llm_infos=infos, fault_step=3)

    assert res["status"] == "rolled_back"
    assert res["rollback"]["failed_step"] == 3
    assert res["rollback"]["restored_identical"] is True
    assert (proj / "note.txt").read_text(encoding="utf-8") == "v1"
    assert len(res["steps"]) == 3
