"""组合改版（ChangeSet / combo）：把一组自然语言改版请求拆成有序步骤。

设计要点
--------
* 每一步都复用单步 ECO 流水线 ``execute_change``：快照 → 计划 → 真实写入 →
  重新打开工程回读 → 验证 → （单步失败也会先回滚该步）；
* 组合层在开始前额外持有一份**整个组合的外层快照**：只要任意一步没有到
  ``applied``，整个工程原子回滚到组合开始前，并逐字节核验恢复一致；
* 全部步骤都通过后，额外输出累计 diff（基线 → 终态）与面向人的
  ``CHANGESET.md`` 变更单，便于评审直接查看每一步和最终结果。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from pathlib import Path
from typing import Any

from .change import ChangeRequest
from .compare import diff_states
from .eda_cli import EdaCLI
from .locks import LockSet
from .project import (
    build_manifest,
    diff_manifests,
    resolve_project_file,
    restore_snapshot,
    snapshot_project,
    write_json,
)
from .runner import execute_change
from .state import ProjectState

REPO_ROOT = Path(__file__).resolve().parent.parent

_CLAUSE_SEP = re.compile(r"[;；\n]+")
_CLAUSE_PREFIX = re.compile(r"^(?:\d{1,2}\s*[)）.、:：]|[①②③④⑤⑥⑦⑧⑨⑩])\s*")


def _slug(text: str) -> str:
    s = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "-", text).strip("-")
    return (s[:28] or "step")


def split_clauses(text: str) -> list[str]:
    """把一条组合改版文本拆成多条单步请求（支持中文分号、换行、1) / ① 编号）。"""
    raw = (text or "").strip()
    if not raw:
        return []
    out: list[str] = []
    for part in _CLAUSE_SEP.split(raw):
        clause = part.strip()
        if not clause:
            continue
        clause = _CLAUSE_PREFIX.sub("", clause).strip()
        clause = clause.strip("。").strip()
        if clause:
            out.append(clause)
    return out


def parse_changeset(
    text: str,
    *,
    provider: Any = None,
    allow_fallback: bool = True,
) -> tuple[list[ChangeRequest], list[dict[str, Any]]]:
    """拆分并逐条解析为 ChangeRequest；任意一条解析/校验失败即整体拒绝。"""
    from .llm import parse_request

    clauses = split_clauses(text)
    if not clauses:
        raise ValueError("组合改版请求为空：请用「；」或换行分隔多条改版请求")
    requests: list[ChangeRequest] = []
    infos: list[dict[str, Any]] = []
    errors: list[str] = []
    for idx, clause in enumerate(clauses, 1):
        if provider is not None:
            req, info = parse_request(clause, provider=provider, allow_fallback=allow_fallback)
        else:
            req, info = parse_request(clause)
        errs = req.validate()
        if req.intent == "add_decoupling" and not req.between:
            # 与单步 run 一致：between 留空时由 planner 依据 near 器件的网络自动推断电源/地。
            errs = [e for e in errs if "between" not in e]
        if errs:
            errors.append(f"第 {idx} 条「{clause}」：{'；'.join(errs)}")
        requests.append(req)
        infos.append(info or {})
    if errors:
        raise ValueError("组合改版请求解析失败：" + " | ".join(errors))
    return requests, infos


def default_changeset_dir(requests: list[ChangeRequest]) -> Path:
    base = REPO_ROOT / "runs"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"{stamp}_combo{len(requests)}"
    p = base / name
    i = 2
    while p.exists():
        p = base / f"{name}_{i}"
        i += 1
    return p


def _read_json(path: Path) -> Any | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _md_escape_cell(text: Any) -> str:
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ")


def render_changeset_md(result: dict[str, Any]) -> str:
    """把组合改版结果渲染成面向人的 CHANGESET.md 变更单。"""
    lines: list[str] = []
    status = result.get("status")
    status_zh = {
        "applied": "已应用（APPLIED，全部步骤通过验证）",
        "rolled_back": "已整体回滚（ROLLED_BACK，任一步失败即原子回滚）",
        "rejected_plan": "已拒绝（REJECTED_PLAN，未写入工程）",
        "error": "异常（ERROR）",
    }.get(status, str(status))
    lines.append("# ChangePilot · 组合改版变更单（ChangeSet ECO）")
    lines.append("")
    lines.append(f"- **组合编号**：`{result.get('combo_id')}`")
    lines.append(f"- **状态**：**{status_zh}**")
    lines.append(f"- **生成时间**：{time.strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"- **端到端耗时**：{result.get('timings', {}).get('total_sec')} s")
    lines.append(f"- **工程**：`{result.get('project_name') or ''}`")
    lines.append(f"- **组合步骤数**：{len(result.get('steps') or [])}")
    lines.append("")
    lines.append("## 1. 组合改版请求（按执行顺序）")
    lines.append("")
    lines.append("| # | 意图 | 请求 | 解析结果 |")
    lines.append("|---|---|---|---|")
    for step in result.get("steps") or []:
        req = step.get("request") or {}
        detail = []
        if req.get("target"):
            detail.append(f"target=`{req['target']}`")
        if req.get("value"):
            detail.append(f"value=`{req['value']}`")
        if req.get("between"):
            detail.append(f"between=`{'+'.join(req['between'])}`")
        if req.get("near"):
            detail.append(f"near=`{req['near']}`")
        if req.get("designator"):
            detail.append(f"designator=`{req['designator']}`")
        if req.get("package"):
            detail.append(f"package=`{req['package']}`")
        if req.get("lcsc"):
            detail.append(f"lcsc=`{req['lcsc']}`")
        lines.append(
            f"| {step.get('index')} | `{req.get('intent')}` | {_md_escape_cell(step.get('raw_text') or req.get('raw_text') or '')} | "
            + _md_escape_cell(" ".join(detail))
            + " |"
        )
    lines.append("")
    lines.append("## 2. 逐步执行与验证")
    lines.append("")
    lines.append("| # | 状态 | 验证 | 单步耗时(s) | 改前摘要 | 改后摘要 | 证据目录 |")
    lines.append("|---|---|---|---|---|---|---|")
    for step in result.get("steps") or []:
        v = "✅" if step.get("verification_passed") else "❌"
        lines.append(
            "| {idx} | `{st}` | {v} | {dur} | {b} | {a} | `{rd}` |".format(
                idx=step.get("index"),
                st=step.get("status"),
                v=v,
                dur=step.get("elapsed_sec"),
                b=_md_escape_cell(step.get("before_line") or ""),
                a=_md_escape_cell(step.get("after_line") or ""),
                rd=step.get("run_dir"),
            )
        )
    lines.append("")
    lines.append("## 3. 基线 → 终态（累计 diff）")
    lines.append("")
    cum = result.get("cumulative_diff") or {}
    if cum:
        bs = cum.get("before_summary") or {}
        fs = cum.get("after_summary") or {}
        lines.append(f"- **基线**：{json.dumps(bs, ensure_ascii=False)}")
        lines.append(f"- **终态**：{json.dumps(fs, ensure_ascii=False)}")
        comp = cum.get("components") or {}
        lines.append(f"- **器件变更**：新增 {comp.get('added') or '无'}；移除 {comp.get('removed') or '无'}；变更 {list((comp.get('changed') or {}).keys()) or '无'}")
        for des, e in (comp.get("changed") or {}).items():
            lines.append(f"  - `{des}`：{json.dumps(e, ensure_ascii=False)}")
        pcb = cum.get("pcb") or {}
        lines.append(f"- **PCB**：新增 {pcb.get('added') or '无'}；移除 {pcb.get('removed') or '无'}；移动 {list((pcb.get('moved') or {}).keys()) or '无'}")
        nets = cum.get("nets") or {}
        lines.append(f"- **网络**：新增 {nets.get('added') or '无'}；移除 {nets.get('removed') or '无'}；引脚变化 {list((nets.get('changed') or {}).keys()) or '无'}")
        for net, e in (nets.get("changed") or {}).items():
            lines.append(f"  - `{net}`：+{e.get('added_members')} -{e.get('removed_members')}")
        erc = cum.get("erc") or {}
        drc = cum.get("pcb_drc") or {}
        erc_changed = erc.get("changed_existing") or []
        erc_note = f"；基线已有告警成员减少 {len(erc_changed)} 条（对象集合为基线子集，不计新增）" if erc_changed else ""
        lines.append(f"- **ERC**：{erc.get('before_total')} → {erc.get('after_total')}（新增 {len(erc.get('new') or [])}{erc_note}）")
        lines.append(f"- **PCB DRC**：{drc.get('before_total')} → {drc.get('after_total')}（新增 {len(drc.get('new') or [])}）")
        lines.append(f"- **严格校验**：passed={cum.get('strict_passed')} violations={cum.get('strict_violations') or '无'}")
    else:
        lines.append("- （组合未全部应用或缺少状态文件，无累计 diff）")
    lines.append("")
    lines.append("## 4. 原子性（整组回滚）")
    rb = result.get("rollback") or {}
    lines.append(f"- performed：`{rb.get('performed')}`")
    if rb.get("performed"):
        lines.append(f"- reason：`{rb.get('reason')}`；failed_step：`{rb.get('failed_step')}`")
        lines.append(f"- restored_identical：`{rb.get('restored_identical')}`；restored_files：`{rb.get('restored_files')}`")
    else:
        lines.append("- 全部步骤 applied，无需回滚。")
    if result.get("error"):
        lines.append(f"- error：`{result.get('error')}`")
    lines.append("")
    lines.append("## 5. 证据与复现")
    lines.append("")
    lines.append(f"- `changeset.json`：组合结果（请求 / 每步状态 / 累计 diff / 回滚记录）")
    lines.append(f"- `diff_baseline_to_final.json`：基线状态 vs 终态状态的完整 diff 报告（如已生成）")
    lines.append(f"- `steps/NN_*/`：每一步的完整单步证据（baseline_state / plan / actions / after_state / verification / ECO.md 等）")
    lines.append(f"- `manifest_changeset_before.json` / `manifest_changeset_after.json`：组合前后工程文件哈希清单")
    lines.append("")
    lines.append("> 本变更单由 ChangePilot 自动生成；所有结论仅来自真实嘉立创 EDA 读回与官方工具输出，不含预设结果。")
    lines.append("")
    return "\n".join(lines)


def _summary_line(summary: dict[str, Any] | None) -> str:
    if not summary:
        return ""
    return (
        f"器件 {summary.get('components')} / 网络 {summary.get('nets')} / PCB {summary.get('pcb_components')} "
        f"/ ERC {summary.get('erc_total')} / PCB DRC {summary.get('pcb_drc_total')}"
    )


def execute_changeset(
    cli: EdaCLI,
    project_path: str | Path,
    requests: list[ChangeRequest],
    locks: LockSet,
    *,
    run_dir: str | Path | None = None,
    keep_snapshot: bool = False,
    llm_infos: list[dict[str, Any]] | None = None,
    fault_step: int | None = None,
) -> dict[str, Any]:
    """执行组合改版：逐步单步 ECO + 外层快照原子回滚。

    ``fault_step`` 仅用于自测：在指定步骤（1-based）执行前强制判失败，
    验证外层快照确实把已应用的前序步骤一并回滚。
    """
    started = time.time()
    t: dict[str, Any] = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    if not requests:
        raise ValueError("组合改版至少需要一条请求")
    eprj3 = resolve_project_file(project_path)
    root = eprj3.parent
    rd = Path(run_dir).expanduser().resolve() if run_dir else default_changeset_dir(requests)
    if rd.exists() and any(rd.iterdir()):
        raise FileExistsError(f"run 目录已存在且非空，拒绝覆盖: {rd}")
    rd.mkdir(parents=True, exist_ok=True)

    combo_id = f"CPC-{time.strftime('%Y%m%d-%H%M%S')}-{hashlib.sha1('|'.join(r.title() for r in requests).encode('utf-8')).hexdigest()[:6]}"
    snap_dir = rd / "snapshot_changeset_before"
    snap = snapshot_project(eprj3, snap_dir)
    baseline_manifest = snap["files"]
    write_json(rd / "manifest_changeset_before.json", baseline_manifest)

    status = "error"
    error: str | None = None
    rollback: dict[str, Any] | None = None
    steps: list[dict[str, Any]] = []
    baseline_state: dict[str, Any] | None = None
    final_state: dict[str, Any] | None = None
    project_name = eprj3.stem

    try:
        for idx, req in enumerate(requests, 1):
            step_dir = rd / "steps" / f"{idx:02d}_{_slug(req.title())}"
            t0 = time.time()
            if fault_step is not None and idx == fault_step:
                res: dict[str, Any] = {
                    "status": "rolled_back",
                    "run_dir": str(step_dir),
                    "verification_passed": False,
                    "failed_checks": ["injected_fault"],
                    "error": f"显式注入故障（--fault-step {idx}）：仅用于验证整组回滚路径",
                }
            else:
                try:
                    res = execute_change(
                        cli,
                        project_path,
                        req,
                        locks,
                        run_dir=step_dir,
                        dry_run=False,
                        llm_info=(llm_infos[idx - 1] if llm_infos else None),
                        keep_snapshot=False,
                        fault_injection=None,
                    )
                except Exception as exc:  # noqa: BLE001 - 单步异常也要触发整组回滚
                    res = {
                        "status": "error",
                        "run_dir": str(step_dir),
                        "verification_passed": False,
                        "failed_checks": [],
                        "error": f"{type(exc).__name__}: {exc}",
                    }
            elapsed = round(time.time() - t0, 2)
            if idx == 1:
                baseline_state = _read_json(step_dir / "baseline_state.json")
                if isinstance(baseline_state, dict):
                    pname = (baseline_state.get("project") or {}).get("name")
                    if pname:
                        project_name = str(pname)
            if res.get("status") == "applied":
                st = _read_json(step_dir / "after_state.json")
                if isinstance(st, dict):
                    final_state = st
            steps.append(
                {
                    "index": idx,
                    "raw_text": req.raw_text or req.title(),
                    "request": req.to_dict(),
                    "status": res.get("status"),
                    "verification_passed": res.get("verification_passed"),
                    "failed_checks": res.get("failed_checks") or [],
                    "plan_id": res.get("plan_id"),
                    "run_dir": res.get("run_dir") or str(step_dir),
                    "eco": res.get("eco"),
                    "elapsed_sec": elapsed,
                    "before_summary": res.get("before_summary"),
                    "after_summary": res.get("after_summary"),
                    "before_line": _summary_line(res.get("before_summary")),
                    "after_line": _summary_line(res.get("after_summary")),
                    "error": res.get("error"),
                }
            )
            if res.get("status") != "applied":
                # 任一步失败：整体回滚到组合开始前的外层快照。
                restore_snapshot(snap["snapshot_dir"], root)
                restored = build_manifest(root)
                rollback = {
                    "performed": True,
                    "reason": f"step_{idx}_{res.get('status')}",
                    "failed_step": idx,
                    "failed_step_status": res.get("status"),
                    "failed_checks": res.get("failed_checks") or [],
                    "error": res.get("error"),
                    "restored_identical": restored == baseline_manifest,
                    "restored_files": len(restored),
                }
                write_json(rd / "rollback.json", rollback)
                status = "rejected_plan" if idx == 1 and res.get("status") == "rejected_plan" else "rolled_back"
                error = res.get("error") or f"第 {idx} 步状态为 {res.get('status')}"
                break
        else:
            status = "applied"
            rollback = {"performed": False}
    except Exception as exc:  # noqa: BLE001 - 组合编排异常也必须回滚
        error = f"{type(exc).__name__}: {exc}"
        try:
            restore_snapshot(snap["snapshot_dir"], root)
            restored = build_manifest(root)
            rollback = {
                "performed": True,
                "reason": "changeset_error",
                "error": error,
                "restored_identical": restored == baseline_manifest,
                "restored_files": len(restored),
            }
            write_json(rd / "rollback.json", rollback)
        except Exception:
            rollback = {"performed": False, "error": error}
        status = "error"

    manifest_after = build_manifest(root)
    write_json(rd / "manifest_changeset_after.json", manifest_after)
    manifest_diff = diff_manifests(baseline_manifest, manifest_after)

    cumulative: dict[str, Any] | None = None
    if status == "applied" and baseline_state and final_state:
        try:
            cumulative = diff_states(
                ProjectState.from_dict(baseline_state),
                ProjectState.from_dict(final_state),
                locks,
            )
            write_json(rd / "diff_baseline_to_final.json", cumulative)
        except Exception as exc:  # noqa: BLE001 - 累计 diff 失败不影响单步结论，但要如实记录
            cumulative = {"__error__": f"{type(exc).__name__}: {exc}"}
    t["total_sec"] = round(time.time() - started, 2)

    result: dict[str, Any] = {
        "combo_id": combo_id,
        "status": status,
        "project": str(eprj3),
        "project_name": project_name,
        "request_count": len(requests),
        "steps": steps,
        "cumulative_diff": cumulative,
        "manifest_diff": manifest_diff,
        "rollback": rollback,
        "error": error,
        "timings": t,
        "run_dir": str(rd),
        "changeset_md": str(rd / "CHANGESET.md"),
    }
    write_json(rd / "changeset.json", result)
    md_path = rd / "CHANGESET.md"
    md_path.write_text(render_changeset_md(result), encoding="utf-8")
    if not keep_snapshot:
        shutil.rmtree(snap["snapshot_dir"], ignore_errors=True)
    return result
