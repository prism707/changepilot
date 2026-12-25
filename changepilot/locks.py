"""Constraint lock files and verification.

Locks are how ChangePilot prevents a natural-language change from turning into
collateral damage.  Three kinds are supported:

* ``locked_components`` — exact electrical identity + PCB placement must not
  change (designator, unique ID, page, footprint, device, symbol, pin→net).
* ``locked_nets`` — a net's pin membership must not change.  Use
  ``mode: preserve_members`` for rails where adding a new decoupling capacitor
  pin is allowed while losing any existing member is not.
* ``locked_regions`` — every baseline PCB component whose origin lies inside
  the given rectangle must keep its placement, and optionally no new
  component may be placed inside.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .project import write_json
from .state import ProjectState


@dataclass
class NetLock:
    name: str
    mode: str = "exact"  # exact | preserve_members

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "mode": self.mode}


@dataclass
class RegionLock:
    name: str
    bounds: tuple[float, float, float, float]  # x_min, y_min, x_max, y_max
    forbid_new: bool = False

    def contains(self, x: float, y: float) -> bool:
        x1, y1, x2, y2 = self.bounds
        return x1 <= float(x) <= x2 and y1 <= float(y) <= y2

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "bounds": list(self.bounds),
            "forbid_new": self.forbid_new,
        }


@dataclass
class LockSet:
    version: int = 1
    description: str = ""
    locked_components: list[str] = field(default_factory=list)
    locked_nets: list[NetLock] = field(default_factory=list)
    locked_regions: list[RegionLock] = field(default_factory=list)
    source_path: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any], source_path: str = "") -> "LockSet":
        comps = [str(x).strip() for x in (data.get("locked_components") or []) if str(x).strip()]
        nets: list[NetLock] = []
        for raw in data.get("locked_nets") or []:
            if isinstance(raw, str):
                nets.append(NetLock(raw, "exact"))
            elif isinstance(raw, dict):
                nets.append(NetLock(str(raw.get("name") or ""), str(raw.get("mode") or "exact")))
        regions: list[RegionLock] = []
        for raw in data.get("locked_regions") or []:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or f"region_{len(regions) + 1}")
            bounds_raw = raw.get("bounds") or raw.get("box") or []
            if len(bounds_raw) != 4:
                raise ValueError(f"locked_regions[{name}].bounds 必须是 [x_min, y_min, x_max, y_max]")
            bounds = tuple(float(v) for v in bounds_raw)  # type: ignore[assignment]
            regions.append(RegionLock(name=name, bounds=bounds, forbid_new=bool(raw.get("forbid_new", False))))
        return cls(
            version=int(data.get("version", 1)),
            description=str(data.get("description") or ""),
            locked_components=comps,
            locked_nets=nets,
            locked_regions=regions,
            source_path=source_path,
        )

    @classmethod
    def load(cls, path: str | Path | None) -> "LockSet":
        if not path:
            return cls()
        p = Path(path).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError(f"约束锁文件不存在: {p}")
        data = yaml.safe_load(p.read_text(encoding="utf-8-sig")) or {}
        if not isinstance(data, dict):
            raise ValueError(f"约束锁必须是 YAML 映射: {p}")
        locks = cls.from_dict(data, source_path=str(p))
        names = [n.name for n in locks.locked_nets]
        if len(names) != len(set(names)):
            raise ValueError("locked_nets 中存在重复网络名")
        return locks

    @property
    def is_empty(self) -> bool:
        return not (self.locked_components or self.locked_nets or self.locked_regions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "description": self.description,
            "locked_components": list(self.locked_components),
            "locked_nets": [n.to_dict() for n in self.locked_nets],
            "locked_regions": [r.to_dict() for r in self.locked_regions],
        }

    def save(self, path: str | Path) -> None:
        Path(path).write_text(yaml.safe_dump(self.to_dict(), allow_unicode=True, sort_keys=False), encoding="utf-8")


def check_locks(before: ProjectState, after: ProjectState, locks: LockSet) -> list[dict[str, Any]]:
    """Return one result row per lock; ``passed`` is False on any drift."""
    results: list[dict[str, Any]] = []

    for des in locks.locked_components:
        b = before.components.get(des)
        a = after.components.get(des)
        reasons: list[str] = []
        if b is None:
            reasons.append("基线中不存在该器件，锁配置可疑")
        if a is None:
            reasons.append("改版后器件丢失")
        if b is not None and a is not None:
            if b.identity_hash() != a.identity_hash():
                reasons.append("电气身份/封装/页码发生变化")
            bp = before.pcb_components.get(des)
            ap = after.pcb_components.get(des)
            if bp is not None:
                if ap is None:
                    reasons.append("PCB 封装丢失")
                elif bp.placement_hash() != ap.placement_hash():
                    reasons.append("PCB 布局坐标/旋转/层发生变化")
        results.append(
            {
                "kind": "component",
                "name": des,
                "passed": not reasons,
                "before_hash": b.identity_hash() if b else None,
                "after_hash": a.identity_hash() if a else None,
                "reasons": reasons,
            }
        )

    b_nets = before.pin_sets()
    a_nets = after.pin_sets()
    for nl in locks.locked_nets:
        b_set = b_nets.get(nl.name)
        a_set = a_nets.get(nl.name)
        reasons = []
        if b_set is None:
            reasons.append("基线中不存在该网络")
        elif nl.mode == "preserve_members":
            if a_set is None:
                reasons.append("改版后网络消失")
            else:
                missing = sorted(b_set - a_set)
                if missing:
                    reasons.append(f"已有网络成员丢失: {missing}")
        else:
            if a_set is None:
                reasons.append("改版后网络消失")
            elif b_set != a_set:
                removed = sorted(b_set - (a_set or set()))
                added = sorted((a_set or set()) - b_set)
                if removed:
                    reasons.append(f"移除了引脚: {removed}")
                if added:
                    reasons.append(f"新增了引脚: {added}")
        results.append(
            {
                "kind": "net",
                "name": nl.name,
                "mode": nl.mode,
                "passed": not reasons,
                "reasons": reasons,
            }
        )

    for reg in locks.locked_regions:
        baseline_in_region = {
            des for des, p in before.pcb_components.items() if reg.contains(p.x, p.y)
        }
        now_in_region = {des for des, p in after.pcb_components.items() if reg.contains(p.x, p.y)}
        reasons = []
        moved = []
        for des in sorted(baseline_in_region):
            bp = before.pcb_components[des]
            ap = after.pcb_components.get(des)
            if ap is None:
                reasons.append(f"{des} 在锁区内被删除")
                continue
            if bp.placement_hash() != ap.placement_hash():
                moved.append(des)
        if moved:
            reasons.append(f"锁区内器件被移动: {sorted(moved)}")
        new_in_region = sorted(now_in_region - baseline_in_region)
        if reg.forbid_new and new_in_region:
            reasons.append(f"锁区禁止新增器件: {new_in_region}")
        results.append(
            {
                "kind": "region",
                "name": reg.name,
                "passed": not reasons,
                "baseline_members": sorted(baseline_in_region),
                "reasons": reasons,
            }
        )
    return results


def locks_all_passed(results: list[dict[str, Any]]) -> bool:
    return all(bool(r.get("passed")) for r in results)


def save_lock_report(results: list[dict[str, Any]], path: str | Path) -> None:
    write_json(path, {"passed": locks_all_passed(results), "results": results})