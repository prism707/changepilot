"""Independent post-change verification and regression checks.

Everything here compares two *read-back* `ProjectState` objects (before/after),
two on-disk manifests, two format-validator runs and the declared constraint
locks.  No check trusts the executor's own return value.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .eda_cli import EdaCLI, EdaCliError
from .library import same_value
from .locks import LockSet, check_locks, locks_all_passed
from .planner import Plan
from .state import DrcIssue, ProjectState

SOURCE_SUFFIXES = (".esch2", ".epcb2", ".epan2")


def validate_source_files(
    cli: EdaCLI, root: str | Path, *, rels: list[str] | None = None
) -> dict[str, dict[str, Any]]:
    """Run official `format validate --lenient true` on layout source files.

    The official example fixture itself carries a known baseline format error
    (dangling symbol image BLOB) and an unsupported `.eprj3` folder index, so
    we record per-file error codes and grade *deltas* against baseline rather
    than pretending the baseline is pristine.

    When ``rels`` is supplied only those project-relative files are validated
    (the caller passes the manifest-confirmed changed source files).
    """
    root = Path(root)
    out: dict[str, dict[str, Any]] = {}
    if rels is not None:
        files = [root / rel for rel in rels if Path(rel).suffix.lower() in SOURCE_SUFFIXES]
    else:
        files = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in SOURCE_SUFFIXES)
    for p in files:
        rel = p.relative_to(root).as_posix()
        try:
            raw = cli.validate_format(p, lenient=True)
            val = raw.get("value") if isinstance(raw, dict) else {}
            val = val or {}
            problems = list(val.get("problems") or [])
            errors = [x for x in problems if x.get("severity") == "error"]
            warnings = [x for x in problems if x.get("severity") == "warning"]
            out[rel] = {
                "ok": bool(val.get("ok")),
                "errors": len(errors),
                "warnings": len(warnings),
                "error_codes": sorted({str(x.get("code") or "?") for x in errors}),
                "warning_codes": sorted({str(x.get("code") or "?") for x in warnings}),
                "error_samples": [
                    {
                        str(k): (str(v)[:180] if not isinstance(v, (int, float, bool)) and v is not None else v)
                        for k, v in x.items()
                        if k in ("code", "severity", "message", "path", "file", "line", "column", "detail")
                    }
                    for x in errors[:4]
                ],
            }
        except Exception as exc:  # validation failure is recorded, not hidden
            out[rel] = {"ok": None, "errors": None, "warnings": None, "cli_error": str(exc)[:400]}
    return out


def _issue_dict(i: DrcIssue) -> dict[str, Any]:
    return {
        "domain": i.domain,
        "rule": i.rule,
        "severity": i.severity,
        "objects": list(i.objects),
        "key": i.key(),
        "page": i.page,
        "explanation": (i.payload or {}).get("explanation") or (i.payload or {}).get("message") or "",
    }


def _issue_delta(before: list[DrcIssue], after: list[DrcIssue]) -> dict[str, Any]:
    b = {i.key(): i for i in before}
    a = {i.key(): i for i in after}
    new = [a[k] for k in sorted(set(a) - set(b))]
    removed = [b[k] for k in sorted(set(b) - set(a))]
    return {
        "before_count": len(before),
        "after_count": len(after),
        "new": [_issue_dict(i) for i in new],
        "removed": [_issue_dict(i) for i in removed],
        "unchanged": len(set(a) & set(b)),
    }


def _absorb_subset_residuals(
    new: list[dict[str, Any]], removed: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Distinguish a shrunken pre-existing issue from a genuinely new one.

    EDA issue keys include the object-id list.  Editing one member of a
    multi-object baseline issue (observed on a real board: changing R13's
    value makes R13 drop out of the page-level ``ATTRMATCHCODE`` ERC warning,
    14 objects -> 13 objects) changes the key without creating a new problem.
    Such an "after" issue is a *residual* of a baseline issue when it has the
    same domain/rule/severity/page and its object set is a strict subset of
    the baseline issue's objects.  Only residuals are absorbed; an issue that
    gains any new object, changes rule/severity/page, or has no baseline
    parent stays in ``new`` and still fails the gate.

    Returns ``(truly_new, remaining_removed, absorbed)``.
    """
    truly_new: list[dict[str, Any]] = []
    absorbed: list[dict[str, Any]] = []
    used: set[int] = set()
    for item in new:
        parent_idx: int | None = None
        item_objs = set(item.get("objects") or [])
        for idx, old in enumerate(removed):
            if idx in used:
                continue
            same_class = (
                old.get("domain"),
                old.get("rule"),
                old.get("severity"),
                old.get("page") or "",
            ) == (
                item.get("domain"),
                item.get("rule"),
                item.get("severity"),
                item.get("page") or "",
            )
            old_objs = set(old.get("objects") or [])
            if same_class and item_objs and item_objs < old_objs:
                parent_idx = idx
                break
        if parent_idx is None:
            truly_new.append(item)
            continue
        used.add(parent_idx)
        old = removed[parent_idx]
        absorbed.append(
            {
                "rule": item.get("rule"),
                "severity": item.get("severity"),
                "page": item.get("page") or "",
                "before_objects": len(old.get("objects") or []),
                "after_objects": len(item.get("objects") or []),
                "dropped_objects": sorted(set(old.get("objects") or []) - item_objs),
                "after_key": item.get("key"),
                "baseline_key": old.get("key"),
                "note": "基线已有告警的成员减少（对象集合为基线子集），不是新增告警",
            }
        )
    remaining_removed = [old for idx, old in enumerate(removed) if idx not in used]
    return truly_new, remaining_removed, absorbed


def _drc_by_rule(issues: list[DrcIssue]) -> dict[str, int]:
    out: dict[str, int] = {}
    for i in issues:
        k = f"{i.rule}:{i.severity}"
        out[k] = out.get(k, 0) + 1
    return dict(sorted(out.items()))


def _check(cid: str, name: str, passed: bool, detail: Any) -> dict[str, Any]:
    return {"id": cid, "name": name, "passed": bool(passed), "detail": detail}


def verify_change(
    before: ProjectState,
    after: ProjectState,
    plan: Plan,
    locks: LockSet,
    *,
    manifest_diff: dict[str, Any],
    format_before: dict[str, dict[str, Any]],
    format_after: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    req = plan.request
    checks: list[dict[str, Any]] = []
    details: dict[str, Any] = {}

    target_ok, target_detail = _verify_target_effect(before, after, plan)
    checks.append(_check("target_effect", "目标变更效果（读回）", target_ok, target_detail))
    details["target_effect"] = target_detail

    net_ok, net_detail = _verify_net_topology(before, after, plan)
    checks.append(_check("net_topology", "非目标网络等价性 / 目标网络精确增量", net_ok, net_detail))
    details["net_topology"] = net_detail

    lock_results = check_locks(before, after, locks)
    lock_ok = locks_all_passed(lock_results)
    checks.append(
        _check(
            "constraint_locks",
            "constraints.lock.yaml 约束锁",
            lock_ok,
            {"lock_count": len(lock_results), "passed": lock_ok, "results": lock_results},
        )
    )
    details["locks"] = lock_results

    # ---------------- ERC ----------------
    erc_delta = _issue_delta(before.erc, after.erc)
    new_erc, remaining_erc_removed, erc_absorbed = _absorb_subset_residuals(
        erc_delta["new"], erc_delta["removed"]
    )
    erc_detail = {
        "before_total": erc_delta["before_count"],
        "after_total": erc_delta["after_count"],
        "new": new_erc,
        "removed": remaining_erc_removed,
        "unchanged": erc_delta["unchanged"],
        "changed_existing": erc_absorbed,
    }
    erc_delta = {**erc_delta, "new": new_erc, "removed": remaining_erc_removed, "absorbed": erc_absorbed}
    checks.append(
        _check(
            "erc_clean",
            "ERC 复验：无新增错误或警告",
            len(new_erc) == 0,
            erc_detail,
        )
    )
    details["erc_delta"] = erc_delta

    # ---------------- PCB DRC ----------------
    # Some real projects (observed: typec-555-breath-led after importChanges)
    # get all PCB primitive ids rebuilt by the editor.  Object-id-based DRC
    # keys then rotate for every baseline issue and would mislabel all of them
    # as "new".  When that happens, fall back to an explicit per-rule count
    # delta (never claims 0 violations), and record the primitive-id rotation
    # as evidence.  In the normal branch the comparison stays per-object.
    rotated = [
        des
        for des, pb in before.pcb_components.items()
        if des in after.pcb_components
        and pb.primitive_id
        and after.pcb_components[des].primitive_id
        and pb.primitive_id != after.pcb_components[des].primitive_id
    ]
    allowed_cap = 2 if req.intent == "add_decoupling" else 0
    drc_detail: dict[str, Any] = {
        "before_total": len(before.pcb_drc),
        "after_total": len(after.pcb_drc),
        "before_by_rule": _drc_by_rule(before.pcb_drc),
        "after_by_rule": _drc_by_rule(after.pcb_drc),
        "baseline_state": before.pcb_drc_state,
        "after_state": after.pcb_drc_state,
        "allowed_rule": "new Common:No Connection ≤ 2 for add_decoupling" if req.intent == "add_decoupling" else "none",
    }
    if rotated:
        b_counts = _drc_by_rule(before.pcb_drc)
        a_counts = _drc_by_rule(after.pcb_drc)
        allowed_new = []
        forbidden_new = []
        rule_deltas = {}
        for key in sorted(set(b_counts) | set(a_counts)):
            b_n = b_counts.get(key, 0)
            a_n = a_counts.get(key, 0)
            delta = a_n - b_n
            rule_deltas[key] = {"before": b_n, "after": a_n, "delta": delta}
            if delta > 0:
                rule, _, severity = key.partition(":")
                entry = {
                    "domain": "pcb_drc",
                    "rule": rule,
                    "severity": severity,
                    "delta": delta,
                    "key": f"pcb_drc-count-delta|{rule}|{severity}",
                }
                if req.intent == "add_decoupling" and severity == "No Connection":
                    allowed_new.append(entry)
                else:
                    forbidden_new.append(entry)
        allowed_total = sum(x["delta"] for x in allowed_new)
        drc_ok = len(forbidden_new) == 0 and allowed_total <= allowed_cap
        drc_detail.update(
            {
                "comparison_mode": "rule_count_fallback_primitive_ids_rotated",
                "primitive_ids_rotated": len(rotated),
                "primitive_ids_rotated_designators": sorted(rotated),
                "rule_deltas": rule_deltas,
                "new_forbidden": forbidden_new,
                "new_allowed": allowed_new,
                "removed": [
                    {"rule": k.split(":", 1)[0], "severity": k.split(":", 1)[1], "delta": v["delta"]}
                    for k, v in rule_deltas.items()
                    if v["delta"] < 0
                ],
                "passed": drc_ok,
            }
        )
    else:
        drc_delta = _issue_delta(before.pcb_drc, after.pcb_drc)
        new_drc = drc_delta["new"]
        allowed_new = []
        forbidden_new = []
        for item in new_drc:
            if req.intent == "add_decoupling" and item["severity"] == "No Connection":
                allowed_new.append(item)
            else:
                forbidden_new.append(item)
        drc_ok = len(forbidden_new) == 0 and len(allowed_new) <= allowed_cap
        drc_detail.update(
            {
                "comparison_mode": "per_object_key",
                "new_forbidden": forbidden_new,
                "new_allowed": allowed_new,
                "removed": drc_delta["removed"],
                "passed": drc_ok,
            }
        )
    checks.append(_check("pcb_drc_delta", "PCB DRC 增量复验（对标基线，不伪造 0 违规）", drc_ok, drc_detail))
    details["pcb_drc_delta"] = drc_detail

    # ---------------- format validator ----------------
    changed_source = [
        rel
        for rel in sorted(set(manifest_diff.get("modified", [])) | set(manifest_diff.get("added", [])))
        if rel.lower().endswith(SOURCE_SUFFIXES)
    ]
    fmt_rows: list[dict[str, Any]] = []
    fmt_ok = True
    for rel in changed_source:
        b = format_before.get(rel) or {"errors": 0, "error_codes": [], "ok": None}
        a = format_after.get(rel) or {"errors": None, "error_codes": None, "ok": None}
        row = {"file": rel, "baseline": b, "after": a}
        if a.get("cli_error"):
            row["passed"] = False
            fmt_ok = False
        else:
            b_err = int(b.get("errors") or 0)
            a_err = int(a.get("errors") or 0)
            new_codes = sorted(set(a.get("error_codes") or []) - set(b.get("error_codes") or []))
            row["new_error_codes"] = new_codes
            row["passed"] = (a_err <= b_err) and not new_codes
            if not row["passed"]:
                fmt_ok = False
        fmt_rows.append(row)
    if not changed_source:
        fmt_ok = False
    checks.append(
        _check(
            "file_format_valid",
            "官方 format validate（lenient）改版文件相对基线无新增 error",
            fmt_ok,
            {"changed_source_files": changed_source, "rows": fmt_rows},
        )
    )
    details["format"] = {"rows": fmt_rows}

    # ---------------- manifest ----------------
    manifest_ok = bool(manifest_diff.get("modified") or manifest_diff.get("added") or manifest_diff.get("removed"))
    checks.append(_check("on_disk_change", "工程文件确有落盘修改", manifest_ok, manifest_diff))

    passed = all(c["passed"] for c in checks)
    failed = [c["id"] for c in checks if not c["passed"]]
    return {
        "passed": passed,
        "failed_checks": failed,
        "checks": checks,
        "details": details,
        "manifest_diff": manifest_diff,
        "verdict": "APPLIED" if passed else "ROLLED_BACK",
    }


def _verify_target_effect(before: ProjectState, after: ProjectState, plan: Plan) -> tuple[bool, dict[str, Any]]:
    req = plan.request
    intent = req.intent
    if intent in ("set_value", "replace_part"):
        des = req.target or ""
        b = before.components.get(des)
        a = after.components.get(des)
        if b is None or a is None:
            return False, {"reason": f"{des} 改前或改后不存在", "before_exists": b is not None, "after_exists": a is not None}
        fp_ok = b.identity_hash() == a.identity_hash()
        expected_val = req.value if intent == "set_value" else ((plan.device or {}).get("value") or req.value)
        value_ok = same_value(a.value, expected_val)
        patch = {}
        for act in plan.actions:
            if act.type == "set_component_properties":
                patch = dict(act.params.get("properties_patch") or {})
        prop_mismatch = []
        for k, v in patch.items():
            actual = a.properties.get(k)
            if k == "Value":
                if not same_value(str(actual), str(v)):
                    prop_mismatch.append({"key": k, "expected": v, "actual": actual})
            elif str(actual if actual is not None else "") != str(v if v is not None else ""):
                prop_mismatch.append({"key": k, "expected": v, "actual": actual})
        ok = fp_ok and value_ok and not prop_mismatch
        detail = {
            "designator": des,
            "strategy": "bom_alternate (symbol/footprint/pin-map fixed)",
            "before_value": b.value,
            "after_value": a.value,
            "expected_value": expected_val,
            "identity_unchanged": fp_ok,
            "before_identity": b.connectivity_fingerprint(),
            "after_identity": a.connectivity_fingerprint(),
            "value_matches": value_ok,
            "property_mismatches": prop_mismatch,
            "checked_properties": len(patch),
            "after_bom_identity": {
                "LCSC Part Name": a.properties.get("LCSC Part Name"),
                "Supplier Part": a.properties.get("Supplier Part"),
                "Manufacturer": a.properties.get("Manufacturer"),
                "Manufacturer Part": a.properties.get("Manufacturer Part"),
                "Supplier Footprint": a.properties.get("Supplier Footprint"),
                "Value": a.value,
            },
        }
        return ok, detail

    if intent == "remove_component":
        des = req.target or ""
        b = before.components.get(des)
        a = after.components.get(des)
        bpcb = before.pcb_components.get(des)
        apcb = after.pcb_components.get(des)
        others_ok = True
        changed_others: list[str] = []
        for other, bc in before.components.items():
            if other == des:
                continue
            ac = after.components.get(other)
            if ac is None or ac.identity_hash() != bc.identity_hash():
                others_ok = False
                changed_others.append(other)
        ok = (b is not None) and (a is None) and (apcb is None) and (bpcb is not None) and others_ok
        detail = {
            "designator": des,
            "before_present": b is not None,
            "after_present": a is not None,
            "before_pcb_present": bpcb is not None,
            "after_pcb_present": apcb is not None,
            "other_components_unchanged": others_ok,
            "changed_other_components": changed_others,
        }
        return ok, detail

    if intent == "add_decoupling":
        des = req.designator or ""
        if not des:
            # planner resolves designator into action params
            for act in plan.actions:
                if act.type == "add_decoupling":
                    des = str(act.params.get("designator") or "")
        a = after.components.get(des)
        apcb = after.pcb_components.get(des)
        if a is None:
            return False, {"reason": f"新增位号 {des} 未出现在读回网表", "after_components": sorted(after.components)}
        expected_val = req.value or ""
        expected_fp = str((plan.device or {}).get("footprint_name") or "")
        pin_nets = {num: p.net for num, p in a.pins.items()}
        pin_set = sorted(set(pin_nets.values()) - {""})
        nets_ok = pin_set == sorted(set(req.between)) and all(n in req.between for n in pin_nets.values() if n)
        value_ok = same_value(a.value, expected_val)
        fp_ok = (not expected_fp) or (a.footprint_name.lower() == expected_fp.lower())
        near = req.near
        dist = None
        if near and near in after.pcb_components and apcb is not None:
            npos = after.pcb_components[near]
            dist = round(math.hypot(apcb.x - npos.x, apcb.y - npos.y), 2)
        near_ok = (dist is not None and dist <= 350.0) if (near and near in after.pcb_components) else (apcb is not None)
        ok = (apcb is not None) and nets_ok and value_ok and fp_ok and near_ok and a.unique_id != ""
        detail = {
            "designator": des,
            "value": a.value,
            "expected_value": expected_val,
            "value_matches": value_ok,
            "footprint_name": a.footprint_name,
            "expected_footprint_name": expected_fp,
            "footprint_matches": fp_ok,
            "unique_id": a.unique_id,
            "pins": pin_nets,
            "expected_nets": list(req.between),
            "nets_match": nets_ok,
            "pcb_present": apcb is not None,
            "pcb_placement": apcb.to_dict() if apcb else None,
            "near": near,
            "distance_to_near": dist,
            "near_ok": near_ok,
        }
        return ok, detail

    return False, {"reason": f"未知 intent: {intent}"}


def _verify_net_topology(before: ProjectState, after: ProjectState, plan: Plan) -> tuple[bool, dict[str, Any]]:
    req = plan.request
    bsets = before.pin_sets()
    asets = after.pin_sets()

    allowed_removed: set[str] = set()
    allowed_added: set[str] = set()
    new_pin_net: dict[str, str] = {}
    if req.intent == "remove_component":
        target = req.target or ""
        for members in bsets.values():
            allowed_removed |= {m for m in members if m.split(".", 1)[0] == target}
    if req.intent == "add_decoupling":
        des = req.designator or ""
        for act in plan.actions:
            if act.type == "add_decoupling":
                des = str(act.params.get("designator") or des)
        comp = after.components.get(des)
        if comp is not None:
            allowed_added = {f"{des}.{num}" for num in comp.pins}
            new_pin_net = {f"{des}.{num}": pin.net for num, pin in comp.pins.items()}

    all_before = set().union(*bsets.values()) if bsets else set()
    all_after = set().union(*asets.values()) if asets else set()
    lost = sorted(all_before - all_after)
    gained = sorted(all_after - all_before)
    unexplained_lost = sorted(set(lost) - allowed_removed)
    unexplained_gained = sorted(set(gained) - allowed_added)

    target_nets = set(plan.target_nets)
    all_nets = sorted(set(bsets) | set(asets))
    mutations: list[dict[str, Any]] = []
    for net in all_nets:
        b = bsets.get(net, frozenset())
        a = asets.get(net, frozenset())
        removed_allowed = {p for p in allowed_removed if p in b}
        # Only add pins that actually ended up in this target net.
        added_expected = (
            {p for p in allowed_added if new_pin_net.get(p) == net} if net in target_nets else set()
        )
        expected = (b - removed_allowed) | added_expected
        if expected != a:
            mutations.append(
                {
                    "net": net,
                    "target_net": net in target_nets,
                    "expected_removed": sorted(b - expected),
                    "expected_added": sorted(expected - b),
                    "actual_removed": sorted(b - a),
                    "actual_added": sorted(a - b),
                }
            )
    # For add: new pins must land only in target nets (and both nets must be used; target_effect checks pins)
    new_pin_outside_target: list[str] = []
    if req.intent == "add_decoupling":
        des = next((str(act.params.get("designator")) for act in plan.actions if act.type == "add_decoupling"), req.designator or "")
        comp = after.components.get(des)
        if comp:
            for num, pin in comp.pins.items():
                if pin.net not in target_nets:
                    new_pin_outside_target.append(f"{des}.{num}->{pin.net or '∅'}")
    # removed target component's pins: ensure no lost pin from any other component (already via unexplained_lost)
    ok = not unexplained_lost and not unexplained_gained and not mutations and not new_pin_outside_target
    detail = {
        "baseline_nets": len(bsets),
        "after_nets": len(asets),
        "target_nets": sorted(target_nets),
        "collateral_nets": sorted(set(all_nets) - target_nets),
        "baseline_pin_count": len(all_before),
        "after_pin_count": len(all_after),
        "allowed_removed_pins": sorted(allowed_removed),
        "allowed_added_pins": sorted(allowed_added),
        "lost_pins": lost,
        "gained_pins": gained,
        "unexplained_lost_pins": unexplained_lost,
        "unexplained_gained_pins": unexplained_gained,
        "new_pins_outside_target_nets": new_pin_outside_target,
        "net_mutations": mutations,
        "collateral_net_mutations": len([m for m in mutations if not m["target_net"]]),
        "target_net_mutations": len([m for m in mutations if m["target_net"]]),
    }
    return ok, detail