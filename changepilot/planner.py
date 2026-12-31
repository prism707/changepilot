"""Deterministic change planner + impact analysis.

The LLM (when configured) only proposes a `ChangeRequest`.  This module turns
that request into a typed plan using the baseline read-back: target checks,
constraint-lock conflicts, device-library resolution, footprint/pin
compatibility checks and impact analysis.  Executors consume this plan; they
never ask an LLM for coordinates or raw file writes.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

from .change import ChangeRequest
from .eda_cli import EdaCLI
from .library import (
    designator_kind,
    is_multi_element_device,
    rank_value_candidates,
    same_value,
    search_devices,
    select_device_for_replace,
    select_value_candidate,
    symbol_geometry,
)
from .locks import LockSet
from .state import ProjectState

# Properties that must remain bound to the existing device / symbol / footprint.
PROTECTED_PROP_KEYS = {
    "Symbol",
    "SymbolName",
    "Device",
    "DeviceName",
    "Devices",
    "Footprint",
    "FootprintName",
    "Footprints",
    "Unique ID",
    "Designator",
    "3D Model",
    "3D Model Title",
    "3D Model Transform",
    "Key",
    "Sheet",
}

GROUND_HINTS = ("GND", "VSS", "AGND", "DGND", "0V", "GROUND")
POWER_HINTS = ("VCC", "VDD", "VIN", "VBUS", "3V3", "5V", "+5V", "+3V3", "12V", "VBAT")


@dataclass
class Action:
    type: str
    description: str
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "description": self.description, "params": self.params}


@dataclass
class Plan:
    plan_id: str
    request: ChangeRequest
    status: str  # ready | rejected
    target_components: list[str] = field(default_factory=list)
    target_nets: list[str] = field(default_factory=list)
    impact: dict[str, Any] = field(default_factory=dict)
    actions: list[Action] = field(default_factory=list)
    device: dict[str, Any] | None = None
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    precheck_locks: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""

    @property
    def ready(self) -> bool:
        return self.status == "ready"

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "status": self.status,
            "summary": self.summary,
            "request": self.request.to_dict(),
            "target_components": self.target_components,
            "target_nets": self.target_nets,
            "impact": self.impact,
            "device": self.device,
            "actions": [a.to_dict() for a in self.actions],
            "blockers": self.blockers,
            "warnings": self.warnings,
            "precheck_locks": self.precheck_locks,
        }


def _derive_package(footprint_name: str | None) -> str | None:
    if not footprint_name:
        return None
    m = re.search(r"(0201|0402|0603|0805|1206|1210)", footprint_name)
    return m.group(1) if m else None


def _next_designator(state: ProjectState, prefix: str) -> str:
    nums: list[int] = []
    for des in list(state.components) + list(state.pcb_components):
        m = re.fullmatch(rf"{re.escape(prefix)}(\d+)", des or "")
        if m:
            nums.append(int(m.group(1)))
    return f"{prefix}{(max(nums) + 1) if nums else 1}"


def _pick_between_nets(state: ProjectState, req: ChangeRequest) -> list[str]:
    if len(req.between) == 2:
        return [req.between[0], req.between[1]]
    candidate_nets: set[str] = set()
    if req.near and req.near in state.components:
        candidate_nets |= state.component_nets(req.near)
    if not candidate_nets:
        candidate_nets = set(state.nets)
    # Ground first
    gnd = None
    pwr = None
    for n in sorted(candidate_nets):
        up = n.upper()
        if gnd is None and any(h in up for h in GROUND_HINTS):
            gnd = n
        if pwr is None and any(h in up for h in POWER_HINTS):
            pwr = n
    if pwr is None:
        # fallback: most-connected non-ground net
        non_gnd = [n for n in candidate_nets if n != gnd]
        non_gnd.sort(key=lambda n: len(state.nets.get(n, [])), reverse=True)
        pwr = non_gnd[0] if non_gnd else None
    if gnd is None:
        rest = [n for n in candidate_nets if n != pwr]
        gnd = rest[0] if rest else None
    return [n for n in (pwr, gnd) if n]


def _device_summary(dev: dict[str, Any]) -> dict[str, Any]:
    other = dev.get("other_property") or {}
    return {
        "name": dev.get("name"),
        "uuid": dev.get("uuid"),
        "library_uuid": dev.get("library_uuid"),
        "supplier_id": dev.get("supplier_id") or other.get("Supplier Part"),
        "manufacturer": dev.get("manufacturer") or other.get("Manufacturer"),
        "manufacturer_id": dev.get("manufacturer_id") or other.get("Manufacturer Part"),
        "value": other.get("Value"),
        "footprint_name": dev.get("footprint_name"),
        "footprint_uuid": dev.get("footprint_uuid"),
        "symbol_name": dev.get("symbol_name"),
        "symbol_uuid": dev.get("symbol_uuid"),
        "description": dev.get("description"),
    }


def _property_patch(dev: dict[str, Any], existing: dict[str, Any]) -> dict[str, Any]:
    """Business properties to copy from a selected library device.

    Symbol / footprint / unique ID / 3D model bindings are deliberately kept
    from the existing component: this is a drop-in BOM alternate that keeps
    the schematic symbol and PCB footprint fixed.
    """
    other = dict(dev.get("other_property") or {})
    patch: dict[str, Any] = {}
    for k, v in other.items():
        if k in PROTECTED_PROP_KEYS:
            continue
        if v is None:
            continue
        patch[k] = v
    # Ensure canonical fallbacks exist
    for key, val in (
        ("Manufacturer", dev.get("manufacturer")),
        ("Manufacturer Part", dev.get("manufacturer_id")),
        ("Supplier Part", dev.get("supplier_id")),
        ("LCSC Part Name", dev.get("description")),
    ):
        if val and key not in patch:
            patch[key] = val
    if "Description" in existing and dev.get("description"):
        patch["Description"] = dev.get("description")
    return patch


def _strip_legacy_supplier_overrides(
    patch: dict[str, Any],
    existing: dict[str, Any],
    warnings: list[str],
    designator: str,
) -> dict[str, Any]:
    """Do not inject supplier overrides into a legacy custom-device project.

    In the ``typec-555-breath-led`` fixture the embedded device library carries
    no standardized supplier metadata.  Writing component-level ``Supplier
    Part`` / ``Manufacturer Part`` attributes onto such parts makes the editor's
    ERC standardization check (``ATTRMATCHCODE``) warn on that component.  Keep
    updating Value / Manufacturer / LCSC Part Name etc., but skip the two
    override keys when the baseline component has neither, preserving ERC=0.
    """
    has_std = bool(
        str(existing.get("Supplier Part") or "").strip()
        or str(existing.get("Manufacturer Part") or "").strip()
    )
    if has_std:
        return patch
    removed = [k for k in ("Supplier Part", "Manufacturer Part") if k in patch]
    for k in removed:
        patch.pop(k, None)
    if removed:
        warnings.append(
            f"{designator} 所在工程的器件库没有标准化供应商元数据；已跳过写入组件级 "
            f"{' / '.join(removed)} 覆写，避免引入 ERC ATTRMATCHCODE 告警；"
            "Value / Manufacturer / LCSC Part Name 等字段照常更新。"
        )
    return patch


def build_plan_for_request(
    cli: EdaCLI | None,
    session_id: str | None,
    state: ProjectState,
    request: ChangeRequest,
    locks: LockSet,
    *,
    plan_id: str | None = None,
) -> Plan:
    """Plan without touching the project; device lookups use a live session if supplied."""
    req = request
    blockers: list[str] = []
    warnings: list[str] = []
    actions: list[Action] = []
    device: dict[str, Any] | None = None
    precheck_locks: list[dict[str, Any]] = []
    impact: dict[str, Any] = {}
    target_components: list[str] = []
    target_nets: list[str] = []

    # Infer rails for add_decoupling before validation.
    if req.intent == "add_decoupling" and len(req.between) != 2:
        req.between = _pick_between_nets(state, req)
    errors = req.validate()
    if errors:
        blockers.extend(errors)

    pid = plan_id or f"CP-{time.strftime('%Y%m%d-%H%M%S')}-{hashlib.sha1(req.title().encode()).hexdigest()[:6]}"

    # ---- common target checks ---------------------------------------
    if req.intent in ("set_value", "replace_part", "remove_component") and req.target:
        if req.target not in state.components:
            blockers.append(f"目标器件 {req.target} 不在工程 {state.project_uuid[:8]} 的网表中")
        else:
            target_components = [req.target]
            target_nets = sorted(state.component_nets(req.target))
            if req.target in locks.locked_components:
                blockers.append(f"约束冲突：{req.target} 被 locked_components 锁定，不能修改")
                precheck_locks.append({"kind": "component", "name": req.target, "passed": False, "reasons": ["目标被锁定"]})
            if req.intent == "remove_component":
                for reg in locks.locked_regions:
                    pc = state.pcb_components.get(req.target)
                    if pc and reg.contains(pc.x, pc.y):
                        # Region locks require baseline members to survive.
                        blockers.append(f"约束冲突：{req.target} 位于锁区 {reg.name} 内，移除会破坏区域锁")
                        precheck_locks.append({"kind": "region", "name": reg.name, "passed": False, "reasons": [f"目标 {req.target} 在锁区内"]})
            # If changing value/replace, locked nets must not require changing membership;
            # both operations keep pin→net mapping intact, so nothing to precheck beyond target.

    # ---- intent-specific planning -----------------------------------
    if not blockers and req.intent == "set_value":
        existing = state.components[req.target]
        if req.lcsc:
            query = req.lcsc
        else:
            kind = designator_kind(req.target)
            pkg = req.package or _derive_package(existing.footprint_name)
            query = " ".join(x for x in [req.value, pkg, kind] if x)
        warnings.append(f"器件库检索词: {query}")
        if cli is None or not session_id:
            blockers.append("set_value 需要打开 EDA 会话以检索真实器件库（不会伪造器件属性）")
        else:
            found = search_devices(cli, session_id, query, limit=8)
            if req.lcsc and not any(str(d.get("supplier_id") or "").upper() == req.lcsc for d in found):
                found = search_devices(cli, session_id, req.lcsc, limit=8) or found
            dev = select_value_candidate(
                found,
                desired_value=req.value or "",
                existing_footprint=existing.footprint_name,
                package=req.package or _derive_package(existing.footprint_name),
                lcsc=req.lcsc,
            )
            if not dev:
                blockers.append(f"器件库中找不到匹配 {req.value} (封装 {existing.footprint_name}) 的器件；请指定 LCSC 编号或更精确的 query")
            else:
                device = _device_summary(dev)
                device["raw"] = dev
                # pin compatibility check based on real symbol geometry
                pin_ok, pin_msg = _check_pin_compat(cli, session_id, existing.pins, dev)
                if not pin_ok:
                    blockers.append(pin_msg)
                existing_fp = (existing.footprint_name or "").lower()
                cand_fp = str(dev.get("footprint_name") or "").lower()
                if existing_fp and cand_fp and existing_fp != cand_fp:
                    blockers.append(
                        f"候选器件封装 {dev.get('footprint_name')} 与现有封装 {existing.footprint_name} 不一致；"
                        "自动改版只做封装不变的兼容替代，避免未经布局验证的封装变更"
                    )
                patch = _property_patch(dev, existing.properties)
                _strip_legacy_supplier_overrides(patch, existing.properties, warnings, req.target)
                new_value = patch.get("Value") or req.value
                if not same_value(new_value, req.value):
                    warnings.append(f"候选器件 Value={new_value!r} 与请求 {req.value!r} 不完全一致，请复核")
                actions.append(
                    Action(
                        type="set_component_properties",
                        description=f"保持符号/封装/Unique ID 不变，更新 {req.target} 的商业属性为 {device.get('name')}（{new_value}）",
                        params={
                            "designator": req.target,
                            "properties_patch": patch,
                            "expected_value": req.value,
                            "strategy": "bom_alternate",
                        },
                    )
                )
                if state.pcb_components:
                    actions.append(
                        Action(
                            type="sync_pcb",
                            description="将属性变更同步到 PCB（importChanges），清除原理图/PCB 之间的 Netlist Error 并保持既有布线",
                            params={"import_changes": True},
                        )
                    )
                impact["device"] = device
        impact["target"] = req.target
        impact["neighbors"] = state.neighbors(req.target)
        impact["target_nets"] = target_nets
        impact["collateral_nets"] = sorted(set(state.nets) - set(target_nets))
        impact["expected_net_effect"] = "none (pin→net topology must stay identical)"

    elif not blockers and req.intent == "replace_part":
        existing = state.components[req.target]
        query = req.lcsc or req.query or ""
        if cli is None or not session_id:
            blockers.append("replace_part 需要打开 EDA 会话以检索真实器件库")
        else:
            found = search_devices(cli, session_id, query, limit=8)
            dev = select_device_for_replace(found, existing_footprint=existing.footprint_name, lcsc=req.lcsc)
            if not dev:
                blockers.append(f"器件库中找不到替代料 {query!r}")
            else:
                if req.lcsc and str(dev.get("supplier_id") or "").upper() != req.lcsc:
                    blockers.append(f"器件库返回的候选 {dev.get('name')} 不是指定的 LCSC {req.lcsc}，拒绝张冠李戴")
                device = _device_summary(dev)
                device["raw"] = dev
                pin_ok, pin_msg = _check_pin_compat(cli, session_id, existing.pins, dev)
                if not pin_ok:
                    blockers.append(pin_msg)
                candidate_fp = str(dev.get("footprint_name") or "").lower()
                if candidate_fp != (existing.footprint_name or "").lower():
                    blockers.append(
                        f"替代料封装 {dev.get('footprint_name') or '∅'} ≠ 原封装 {existing.footprint_name or '∅'}；"
                        "跨封装替换需要布局重布与 DRC 验证，不在自动 ECO 范围"
                    )
                patch = _property_patch(dev, existing.properties)
                _strip_legacy_supplier_overrides(patch, existing.properties, warnings, req.target)
                actions.append(
                    Action(
                        type="set_component_properties",
                        description=f"采用兼容替代料 {dev.get('name')}（{req.lcsc or ''}）替换 {req.target} 的商业/BOM 属性，保持符号、封装与布局绑定不变",
                        params={
                            "designator": req.target,
                            "properties_patch": patch,
                            "expected_value": patch.get("Value") or existing.value,
                            "strategy": "bom_alternate",
                        },
                    )
                )
                if state.pcb_components:
                    actions.append(
                        Action(
                            type="sync_pcb",
                            description="将属性变更同步到 PCB（importChanges），清除原理图/PCB 之间的 Netlist Error 并保持既有布线",
                            params={"import_changes": True},
                        )
                    )
        impact["target"] = req.target
        impact["neighbors"] = state.neighbors(req.target)
        impact["target_nets"] = target_nets
        impact["collateral_nets"] = sorted(set(state.nets) - set(target_nets))
        impact["expected_net_effect"] = "none (drop-in alternate keeps pin→net topology identical)"

    elif not blockers and req.intent == "remove_component":
        existing = state.components[req.target]
        actions.append(
            Action(
                type="remove_component",
                description=f"从图页 {existing.schematic_name}/{existing.page_name} 移除 {req.target}（保留公共母线上的其他引脚与导线）",
                params={
                    "designator": req.target,
                    "primitive_id": existing.primitive_id,
                    "schematic_name": existing.schematic_name,
                    "page_name": existing.page_name,
                    "with_wires": False,
                },
            )
        )
        actions.append(
            Action(
                type="sync_pcb",
                description="将原理图变更导入 PCB（importChanges），删除对应的 PCB 封装",
                params={"import_changes": True},
            )
        )
        impact["target"] = req.target
        impact["neighbors"] = state.neighbors(req.target)
        impact["target_nets"] = target_nets
        impact["collateral_nets"] = sorted(set(state.nets) - set(target_nets))
        impact["expected_net_effect"] = "target pins removed from incident nets only"

    elif not blockers and req.intent == "add_decoupling":
        # Resolve designator/page
        new_des = req.designator or _next_designator(state, "C")
        req.designator = new_des
        if new_des in state.components or new_des in state.pcb_components:
            blockers.append(f"位号 {new_des} 已存在；请指定新的 designator")
        page_info = None
        near = req.near
        if req.page:
            for p in state.pages:
                if p.get("name") == req.page or f"{p.get('schematicName')}/{p.get('name')}" == req.page:
                    page_info = {"schematicName": p.get("schematicName"), "pageName": p.get("name"), "pageUuid": p.get("uuid")}
                    break
            if not page_info:
                blockers.append(f"找不到指定图页 {req.page}")
        elif near and near in state.components:
            c = state.components[near]
            page_info = {"schematicName": c.schematic_name, "pageName": c.page_name, "pageUuid": ""}
        else:
            # pick a page containing both rails
            counts: dict[tuple[str, str], int] = {}
            for p in state.pages:
                pass
            for des, comp in state.components.items():
                if all(net in comp.connected_nets for net in req.between):
                    k = (comp.schematic_name, comp.page_name)
                    counts[k] = counts.get(k, 0) + 1
            if counts:
                best = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
                page_info = {"schematicName": best[0], "pageName": best[1], "pageUuid": ""}
            elif state.pages:
                p = state.pages[0]
                page_info = {"schematicName": p.get("schematicName"), "pageName": p.get("name"), "pageUuid": p.get("uuid")}
            if page_info is None:
                blockers.append("工程没有可用原理图页")
        if near and near not in state.components:
            blockers.append(f"near 指定的目标器件 {near} 不存在")
        if len(req.between) == 2:
            for net in req.between:
                if net not in state.nets:
                    blockers.append(f"目标网络 {net} 不在工程网表中")
        if cli is None or not session_id:
            blockers.append("add_decoupling 需要打开 EDA 会话以检索器件库并读取引脚几何")
        if not blockers:
            pkg = req.package or "0402"
            kind = "capacitor"
            if req.lcsc:
                # Explicit LCSC code: pin the BOM to that exact basic-library part.
                warnings.append(f"器件库检索词: {req.lcsc}")
                found = search_devices(cli, session_id, req.lcsc, limit=30)
                candidates = rank_value_candidates(
                    found, desired_value=req.value or "", existing_footprint=None, package=None, lcsc=req.lcsc, exclude_arrays=True
                )
                if not candidates:
                    candidates = [
                        d for d in found if str(d.get("supplier_id") or "").upper() == req.lcsc.upper() and not is_multi_element_device(d)
                    ]
            else:
                query = f"{req.value} {pkg} {kind}"
                warnings.append(f"器件库检索词: {query}")
                found = search_devices(cli, session_id, query, limit=30)
                candidates = rank_value_candidates(found, desired_value=req.value or "", existing_footprint=None, package=pkg, exclude_arrays=True)
                if not candidates:
                    found = search_devices(cli, session_id, f"{req.value} {kind}", limit=30)
                    candidates = rank_value_candidates(found, desired_value=req.value or "", existing_footprint=None, package=pkg, exclude_arrays=True)
            if req.lcsc and not any(str(c.get("supplier_id") or "").upper() == req.lcsc.upper() for c in candidates):
                blockers.append(f"器件库中找不到指定 LCSC 编号 {req.lcsc} 的 {req.value} 电容")
                candidates = []
            dev = None
            pins: list[Any] = []
            skipped: list[str] = []
            for cand in candidates:
                if not cand.get("symbol_uuid"):
                    continue
                geo = symbol_geometry(cli, session_id, cand.get("symbol_uuid") or "", cand.get("library_uuid") or "")
                cand_pins = (geo or {}).get("pins") or []
                if len(cand_pins) == 2:
                    dev, pins = cand, cand_pins
                    break
                skipped.append(f"{cand.get('name')}({len(cand_pins)}脚)")
            if dev is None:
                if skipped:
                    blockers.append(f"器件库候选 {req.value} 均不是 2 脚去耦电容（已跳过: {', '.join(skipped[:3])}）")
                else:
                    blockers.append(f"器件库中找不到 {req.value} 电容候选")
            else:
                device = _device_summary(dev)
                device["raw"] = dev
                device["pin_count"] = len(pins)
                warnings.append(
                    "新增去耦电容会进入原理图与 PCB 封装层；放置完成后由嘉立创 EDA 官方自动布线（autoRouting）补齐新网络连线，"
                    "并以回读 DRC 结果为准。"
                )
                actions.append(
                    Action(
                        type="add_decoupling",
                        description=(
                            f"在 {page_info['schematicName']}/{page_info['pageName']} 新增 {new_des} ({req.value}, {dev.get('footprint_name')})，"
                            f"连接 {req.between[0]} 与 {req.between[1]}，并同步到 PCB 摆放在 {near or '页内电源器件'} 附近"
                        ),
                        params={
                            "designator": new_des,
                            "library_uuid": dev.get("library_uuid"),
                            "device_name": dev.get("name"),
                            "device_uuid": dev.get("uuid"),
                            "schematic_name": page_info["schematicName"],
                            "page_name": page_info["pageName"],
                            "page_uuid": page_info.get("pageUuid", ""),
                            "rail_net": req.between[0],
                            "ground_net": req.between[1],
                            "near": near,
                            "package": pkg,
                            "pin_count": len(pins),
                        },
                    )
                )
        target_components = [new_des]
        target_nets = list(req.between) if len(req.between) == 2 else []
        impact["target_components"] = target_components
        impact["near"] = near
        impact["neighbors"] = state.neighbors(near) if near and near in state.components else []
        impact["target_nets"] = target_nets
        impact["collateral_nets"] = sorted(set(state.nets) - set(target_nets))
        impact["expected_net_effect"] = "new target pins added to target nets only; all other nets exact"

    if blockers:
        status = "rejected"
    else:
        status = "ready"
        summary = f"{_intent_label(req)}：{req.target or req.designator or ''} → {req.value or (device or {}).get('name', '')}"
    if "summary" not in locals():
        summary = f"{_intent_label(req)}：{req.target or req.designator or ''}"

    return Plan(
        plan_id=pid,
        request=req,
        status=status,
        target_components=target_components,
        target_nets=target_nets,
        impact=impact,
        actions=actions,
        device=device,
        blockers=blockers,
        warnings=warnings,
        precheck_locks=precheck_locks,
        summary=summary,
    )


def _intent_label(req: ChangeRequest) -> str:
    return {
        "set_value": "改值",
        "replace_part": "兼容替代料",
        "remove_component": "移除器件",
        "add_decoupling": "新增去耦电容",
    }.get(req.intent, req.intent or "未知请求")


def _check_pin_compat(
    cli: EdaCLI, session_id: str, existing_pins: dict[str, Any], dev: dict[str, Any]
) -> tuple[bool, str]:
    sym = dev.get("symbol") or {}
    su = dev.get("symbol_uuid") or sym.get("uuid")
    lu = sym.get("libraryUuid") or dev.get("library_uuid")
    if not su or not lu:
        return False, f"候选器件 {dev.get('name')} 缺少符号信息，无法验证引脚兼容"
    geo = symbol_geometry(cli, session_id, su, lu)
    pins = (geo or {}).get("pins") or []
    if not pins:
        return False, f"候选器件 {dev.get('name')} 符号几何为空，无法验证引脚兼容"
    cand_nums = {str(p.get("pinNumber") or "").strip() for p in pins if str(p.get("pinNumber") or "").strip()}
    existing_nums = {str(k).strip() for k in existing_pins}
    if cand_nums != existing_nums:
        return False, f"候选器件 {dev.get('name')} 引脚集合 {sorted(cand_nums)} 与现有 {sorted(existing_nums)} 不一致，拒绝非 drop-in 替换"
    return True, ""