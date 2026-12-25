"""Unit tests for baseline_repair's ERP attribute cleanup (no EDA required)."""

from __future__ import annotations

import json

from changepilot.baseline_repair import cleanup_legacy_supplier_overrides


def _write_sch(path, *, device_supplier: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    meta_attrs = (
        {"Supplier Part": "C23186", "Manufacturer Part": "0603WAF5101T5E"}
        if device_supplier
        else {"Supplier Part": "", "Manufacturer Part": ""}
    )
    lines = [
        '{"type":"DOCHEAD","ticket":1}||{"docType":"DEVICE","uuid":"D1"}|',
        '{"type":"META","ticket":2}||' + json.dumps({"attributes": meta_attrs}) + "|",
        '{"type":"ATTR","ticket":3,"id":"a1"}||{"parentId":"p1","key":"Device","value":"D1"}|',
        '{"type":"ATTR","ticket":4,"id":"a2"}||{"parentId":"p1","key":"Designator","value":"R1"}|',
        '{"type":"ATTR","ticket":5,"id":"e_comp_attr_R1_1"}||{"parentId":"p1","key":"Supplier Part","value":"C23189"}|',
        '{"type":"ATTR","ticket":6,"id":"e_comp_attr_R1_2"}||{"parentId":"p1","key":"Manufacturer Part","value":"0603WAF5101T5E"}|',
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_removes_unbacked_legacy_supplier_overrides(tmp_path):
    proj = tmp_path / "demo.eprj3"
    proj.write_text("", encoding="utf-8")
    sch = tmp_path / "sch" / "Schematic1" / "P1.esch2"
    _write_sch(sch, device_supplier=False)

    report = cleanup_legacy_supplier_overrides(proj)

    assert report["removed_count"] == 2
    assert {r["key"] for r in report["removed"]} == {"Supplier Part", "Manufacturer Part"}
    text = sch.read_text(encoding="utf-8")
    assert "e_comp_attr_R1" not in text
    assert '"key":"Supplier Part"' not in text
    assert '"key":"Manufacturer Part"' not in text
    assert '"key":"Designator"' in text


def test_keeps_override_when_device_library_has_metadata(tmp_path):
    proj = tmp_path / "demo.eprj3"
    proj.write_text("", encoding="utf-8")
    sch = tmp_path / "sch" / "Schematic1" / "P1.esch2"
    _write_sch(sch, device_supplier=True)

    report = cleanup_legacy_supplier_overrides(proj)

    assert report["removed_count"] == 0
    assert "e_comp_attr_R1_1" in sch.read_text(encoding="utf-8")