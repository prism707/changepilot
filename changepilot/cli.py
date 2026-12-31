"""Command-line entry point for ChangePilot.

Commands are intentionally thin wrappers around the library modules so every
step can be reproduced from a shell and every artifact stays inspectable.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from . import __version__
from .bench import BenchError, DEFAULT_CASES, load_cases, run_bench
from .change import ChangeRequest
from .compare import diff_states
from .driver import read_state_in_session
from .eda_cli import EdaCLI, EdaCliError
from .llm import (
    LLMError,
    list_models,
    parse_change_request_with_llm,
    parse_request,
    provider_test_prompt,
    resolve_provider,
)
from .locks import LockSet, locks_all_passed
from .planner import build_plan_for_request
from .project import resolve_project_file, write_json
from .runner import execute_change
from .state import ProjectState

REPO_ROOT = Path(__file__).resolve().parent.parent


def _out_json(obj: Any, path: str | Path | None = None) -> None:
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    if path:
        p = Path(path).expanduser().resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        print(f"已写入: {p}")
    else:
        print(text)


def _add_llm_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--provider", "-p", default=None, help="模型提供方名称，如 deepseek / dashscope / local")
    p.add_argument("--base-url", default=None, help="覆盖提供方的 OpenAI 兼容 base_url")
    p.add_argument("--model", default=None, help="覆盖提供方模型名/版本")
    p.add_argument("--api-key-env", default=None, help="API key 所在环境变量名（不接收明文 key）")
    p.add_argument("--llm-config", default=None, help="模型配置文件 YAML（默认 models.yaml 或 ~/.changepilot/models.yaml）")
    p.add_argument("--timeout", type=float, default=None, help="单次模型请求超时秒数")


def _provider_from_args(args: argparse.Namespace) -> Any:
    if not getattr(args, "provider", None) and not getattr(args, "base_url", None):
        return None
    name = args.provider or "local"
    return resolve_provider(
        name,
        config_path=args.llm_config,
        base_url=args.base_url,
        model=args.model,
        api_key_env=args.api_key_env,
        timeout_sec=args.timeout,
    )


def _cmd_doctor(args: argparse.Namespace) -> int:
    cli = EdaCLI()
    print(f"EDA 可执行文件: {cli.exe}")
    try:
        raw = cli.doctor()
    except EdaCliError as exc:
        print(f"[FAIL] doctor: {exc}")
        return 1
    value = raw.get("value") if isinstance(raw, dict) else None
    if not args.no_launch:
        try:
            value = cli.ensure_bridge()
        except EdaCliError as exc:
            print(f"[FAIL] CLI 结果通道未就绪: {exc}")
            if args.json:
                _out_json(raw)
            return 1
    if args.json:
        _out_json({"exe": str(cli.exe), "doctor": raw, "bridge": value})
    else:
        print(f"CLI 连接: {bool(raw.get('ok'))}")
        if isinstance(value, dict):
            for k in ("connected", "resultChannel", "version", "appVersion", "mode", "projectId"):
                if k in value:
                    print(f"  {k}: {value[k]}")
            print(f"  原始字段: {', '.join(sorted(value))}")
        else:
            print(f"  原始返回: {raw}")
    return 0 if raw.get("ok") else 1


def _cmd_inspect(args: argparse.Namespace) -> int:
    cli = EdaCLI(tmpdir=Path(args.tmpdir).expanduser() if args.tmpdir else None)
    eprj3 = resolve_project_file(args.project)
    t0 = time.time()
    sid = cli.open_project(eprj3)
    try:
        state = read_state_in_session(cli, sid)
    finally:
        cli.close_session(sid, destroy=True)
    elapsed = round(time.time() - t0, 2)
    if args.out:
        write_json(args.out, state.to_dict())
    if args.json:
        _out_json({"state_path": args.out, "elapsed_sec": elapsed, **state.to_dict()})
        return 0
    print(f"工程: {eprj3}  (读回 {elapsed}s)")
    print(f"项目名: {state.project_name}  uuid: {state.project_uuid}")
    print(f"图页: {len(state.pages)}  |  原理图器件: {len(state.components)}  |  网络: {len(state.nets)}  |  PCB 封装: {len(state.pcb_components)}")
    print(f"ERC: {len(state.erc)} 条  |  PCB DRC: {len(state.pcb_drc)} 条  state={state.pcb_drc_state}")
    if state.pcb_drc:
        for k, v in state.drc_summary().get("pcb_drc_by_rule", {}).items():
            print(f"  - {k}: {v}")
    print("\n器件:")
    for des, c in sorted(state.components.items()):
        pc = state.pcb_components.get(des)
        pos = f"PCB({pc.x:.2f},{pc.y:.2f})" if pc else "PCB(-)"
        pins = ",".join(f"{k}->{v.net or '-'}" for k, v in c.pins.items())
        print(f"  {des:4s} {c.value or '-':10s} {c.footprint_name or '-':12s} {c.schematic_name}/{c.page_name:8s} {pos:22s} pins[{pins}]")
    print("\n网络:")
    for net, members in state.nets.items():
        print(f"  {net}: {', '.join(members)}")
    if args.out:
        print(f"\n状态已写入: {Path(args.out).resolve()}")
    return 0


def _build_plan_cli(cli: EdaCLI, eprj3: Path, request: ChangeRequest, locks: LockSet) -> tuple[ProjectState, Any]:
    sid = cli.open_project(eprj3)
    try:
        before = read_state_in_session(cli, sid)
        plan = build_plan_for_request(cli, sid, before, request, locks)
        return before, plan
    finally:
        cli.close_session(sid, destroy=True)


def _print_plan(plan: Any) -> None:
    print(f"Plan: {plan.plan_id}  status={plan.status}")
    print(f"摘要: {plan.summary}")
    req = plan.request
    print(f"请求: intent={req.intent} target={req.target} value={req.value} lcsc={req.lcsc} between={req.between} near={req.near} designator={req.designator}")
    if plan.blockers:
        print("阻断项:")
        for b in plan.blockers:
            print(f"  - {b}")
    if plan.warnings:
        print("警告/备注:")
        for w in plan.warnings:
            print(f"  - {w}")
    if plan.precheck_locks:
        print("约束锁写前预检:")
        for l in plan.precheck_locks:
            print(f"  - {l.get('kind')}/{l.get('name')}: passed={l.get('passed')} {l.get('reasons')}")
    if plan.device:
        d = plan.device
        print(
            f"器件候选: {d.get('name')}  LCSC={d.get('supplier_id')}  MPN={d.get('manufacturer_part') or d.get('mpn') or '-'} "
            f"封装={d.get('footprint_name')}"
        )
    if plan.impact:
        print("影响面:")
        print(f"  目标器件: {plan.target_components}")
        print(f"  涉及网络: {plan.target_nets}")
        print(f"  相邻器件: {plan.impact.get('neighbors')}")
        print(f"  非目标网络(不得误改): {plan.impact.get('collateral_nets')}")
        print(f"  预期网络效果: {plan.impact.get('expected_net_effect')}")
    print("动作:")
    if not plan.actions:
        print("  (无)")
    for a in plan.actions:
        print(f"  - [{a.type}] {a.description}")
        print(f"      params={json.dumps(a.params, ensure_ascii=False)}")


def _cmd_plan(args: argparse.Namespace) -> int:
    cli = EdaCLI(tmpdir=Path(args.tmpdir).expanduser() if args.tmpdir else None)
    eprj3 = resolve_project_file(args.project)
    locks = LockSet.load(args.lock)
    provider = _provider_from_args(args)
    req, llm_info = parse_request(
        args.request,
        provider=provider,
        allow_fallback=True,
    ) if provider else parse_request(args.request)
    before, plan = _build_plan_cli(cli, eprj3, req, locks)
    result = {
        "project": str(eprj3),
        "llm_info": llm_info,
        "before_summary": before.summary(),
        "locks": locks.to_dict(),
        "plan": plan.to_dict(),
    }
    if args.out:
        write_json(args.out, result)
    if args.json:
        _out_json(result)
    else:
        print(f"工程: {eprj3}")
        print(f"基线: {before.summary()}")
        if llm_info.get("mode") == "llm":
            print(f"模型解析: provider={llm_info.get('provider')} model={llm_info.get('model')} accepted={llm_info.get('accepted')} fallback={llm_info.get('fallback_used')}")
        _print_plan(plan)
        if args.out:
            print(f"\n计划已写入: {Path(args.out).resolve()}")
    return 0 if plan.ready else 2


def _cmd_run(args: argparse.Namespace) -> int:
    cli = EdaCLI(tmpdir=Path(args.tmpdir).expanduser() if args.tmpdir else None)
    locks = LockSet.load(args.lock)
    provider = _provider_from_args(args)
    if provider is not None:
        req, llm_info = parse_request(args.request, provider=provider, allow_fallback=not args.strict_llm)
    else:
        req, llm_info = parse_request(args.request)
    out_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else None
    t0 = time.time()
    if not args.json:
        print(f"ChangePilot run: {args.request}")
        if llm_info.get("mode") == "llm":
            print(f"  模型解析: {llm_info.get('provider')} / {llm_info.get('model')} accepted={llm_info.get('accepted')} fallback={llm_info.get('fallback_used')}")
        print(f"  工程: {resolve_project_file(args.project)}")
        print(f"  约束锁: {args.lock or '（无）'}")
        print(f"  fault: {args.fault or '（无）'}")
    res = execute_change(
        cli,
        args.project,
        req,
        locks,
        run_dir=out_dir,
        dry_run=args.dry_run,
        llm_info=llm_info,
        keep_snapshot=args.keep_snapshot,
        fault_injection=args.fault,
    )
    res_public = dict(res)
    if args.json:
        _out_json(res_public)
    else:
        print(f"\nSTATUS: {res.get('status')}")
        print(f"verification_passed: {res.get('verification_passed')}")
        print(f"failed_checks: {res.get('failed_checks')}")
        if res.get("dry_run"):
            print("dry_run: 只生成计划，未写入工程")
        if res.get("before_summary"):
            print(f"before: {res['before_summary']}")
        if res.get("after_summary"):
            print(f"after:  {res['after_summary']}")
        rb = res.get("rollback")
        if rb:
            print(f"rollback: {json.dumps(rb, ensure_ascii=False)}")
        if res.get("error"):
            print(f"error: {res['error']}")
        print(f"耗时: {res.get('timings', {}).get('total_sec')}s")
        print(f"证据目录: {res.get('run_dir')}")
        eco = res.get("eco") or {}
        if eco.get("markdown"):
            print(f"ECO 变更单: {eco['markdown']}")
    status = res.get("status")
    return {"applied": 0, "planned": 0, "rejected_plan": 2, "rolled_back": 3}.get(status, 1)


def _cmd_combo(args: argparse.Namespace) -> int:
    from .combo import execute_changeset, parse_changeset

    cli = EdaCLI(tmpdir=Path(args.tmpdir).expanduser() if args.tmpdir else None)
    locks = LockSet.load(args.lock)
    provider = _provider_from_args(args)
    if provider is not None:
        requests, infos = parse_changeset(args.request, provider=provider, allow_fallback=not args.strict_llm)
    else:
        requests, infos = parse_changeset(args.request)
    out_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else None
    if not args.json:
        print(f"ChangePilot combo: {len(requests)} 步组合改版（任一步失败→整组回滚）")
        for i, req in enumerate(requests, 1):
            print(f"  {i}. [{req.intent}] {req.raw_text or req.title()}")
        print(f"  工程: {resolve_project_file(args.project)}")
        print(f"  约束锁: {args.lock or '（无）'}")
    res = execute_changeset(
        cli,
        args.project,
        requests,
        locks,
        run_dir=out_dir,
        keep_snapshot=args.keep_snapshot,
        llm_infos=infos,
        fault_step=args.fault_step,
    )
    if args.json:
        _out_json(res)
    else:
        print(f"\nCOMBO STATUS: {res.get('status')}   steps={res.get('request_count')}   耗时={res.get('timings', {}).get('total_sec')}s")
        for step in res.get("steps") or []:
            ok = "OK" if step.get("verification_passed") else "FAIL"
            print(
                f"  [{step.get('index')}/{res.get('request_count')}] {str(step.get('status')).ljust(12)} verify={ok:4s} "
                f"{step.get('elapsed_sec')}s  {step.get('raw_text')}"
            )
        rb = res.get("rollback") or {}
        if rb:
            print(f"rollback: {json.dumps(rb, ensure_ascii=False)}")
        if res.get("error"):
            print(f"error: {res.get('error')}")
        cum = res.get("cumulative_diff") or {}
        if cum and not cum.get("__error__"):
            print(f"累计: {cum.get('before_summary')} → {cum.get('after_summary')}")
        print(f"证据目录: {res.get('run_dir')}")
        print(f"组合变更单: {res.get('changeset_md')}")
    status = res.get("status")
    return {"applied": 0, "rejected_plan": 2, "rolled_back": 3}.get(status, 1)


def _load_state_file(path: str | Path) -> ProjectState:
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"状态文件不存在: {p}")
    data = json.loads(p.read_text(encoding="utf-8"))
    return ProjectState.from_dict(data)


def _cmd_diff(args: argparse.Namespace) -> int:
    before = _load_state_file(args.before)
    after = _load_state_file(args.after)
    locks = LockSet.load(args.lock)
    report = diff_states(before, after, locks)
    if args.out:
        write_json(args.out, report)
    if args.json:
        _out_json(report)
    else:
        print(f"before: {report['before_summary']}")
        print(f"after:  {report['after_summary']}")
        comp = report["components"]
        print(f"器件: 新增 {comp['added'] or '无'} | 移除 {comp['removed'] or '无'} | 变更 {list(comp['changed']) or '无'}")
        for des, e in comp["changed"].items():
            print(f"  - {des}: {json.dumps(e, ensure_ascii=False)}")
        pcb = report["pcb"]
        print(f"PCB: 新增 {pcb['added'] or '无'} | 移除 {pcb['removed'] or '无'} | 移动 {list(pcb['moved']) or '无'}")
        nets = report["nets"]
        print(f"网络: 新增 {nets['added'] or '无'} | 移除 {nets['removed'] or '无'} | 变更 {list(nets['changed']) or '无'}")
        for net, e in nets["changed"].items():
            print(f"  - {net}: +{e['added_members']} -{e['removed_members']}")
        print(f"ERC: {report['erc']['before_total']} -> {report['erc']['after_total']}  new={len(report['erc']['new'])}")
        print(f"PCB DRC: {report['pcb_drc']['before_total']} -> {report['pcb_drc']['after_total']}  new={len(report['pcb_drc']['new'])}")
        if report.get("locks"):
            print(f"约束锁: passed={report['locks']['passed']}")
            for l in report["locks"]["results"]:
                print(f"  - {l.get('kind')}/{l.get('name')}: {l.get('passed')} {l.get('reasons')}")
        print(f"strict: passed={report['strict_passed']} violations={report['strict_violations'] or '无'}")
    if args.strict and not report["strict_passed"]:
        return 1
    return 0


def _cmd_models(args: argparse.Namespace) -> int:
    if args.models_action == "list":
        items = list_models(args.llm_config)
        if args.json:
            _out_json(items)
        else:
            print("可用模型提供方（built-in + 配置覆盖；不包含任何密钥）:")
            for p in items:
                key = "需要 API key" if p.get("api_key_env") else "无需 key"
                state = "已设置" if p.get("api_key_set") else ("未设置" if p.get("api_key_env") else "本地")
                print(f"  {p['name']:12s} {p['label']:32s} model={p['model']:30s} base={p['base_url']}  [{key}: {state}]")
        return 0
    # models test
    provider = _provider_from_args(args)
    if provider is None:
        if args.provider:
            provider = resolve_provider(args.provider, config_path=args.llm_config)
        else:
            raise LLMError("请用 --provider 指定要实测的模型提供方，或先运行 `changepilot models list`。")
    text = args.text or provider_test_prompt()
    req, info = parse_change_request_with_llm(text, provider, timeout=args.timeout)
    record = {
        "tested_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "text": text,
        "provider": provider.public_dict(),
        "accepted": info.get("accepted"),
        "used_llm": info.get("used_llm"),
        "latency_sec": info.get("latency_sec"),
        "error": info.get("error"),
        "raw_response": info.get("raw_response"),
        "parsed": info.get("parsed"),
        "parsed_request": req.to_dict() if req else None,
        "usage": info.get("usage"),
    }
    out = Path(args.out).expanduser().resolve() if args.out else (
        REPO_ROOT / "bench" / "results" / "models" / f"models_test_{provider.name}_{time.strftime('%Y%m%d-%H%M%S')}.json"
    )
    write_json(out, record)
    if args.json:
        _out_json(record)
    else:
        print(f"provider: {provider.name}  model: {provider.model}  base_url: {provider.base_url}")
        print(f"input: {text}")
        print(f"accepted: {info.get('accepted')}  latency: {info.get('latency_sec')}s")
        if info.get("error"):
            print(f"error: {info.get('error')}")
        if info.get("raw_response"):
            print(f"raw_response: {info.get('raw_response')[:800]}")
        if req:
            print(f"parsed_request: {json.dumps(req.to_dict(), ensure_ascii=False)}")
        print(f"证据: {out}")
    return 0 if info.get("accepted") else 1


def _cmd_repair_baseline(args: argparse.Namespace) -> int:
    from .baseline_repair import repair_baseline

    report = repair_baseline(
        args.project,
        run_dir=args.out,
        route=not args.no_route,
        cleanup_supplier=not args.keep_supplier,
    )
    if args.json:
        _out_json(report)
    else:
        b = report["baseline"]["drc_summary"]
        f = report["final"]["drc_summary"]
        print(f"修复工程: {report['project_file']}")
        print(
            f"ERC: {b.get('erc_total')} → {f.get('erc_total')} | "
            f"PCB DRC: {b.get('pcb_drc_total')} → {f.get('pcb_drc_total')} | "
            f"state={f.get('pcb_drc_state')}"
        )
        print(f"清除组件 Supplier Part / Manufacturer Part 覆写: {report['cleanup'].get('removed_count', 0)} 条")
        print(f"证据目录: {report.get('evidence_dir')}")
        print(
            "结果: "
            + ("PASS（ERC=0 且 PCB DRC=0）" if all(report["final_zero"].values()) else "CHECK")
        )
    return 0 if all(report["final_zero"].values()) else 1


def _cmd_bench(args: argparse.Namespace) -> int:
    if args.bench_action == "list":
        suite = load_cases(args.cases)
        if args.json:
            _out_json(suite)
        else:
            print(f"Suite: {suite.get('suite')} v{suite.get('version')}")
            for c in suite["cases"]:
                print(f"  {c['id']:38s} [{c.get('category','-'):24s}] {c.get('title')}")
        return 0
    provider = _provider_from_args(args)
    try:
        summary = run_bench(
            cases_path=args.cases,
            case_ids=args.case or None,
            out_dir=args.out,
            work_root=args.work_dir,
            keep_work=args.keep_work,
            provider_cfg=provider,
        )
    except BenchError as exc:
        print(f"[FAIL] {exc}")
        return 1
    if args.json:
        _out_json(summary)
    else:
        print(f"\nChangeBench: {summary['passed']}/{summary['total']} 通过，耗时 {summary['total_sec']}s")
        print(f"报告目录: {summary.get('report_dir')}")
        print(f"报告文件: {Path(summary.get('report_dir', '.')) / 'REPORT.md'}")
    return 0 if summary.get("all_passed") else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="changepilot",
        description="ChangePilot · 硬件工程改版 Agent（受约束、可验证、可回滚的嘉立创 EDA ECO 引擎）",
    )
    p.add_argument("--version", action="version", version=f"changepilot {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("doctor", help="检查嘉立创 EDA 专业版 CLI 与结果通道")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--no-launch", action="store_true", help="只检查，不尝试启动 EDA 主程序")
    sp.set_defaults(func=_cmd_doctor)

    for name in ("inspect", "scan"):
        sp = sub.add_parser(name, help="读取真实 .eprj3 工程，输出语义图（器件/网络/PCB/ERC/DRC）")
        sp.add_argument("project", help="工程目录或 .eprj3 文件")
        sp.add_argument("--out", default=None, help="保存状态 JSON 路径")
        sp.add_argument("--json", action="store_true")
        sp.add_argument("--tmpdir", default=None)
        sp.set_defaults(func=_cmd_inspect)

    sp = sub.add_parser("plan", help="解析变更请求并生成类型化变更计划（不写工程）")
    sp.add_argument("project")
    sp.add_argument("request")
    sp.add_argument("--lock", default=None, help="约束锁 YAML")
    sp.add_argument("--out", default=None, help="保存 plan/impact JSON")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--tmpdir", default=None)
    _add_llm_args(sp)
    sp.set_defaults(func=_cmd_plan)

    sp = sub.add_parser("run", help="执行一次真实改版：快照→计划→写入→回读→验证→ECO 或回滚")
    sp.add_argument("project")
    sp.add_argument("request")
    sp.add_argument("--lock", default=None)
    sp.add_argument("--output-dir", default=None, help="证据输出目录（必须不存在或为空）")
    sp.add_argument("--dry-run", action="store_true", help="只生成计划，不写入")
    sp.add_argument("--keep-snapshot", action="store_true")
    sp.add_argument("--fault", choices=["verify"], default=None, help="显式故障注入（仅 verify，用于回滚自检）")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--tmpdir", default=None)
    _add_llm_args(sp)
    sp.add_argument("--strict-llm", action="store_true", help="模型解析失败时直接报错，不退回规则解析")
    sp.set_defaults(func=_cmd_run)

    sp = sub.add_parser("combo", help="组合改版：多条请求按序逐步真实执行+验证，任一步失败整组原子回滚")
    sp.add_argument("project")
    sp.add_argument("request", help="组合改版请求：多条之间用中文分号「；」或换行分隔")
    sp.add_argument("--lock", default=None)
    sp.add_argument("--output-dir", default=None, help="组合证据输出目录（必须不存在或为空）")
    sp.add_argument("--keep-snapshot", action="store_true")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--tmpdir", default=None)
    _add_llm_args(sp)
    sp.add_argument("--strict-llm", action="store_true", help="模型解析失败时直接报错，不退回规则解析")
    sp.add_argument("--fault-step", type=int, default=None, help=argparse.SUPPRESS)
    sp.set_defaults(func=_cmd_combo)

    sp = sub.add_parser("diff", help="对比两份状态快照（基线/改后），可选严格校验与约束锁")
    sp.add_argument("before")
    sp.add_argument("after")
    sp.add_argument("--lock", default=None)
    sp.add_argument("--strict", action="store_true")
    sp.add_argument("--out", default=None)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=_cmd_diff)

    sp = sub.add_parser("models", help="列出/实测 OpenAI 兼容模型提供方")
    msub = sp.add_subparsers(dest="models_action", required=True)
    mp = msub.add_parser("list", help="列出内置与配置的提供方（不显示密钥）")
    mp.add_argument("--llm-config", default=None)
    mp.add_argument("--json", action="store_true")
    mp.set_defaults(func=_cmd_models)
    mp = msub.add_parser("test", help="对一个提供方做真实的变更请求解析测试")
    mp.add_argument("--provider", "-p", default=None)
    mp.add_argument("--base-url", default=None)
    mp.add_argument("--model", default=None)
    mp.add_argument("--api-key-env", default=None)
    mp.add_argument("--llm-config", default=None)
    mp.add_argument("--timeout", type=float, default=None)
    mp.add_argument("--text", default=None, help="自定义测试请求（默认：把 R1 改成 10kΩ）")
    mp.add_argument("--out", default=None)
    mp.add_argument("--json", action="store_true")
    mp.set_defaults(func=_cmd_models)

    sp = sub.add_parser("repair-baseline", help="修复工程基线：清除伪供应商覆写、同步网表并用官方自动布线清零 PCB DRC")
    sp.add_argument("project", help="工程目录或 .eprj3 文件（原地修复）")
    sp.add_argument("--out", default=None, help="证据输出目录（默认 bench/results/baseline-repair/<stem>）")
    sp.add_argument("--no-route", action="store_true", help="只做 ERC 属性清理与网表同步，不自动布线")
    sp.add_argument("--keep-supplier", action="store_true", help="不清除组件级 Supplier Part / Manufacturer Part 覆写")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=_cmd_repair_baseline)

    sp = sub.add_parser("bench", help="ChangeBench 用例与跑批")
    bsub = sp.add_subparsers(dest="bench_action", required=True)
    bp = bsub.add_parser("list", help="列出用例")
    bp.add_argument("--cases", default=None)
    bp.add_argument("--json", action="store_true")
    bp.set_defaults(func=_cmd_bench)
    bp = bsub.add_parser("run", help="运行 ChangeBench")
    bp.add_argument("--cases", default=None)
    bp.add_argument("--case", action="append", default=[], help="只运行指定 case id（可重复）")
    bp.add_argument("--out", default=None, help="报告输出目录")
    bp.add_argument("--work-dir", default=None)
    bp.add_argument("--keep-work", action="store_true")
    bp.add_argument("--json", action="store_true")
    _add_llm_args(bp)
    bp.set_defaults(func=_cmd_bench)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except (EdaCliError, LLMError, BenchError, FileNotFoundError, FileExistsError, ValueError) as exc:
        print(f"[ERROR] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())