"""JavaScript snippets executed inside the real 嘉立创 EDA editor via `invoke`.

Only official `eda.*` APIs are used.  The snippets are deliberately verbose
about what they read so every number in a ChangePilot report can be traced
back to an editor read-back rather than to a local guess.
"""

from __future__ import annotations

PROBE_JS = r"""
const info = await eda.dmt_Project.getCurrentProjectInfo();
if (!info || !info.uuid) throw new Error("PROJECT_NOT_READY");
const __t0 = Date.now();
const __timing = {};
const schemas = await eda.dmt_Schematic.getAllSchematicsInfo();
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const schNameByUuid = {};
for (const s of (schemas || [])) schNameByUuid[s.uuid] = s.name;

const pagesMeta = [];
const placements = [];
const erc = [];
for (const p of (pages || [])) {
  const schName = schNameByUuid[p.parentSchematicUuid] || "";
  pagesMeta.push({uuid: p.uuid, name: p.name, schematicName: schName, schematicUuid: p.parentSchematicUuid});
  let comps = [];
  try {
    const tab = await eda.dmt_EditorControl.openDocument(p.uuid);
    await eda.dmt_EditorControl.activateDocument(tab);
    await eda.dmt_EditorControl.waitForDocumentReady(tab);
    comps = await eda.sch_PrimitiveComponent.getAll();
  } catch (e) {
    erc.push({type: "error", rule: "OPEN_PAGE_ERROR", page: p.name, message: String(e && e.message || e)});
    continue;
  }
  for (const c of (comps || [])) {
    const des = String((c.getState_Designator && c.getState_Designator()) || "").trim();
    const ctype = String((c.getState_ComponentType && c.getState_ComponentType()) || "");
    if (!des && ctype !== "netflag") continue;
    const primitiveId = c.getState_PrimitiveId();
    let pinGeometry = [];
    try {
      const g = await eda.sch_SourcePin.getGeometry({
        projectId: info.uuid,
        schematicName: schName,
        pageName: p.name,
        primitiveId,
      });
      if (g && g.ok) pinGeometry = g.value || [];
    } catch (e) { /* geometry is optional for state, required only for wiring */ }
    placements.push({
      designator: des,
      componentType: ctype,
      name: String((c.getState_Name && c.getState_Name()) || ""),
      primitiveId,
      pageName: p.name,
      schematicName: schName,
      pageUuid: p.uuid,
      pinGeometry,
    });
  }
}
// ERC: `sch_Drc.check` returns project-wide violations regardless of which
// page was opened in this loop.  Call once and dedupe by rule+primitives so
// each real violation is counted exactly once.
const pageNameByUuid = {};
for (const pm of pagesMeta) pageNameByUuid[pm.uuid] = pm.name;
try {
  const d = await eda.sch_Drc.check(true, false, true);
  const arr = Array.isArray(d) ? d : (d && d.violations) || [];
  const seen = new Set();
  for (const v of arr) {
    const prims = Array.isArray(v.primitives) ? v.primitives : [];
    const sig = String(v.rule || "") + "|" + String(v.type || "") + "|" +
      prims.map(x => (x && x.primitiveId) ? x.primitiveId : String(x)).sort().join(",");
    if (seen.has(sig)) continue;
    seen.add(sig);
    const sheet = prims.length && prims[0] && prims[0].sheet ? prims[0].sheet : "";
    erc.push({...v, page: pageNameByUuid[sheet] || v.page || "", pageUuid: sheet || ""});
  }
} catch (e) {
  erc.push({type: "error", rule: "ERC_API_ERROR", page: "", message: String(e && e.message || e)});
}

__timing.pages_ms = Date.now() - __t0;
let netlist = null;
let netlistError = null;
try {
  const raw = await eda.sch_Netlist.getNetlist("JLCEDA");
  netlist = JSON.parse(raw);
} catch (e) {
  netlistError = String(e && e.message || e);
}

__timing.netlist_ms = Date.now() - __t0;
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pcbComponents = [];
const pcbDrc = [];
let pcbDrcState = null;
for (const pcb of (pcbs || [])) {
  try {
    const tab = await eda.dmt_EditorControl.openDocument(pcb.uuid);
    await eda.dmt_EditorControl.activateDocument(tab);
    await eda.dmt_EditorControl.waitForDocumentReady(tab);
    const ids = await eda.pcb_PrimitiveComponent.getAllPrimitiveId();
    if (ids && ids.length) {
      const arr = await eda.pcb_PrimitiveComponent.get(ids);
      for (const c of (arr || [])) {
        const des = String((c.getState_Designator && c.getState_Designator()) || "").trim();
        if (!des) continue;
        pcbComponents.push({
          designator: des,
          primitiveId: c.getState_PrimitiveId(),
          x: c.getState_X(),
          y: c.getState_Y(),
          rotation: c.getState_Rotation(),
          layer: c.getState_Layer(),
          pcbUuid: pcb.uuid,
          pcbName: pcb.name,
        });
      }
    }
    const d = await eda.pcb_Drc.checkDetailed({includeGroups: false});
    pcbDrcState = d && d.state ? d.state : "unknown";
    const viol = (d && d.violations) || [];
    for (const v of viol) pcbDrc.push({...v, pcbName: pcb.name});
  } catch (e) {
    pcbDrc.push({type: "error", ruleName: "PCB_API_ERROR", explanation: String(e && e.message || e)});
  }
}

__timing.pcb_ms = Date.now() - __t0;
return {
  _timing: __timing,
  project: {uuid: info.uuid, name: info.name || info.title || ""},
  pages: pagesMeta,
  placements,
  netlist,
  netlistError,
  erc,
  pcbs: (pcbs || []).map(p => ({uuid: p.uuid, name: p.name})),
  pcbComponents,
  pcbDrc,
  pcbDrcState,
};
"""