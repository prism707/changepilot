"""Typed action executors: the only module that mutates a project.

Every mutation is performed through official 嘉立创 EDA source/PCB APIs inside
an editor session, and every executor returns raw EDA responses as evidence.
Read-back and pass/fail decisions live in `verifier.py`; rollback lives in
`runner.py` via the pre-change snapshot.
"""

from __future__ import annotations

import json
import math
from typing import Any

from .eda_cli import EdaCLI, EdaCliError
from .planner import PROTECTED_PROP_KEYS
from .state import Component, ProjectState


# Keys rejected by SCH_SourcePrimitiveComponent.update (managed by the editor).
RESERVED_UPDATE_KEYS = [
    "Symbol",
    "SymbolName",
    "Device",
    "DeviceName",
    "Devices",
    "Footprint",
    "FootprintName",
    "Footprints",
    "Unique ID",
]


def _js(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _page_for(comp: Component, state: ProjectState) -> dict[str, Any]:
    for p in state.pages:
        if p.get("name") == comp.page_name and (not comp.schematic_name or p.get("schematicName") == comp.schematic_name):
            return p
    raise EdaCliError(f"找不到器件 {comp.designator} 所在图页 {comp.schematic_name}/{comp.page_name}")


def _open_page_js(page_uuid: str) -> str:
    return f"""
const tab = await eda.dmt_EditorControl.openDocument({_js(page_uuid)});
await eda.dmt_EditorControl.activateDocument(tab);
await eda.dmt_EditorControl.waitForDocumentReady(tab);
"""


def _unwrap_js(var: str, out: str) -> str:
    """Normalize Source* API responses that may be either raw or {ok,value}."""
    return f"""
const {out}_raw = {var};
let {out} = null;
if ({out}_raw && Object.prototype.hasOwnProperty.call({out}_raw, "ok")) {{
  if (!{out}_raw.ok) {{
    const em = {out}_raw.error && {out}_raw.error.message ? {out}_raw.error.message : JSON.stringify({out}_raw).slice(0, 400);
    throw new Error("{out} failed: " + em);
  }}
  {out} = {out}_raw.value;
}} else {{
  {out} = {out}_raw;
}}
"""


def apply_set_component_properties(cli: EdaCLI, session_id: str, state: ProjectState, action_params: dict[str, Any]) -> dict[str, Any]:
    des = str(action_params["designator"])
    comp = state.components.get(des)
    if comp is None:
        raise EdaCliError(f"基线中不存在器件 {des}")
    page = _page_for(comp, state)
    patch = dict(action_params.get("properties_patch") or {})
    code = _open_page_js(page["uuid"]) + f"""
const info = await eda.dmt_Project.getCurrentProjectInfo();
const projectId = info.uuid;
const schematicName = {_js(comp.schematic_name)};
const pageName = {_js(comp.page_name)};
const resGetRaw = await eda.sch_SourcePrimitiveComponent.get({{projectId, schematicName, pageName, designator: {_js(des)}}});
let resGet = null;
if (resGetRaw && Object.prototype.hasOwnProperty.call(resGetRaw, "ok")) {{
  if (!resGetRaw.ok) throw new Error("get failed: " + JSON.stringify(resGetRaw).slice(0, 400));
  resGet = resGetRaw.value;
}} else {{ resGet = resGetRaw; }}
if (!resGet) throw new Error("get returned no component for {des}");
const primitiveId = resGet.primitiveId;
const oldProps = resGet.properties || {{}};
const reserved = {_js(RESERVED_UPDATE_KEYS)};
const newProps = {{}};
for (const k of Object.keys(oldProps)) {{
  if (!reserved.includes(k)) newProps[k] = oldProps[k];
}}
const patch = {_js(patch)};
for (const k of Object.keys(patch)) {{
  if (!reserved.includes(k)) newProps[k] = patch[k];
}}
const updRaw = await eda.sch_SourcePrimitiveComponent.update({{projectId, schematicName, pageName, primitiveId, properties: newProps}});
let updVal = null;
if (updRaw && Object.prototype.hasOwnProperty.call(updRaw, "ok")) {{
  if (!updRaw.ok) throw new Error("update failed: " + JSON.stringify(updRaw).slice(0, 600));
  updVal = updRaw.value;
}} else {{ updVal = updRaw; }}
await new Promise(r => setTimeout(r, 1200));
const backRaw = await eda.sch_SourcePrimitiveComponent.get({{projectId, schematicName, pageName, designator: {_js(des)}}});
let back = null;
if (backRaw && Object.prototype.hasOwnProperty.call(backRaw, "ok")) {{
  if (!backRaw.ok) throw new Error("readback failed: " + JSON.stringify(backRaw).slice(0, 400));
  back = backRaw.value;
}} else {{ back = backRaw; }}
const appliedProps = (back && back.properties) || {{}};
const matched = {{}};
for (const k of Object.keys(patch)) matched[k] = {{expected: patch[k], actual: appliedProps[k] ?? null, equal: String(appliedProps[k] ?? "") === String(patch[k] ?? "")}};
return {{
  primitiveId,
  old_value: oldProps["Value"] ?? null,
  updated: updVal,
  readback_value: appliedProps["Value"] ?? null,
  readback_properties: appliedProps,
  patch_matched: matched,
  rotation: back ? back.rotation : null,
  x: back ? back.x : null,
  y: back ? back.y : null,
}};
"""
    return cli.invoke(session_id, code, timeout=90)


def apply_remove_component(cli: EdaCLI, session_id: str, state: ProjectState, action_params: dict[str, Any]) -> dict[str, Any]:
    des = str(action_params["designator"])
    comp = state.components.get(des)
    if comp is None:
        raise EdaCliError(f"基线中不存在器件 {des}")
    page = _page_for(comp, state)
    code = _open_page_js(page["uuid"]) + f"""
const info = await eda.dmt_Project.getCurrentProjectInfo();
const projectId = info.uuid;
const schematicName = {_js(comp.schematic_name)};
const pageName = {_js(comp.page_name)};
const resGetRaw = await eda.sch_SourcePrimitiveComponent.get({{projectId, schematicName, pageName, designator: {_js(des)}}});
let resGet = null;
if (resGetRaw && Object.prototype.hasOwnProperty.call(resGetRaw, "ok")) {{
  if (!resGetRaw.ok) throw new Error("get failed: " + JSON.stringify(resGetRaw).slice(0, 400));
  resGet = resGetRaw.value;
}} else {{ resGet = resGetRaw; }}
if (!resGet) throw new Error("component not found: {des}");
const primitiveId = resGet.primitiveId;
const removeRaw = await eda.sch_SourcePrimitiveComponent.remove({{projectId, schematicName, pageName, primitiveId, withWires: false}});
let removeVal = null;
if (removeRaw && Object.prototype.hasOwnProperty.call(removeRaw, "ok")) {{
  if (!removeRaw.ok) throw new Error("remove failed: " + JSON.stringify(removeRaw).slice(0, 600));
  removeVal = removeRaw.value;
}} else {{ removeVal = removeRaw; }}
await new Promise(r => setTimeout(r, 1200));
const backRaw = await eda.sch_SourcePrimitiveComponent.get({{projectId, schematicName, pageName, designator: {_js(des)}}});
let back = null;
let backOk = null;
if (backRaw && Object.prototype.hasOwnProperty.call(backRaw, "ok")) {{
  backOk = backRaw.ok;
  back = backRaw.value ?? null;
}} else {{ back = backRaw; backOk = !!backRaw; }}
return {{primitiveId, removed: removeVal, still_present: back ? {{
  primitiveId: back.primitiveId, properties: back.properties
}} : null, still_present_ok: backOk}};
"""
    return cli.invoke(session_id, code, timeout=90)


def _schematic_geometry_for_cap(
    state: ProjectState,
    page_name: str,
    schematic_name: str,
    rail_net: str,
    ground_net: str,
) -> dict[str, Any]:
    """Compute a free grid slot to the right of all pins/bodies for a 2-pin cap.

    Picks the rail/ground pin pair with minimal estimated Manhattan wire length
    (pins at different y required so the two L-shaped routes cannot meet at the
    capacitor), places the capacitor at the midpoint y, and connects each real
    symbol pin after add/rotate via read-back geometry.  All inputs come from
    baseline live pin geometry and read-back pins, not hard-coded coordinates.
    """
    page_comps = [
        c
        for c in state.components.values()
        if c.page_name == page_name and c.schematic_name == schematic_name
    ]
    if not page_comps:
        raise EdaCliError(f"图页 {schematic_name}/{page_name} 上没有找到基线器件")
    pins: list[dict[str, Any]] = []
    max_pin_x = -1e18
    max_body_x = -1e18
    for comp in page_comps:
        for g in comp.pin_geometry:
            num = str(g.get("pinNumber") or "").strip()
            pin = comp.pins.get(num)
            if pin is None:
                continue
            x, y = float(g.get("x")), float(g.get("y"))
            max_pin_x = max(max_pin_x, x)
            bb = g.get("bodyBBox") or {}
            if bb.get("maxX") is not None:
                max_body_x = max(max_body_x, float(bb["maxX"]))
            pins.append({"designator": comp.designator, "pin": num, "x": x, "y": y, "net": pin.net})
    # include component body bboxes even if pins didn't have one
    if not pins:
        raise EdaCliError(f"图页 {schematic_name}/{page_name} 缺少引脚几何，无法定位去耦电容")
    rail_pins = [pr for pr in pins if pr["net"] == rail_net]
    gnd_pins = [pg for pg in pins if pg["net"] == ground_net]
    if not rail_pins or not gnd_pins:
        raise EdaCliError(
            f"图页 {page_name} 上缺少 {rail_net}/{ground_net} 引脚，无法定位去耦电容："
            f"rail={len(rail_pins)} ground={len(gnd_pins)}"
        )
    # Snap to the 5-unit schematic grid.  x_new sits to the right of every
    # existing symbol pin/body so the two horizontal wires do not cross symbols.
    x_new = math.ceil(max(max_pin_x + 60.0, max_body_x + 25.0) / 5.0) * 5.0
    # Pick the (rail pin, ground pin) pair that minimizes estimated Manhattan
    # wire length; horizontal runs stay in open space on the right, vertical
    # stubs connect to the real capacitor pin positions read back after add.
    # This works for any symbol pitch (official example 0402 pitch=20; real
    # typec-555 board has horizontal 0603 symbols and no 40-unit vertical pair).
    candidate_pairs = [
        (r, g) for r in rail_pins for g in gnd_pins if abs(r["y"] - g["y"]) >= 10.0
    ]
    if not candidate_pairs:
        raise EdaCliError(
            f"图页 {page_name} 上 {rail_net}/{ground_net} 引脚都位于同一水平线，"
            "两路 L 形走线会在电容处汇合短路；请人工指定或改用垂直配对"
        )

    def _pair_cost(pr: dict[str, Any], pg: dict[str, Any]) -> float:
        return (2.0 * x_new - pr["x"] - pg["x"]) + 0.5 * abs(pr["y"] - pg["y"])

    pr, pg = min(candidate_pairs, key=lambda pair: (_pair_cost(pair[0], pair[1]), pair[0]["x"] + pair[1]["x"]))
    center_y = round(((pr["y"] + pg["y"]) / 2.0) / 5.0) * 5.0
    return {
        "x": x_new,
        "y": center_y,
        "rotation": 90,
        "rail_anchor": {"x": pr["x"], "y": pr["y"], "designator": pr["designator"], "pin": pr["pin"], "net": rail_net},
        "ground_anchor": {"x": pg["x"], "y": pg["y"], "designator": pg["designator"], "pin": pg["pin"], "net": ground_net},
        "wires": [
            [pr["x"], pr["y"], x_new, pr["y"]],
            [pg["x"], pg["y"], x_new, pg["y"]],
        ],
        "pin_expect": [
            {"pin": "1", "x": x_new, "y": pr["y"], "net": rail_net},
            {"pin": "2", "x": x_new, "y": pg["y"], "net": ground_net},
        ],
    }


def _pcb_candidate_positions(
    state: ProjectState,
    near: str | None,
    new_designator: str,
    locked_regions: list[dict[str, Any]] | None = None,
) -> list[list[float]]:
    if near and near in state.pcb_components:
        anchor = state.pcb_components[near]
    elif state.pcb_components:
        anchor = list(state.pcb_components.values())[0]
    else:
        return [[100.0, 100.0]]
    xs = [p.x for p in state.pcb_components.values()]
    ys = [p.y for p in state.pcb_components.values()]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    # Grid around anchor; prefer right side and small displacement.  Coordinates
    # are compared by real DRC in the placement loop, not assumed safe.
    offsets: list[tuple[float, float]] = []
    steps = [45, 90, 140, 200, 270, 350, 440, 540, 650, 770, 900]
    dxs = sorted(set([0.0] + [float(s) for s in steps] + [-float(s) for s in steps]))
    dys = sorted(set([0.0] + [v for s in steps for v in (float(s), -float(s))]))
    for dx in dxs:
        for dy in dys:
            offsets.append((dx + 0.0, dy + 0.0))
    offsets.sort(key=lambda o: (abs(o[0]) + abs(o[1]), abs(o[1]), o[0] < 0))
    forbidden = [r for r in (locked_regions or []) if r.get("forbid_new")]
    # Stay inside the board envelope (not above/left of the layout, where the
    # auto-router treats pads as outside the board and refuses to route).
    lo_x, hi_x = minx - 30.0, maxx + 80.0
    lo_y, hi_y = miny - 30.0, maxy + 80.0
    out: list[list[float]] = []
    seen: set[tuple[float, float]] = set()
    for dx, dy in offsets:
        x, y = round(anchor.x + dx, 4), round(anchor.y + dy, 4)
        if x < lo_x or x > hi_x or y < lo_y or y > hi_y:
            continue
        key = (round(x, 2), round(y, 2))
        if key in seen:
            continue
        seen.add(key)
        blocked = False
        for reg in forbidden:
            b = reg.get("bounds") or []
            if len(b) == 4 and b[0] <= x <= b[2] and b[1] <= y <= b[3]:
                blocked = True
                break
        if blocked:
            continue
        out.append([x, y])
    return out[:140]


def apply_add_decoupling_schematic(
    cli: EdaCLI,
    session_id: str,
    state: ProjectState,
    plan_action_params: dict[str, Any],
) -> dict[str, Any]:
    p = plan_action_params
    page_name = str(p["page_name"])
    sch_name = str(p["schematic_name"])
    designator = str(p["designator"])
    rail_net = str(p["rail_net"])
    ground_net = str(p["ground_net"])
    page = None
    for pg in state.pages:
        if pg.get("name") == page_name and (pg.get("schematicName") == sch_name or not sch_name):
            page = pg
            break
    if page is None:
        raise EdaCliError(f"找不到目标图页 {sch_name}/{page_name}")
    geom = _schematic_geometry_for_cap(state, page_name, sch_name, rail_net, ground_net)
    x, y = geom["x"], geom["y"]

    # ---- 1) add symbol + wires on the schematic --------------------------
    js_add = _open_page_js(page["uuid"]) + f"""
const info = await eda.dmt_Project.getCurrentProjectInfo();
const projectId = info.uuid;
const schematicName = {_js(sch_name)};
const pageName = {_js(page_name)};
const beforeIdsRaw = await eda.sch_PrimitiveComponent.getAll();
const beforeIds = (beforeIdsRaw || []).map(c => c.getState_PrimitiveId());
const addRaw = await eda.sch_SourcePrimitiveComponent.add({{
  projectId, schematicName, pageName,
  libraryUuid: {_js(str(p["library_uuid"]))},
  name: {_js(str(p["device_name"]))},
  x: {float(x)}, y: {float(y)},
  designator: {_js(designator)},
  rotation: {float(geom["rotation"])},
}});
let addVal = null;
if (addRaw && Object.prototype.hasOwnProperty.call(addRaw, "ok")) {{
  if (!addRaw.ok) throw new Error("add failed: " + JSON.stringify(addRaw).slice(0, 600));
  addVal = addRaw.value;
}} else {{ addVal = addRaw; }}
await new Promise(r => setTimeout(r, 900));
let afterComps = await eda.sch_PrimitiveComponent.getAll();
let newComp = (afterComps || []).find(c => String(c.getState_Designator() || "").trim() === {_js(designator)});
if (!newComp) {{
  const ids = await eda.sch_PrimitiveComponent.getAllPrimitiveId();
  for (const id of (ids || [])) {{
    const c = await eda.sch_PrimitiveComponent.get(id);
    if (c && String(c.getState_Designator() || "").trim() === {_js(designator)}) {{ newComp = c; break; }}
  }}
}}
if (!newComp) throw new Error("added component {designator} not found after add");
const newPrimId = newComp.getState_PrimitiveId();
const updRaw = await eda.sch_SourcePrimitiveComponent.update({{
  projectId, schematicName, pageName, primitiveId: newPrimId, rotation: {float(geom["rotation"])},
}});
let updVal = null;
if (updRaw && Object.prototype.hasOwnProperty.call(updRaw, "ok")) {{
  if (!updRaw.ok) throw new Error("rotation update failed: " + JSON.stringify(updRaw).slice(0, 600));
  updVal = updRaw.value;
}} else {{ updVal = updRaw; }}
await new Promise(r => setTimeout(r, 700));
const geoRaw = await eda.sch_SourcePin.getGeometry({{projectId, schematicName, pageName, primitiveId: newPrimId}});
let pinGeo = [];
if (geoRaw && Object.prototype.hasOwnProperty.call(geoRaw, "ok")) {{
  if (!geoRaw.ok) throw new Error("pin geometry failed: " + JSON.stringify(geoRaw).slice(0, 300));
  pinGeo = geoRaw.value || [];
}} else if (Array.isArray(geoRaw)) {{
  pinGeo = geoRaw;
}}
const pinList = (pinGeo || []).map(p => ({{pinNumber: String(p.pinNumber), x: Number(p.x), y: Number(p.y)}}))
  .filter(p => Number.isFinite(p.x) && Number.isFinite(p.y));
const railY = {float(geom["rail_anchor"]["y"])};
const gndY = {float(geom["ground_anchor"]["y"])};
const railAnchorX = {float(geom["rail_anchor"]["x"])};
const gndAnchorX = {float(geom["ground_anchor"]["x"])};
if (pinList.length !== 2) {{
  throw new Error("CAP_PIN_GEOMETRY_UNEXPECTED expected 2 pins, got " + JSON.stringify(pinList));
}}
const [pA, pB] = pinList;
const costAB = Math.abs(pA.y - railY) + Math.abs(pB.y - gndY);
const costBA = Math.abs(pB.y - railY) + Math.abs(pA.y - gndY);
const railPin = costAB <= costBA ? pA : pB;
const gndPin = railPin === pA ? pB : pA;
// Each connection is an L-shaped pair of orthogonal wires: extend the
// existing bus horizontally to the capacitor's x, then a vertical stub to
// the actual symbol pin.  Works for any 2-pin symbol pitch, not just 40.
const wires = [];
function addL(anchorX, anchorY, pin, netName) {{
  // Source API `line` takes a polyline of points: [[x1,y1],[x2,y2]].
  wires.push({{net: netName, line: [[anchorX, anchorY], [pin.x, anchorY]]}});
  if (Math.abs(pin.y - anchorY) > 0.01) {{
    wires.push({{net: netName, line: [[pin.x, anchorY], [pin.x, pin.y]]}});
  }}
}}
addL(railAnchorX, railY, railPin, {_js(rail_net)});
addL(gndAnchorX, gndY, gndPin, {_js(ground_net)});
const pinAssignments = [
  {{pin: railPin.pinNumber, x: railPin.x, y: railPin.y, target_net: {_js(rail_net)}}},
  {{pin: gndPin.pinNumber, x: gndPin.x, y: gndPin.y, target_net: {_js(ground_net)}}},
];
const wireResults = [];
for (const w of wires) {{
  const wRaw = await eda.sch_SourcePrimitiveWire.add({{projectId, schematicName, pageName, line: w.line, net: w.net}});
  let wVal = null;
  if (wRaw && Object.prototype.hasOwnProperty.call(wRaw, "ok")) {{
    if (!wRaw.ok) throw new Error("wire add failed: " + JSON.stringify(wRaw).slice(0, 600));
    wVal = wRaw.value;
  }} else {{ wVal = wRaw; }}
  wireResults.push({{net: w.net, line: w.line, result: wVal}});
  await new Promise(r => setTimeout(r, 250));
}}
try {{
  const persisted = await eda.sch_SourceDocument.waitForPersistReady({{ projectId }});
  if (persisted && persisted.ok === false) {{
    throw new Error("persist failed: " + JSON.stringify(persisted).slice(0, 300));
  }}
}} catch (e) {{
  // close_session also flushes; do not hide a genuine write failure
  throw e;
}}
await new Promise(r => setTimeout(r, 800));
return {{
  added: addVal,
  primitiveId: newPrimId,
  rotation_update: updVal,
  wires: wireResults,
  pin_geometry: pinList,
  pin_assignments: pinAssignments,
  wires_used: wires,
  x: {float(x)}, y: {float(y)}, rotation: {float(geom["rotation"])},
}};
"""
    sch_result = cli.invoke(session_id, js_add, timeout=90)
    return {"schematic": sch_result, "geometry": geom}


def apply_add_decoupling_pcb(
    cli: EdaCLI,
    session_id: str,
    state: ProjectState,
    plan_action_params: dict[str, Any],
    *,
    geometry: dict[str, Any],
    locked_regions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """PCB half of add_decoupling.

    Must run in a *fresh* session opened after the schematic symbol/wire edits
    were saved: the editor only resolves the newly added library device into
    its footprint on reload (same-session `importChanges` otherwise cannot
    find the new PCB component, as observed and proven by rollback test).
    """
    p = plan_action_params
    designator = str(p["designator"])
    near = p.get("near")
    geom = geometry

    # ---- 2) sync PCB and search a low-violation placement ---------------
    candidates = _pcb_candidate_positions(state, near, designator, locked_regions)
    if not candidates:
        raise EdaCliError("无法为新增器件生成任何候选摆放点")
    pcb_uuid = None
    if state.pcb_components:
        first = next(iter(state.pcb_components.values()))
        pcb_uuid = first.pcb_uuid or None
    js_pcb = f"""
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
if (!pcbs || !pcbs.length) throw new Error("NO_PCB");
const pcb = pcbs[0];
const tab = await eda.dmt_EditorControl.openDocument(pcb.uuid);
await eda.dmt_EditorControl.activateDocument(tab);
await eda.dmt_EditorControl.waitForDocumentReady(tab);
// Full import replaces PCB components with new primitive ids.  Legacy
// component attributes stored as separate ATTR primitives (Supplier Part /
// Manufacturer Part / Value, as found in typec-555-breath-led) are not
// tombstoned by importChanges, leaving REF_DANGLING in the saved file.  Delete
// those non-structural attrs first; importChanges rebuilds components and
// their inline attrs from the schematic.  Designator/Device/Footprint are
// kept so the pre-import board remains readable until the import runs.
const preImportCleanup = {{checked: false, legacy_count: 0, deleted: [], errors: []}};
try {{
  const compIds0 = new Set((await eda.pcb_PrimitiveComponent.getAllPrimitiveId()) || []);
  const attrIds0Raw = await eda.pcb_PrimitiveAttribute.getAllPrimitiveId();
  const attrIds0 = (attrIds0Raw && Object.prototype.hasOwnProperty.call(attrIds0Raw, "ok")) ? attrIds0Raw.value : attrIds0Raw;
  if (Array.isArray(attrIds0) && attrIds0.length) {{
    const attrs0Raw = await eda.pcb_PrimitiveAttribute.get(attrIds0);
    const attrs0Val = (attrs0Raw && Object.prototype.hasOwnProperty.call(attrs0Raw, "ok")) ? attrs0Raw.value : attrs0Raw;
    const attrs0 = Array.isArray(attrs0Val) ? attrs0Val : (attrs0Val ? [attrs0Val] : []);
    const keep = new Set(["Designator", "Device", "Footprint"]);
    const legacy = attrs0.filter(a => a && typeof a.getState_ParentPrimitiveId === "function" && typeof a.getState_Key === "function"
      && compIds0.has(String(a.getState_ParentPrimitiveId())) && !keep.has(String(a.getState_Key())));
    preImportCleanup.checked = true;
    preImportCleanup.legacy_count = legacy.length;
    for (const a of legacy) {{
      try {{
        const delRaw = await eda.pcb_PrimitiveAttribute.delete(a.getState_PrimitiveId());
        const delOk = (delRaw && Object.prototype.hasOwnProperty.call(delRaw, "ok")) ? !!delRaw.ok : !!delRaw;
        preImportCleanup.deleted.push({{id: a.getState_PrimitiveId(), parent_id: String(a.getState_ParentPrimitiveId()), key: String(a.getState_Key()), ok: delOk}});
      }} catch (e) {{ preImportCleanup.errors.push(String(e && e.message || e)); }}
    }}
  }} else {{ preImportCleanup.checked = true; }}
}} catch (e) {{ preImportCleanup.error = String(e && e.message || e); }}
const schs = await eda.dmt_Schematic.getAllSchematicsInfo();
const schUuid = (Array.isArray(schs) && schs.length) ? schs[0].uuid : undefined;
const impRaw = await eda.pcb_Document.importChanges(schUuid, true);
await new Promise(r => setTimeout(r, 1800));
// Force-import on some real projects (observed: typec-555-breath-led) rebuilds
// existing PCB component primitive ids but leaves the old attribute primitives
// anchored to deleted parent ids.  Those orphans are invisible debris and make
// the official format validator report REF_DANGLING.  Remove only attributes
// whose parent primitive is not in the current component-id set.
const compIds = new Set((await eda.pcb_PrimitiveComponent.getAllPrimitiveId()) || []);
const orphanCleanup = {{checked: false, orphan_count: 0, deleted: [], errors: []}};
try {{
  const allAttrRaw = await eda.pcb_PrimitiveAttribute.getAllPrimitiveId();
  const allAttrIds = (allAttrRaw && Object.prototype.hasOwnProperty.call(allAttrRaw, "ok")) ? allAttrRaw.value : allAttrRaw;
  if (Array.isArray(allAttrIds) && allAttrIds.length) {{
    const attrsRaw = await eda.pcb_PrimitiveAttribute.get(allAttrIds);
    const attrsVal = (attrsRaw && Object.prototype.hasOwnProperty.call(attrsRaw, "ok")) ? attrsRaw.value : attrsRaw;
    const attrList = Array.isArray(attrsVal) ? attrsVal : (attrsVal ? [attrsVal] : []);
    const orphans = attrList.filter(a => a && typeof a.getState_ParentPrimitiveId === "function" && !compIds.has(String(a.getState_ParentPrimitiveId())));
    orphanCleanup.checked = true;
    orphanCleanup.orphan_count = orphans.length;
    for (const a of orphans) {{
      const aid = a.getState_PrimitiveId();
      try {{
        const delRaw = await eda.pcb_PrimitiveAttribute.delete(aid);
        const delOk = (delRaw && Object.prototype.hasOwnProperty.call(delRaw, "ok")) ? !!delRaw.ok : !!delRaw;
        orphanCleanup.deleted.push({{id: aid, parent_id: String(a.getState_ParentPrimitiveId()), key: String(a.getState_Key ? a.getState_Key() : ""), ok: delOk}});
      }} catch (e) {{ orphanCleanup.errors.push(String(e && e.message || e)); }}
    }}
  }} else {{ orphanCleanup.checked = true; }}
}} catch (e) {{ orphanCleanup.error = String(e && e.message || e); }}
await new Promise(r => setTimeout(r, 500));
let ids = await eda.pcb_PrimitiveComponent.getAllPrimitiveId();
let arr = await eda.pcb_PrimitiveComponent.get(ids);
let target = (arr || []).find(c => String(c.getState_Designator() || "").trim() === {_js(designator)});
if (!target) {{
  ids = await eda.pcb_PrimitiveComponent.getAllPrimitiveId();
  arr = await eda.pcb_PrimitiveComponent.get(ids);
  target = (arr || []).find(c => String(c.getState_Designator() || "").trim() === {_js(designator)});
}}
if (!target) throw new Error("PCB component {designator} not found after importChanges");
const primId = target.getState_PrimitiveId();
const defaultPlacement = {{x: target.getState_X(), y: target.getState_Y(), rotation: target.getState_Rotation(), layer: target.getState_Layer(), primitiveId: primId}};
const candidates = {_js(candidates)};
const results = [];
let best = null;
for (const c of candidates) {{
  await eda.pcb_PrimitiveComponent.modify(primId, {{x: c[0], y: c[1]}});
  await new Promise(r => setTimeout(r, 120));
  const d = await eda.pcb_Drc.checkDetailed({{includeGroups: false}});
  const by = {{}};
  for (const v of ((d && d.violations) || [])) {{
    const k = String(v.ruleName || "?") + ":" + String(v.errorType || "?");
    by[k] = (by[k] || 0) + 1;
  }}
  const res = {{x: c[0], y: c[1], totalCount: d ? d.totalCount : null, state: d ? d.state : null, byRule: by}};
  // New capacitor pins are expected to start as Common:No Connection until
  // the auto-router runs; prefer placements with zero non-NC violations
  // (pad/track/pour spacing), then the lowest total.
  res.blocking_count = (res.totalCount || 0) - (by["Common:No Connection"] || 0);
  results.push(res);
  if (best === null
      || res.blocking_count < best.blocking_count
      || (res.blocking_count === best.blocking_count && res.totalCount < best.totalCount)) {{
    best = res;
  }}
  // A valid spot inside the board with only the 2 expected NC errors cannot be
  // beaten; stop early to keep the placement search fast.
  if (res.blocking_count === 0 && (res.totalCount || 0) <= 2) break;
}}
let finalMove = null;
if (best) {{
  finalMove = await eda.pcb_PrimitiveComponent.modify(primId, {{x: best.x, y: best.y}});
  await new Promise(r => setTimeout(r, 250));
}}
let pourRebuild = null;
try {{
  const pRaw = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
  let pVal = pRaw;
  if (pRaw && Object.prototype.hasOwnProperty.call(pRaw, "ok")) {{
    pVal = pRaw.ok ? pRaw.value : null;
  }}
  pourRebuild = {{ok: !!(pRaw && pRaw.ok !== false), count: Array.isArray(pVal) ? pVal.length : null}};
}} catch (e) {{
  pourRebuild = {{ok: false, error: String(e && e.message || e)}};
}}
// Route the newly added connections with the official auto-router.  Existing
// copper is preserved by the router's default existingPrimitiveMode.
let autoroute = null;
try {{
  if (typeof eda.pcb_Document.startAutoRouting === "function") {{
    await eda.pcb_Document.save();
    await new Promise(r => setTimeout(r, 500));
    const job = await eda.pcb_Document.startAutoRouting({{optimization: 2}});
    const jobId = job && (job.jobId || job.id || job);
    let status = null;
    const arT0 = Date.now();
    for (let i = 0; i < 90; i++) {{
      await new Promise(r => setTimeout(r, 1000));
      status = await eda.pcb_Document.getAutoJobStatus(jobId);
      if (status && (status.state === "completed" || status.state === "failed" || status.state === "canceled")) break;
    }}
    let log = null;
    try {{ log = await eda.pcb_Document.getAutoJobLog(jobId); }} catch (e) {{ log = {{error: String(e && e.message || e)}}; }}
    autoroute = {{job_id: String(jobId), status: status, elapsed_ms: Date.now() - arT0, log: log}};
  }} else {{
    autoroute = {{error: "START_AUTOROUTING_API_UNAVAILABLE"}};
  }}
}} catch (e) {{
  autoroute = {{error: String(e && e.message || e)}};
}}
await new Promise(r => setTimeout(r, 800));
const saved = await eda.pcb_Document.save();
await new Promise(r => setTimeout(r, 500));
const d2 = await eda.pcb_Drc.checkDetailed({{includeGroups: false}});
const by2 = {{}};
for (const v of ((d2 && d2.violations) || [])) {{
  const k = String(v.ruleName || "?") + ":" + String(v.errorType || "?");
  by2[k] = (by2[k] || 0) + 1;
}}
return {{
  import_raw: impRaw,
  pre_import_cleanup: preImportCleanup,
  orphan_cleanup: orphanCleanup,
  new_pcb_primitive_id: primId,
  default_placement: defaultPlacement,
  candidates_tested: results.length,
  candidate_results: results,
  best: best,
  final_move: finalMove,
  pour_rebuild: pourRebuild,
  autoroute: autoroute,
  final_drc: {{totalCount: d2 ? d2.totalCount : null, state: d2 ? d2.state : null, byRule: by2}},
  saved: saved,
}};
"""
    pcb_result = cli.invoke(session_id, js_pcb, timeout=210)
    return {"schematic": {"carried_from_previous_session": True}, "geometry": geom, "pcb": pcb_result}


def apply_sync_pcb(cli: EdaCLI, session_id: str, state: ProjectState) -> dict[str, Any]:
    js = """
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
if (!pcbs || !pcbs.length) throw new Error("NO_PCB");
const pcb = pcbs[0];
const tab = await eda.dmt_EditorControl.openDocument(pcb.uuid);
await eda.dmt_EditorControl.activateDocument(tab);
await eda.dmt_EditorControl.waitForDocumentReady(tab);
const impRaw = await eda.pcb_Document.importChanges(undefined, true);
await new Promise(r => setTimeout(r, 1500));
// Removing a component from a routed board leaves its copper stub behind.
// The DRC reports these as `Common:No Connection` on Track / Via primitives;
// delete the dangling primitives iteratively (deleting one exposes the next
// segment of the stub) until no dangling copper remains.  Only objects of
// type Track/Via flagged No Connection are touched.
const danglingCleanup = {rounds: 0, deleted: [], errors: []};
for (let round = 0; round < 30; round++) {
  await new Promise(r => setTimeout(r, round === 0 ? 400 : 250));
  const dc = await eda.pcb_Drc.checkDetailed({includeGroups: false});
  const targets = ((dc && dc.violations) || []).filter(v => v && v.errorType === "No Connection"
    && (v.obj1Type === "Track" || v.obj1Type === "Via") && v.obj1);
  if (!targets.length) break;
  let n = 0;
  for (const v of targets) {
    try {
      let r = null;
      if (v.obj1Type === "Track") r = await eda.pcb_PrimitiveLine.delete(v.obj1);
      else r = await eda.pcb_PrimitiveVia.delete(v.obj1);
      danglingCleanup.deleted.push({round: round, id: v.obj1, type: v.obj1Type, result: r});
      n++;
    } catch (e) {
      danglingCleanup.errors.push(String(e && e.message || e));
    }
  }
  danglingCleanup.rounds = round + 1;
  if (!n) break;
}
let saved = await eda.pcb_Document.save();
await new Promise(r => setTimeout(r, 600));
const dPre = await eda.pcb_Drc.checkDetailed({includeGroups: false});
const preNC = ((dPre && dPre.violations) || []).filter(v => v && v.errorType === "No Connection").length;
let autoroute = null;
if (preNC > 0) {
  try {
    if (typeof eda.pcb_Document.startAutoRouting === "function") {
      const job = await eda.pcb_Document.startAutoRouting({optimization: 2});
      const jobId = job && (job.jobId || job.id || job);
      let status = null;
      const arT0 = Date.now();
      for (let i = 0; i < 90; i++) {
        await new Promise(r => setTimeout(r, 1000));
        status = await eda.pcb_Document.getAutoJobStatus(jobId);
        if (status && (status.state === "completed" || status.state === "failed" || status.state === "canceled")) break;
      }
      let log = null;
      try { log = await eda.pcb_Document.getAutoJobLog(jobId); } catch (e) { log = {error: String(e && e.message || e)}; }
      autoroute = {job_id: String(jobId), status: status, elapsed_ms: Date.now() - arT0, log: log};
      await new Promise(r => setTimeout(r, 600));
      saved = await eda.pcb_Document.save();
      await new Promise(r => setTimeout(r, 700));
    } else {
      autoroute = {error: "START_AUTOROUTING_API_UNAVAILABLE"};
    }
  } catch (e) {
    autoroute = {error: String(e && e.message || e)};
  }
}
const d = await eda.pcb_Drc.checkDetailed({includeGroups: false});
const by = {};
for (const v of ((d && d.violations) || [])) {
  const k = String(v.ruleName || "?") + ":" + String(v.errorType || "?");
  by[k] = (by[k] || 0) + 1;
}
return {import_raw: impRaw, dangling_cleanup: danglingCleanup, autoroute: autoroute, saved: saved, drc: {totalCount: d ? d.totalCount : null, state: d ? d.state : null, byRule: by}};
"""
    return cli.invoke(session_id, js, timeout=180)