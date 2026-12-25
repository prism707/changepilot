"""Baseline repair for legacy / unrouted 嘉立创 EDA projects.

Two real defects are fixed through official editor capabilities:

1. Legacy projects occasionally carry manual ``Supplier Part`` / ``Manufacturer
   Part`` attribute overrides on schematic components while the embedded
   device library has no supplier metadata (and, in the ``typec-555-breath-led``
   fixture, several of those codes do not even match the part's MPN).  The
   editor's ERC standardization rule (``ATTRMATCHCODE``) then warns on every
   component.  Removing those unbacked overrides lets the device library be the
   single source of truth and clears ERC.
2. Boards that only contain placement / netlist data have ``Import Changes:
   Netlist Error`` and ``Common: No Connection`` PCB DRC errors.  A full
   ``importChanges`` syncs the schematic netlist, then the editor's official
   auto-router (``pcb_Document.startAutoRouting``) routes every open connection.
   The repaired boards are re-read in a fresh session to prove ERC=0, PCB DRC=0.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from .driver import read_state_in_session
from .eda_cli import EdaCLI, EdaCliError
from .project import resolve_project_file, write_json
from .state import ProjectState

LEGACY_SUPPLIER_KEYS = ("Supplier Part", "Manufacturer Part")


def _schematic_files(project_file: Path) -> list[Path]:
    root = project_file.parent if project_file.is_file() else project_file
    return sorted(root.rglob("*.esch2"))


def _device_has_supplier(device_attrs: dict[str, dict[str, Any]], device_uuid: str) -> bool:
    attrs = device_attrs.get(device_uuid) or {}
    return all(str(attrs.get(k) or "").strip() for k in LEGACY_SUPPLIER_KEYS)


def _device_attrs_from_esch2(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Return (device_uuid -> META.attributes, component_parent_id -> designator)."""
    devices: dict[str, dict[str, Any]] = {}
    comps: dict[str, str] = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if "||" in line:
            left, right = line.split("||", 1)
            try:
                head = json.loads(left)
            except Exception:
                head = {}
            if head.get("type") == "DOCHEAD" and '"docType":"DEVICE"' in line and i + 1 < len(lines):
                try:
                    hb = json.loads(right.rstrip("|"))
                    ml, mr = lines[i + 1].split("||", 1)
                    mb = json.loads(mr.rstrip("|"))
                except Exception:
                    i += 1
                    continue
                duuid = str(hb.get("uuid") or "")
                if duuid:
                    devices[duuid] = dict(mb.get("attributes") or {})
                i += 2
                continue
            if head.get("type") == "ATTR":
                try:
                    b = json.loads(right.rstrip("|"))
                except Exception:
                    b = {}
                if b.get("key") == "Designator" and b.get("value") and b.get("parentId"):
                    comps[str(b["parentId"])] = str(b["value"])
        i += 1
    return devices, comps


def cleanup_legacy_supplier_overrides(
    project_file: Path,
    state: ProjectState | None = None,
    *,
    backup_dir: Path | None = None,
) -> dict[str, Any]:
    """Remove legacy per-component Supplier Part / Manufacturer Part attrs.

    Only components whose embedded device library has no matching supplier
    metadata are touched; every removal is recorded with component designator,
    attribute key and old value for the ECO / evidence trail.
    """
    project_file = resolve_project_file(str(project_file))
    removed: list[dict[str, Any]] = []
    changed_files: list[str] = []
    for sch in _schematic_files(project_file):
        devices, comp_designator = _device_attrs_from_esch2(sch)
        # Map component primitive id -> device uuid from Device attr lines.
        prim_to_device: dict[str, str] = {}
        lines = sch.read_text(encoding="utf-8").splitlines()
        for line in lines:
            if not line.startswith('{"type":"ATTR"') or "||" not in line:
                continue
            try:
                h, r = line.split("||", 1)
                b = json.loads(r.rstrip("|"))
            except Exception:
                continue
            if b.get("key") == "Device" and b.get("parentId") and b.get("value"):
                prim_to_device[str(b["parentId"])] = str(b["value"])
        # Prefer live state's component map when supplied (covers all pages).
        if state is not None:
            for c in state.components.values():
                if c.primitive_id and c.device_uuid:
                    prim_to_device[c.primitive_id] = c.device_uuid
                if c.primitive_id and c.designator:
                    comp_designator[c.primitive_id] = c.designator
        out: list[str] = []
        file_removed = 0
        for line in lines:
            if line.startswith('{"type":"ATTR"') and "e_comp_attr_" in line and "||" in line:
                try:
                    h, r = line.split("||", 1)
                    b = json.loads(r.rstrip("|"))
                except Exception:
                    out.append(line)
                    continue
                key = str(b.get("key") or "")
                pid = str(b.get("parentId") or "")
                dev = prim_to_device.get(pid, "")
                if key in LEGACY_SUPPLIER_KEYS and dev and not _device_has_supplier(devices, dev):
                    removed.append(
                        {
                            "schematic_file": sch.name,
                            "designator": comp_designator.get(pid, ""),
                            "parent_id": pid,
                            "device": dev,
                            "key": key,
                            "old_value": b.get("value"),
                            "reason": "embedded device library has no supplier metadata; override removed",
                        }
                    )
                    file_removed += 1
                    continue
            out.append(line)
        if file_removed:
            if backup_dir is not None:
                backup_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(sch, backup_dir / sch.name)
            sch.write_text("\n".join(out) + "\n", encoding="utf-8")
            changed_files.append(str(sch))
    return {"removed": removed, "removed_count": len(removed), "changed_files": changed_files}


AUTOROUTE_JS = r"""
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
if (!pcbs || !pcbs.length) throw new Error("NO_PCB");
const pcb = pcbs[0];
const tab = await eda.dmt_EditorControl.openDocument(pcb.uuid);
await eda.dmt_EditorControl.activateDocument(tab);
await eda.dmt_EditorControl.waitForDocumentReady(tab);
const imp = await eda.pcb_Document.importChanges(undefined, true);
await new Promise(r => setTimeout(r, 1800));
await eda.pcb_Document.save();
await new Promise(r => setTimeout(r, 800));
if (typeof eda.pcb_Document.startAutoRouting !== "function") {
  return {import_result: imp, autoroute: {error: "START_AUTOROUTING_API_UNAVAILABLE"}};
}
let job;
try {
  job = await eda.pcb_Document.startAutoRouting({optimization: 2});
} catch (e) {
  return {import_result: imp, autoroute: {error: String(e && e.message || e)}};
}
const jobId = job && (job.jobId || job.id || job);
let status = null;
const t0 = Date.now();
for (let i = 0; i < 180; i++) {
  await new Promise(r => setTimeout(r, 1000));
  status = await eda.pcb_Document.getAutoJobStatus(jobId);
  if (status && (status.state === "completed" || status.state === "failed" || status.state === "canceled")) break;
}
let log = null;
try { log = await eda.pcb_Document.getAutoJobLog(jobId); } catch (e) { log = {error: String(e && e.message || e)}; }
const drc = await eda.pcb_Drc.checkDetailed({includeGroups: false});
const saved = await eda.pcb_Document.save();
await new Promise(r => setTimeout(r, 1200));
function summ(d) {
  const by = {};
  for (const v of ((d && d.violations) || [])) {
    const k = String(v.ruleName || "?") + ":" + String(v.errorType || "?");
    by[k] = (by[k] || 0) + 1;
  }
  return {state: d ? d.state : null, total: d ? d.totalCount : null, by};
}
return {
  import_result: imp,
  autoroute: {
    job_id: String(jobId),
    status: status,
    elapsed_ms: Date.now() - t0,
    log: log,
    drc_after: summ(drc),
    saved: saved,
  },
};
"""


def _summarize(state: ProjectState) -> dict[str, Any]:
    return {
        "summary": state.summary(),
        "erc": [
            {"rule": e.rule, "severity": e.severity, "page": e.page, "objects": e.objects}
            for e in state.erc
        ],
        "pcb_drc": [
            {"rule": e.rule, "severity": e.severity, "page": e.page, "objects": e.objects}
            for e in state.pcb_drc
        ],
        "drc_summary": state.drc_summary(),
        "pcb_components": {
            k: {"primitive_id": v.primitive_id, "x": v.x, "y": v.y}
            for k, v in sorted(state.pcb_components.items())
        },
    }


def repair_baseline(
    project: str | Path,
    *,
    run_dir: str | Path | None = None,
    route: bool = True,
    cleanup_supplier: bool = True,
    cli: EdaCLI | None = None,
    timeout_sec: int = 240,
) -> dict[str, Any]:
    """"Repair a project baseline and return a full before/after evidence dict."""
    project_file = resolve_project_file(str(project))
    repo_root = Path(__file__).resolve().parent.parent
    if run_dir is None:
        run_dir = repo_root / "bench" / "results" / "baseline-repair" / project_file.stem
    run_dir = Path(run_dir).expanduser().resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    backup_dir = run_dir / "backup"
    backup_dir.mkdir(parents=True, exist_ok=True)
    # Preserve the original project files (schematic + PCB) for provenance.
    for f in project_file.parent.rglob("*"):
        if f.is_file() and f.suffix in {".esch2", ".epcb2", ".eprj3", ".ecfg"}:
            rel = f.relative_to(project_file.parent)
            dst = backup_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)

    cli = cli or EdaCLI()
    t0 = time.time()
    baseline_state: ProjectState
    sid = cli.open_project(project_file)
    try:
        baseline_state = read_state_in_session(cli, sid)
    finally:
        cli.close_session(sid, destroy=True)

    cleanup_report: dict[str, Any] = {"removed": [], "removed_count": 0, "changed_files": []}
    if cleanup_supplier:
        cleanup_report = cleanup_legacy_supplier_overrides(
            project_file, baseline_state, backup_dir=run_dir / "attr-backup"
        )

    after_cleanup_state: ProjectState | None = None
    if cleanup_report.get("removed_count"):
        sid = cli.open_project(project_file)
        try:
            after_cleanup_state = read_state_in_session(cli, sid)
        finally:
            cli.close_session(sid, destroy=True)

    autoroute_result: dict[str, Any] | None = None
    if route:
        sid = cli.open_project(project_file)
        try:
            autoroute_result = cli.invoke(sid, AUTOROUTE_JS, timeout=timeout_sec)
        finally:
            cli.close_session(sid, destroy=True)

    # Always re-open from disk for the authoritative final state.
    sid = cli.open_project(project_file)
    try:
        final_state = read_state_in_session(cli, sid)
    finally:
        cli.close_session(sid, destroy=True)

    report = {
        "repaired_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "evidence_dir": str(run_dir),
        "project_file": str(project_file),
        "elapsed_sec": round(time.time() - t0, 2),
        "baseline": _summarize(baseline_state),
        "cleanup": cleanup_report,
        "after_cleanup": _summarize(after_cleanup_state) if after_cleanup_state else None,
        "autoroute": autoroute_result,
        "final": _summarize(final_state),
        "final_zero": {
            "erc": len(final_state.erc) == 0,
            "pcb_drc": len(final_state.pcb_drc) == 0,
            "pcb_drc_state": final_state.pcb_drc_state,
        },
    }
    write_json(run_dir / "repair_report.json", report)
    (run_dir / "REPAIR.md").write_text(_render_report(report), encoding="utf-8")
    return report


def _render_report(report: dict[str, Any]) -> str:
    b = report["baseline"]
    f = report["final"]
    ar = report.get("autoroute") or {}
    a = ar.get("autoroute") if isinstance(ar, dict) else None
    lines = [
        "# Baseline Repair Report",
        "",
        f"- 工程：`{report['project_file']}`",
        f"- 修复时间：{report['repaired_at']}",
        f"- 耗时：{report['elapsed_sec']}s",
        "",
        "## 修复前 → 修复后",
        "",
        "| 指标 | 修复前 | 修复后 |",
        "|---|---:|---:|",
        f"| ERC 条目 | {b['drc_summary'].get('erc_total')} | {f['drc_summary'].get('erc_total')} |",
        f"| PCB DRC 条目 | {b['drc_summary'].get('pcb_drc_total')} | {f['drc_summary'].get('pcb_drc_total')} |",
        f"| PCB DRC state | {b['drc_summary'].get('pcb_drc_state')} | {f['drc_summary'].get('pcb_drc_state')} |",
        "",
        "## 动作",
        "",
        f"1. 清除无设备库供应商元数据支撑的组件级 Supplier Part / Manufacturer Part 覆写：{report['cleanup'].get('removed_count', 0)} 条。",
        "2. `pcb_Document.importChanges` 同步原理图网表，清除 Import Changes: Netlist Error。",
    ]
    if a and not a.get("error"):
        lines.append(
            f"3. 官方自动布线（`optimization=2` / ULTRA_FAST）作业 `{a.get('job_id')}`："
            f"state={ (a.get('status') or {}).get('state') }, elapsed_ms={a.get('elapsed_ms')}。"
        )
    elif a:
        lines.append(f"3. 自动布线：{a.get('error')}")
    lines += ["", "## 修复前 DRC 明细", ""]
    for k, v in (b["drc_summary"].get("pcb_drc_by_rule") or {}).items():
        lines.append(f"- {k}: {v}")
    if b.get("erc"):
        for e in b["erc"]:
            lines.append(f"- ERC {e['rule']} ({e['severity']}, page={e.get('page')}): {len(e.get('objects') or [])} objects")
    lines += ["", "## 校验", ""]
    lines.append(f"- 最终 ERC 0：{'PASS' if report['final_zero']['erc'] else 'FAIL'}")
    lines.append(f"- 最终 PCB DRC 0：{'PASS' if report['final_zero']['pcb_drc'] else 'FAIL'}")
    return "\n".join(lines) + "\n"