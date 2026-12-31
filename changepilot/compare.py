"""State-to-state comparison used by `changepilot diff` and ChangeBench reports."""

from __future__ import annotations

from typing import Any

from .locks import LockSet, check_locks, locks_all_passed
from .state import ProjectState
from .verifier import _absorb_subset_residuals


def _drc_keys(issues: list[Any]) -> set[str]:
    return {issue.key() for issue in issues}


def diff_states(
    before: ProjectState,
    after: ProjectState,
    locks: LockSet | None = None,
) -> dict[str, Any]:
    """Compare two persisted/read-back :class:`ProjectState` snapshots."""
    b_des = set(before.components)
    a_des = set(after.components)
    changed_components: dict[str, Any] = {}
    for des in sorted(b_des & a_des):
        b = before.components[des]
        a = after.components[des]
        entry: dict[str, Any] = {}
        if b.value != a.value:
            entry["value"] = {"before": b.value, "after": a.value}
        if b.footprint_name != a.footprint_name or b.footprint_uuid != a.footprint_uuid:
            entry["footprint"] = {"before": b.footprint_name, "after": a.footprint_name}
        if b.identity_hash() != a.identity_hash():
            entry["identity_changed"] = True
            entry["pins_before"] = b.pin_to_net
            entry["pins_after"] = a.pin_to_net
        if b.page_name != a.page_name or b.schematic_name != a.schematic_name:
            entry["page"] = {
                "before": f"{b.schematic_name}/{b.page_name}",
                "after": f"{a.schematic_name}/{a.page_name}",
            }
        if entry:
            changed_components[des] = entry

    b_pcb = set(before.pcb_components)
    a_pcb = set(after.pcb_components)
    moved_pcb: dict[str, Any] = {}
    for des in sorted(b_pcb & a_pcb):
        b = before.pcb_components[des]
        a = after.pcb_components[des]
        if b.placement_hash() != a.placement_hash():
            moved_pcb[des] = {
                "before": {"x": b.x, "y": b.y, "rotation": b.rotation, "layer": b.layer},
                "after": {"x": a.x, "y": a.y, "rotation": a.rotation, "layer": a.layer},
            }

    b_nets = before.pin_sets()
    a_nets = after.pin_sets()
    nets_changed: dict[str, Any] = {}
    for net in sorted(set(b_nets) | set(a_nets)):
        b_set = set(b_nets.get(net, frozenset()))
        a_set = set(a_nets.get(net, frozenset()))
        if b_set != a_set:
            nets_changed[net] = {
                "added_members": sorted(a_set - b_set),
                "removed_members": sorted(b_set - a_set),
                "before_count": len(b_set),
                "after_count": len(a_set),
            }

    b_erc = _drc_keys(before.erc)
    a_erc = _drc_keys(after.erc)
    b_pcb_drc = _drc_keys(before.pcb_drc)
    a_pcb_drc = _drc_keys(after.pcb_drc)

    lock_results = check_locks(before, after, locks) if locks is not None else []
    lock_passed = locks_all_passed(lock_results) if locks is not None else True

    new_pcb_issues = [i.to_dict() for i in after.pcb_drc if i.key() not in b_pcb_drc]
    new_non_nc = [i for i in new_pcb_issues if str(i.get("severity")) != "No Connection"]
    new_erc_raw = [{**i.to_dict(), "key": i.key()} for i in after.erc if i.key() not in b_erc]
    removed_erc_raw = [{**i.to_dict(), "key": i.key()} for i in before.erc if i.key() not in a_erc]
    # Same semantics as the per-step ERC gate: a baseline multi-object warning
    # that only lost objects (e.g. edited R13/R14 leave the ATTRMATCHCODE list)
    # is a residual of the existing warning, not a new warning.
    new_erc, absorbed_erc_removed, erc_changed_existing = _absorb_subset_residuals(new_erc_raw, removed_erc_raw)
    strict_violations: list[str] = []
    if locks is not None and not lock_passed:
        strict_violations.append("constraint_locks_failed")
    if new_erc:
        strict_violations.append(f"new_erc={len(new_erc)}")
    if new_non_nc:
        strict_violations.append(f"new_pcb_drc_non_no_connection={len(new_non_nc)}")
    if len(after.pcb_drc) > len(before.pcb_drc):
        strict_violations.append("pcb_drc_total_increased")

    return {
        "before_summary": before.summary(),
        "after_summary": after.summary(),
        "components": {
            "added": sorted(a_des - b_des),
            "removed": sorted(b_des - a_des),
            "changed": changed_components,
        },
        "pcb": {
            "added": sorted(a_pcb - b_pcb),
            "removed": sorted(b_pcb - a_pcb),
            "moved": moved_pcb,
        },
        "nets": {
            "added": sorted(set(a_nets) - set(b_nets)),
            "removed": sorted(set(b_nets) - set(a_nets)),
            "changed": nets_changed,
        },
        "erc": {
            "before_total": len(before.erc),
            "after_total": len(after.erc),
            "new": new_erc,
            "removed": sorted(b_erc - a_erc),
            "changed_existing": erc_changed_existing,
        },
        "pcb_drc": {
            "before_total": len(before.pcb_drc),
            "after_total": len(after.pcb_drc),
            "new": new_pcb_issues,
            "removed": sorted(b_pcb_drc - a_pcb_drc),
        },
        "locks": {"passed": lock_passed, "results": lock_results} if locks is not None else None,
        "strict_violations": strict_violations,
        "strict_passed": not strict_violations,
    }