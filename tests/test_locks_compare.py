from changepilot.compare import diff_states
from changepilot.locks import LockSet, check_locks, locks_all_passed
from changepilot.state import DrcIssue, ProjectState


def _state(vcc_members=None, r1_value="10kΩ", extra=None, r1_x=100.0):
    vcc = ["R1.1", "U1.4"] + list(vcc_members or [])
    comps = {
        "R1": {
            "designator": "R1", "unique_id": "u-r1", "value": r1_value,
            "footprint_name": "R0603", "footprint_uuid": "fp-r",
            "device_name": "RES", "device_uuid": "dev-r",
            "symbol_name": "RES", "symbol_uuid": "sym-r",
            "schematic_name": "Schematic1", "page_name": "P1",
            "pins": {"1": {"name": "1", "net": "VCC"}, "2": {"name": "2", "net": "GND"}},
        },
        "U1": {
            "designator": "U1", "unique_id": "u-u1", "value": "IC",
            "footprint_name": "SOIC-8", "footprint_uuid": "fp-u",
            "device_name": "IC", "device_uuid": "dev-u",
            "symbol_name": "IC", "symbol_uuid": "sym-u",
            "schematic_name": "Schematic1", "page_name": "P1",
            "pins": {"4": {"name": "VCC", "net": "VCC"}, "1": {"name": "GND", "net": "GND"},
                     "2": {"name": "IO", "net": "SIG"}},
        },
    }
    pcb = {
        "R1": {"designator": "R1", "primitive_id": "pr1", "x": r1_x, "y": 100, "rotation": 0, "layer": 1},
        "U1": {"designator": "U1", "primitive_id": "pu1", "x": 120, "y": 100, "rotation": 0, "layer": 1},
    }
    for des, info in (extra or {}).items():
        comps[des] = {
            "designator": des, "unique_id": f"u-{des}", "value": info.get("value", "100nF"),
            "footprint_name": "C0603", "footprint_uuid": "fp-c",
            "device_name": "CAP", "device_uuid": "dev-c",
            "symbol_name": "CAP", "symbol_uuid": "sym-c",
            "schematic_name": "Schematic1", "page_name": "P1",
            "pins": {"1": {"name": "1", "net": info["pins"][0]}, "2": {"name": "2", "net": info["pins"][1]}},
        }
        pcb[des] = {"designator": des, "primitive_id": f"p{des}", "x": info.get("x", 200), "y": 100, "rotation": 0, "layer": 1}
    return ProjectState.from_dict({
        "project": {"uuid": "proj", "name": "demo"},
        "pages": [{"name": "P1", "schematicName": "Schematic1"}],
        "components": comps,
        "nets": {"VCC": vcc, "GND": ["R1.2", "U1.1", "C3.2"] if extra else ["R1.2", "U1.1"],
                 "SIG": ["U1.2"]},
        "pcb_components": pcb,
        "erc": [],
        "pcb_drc": [],
        "pcb_drc_state": "passed",
    })


def test_locks_pass_when_only_new_decoupling_added_to_preserve_members():
    locks = LockSet.from_dict({
        "locked_components": ["U1"],
        "locked_nets": [{"name": "VCC", "mode": "preserve_members"}, {"name": "GND", "mode": "preserve_members"}],
        "locked_regions": [{"name": "keepout", "bounds": [90, 90, 110, 110], "forbid_new": True}],
    })
    before = _state()
    after = _state(vcc_members=["C3.1"], extra={"C3": {"pins": ["VCC", "GND"]}})
    results = check_locks(before, after, locks)
    assert locks_all_passed(results) is True


def test_lock_rejects_change_to_locked_component_and_exact_net():
    locks = LockSet.from_dict({
        "locked_components": ["U1"],
        "locked_nets": [{"name": "VCC", "mode": "exact"}],
    })
    before = _state()
    after = _state(vcc_members=["C3.1"], r1_value="4.7kΩ", extra={"C3": {"pins": ["VCC", "GND"]}})
    results = check_locks(before, after, locks)
    by_kind = {(r["kind"], r["name"]): r for r in results}
    assert by_kind[("net", "VCC")]["passed"] is False
    # U1 itself unchanged -> component lock still passes; R1 change is not U1.
    assert by_kind[("component", "U1")]["passed"] is True
    assert locks_all_passed(results) is False


def test_region_forbid_new_blocks_new_component_inside_keepout():
    locks = LockSet.from_dict({
        "locked_regions": [{"name": "keepout", "bounds": [150, 50, 250, 150], "forbid_new": True}],
    })
    before = _state()
    after = _state(vcc_members=["C3.1"], extra={"C3": {"pins": ["VCC", "GND"], "x": 200}})
    results = check_locks(before, after, locks)
    assert results[0]["passed"] is False
    assert any("禁止新增" in r for r in results[0]["reasons"])


def test_diff_states_strict_flags_total_drc_increase():
    before = _state()
    after = _state(vcc_members=["C3.1"], extra={"C3": {"pins": ["VCC", "GND"]}})
    before.pcb_drc = []
    after.pcb_drc = [
        DrcIssue(domain="pcb_drc", rule="Common", severity="No Connection", objects=["p1"], payload={}, page="PCB1")
    ]
    d = diff_states(before, after, LockSet())
    assert d["pcb"]["added"] == ["C3"]
    assert d["strict_passed"] is False
    assert "pcb_drc_total_increased" in d["strict_violations"]