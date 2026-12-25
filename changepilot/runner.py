"""End-to-end ChangePilot run: snapshot → plan → apply → read-back → verify → ECO or rollback."""

from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

from .change import ChangeRequest
from .driver import probe_session, read_state_in_session
from .eco import write_eco_bundle
from .eda_cli import EdaCLI, EdaCliError
from .executor import (
    apply_add_decoupling_pcb,
    apply_add_decoupling_schematic,
    apply_remove_component,
    apply_set_component_properties,
    apply_sync_pcb,
)
from .locks import LockSet
from .planner import Plan, build_plan_for_request
from .project import (
    build_manifest,
    diff_manifests,
    resolve_project_file,
    restore_snapshot,
    snapshot_project,
    write_json,
)
from .repair import cleanup_dangling_pcb_attrs
from .state import ProjectState
from .verifier import validate_source_files, verify_change

REPO_ROOT = Path(__file__).resolve().parent.parent


def _slug(text: str) -> str:
    s = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "-", text).strip("-")
    return (s[:36] or "change")


def default_run_dir(plan_or_req: ChangeRequest) -> Path:
    base = REPO_ROOT / "runs"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"{stamp}_{_slug(plan_or_req.title())}"
    p = base / name
    i = 2
    while p.exists():
        p = base / f"{name}_{i}"
        i += 1
    return p


def execute_change(
    cli: EdaCLI,
    project_path: str | Path,
    request: ChangeRequest,
    locks: LockSet,
    *,
    run_dir: str | Path | None = None,
    dry_run: bool = False,
    llm_info: dict[str, Any] | None = None,
    keep_snapshot: bool = False,
    fault_injection: str | None = None,
) -> dict[str, Any]:
    started = time.time()
    t = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    eprj3 = resolve_project_file(project_path)
    root = eprj3.parent
    rd = Path(run_dir).expanduser().resolve() if run_dir else default_run_dir(request)
    if rd.exists():
        # Caller-provided run dirs are only reused when empty; never overwrite evidence silently.
        if any(rd.iterdir()):
            raise FileExistsError(f"run 目录已存在且非空，拒绝覆盖: {rd}")
    rd.mkdir(parents=True, exist_ok=True)
    snapshot_dir = rd / "snapshot_before"
    snapshot = snapshot_project(eprj3, snapshot_dir)
    baseline_manifest = snapshot["files"]
    write_json(rd / "manifest_before.json", baseline_manifest)

    sid: str | None = None
    before: ProjectState | None = None
    after: ProjectState | None = None
    plan: Plan | None = None
    actions_log: list[dict[str, Any]] = []
    rollback: dict[str, Any] | None = None
    error: str | None = None
    status = "error"
    verification: dict[str, Any] | None = None
    format_repairs: list[dict[str, Any]] = []

    def _timing(name: str, t0: float) -> None:
        t[f"{name}_sec"] = round(time.time() - t0, 2)

    def _cleanup_snapshot() -> None:
        if keep_snapshot:
            return
        try:
            if snapshot_dir.exists():
                shutil.rmtree(snapshot_dir, ignore_errors=True)
        except OSError:
            pass

    def _finish_eco(extra_scope: str | None = None) -> dict[str, str] | None:
        if plan is None:
            return None
        t["total_sec"] = round(time.time() - started, 2)
        try:
            return write_eco_bundle(
                rd,
                status=status,
                plan=plan,
                before=before,
                after=after,
                verification=verification,
                actions=actions_log,
                rollback=rollback,
                error=error,
                llm_info=llm_info,
                elapsed_sec=t["total_sec"],
            )
        except Exception as exc:  # ECO rendering must not hide the primary result
            return {"eco_error": f"{type(exc).__name__}: {exc}"}

    def _result(eco_paths: dict[str, str] | None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "status": status,
            "run_dir": str(rd),
            "project": str(eprj3),
            "request": request.to_dict(),
            "llm_info": llm_info,
            "plan_id": plan.plan_id if plan else None,
            "plan": plan.to_dict() if plan else None,
            "verification_passed": verification.get("passed") if verification else None,
            "failed_checks": verification.get("failed_checks") if verification else None,
            "fault_injection": fault_injection,
            "format_repair": format_repairs or None,
            "rollback": rollback,
            "error": error,
            "timings": t,
            "before_summary": before.summary() if before else None,
            "after_summary": after.summary() if after else None,
            "eco": eco_paths,
        }
        write_json(rd / "result.json", out)
        write_json(rd / "timings.json", t)
        return out

    try:
        # ---- baseline read-back -----------------------------------------
        t0 = time.time()
        sid = cli.open_project(eprj3)
        before = read_state_in_session(cli, sid)
        write_json(rd / "baseline_state.json", before.to_dict())
        _timing("baseline_open_probe", t0)

        # ---- plan (library lookups use the same live session) ------------
        t0 = time.time()
        plan = build_plan_for_request(cli, sid, before, request, locks)
        write_json(rd / "plan.json", plan.to_dict())
        _timing("plan", t0)

        if not plan.ready:
            cli.close_session(sid, destroy=True)
            sid = None
            status = "rejected_plan"
            eco_paths = _finish_eco()
            _cleanup_snapshot()
            return _result(eco_paths)

        if dry_run:
            cli.close_session(sid, destroy=True)
            sid = None
            status = "planned"
            eco_paths = _finish_eco()
            _cleanup_snapshot()
            return _result(eco_paths)

        # ---- apply typed actions (snapshot already on disk) --------------
        t0 = time.time()
        apply_error: str | None = None
        try:
            for act in plan.actions:
                entry: dict[str, Any] = {"action": act.to_dict(), "started_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
                try:
                    if act.type == "set_component_properties":
                        res = apply_set_component_properties(cli, sid, before, act.params)
                    elif act.type == "remove_component":
                        res = apply_remove_component(cli, sid, before, act.params)
                    elif act.type == "add_decoupling":
                        # Two-phase: schematic symbol+wires must be persisted, then a
                        # fresh session resolves the new library device into a footprint
                        # before importChanges / placement search can see it in PCB.
                        sch_part = apply_add_decoupling_schematic(cli, sid, before, act.params)
                        entry["schematic_phase"] = sch_part
                        cli.close_session(sid, destroy=True)
                        sid = None
                        time.sleep(1.0)
                        sid = cli.open_project(eprj3)
                        pcb_part = apply_add_decoupling_pcb(
                            cli,
                            sid,
                            before,
                            act.params,
                            geometry=sch_part["geometry"],
                            locked_regions=[r.to_dict() for r in locks.locked_regions],
                        )
                        res = {
                            "schematic": sch_part["schematic"],
                            "geometry": sch_part["geometry"],
                            "pcb": pcb_part["pcb"],
                        }
                    elif act.type == "sync_pcb":
                        res = apply_sync_pcb(cli, sid, before)
                    else:
                        raise EdaCliError(f"未知动作类型: {act.type}")
                    entry["ok"] = True
                    entry["result"] = res
                except Exception as exc:
                    entry["ok"] = False
                    entry["error"] = f"{type(exc).__name__}: {exc}"
                    actions_log.append(entry)
                    apply_error = entry["error"]
                    break
                actions_log.append(entry)
            write_json(rd / "actions.json", actions_log)
            await_flush_ms = 800
            time.sleep(await_flush_ms / 1000.0)
        finally:
            try:
                cli.close_session(sid, destroy=True)
            except Exception:
                pass
            sid = None
        # ---- post-save legacy format repair (only validator-flagged orphans) --
        for pcb_path in sorted(root.rglob("*.epcb2")):
            try:
                rep = cleanup_dangling_pcb_attrs(cli, pcb_path, root=root)
            except Exception as exc:
                rep = {"file": str(pcb_path), "changed": False, "error": f"{type(exc).__name__}: {exc}"}
            if rep.get("changed") or rep.get("error"):
                format_repairs.append(rep)
        if format_repairs:
            write_json(rd / "format_repair.json", format_repairs)
        _timing("apply", t0)

        if apply_error:
            # Snapshot restore is the primary rollback path; read-back is skipped.
            restore_snapshot(snapshot["snapshot_dir"], root)
            restored = build_manifest(root)
            rollback = {
                "performed": True,
                "reason": "apply_error",
                "error": apply_error,
                "restored_identical": restored == baseline_manifest,
                "restored_files": len(restored),
            }
            write_json(rd / "rollback.json", rollback)
            error = apply_error
            status = "rolled_back"
            eco_paths = _finish_eco()
            _cleanup_snapshot()
            return _result(eco_paths)

        # ---- fresh-session read-back (disk truth) ------------------------
        t0 = time.time()
        after_read_error: str | None = None
        try:
            sid = cli.open_project(eprj3)
            probe = probe_session(cli, sid)
            after = ProjectState.from_probe(probe)
            write_json(rd / "after_state.json", after.to_dict())
        except Exception as exc:
            after_read_error = f"{type(exc).__name__}: {exc}"
        finally:
            try:
                if sid:
                    cli.close_session(sid, destroy=True)
            except Exception:
                pass
            sid = None
        _timing("after_open_probe", t0)

        if after_read_error or after is None:
            restore_snapshot(snapshot["snapshot_dir"], root)
            restored = build_manifest(root)
            rollback = {
                "performed": True,
                "reason": "after_readback_error",
                "error": after_read_error,
                "restored_identical": restored == baseline_manifest,
                "restored_files": len(restored),
            }
            write_json(rd / "rollback.json", rollback)
            error = after_read_error
            status = "rolled_back"
            eco_paths = _finish_eco()
            _cleanup_snapshot()
            return _result(eco_paths)

        # ---- manifest + format + verification ----------------------------
        t0 = time.time()
        manifest_after = build_manifest(root)
        write_json(rd / "manifest_after.json", manifest_after)
        manifest_diff = diff_manifests(baseline_manifest, manifest_after)
        _timing("manifest_after", t0)

        t0 = time.time()
        changed_source = [
            rel
            for rel in sorted(set(manifest_diff.get("modified", [])) | set(manifest_diff.get("added", [])))
            if rel.lower().endswith((".esch2", ".epcb2", ".epan2"))
        ]
        try:
            format_before = validate_source_files(cli, snapshot["snapshot_dir"], rels=changed_source)
        except Exception as exc:
            format_before = {"__error__": {"cli_error": f"{type(exc).__name__}: {exc}"}}
        write_json(rd / "format_before.json", format_before)
        try:
            format_after = validate_source_files(cli, root, rels=changed_source)
        except Exception as exc:
            format_after = {"__error__": {"cli_error": f"{type(exc).__name__}: {exc}"}}
        write_json(rd / "format_after.json", format_after)
        _timing("format_delta", t0)

        t0 = time.time()
        verification = verify_change(
            before,
            after,
            plan,
            locks,
            manifest_diff=manifest_diff,
            format_before=format_before,
            format_after=format_after,
        )
        # Explicit, clearly-labelled rollback self-test: perform a REAL write,
        # then force the verification gate closed and confirm the snapshot
        # restores byte-for-byte. Used by `changepilot run --fault verify`.
        if fault_injection == "verify":
            verification.setdefault("checks", []).append(
                {
                    "id": "injected_fault",
                    "passed": False,
                    "detail": {
                        "note": "显式注入验证失败（--fault verify），仅用于验证真实写入后的回滚路径；非真实工程结论。",
                        "fault_injection": "verify",
                    },
                }
            )
            failed = list(verification.get("failed_checks") or [])
            if "injected_fault" not in failed:
                failed.append("injected_fault")
            verification["failed_checks"] = failed
            verification["passed"] = False
            verification["injected_fault"] = "verify"
        write_json(rd / "verification.json", verification)
        _timing("verify", t0)

        if verification["passed"]:
            status = "applied"
            rollback = {"performed": False}
        else:
            # Debug hook: keep the post-write tree for diagnosis before the
            # snapshot restore.  Opt-in only; never part of normal evidence.
            if os.environ.get("CHANGEPILOT_KEEP_FAILED_AFTER") == "1":
                dbg = rd / "project_after_debug"
                if dbg.exists():
                    shutil.rmtree(dbg, ignore_errors=True)
                shutil.copytree(root, dbg)
            restore_snapshot(snapshot["snapshot_dir"], root)
            restored = build_manifest(root)
            rollback = {
                "performed": True,
                "reason": "verification_failed",
                "failed_checks": verification.get("failed_checks", []),
                "restored_identical": restored == baseline_manifest,
                "restored_files": len(restored),
            }
            write_json(rd / "rollback.json", rollback)
            status = "rolled_back"

        eco_paths = _finish_eco()
        _cleanup_snapshot()
        return _result(eco_paths)

    except Exception as exc:
        # Unexpected orchestration error: best-effort close + restore snapshot.
        error = f"{type(exc).__name__}: {exc}"
        try:
            if sid:
                cli.close_session(sid, destroy=True)
        except Exception:
            pass
        try:
            if snapshot_dir.exists() and status in ("error",):
                restore_snapshot(snapshot["snapshot_dir"], root)
                rollback = {
                    "performed": True,
                    "reason": "orchestration_error",
                    "error": error,
                    "restored_identical": build_manifest(root) == baseline_manifest,
                }
                write_json(rd / "rollback.json", rollback)
        except Exception:
            pass
        status = "error"
        eco_paths = _finish_eco()
        _cleanup_snapshot()
        return _result(eco_paths)