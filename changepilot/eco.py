"""Human-readable ECO change order + machine-readable ECO JSON."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from .change import INTENT_LABELS_ZH
from .planner import Plan
from .project import write_json
from .state import ProjectState

STATUS_LABELS = {
    "applied": "已应用（APPLIED）",
    "rolled_back": "已回滚（ROLLED_BACK）",
    "rejected_plan": "计划被拒绝（REJECTED_PLAN）",
    "planned": "仅计划，未执行（DRY-RUN）",
    "error": "执行异常（ERROR）",
}


def _fmt_bool(v: Any) -> str:
    return "✅ 通过" if v else "❌ 未通过"


def _state_line(st: ProjectState) -> str:
    s = st.summary()
    return (
        f"器件 {s['components']} / 网络 {s['nets']} / PCB 器件 {s['pcb_components']} / "
        f"ERC {s['erc_total']} / PCB DRC {s['pcb_drc_total']}（{s['pcb_drc_state']}）"
    )


def _delta_summary(before: ProjectState, after: ProjectState) -> list[str]:
    lines: list[str] = []
    b_val = {d: c.value for d, c in before.components.items()}
    a_val = {d: c.value for d, c in after.components.items()}
    for d in sorted(set(b_val) | set(a_val)):
        if d not in b_val:
            lines.append(f"- 新增器件 `{d}`：{after.components[d].value}（{after.components[d].footprint_name}）")
        elif d not in a_val:
            lines.append(f"- 移除器件 `{d}`（原值 {b_val[d]}）")
        elif (b_val[d] or "") != (a_val[d] or ""):
            lines.append(f"- 器件 `{d}` 值：`{b_val[d]}` → `{a_val[d]}`")
    for d in sorted(set(before.pcb_components) | set(after.pcb_components)):
        if d not in before.pcb_components:
            p = after.pcb_components[d]
            lines.append(f"- PCB 新增 `{d}` @ ({p.x:.2f}, {p.y:.2f})，旋转 {p.rotation}°，层 {p.layer}")
        elif d not in after.pcb_components:
            lines.append(f"- PCB 移除 `{d}`")
    return lines or ["- 无器件级摘要变化"]


def write_eco_bundle(
    run_dir: str | Path,
    *,
    status: str,
    plan: Plan,
    before: ProjectState | None,
    after: ProjectState | None,
    verification: dict[str, Any] | None,
    actions: list[dict[str, Any]] | None,
    rollback: dict[str, Any] | None,
    error: str | None = None,
    llm_info: dict[str, Any] | None = None,
    elapsed_sec: float | None = None,
) -> dict[str, str]:
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    req = plan.request
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    label = STATUS_LABELS.get(status, status)
    lines: list[str] = []
    lines.append("# ChangePilot · ECO 变更单")
    lines.append("")
    lines.append(f"- **ECO 编号**：`{plan.plan_id}`")
    lines.append(f"- **状态**：**{label}**")
    lines.append(f"- **生成时间**：{now}")
    if elapsed_sec is not None:
        lines.append(f"- **端到端耗时**：{elapsed_sec:.1f} s")
    if before is not None:
        lines.append(f"- **工程**：`{before.project_name or before.project_uuid}`")
        lines.append(f"- **工程 UUID**：`{before.project_uuid}`")
    if llm_info:
        lines.append(f"- **意图前端**：{llm_info.get('provider', '?')} / {llm_info.get('model', '?')}（{llm_info.get('mode', '?')}）")
    lines.append("")
    lines.append("## 1. 变更请求")
    lines.append("")
    if req.raw_text:
        lines.append(f"> {req.raw_text.strip()}")
        lines.append("")
    lines.append(f"- **意图**：`{req.intent}`（{INTENT_LABELS_ZH.get(req.intent, req.intent)}）")
    if req.target:
        lines.append(f"- **目标器件**：`{req.target}`")
    if req.value:
        lines.append(f"- **目标值**：`{req.value}`")
    if req.lcsc:
        lines.append(f"- **目标料号**：`{req.lcsc}`")
    if req.between:
        lines.append(f"- **目标网络**：`{' / '.join(req.between)}`")
    if req.near:
        lines.append(f"- **邻近器件**：`{req.near}`")
    if req.notes:
        lines.append(f"- **备注**：{req.notes}")
    lines.append("")

    lines.append("## 2. 基线（改前实读）")
    lines.append("")
    if before is not None:
        lines.append(f"- {_state_line(before)}")
        lines.append(f"- ERC 明细：`{len(before.erc)}` 条；PCB DRC 分类：`{before.drc_summary().get('pcb_drc_by_rule')}`")
    else:
        lines.append("- 未取得基线读回")
    lines.append("")

    lines.append("## 3. 影响面分析")
    lines.append("")
    lines.append(f"- **目标器件**：{', '.join(f'`{x}`' for x in plan.target_components) or '（由动作决定）'}")
    lines.append(f"- **目标网络**：{', '.join(f'`{x}`' for x in plan.target_nets) or '—'}")
    imp = plan.impact or {}
    if imp.get("neighbors"):
        lines.append(f"- **相邻器件（共享目标网络）**：{', '.join(f'`{x}`' for x in imp['neighbors'])}")
    if imp.get("collateral_nets"):
        lines.append(f"- **附带网络（要求逐引脚等价）**：{', '.join(f'`{x}`' for x in imp['collateral_nets'])}")
    if imp.get("expected_net_effect"):
        lines.append(f"- **预期网络效应**：{imp['expected_net_effect']}")
    dev = plan.device or {}
    if dev.get("name"):
        lines.append(
            f"- **库器件解析**：`{dev.get('name')}` / LCSC `{dev.get('supplier_id') or '—'}` / "
            f"值 `{dev.get('value')}` / 封装 `{dev.get('footprint_name')}`"
        )
        if dev.get("manufacturer_id"):
            lines.append(f"- **厂商料号**：{dev.get('manufacturer') or '—'} / {dev.get('manufacturer_id')}")
    if plan.warnings:
        lines.append("- **计划提示**：")
        for w in plan.warnings:
            lines.append(f"  - {w}")
    if plan.blockers:
        lines.append("- **计划阻塞项**：")
        for b in plan.blockers:
            lines.append(f"  - ❌ {b}")
    lines.append("")

    lines.append("## 4. 计划动作（typed plan）")
    lines.append("")
    if plan.actions:
        for i, act in enumerate(plan.actions, 1):
            lines.append(f"{i}. `{act.type}` — {act.description}")
    else:
        lines.append("- 无动作（计划未通过或仅分析）")
    lines.append("")

    lines.append("## 5. 验证结果")
    lines.append("")
    if verification is None:
        lines.append("- 未进入验证阶段。")
    else:
        lines.append(f"- **总体判定**：{_fmt_bool(verification.get('passed'))}（`{verification.get('verdict')}`）")
        lines.append("")
        lines.append("| 检查项 | 结果 | 说明 |")
        lines.append("|---|---|---|")
        for c in verification.get("checks", []):
            lines.append(f"| {c.get('name')} (`{c.get('id')}`) | {_fmt_bool(c.get('passed'))} | 见 verification.json |")
        lines.append("")
        det = verification.get("details", {})
        te = det.get("target_effect", {})
        if te:
            lines.append("### 目标效果")
            lines.append("")
            if "before_value" in te:
                lines.append(
                    f"- `{te.get('designator')}`：`{te.get('before_value')}` → `{te.get('after_value')}`，"
                    f"期望 `{te.get('expected_value')}`；identity 不变：{te.get('identity_unchanged')}"
                )
                bom = te.get("after_bom_identity") or {}
                lines.append(
                    f"- BOM 身份：Supplier Part `{bom.get('Supplier Part')}` / MPN `{bom.get('Manufacturer Part')}` / "
                    f"LCSC `{bom.get('LCSC Part Name')}`"
                )
            elif "before_present" in te:
                lines.append(
                    f"- `{te.get('designator')}`：改前存在={te.get('before_present')}，改后存在={te.get('after_present')}；"
                    f"PCB 改前={te.get('before_pcb_present')}，改后={te.get('after_pcb_present')}"
                )
            elif "pins" in te:
                pcbp = te.get("pcb_placement") or {}
                lines.append(
                    f"- 新增 `{te.get('designator')}` = `{te.get('value')}`（封装 `{te.get('footprint_name')}`），"
                    f"引脚网络 `{te.get('pins')}`；PCB @ ({pcbp.get('x')}, {pcbp.get('y')})；"
                    f"距 `{te.get('near')}` {te.get('distance_to_near')} 单位"
                )
            lines.append("")
        nt = det.get("net_topology", {})
        if nt:
            lines.append("### 网络等价性")
            lines.append("")
            lines.append(
                f"- 网络数 {nt.get('baseline_nets')} → {nt.get('after_nets')}；引脚数 {nt.get('baseline_pin_count')} → {nt.get('after_pin_count')}"
            )
            lines.append(
                f"- 未解释丢失引脚：{nt.get('unexplained_lost_pins') or '无'}；未解释新增引脚：{nt.get('unexplained_gained_pins') or '无'}；"
                f"网络突变：{len(nt.get('net_mutations') or [])} 条"
            )
            lines.append("")
        d = det.get("pcb_drc_delta", {})
        if d:
            lines.append("### ERC / PCB DRC 复验（增量口径）")
            lines.append("")
            erc = det.get("erc_delta", {})
            lines.append(f"- ERC：{erc.get('before_count')} → {erc.get('after_count')}；新增 {len(erc.get('new') or [])} 条")
            lines.append(f"- PCB DRC：{d.get('before_total')} → {d.get('after_total')}")
            lines.append(f"  - 基线分类：`{d.get('before_by_rule')}`")
            lines.append(f"  - 改后分类：`{d.get('after_by_rule')}`")
            lines.append(f"  - 允许的新增：`{d.get('allowed_rule')}`（实际 {len(d.get('new_allowed') or [])} 条）")
            lines.append(f"  - 禁止的新增：{len(d.get('new_forbidden') or [])} 条")
            lines.append(f"  - 消除的基线问题：{len(d.get('removed') or [])} 条")
            lines.append("")
        fmt = det.get("format", {}).get("rows", [])
        if fmt:
            lines.append("### 官方格式校验（lenient，改版文件）")
            lines.append("")
            for row in fmt:
                lines.append(
                    f"- `{row.get('file')}`：基线 errors={row.get('baseline', {}).get('errors')} → 改后 errors={row.get('after', {}).get('errors')}，"
                    f"新增错误码 {row.get('new_error_codes') or '无'}"
                )
            lines.append("")
        mf = verification.get("manifest_diff") or {}
        lines.append(f"- **落盘变更**：修改 {mf.get('modified')}；新增 {mf.get('added')}；删除 {mf.get('removed')}")
        lines.append("")

    if after is not None:
        lines.append("## 6. 改后读回摘要")
        lines.append("")
        lines.append(f"- {_state_line(after)}")
        for ln in _delta_summary(before, after) if before is not None else []:
            lines.append(ln)
        lines.append("")

    lines.append("## 7. 约束锁复核")
    lines.append("")
    if verification is not None:
        lks = verification.get("details", {}).get("locks", [])
        if lks:
            for r in lks:
                status_txt = "✅ 通过" if r.get("passed") else f"❌ 违反: {r.get('reasons')}"
                lines.append(f"- `{r.get('kind')}` `{r.get('name')}`：{status_txt}")
        else:
            lines.append("- 本次未配置约束锁（LockSet 为空）")
    else:
        lines.append("- 未进入复核阶段")
    lines.append("")

    if rollback:
        lines.append("## 8. 回滚记录")
        lines.append("")
        lines.append(f"- 是否回滚：{rollback.get('performed')}")
        if rollback.get("reason"):
            lines.append(f"- 原因：{rollback.get('reason')} {rollback.get('failed_checks') or ''}")
        if rollback.get("error"):
            lines.append(f"- 异常：{rollback.get('error')}")
        if rollback.get("performed"):
            lines.append(f"- 快照恢复后与改前逐文件一致：{rollback.get('restored_identical')}")
        lines.append("")

    lines.append("## 9. 证据与复现")
    lines.append("")
    lines.append("- `plan.json`：解析后的类型化计划（含目标、影响面、动作参数）")
    lines.append("- `baseline_state.json` / `after_state.json`：真实编辑器读回的改前/改后状态")
    lines.append("- `verification.json`：逐项检查结果（不依赖执行器自报）")
    lines.append("- `format_before.json` / `format_after.json`：官方 format validate 输出摘要")
    lines.append("- `manifest_before.json` / `manifest_after.json`：文件哈希清单")
    if (run_dir / "actions.json").exists():
        lines.append("- `actions.json`：每个动作的真实 EDA API 返回")
    if (run_dir / "rollback.json").exists():
        lines.append("- `rollback.json`：回滚与快照恢复证据")
    lines.append("")
    lines.append(f"> 本 ECO 由 ChangePilot 自动生成；所有结论仅来自真实嘉立创 EDA 读回与官方工具输出，不含预设结果。")
    lines.append("")

    (run_dir / "ECO.md").write_text("\n".join(lines), encoding="utf-8")
    eco_json = {
        "eco_id": plan.plan_id,
        "status": status,
        "generated_at": now,
        "elapsed_sec": round(elapsed_sec, 2) if elapsed_sec is not None else None,
        "request": plan.to_dict(),
        "llm_info": llm_info,
        "before_summary": before.summary() if before else None,
        "after_summary": after.summary() if after else None,
        "verification_passed": verification.get("passed") if verification else None,
        "verification": verification,
        "rollback": rollback,
        "error": error,
    }
    write_json(run_dir / "eco.json", eco_json)
    return {"eco_md": str((run_dir / "ECO.md").resolve()), "eco_json": str((run_dir / "eco.json").resolve())}