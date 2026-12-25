import json

from changepilot.repair import cleanup_dangling_pcb_attrs

MISSING = "aaaaaaaaaaaaaaaa"
CURRENT = "bbbbbbbbbbbbbbbb"


class FakeCli:
    def __init__(self):
        self.calls = 0

    def validate_format(self, path, *, lenient=True):
        self.calls += 1
        if self.calls == 1:
            return {
                "ok": True,
                "value": {
                    "ok": False,
                    "problems": [
                        {
                            "severity": "error",
                            "code": "REF_DANGLING",
                            "message": f'ATTR.parentId 指向的图元 "{MISSING}" 不存在',
                        }
                    ],
                },
            }
        return {"ok": True, "value": {"ok": True, "problems": []}}


def _rec(header, body=None):
    h = json.dumps(header, ensure_ascii=False, separators=(",", ":"))
    if body is None:
        return f"{h}|||\n"
    b = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    return f"{h}||{b}|\n"


def _epcb2():
    return "".join([
        _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "SYMBOL", "uuid": "sym"}),
        _rec({"type": "ATTR", "ticket": 2, "id": "e1_attr"}, {"parentId": "e1", "key": "Pin Name", "value": "VCC"}),
        _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "PCB", "uuid": "pcb"}),
        _rec({"type": "COMPONENT", "ticket": 3, "id": CURRENT}, {"x": 1, "y": 2}),
        _rec({"type": "ATTR", "ticket": 4, "id": "legacy_attr"}, {"parentId": MISSING, "key": "Supplier Part", "value": "C1"}),
        _rec({"type": "ATTR", "ticket": 5, "id": "current_attr"}, {"parentId": CURRENT, "key": "Designator", "value": "R1"}),
    ])


def test_cleanup_removes_only_validator_flagged_orphan_in_pcb_section(tmp_path):
    p = tmp_path / "PCB1.epcb2"
    p.write_text(_epcb2(), encoding="utf-8")
    cli = FakeCli()
    rep = cleanup_dangling_pcb_attrs(cli, p, root=tmp_path)
    assert rep["changed"] is True
    assert rep["removed_count"] == 1
    assert rep["removed"][0]["attr_id"] == "legacy_attr"
    assert rep["format_before"]["errors"] == 1
    assert rep["format_after"]["errors"] == 0
    text = p.read_text(encoding="utf-8")
    assert "legacy_attr" not in text
    assert "e1_attr" in text  # embedded SYMBOL document untouched
    assert "current_attr" in text


def test_cleanup_noop_when_validator_clean(tmp_path):
    p = tmp_path / "PCB1.epcb2"
    original = _epcb2().replace(MISSING, CURRENT)
    p.write_text(original, encoding="utf-8")

    class CleanCli:
        def validate_format(self, path, *, lenient=True):
            return {"ok": True, "value": {"ok": True, "problems": []}}

    rep = cleanup_dangling_pcb_attrs(CleanCli(), p, root=tmp_path)
    assert rep["changed"] is False
    assert p.read_text(encoding="utf-8") == original