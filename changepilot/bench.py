"""ChangeBench: a small, reproducible benchmark for constrained ECO edits.

Each case is executed on a fresh copy of a real ``.eprj3`` fixture through the
same official CLI path as ``changepilot run``.  Nothing is mocked; the report
records the exact run artifacts, verification checks and rollback manifests.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

import yaml

from .change import ChangeRequest
from .eda_cli import EdaCLI
from .locks import LockSet
from .llm import ProviderConfig, parse_request
from .project import build_manifest, resolve_project_file, write_json
from .runner import execute_change

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CASES = REPO_ROOT / "bench" / "cases.yaml"


class BenchError(RuntimeError):
    pass


def load_cases(path: str | Path | None = None) -> dict[str, Any]:
    p = Path(path) if path else DEFAULT_CASES
    if not p.is_absolute():
        p = REPO_ROOT / p
    if not p.is_file():
        raise BenchError(f"ChangeBench 用例文件不存在: {p}")
    data = yaml.safe_load(p.read_text(encoding="utf-8-sig")) or {}
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise BenchError(f"ChangeBench 用例格式错误: {p}")
    seen: set[str] = set()
    for c in data["cases"]:
        if not isinstance(c, dict) or not c.get("id"):
            raise BenchError("每个 case 必须有 id")
        cid = str(c["id"])
        if cid in seen:
            raise BenchError(f"case id 重复: {cid}")
        seen.add(cid)
        if not c.get("project") or not c.get("request") or not isinstance(c.get("expect"), dict):
            raise BenchError(f"case {cid} 缺少 project/request/expect")
    return data


def _find_check(verification: dict[str, Any], check_id: str) -> dict[str, Any] | None:
    for c in verification.get("checks") or []:
        if c.get("id") == check_id:
            return c
    return None


def evaluate_case(case: dict[str, Any], result: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    """Compare a real run's artifacts against the case's declared expectations."""
    expect = case.get("expect") or {}
    reasons: list[str] = []
    status = result.get("status")
    if expect.get("status") and status != expect["status"]:
        reasons.append(f"status={status!r}, expected {expect['status']!r}")
    if "verification_passed" in expect:
        if result.get("verification_passed") is not expect["verification_passed"]:
            reasons.append(
                f"verification_passed={result.get('verification_passed')!r}, expected {expect['verification_passed']!r}"
            )
    failed_checks = result.get("failed_checks") or []
    for need in expect.get("failed_checks_include") or []:
        if need not in failed_checks:
            reasons.append(f"failed_checks 缺少 {need!r} (实际 {failed_checks})")
    if expect.get("rollback_restored"):
        rb = result.get("rollback") or {}
        if not rb.get("performed") or rb.get("restored_identical") is not True:
            reasons.append(f"rollback 未确认逐文件恢复: {rb}")
    if expect.get("plan_blocked"):
        plan = result.get("plan") or {}
        if not plan.get("blockers"):
            reasons.append("rejected_plan 但 plan.blockers 为空")
    if expect.get("lock_passed"):
        vp = out_dir / "verification.json"
        if not vp.is_file():
            reasons.append("缺少 verification.json，无法确认约束锁通过")
        else:
            ver = json.loads(vp.read_text(encoding="utf-8"))
            chk = _find_check(ver, "constraint_locks")
            if not chk or chk.get("passed") is not True:
                reasons.append(f"constraint_locks 未通过: {chk}")

    if "components_count" in expect:
        summary = result.get("after_summary") if status == "applied" else result.get("before_summary")
        got = (summary or {}).get("components")
        if got != expect["components_count"]:
            reasons.append(f"components_count={got}, expected {expect['components_count']}")
        if status == "rolled_back":
            # after_summary reflects the pre-rollback modified state; disk state
            # is proven by restored_identical above, must be baseline count.
            before_count = (result.get("before_summary") or {}).get("components")
            if before_count != expect["components_count"]:
                reasons.append(f"baseline components_count={before_count}, expected {expect['components_count']}")

    target_expect = expect.get("target")
    if target_expect:
        if status != "applied":
            reasons.append("target expectation only applies to applied cases")
        else:
            sp = out_dir / "after_state.json"
            if not sp.is_file():
                reasons.append("缺少 after_state.json，无法核对目标效果")
            else:
                state = json.loads(sp.read_text(encoding="utf-8"))
                des = str(target_expect.get("designator") or "")
                comps = state.get("components") or {}
                if target_expect.get("exists") is False:
                    if des in comps:
                        reasons.append(f"目标 {des} 应已移除但仍存在")
                    if des in (state.get("pcb_components") or {}):
                        reasons.append(f"目标 {des} 的 PCB 封装应已移除但仍存在")
                else:
                    comp = comps.get(des)
                    if not comp:
                        reasons.append(f"目标 {des} 不存在")
                    else:
                        if "value" in target_expect and str(comp.get("value")) != str(target_expect["value"]):
                            reasons.append(f"{des}.value={comp.get('value')!r}, expected {target_expect['value']!r}")
                        if "pins" in target_expect:
                            got_pins = {str(k): str((v or {}).get("net") or "") for k, v in (comp.get("pins") or {}).items()}
                            want_pins = {str(k): str(v) for k, v in target_expect["pins"].items()}
                            if got_pins != want_pins:
                                reasons.append(f"{des} pins={got_pins}, expected {want_pins}")
    return {"passed": not reasons, "reasons": reasons}


def _copy_project(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", "runs", ".pytest_cache", ".changepilot"),
    )


def run_bench(
    *,
    cases_path: str | Path | None = None,
    case_ids: list[str] | None = None,
    out_dir: str | Path | None = None,
    work_root: str | Path | None = None,
    keep_work: bool = False,
    provider_cfg: ProviderConfig | None = None,
    cli: EdaCLI | None = None,
) -> dict[str, Any]:
    """Run all selected cases sequentially and write JSON + Markdown reports."""
    started = time.time()
    suite = load_cases(cases_path)
    cases: list[dict[str, Any]] = suite["cases"]
    if case_ids:
        wanted = set(case_ids)
        cases = [c for c in cases if c["id"] in wanted]
        missing = wanted - {c["id"] for c in cases}
        if missing:
            raise BenchError(f"未知 case id: {sorted(missing)}")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_root = Path(out_dir).expanduser().resolve() if out_dir else REPO_ROOT / "bench" / "results" / stamp
    if out_root.exists() and any(out_root.iterdir()):
        raise BenchError(f"输出目录已存在且非空，拒绝覆盖: {out_root}")
    out_root.mkdir(parents=True, exist_ok=True)
    work = Path(work_root).expanduser().resolve() if work_root else REPO_ROOT / "bench" / ".work" / stamp
    work.mkdir(parents=True, exist_ok=True)
    cli = cli or EdaCLI(tmpdir=work / "_tmp")

    rows: list[dict[str, Any]] = []
    for case in cases:
        cid = str(case["id"])
        case_t0 = time.time()
        proj_src = Path(case["project"])
        if not proj_src.is_absolute():
            proj_src = REPO_ROOT / proj_src
        work_proj = work / cid
        _copy_project(proj_src, work_proj)
        eprj3 = resolve_project_file(work_proj)
        lock_path = case.get("lock")
        if lock_path:
            lp = Path(lock_path)
            if not lp.is_absolute():
                lp = REPO_ROOT / lp
            locks = LockSet.load(lp)
        else:
            locks = LockSet()
        text = str(case["request"])
        llm_info: dict[str, Any] | None = None
        if provider_cfg is not None:
            req, llm_info = parse_request(text, provider=provider_cfg, allow_fallback=True)
        else:
            req, llm_info = parse_request(text)
        run_dir = out_root / cid
        try:
            res = execute_change(
                cli,
                eprj3,
                req,
                locks,
                run_dir=run_dir,
                fault_injection=case.get("fault_injection"),
                llm_info=llm_info,
            )
        except Exception as exc:  # keep the suite going, record real failure
            res = {
                "status": "error",
                "error": f"{type(exc).__name__}: {exc}",
                "run_dir": str(run_dir),
                "request": req.to_dict(),
                "llm_info": llm_info,
                "verification_passed": None,
                "failed_checks": None,
                "rollback": None,
                "before_summary": None,
                "after_summary": None,
                "timings": {"total_sec": round(time.time() - case_t0, 2)},
            }
        eval_res = evaluate_case(case, res, run_dir)
        # Preserve the final on-disk project as evidence (small fixtures only).
        try:
            _copy_project(work_proj, run_dir / "project_after")
        except Exception:
            pass
        row = {
            "id": cid,
            "category": case.get("category"),
            "title": case.get("title"),
            "request": text,
            "expected": case.get("expect"),
            "lock": case.get("lock"),
            "passed": eval_res["passed"],
            "reasons": eval_res["reasons"],
            "status": res.get("status"),
            "verification_passed": res.get("verification_passed"),
            "failed_checks": res.get("failed_checks"),
            "rollback": res.get("rollback"),
            "error": res.get("error"),
            "before_summary": res.get("before_summary"),
            "after_summary": res.get("after_summary"),
            "timings": res.get("timings"),
            "eco": res.get("eco"),
            "run_dir": str(run_dir),
            "llm_info": res.get("llm_info"),
            "elapsed_sec": round(time.time() - case_t0, 2),
        }
        rows.append(row)
        print(f"[bench] {cid}: {'PASS' if row['passed'] else 'FAIL'} status={row['status']} ({row['elapsed_sec']}s)")
        for r in row["reasons"]:
            print(f"  - {r}")

    passed = sum(1 for r in rows if r["passed"])
    summary = {
        "suite": suite.get("suite"),
        "version": suite.get("version"),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "total_sec": round(time.time() - started, 2),
        "total": len(rows),
        "passed": passed,
        "failed": len(rows) - passed,
        "all_passed": passed == len(rows),
        "report_dir": str(out_root),
        "provider": provider_cfg.public_dict() if provider_cfg else None,
        "cases": rows,
    }
    write_json(out_root / "bench_report.json", summary)
    (out_root / "REPORT.md").write_text(render_report_md(summary), encoding="utf-8")
    if not keep_work:
        # keep project_after copies under out_root; remove working copies + tmp JS
        try:
            shutil.rmtree(work, ignore_errors=True)
        except Exception:
            pass
    return summary


def render_report_md(summary: dict[str, Any]) -> str:
    lines = [
        "# ChangeBench 运行报告",
        "",
        f"- 套件：`{summary.get('suite')}` v{summary.get('version')}",
        f"- 开始：{summary.get('started_at')}",
        f"- 耗时：{summary.get('total_sec')} 秒",
        f"- 结果：**{summary.get('passed')}/{summary.get('total')} 通过**（all_passed={summary.get('all_passed')}）",
    ]
    if summary.get("provider"):
        p = summary["provider"]
        lines.append(f"- 模型：`{p.get('name')}` / `{p.get('model')}` @ `{p.get('base_url')}`")
    lines += [
        "",
        "| Case | 类别 | 任务 | 期望 status | 实测 status | 验证 | 结果 | 耗时(s) | 证据 |",
        "| --- | --- | --- | --- | --- | --- | --- | ---: | --- |",
    ]
    for r in summary.get("cases", []):
        exp = r.get("expected") or {}
        v = r.get("verification_passed")
        vtxt = "n/a" if v is None else ("PASS" if v else "FAIL")
        lines.append(
            "| `{id}` | {cat} | {title} | {es} | {st} | {v} | {res} | {el} | `{rd}/ECO.md` |".format(
                id=r["id"],
                cat=r.get("category") or "",
                title=str(r.get("title") or "").replace("|", "/"),
                es=exp.get("status") or "-",
                st=r.get("status") or "-",
                v=vtxt,
                res="✅ PASS" if r.get("passed") else "❌ FAIL",
                el=r.get("elapsed_sec"),
                rd=str(r.get("run_dir") or "").replace("\\", "/").split("/bench/results/")[-1],
            )
        )
        if r.get("reasons"):
            lines.append(f"  - 失败原因：{'; '.join(r['reasons'])}")
    lines += ["", "> 本报告由 `changepilot bench run` 依据真实 `lceda-pro` 运行结果自动生成；每个 case 目录保留 result/plan/actions/verification/ECO 与 project_after 副本。", ""]
    return "\n".join(lines)