"""Project path handling, snapshots, and content manifests."""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from pathlib import Path
from typing import Any, Iterable

IGNORED_DIR_NAMES = {".git", ".changepilot", ".venv", "__pycache__", "runs", ".pytest_cache"}


def resolve_project_file(path: str | Path) -> Path:
    """Accept either a project directory or the `.eprj3` index file."""
    p = Path(path).expanduser().resolve()
    if p.is_dir():
        candidates = sorted(p.glob("*.eprj3"))
        if len(candidates) != 1:
            raise ValueError(f"目录中存在 {len(candidates)} 个 .eprj3 文件，无法唯一确定工程: {p}")
        return candidates[0]
    if p.suffix.lower() != ".eprj3":
        raise ValueError(f"不是 .eprj3 工程索引文件: {p}")
    if not p.is_file():
        raise FileNotFoundError(f"工程文件不存在: {p}")
    return p


def project_root_of(eprj3_file: str | Path) -> Path:
    return resolve_project_file(eprj3_file).parent


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def iter_project_files(root: Path) -> Iterable[Path]:
    root = Path(root)
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel_parts = p.relative_to(root).parts
        if any(part in IGNORED_DIR_NAMES for part in rel_parts):
            continue
        yield p


def build_manifest(root: str | Path, *, include_hash: bool = True) -> dict[str, dict[str, Any]]:
    root = Path(root)
    out: dict[str, dict[str, Any]] = {}
    for p in iter_project_files(root):
        rel = p.relative_to(root).as_posix()
        entry: dict[str, Any] = {"size": p.stat().st_size}
        if include_hash:
            entry["sha256"] = sha256_file(p)
        out[rel] = entry
    return out


def diff_manifests(before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]]) -> dict[str, Any]:
    before_keys = set(before)
    after_keys = set(after)
    modified = sorted(k for k in before_keys & after_keys if before[k].get("sha256") != after[k].get("sha256"))
    return {
        "added": sorted(after_keys - before_keys),
        "removed": sorted(before_keys - after_keys),
        "modified": modified,
        "unchanged_count": len([k for k in before_keys & after_keys if before[k].get("sha256") == after[k].get("sha256")]),
    }


def snapshot_project(eprj3_file: str | Path, dst_root: str | Path) -> dict[str, Any]:
    """Copy a complete project directory and return a baseline manifest."""
    src = project_root_of(eprj3_file)
    dst = Path(dst_root)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        shutil.rmtree(dst)

    def _ignore(_dir: str, names: list[str]) -> set[str]:
        return {n for n in names if n in IGNORED_DIR_NAMES}

    shutil.copytree(src, dst, ignore=_ignore)
    manifest = build_manifest(dst)
    return {
        "source": str(src.resolve()),
        "snapshot_dir": str(dst.resolve()),
        "eprj3_name": resolve_project_file(eprj3_file).name,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "files": manifest,
    }


def restore_snapshot(snapshot_dir: str | Path, target_root: str | Path) -> None:
    """Replace `target_root` contents with the snapshot (rollback primitive)."""
    src = Path(snapshot_dir)
    dst = Path(target_root)
    if not src.is_dir():
        raise FileNotFoundError(f"快照目录不存在: {src}")
    if dst.exists():
        for child in list(dst.iterdir()):
            if child.name in IGNORED_DIR_NAMES:
                continue
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    else:
        dst.mkdir(parents=True, exist_ok=True)
    for child in src.iterdir():
        if child.name in IGNORED_DIR_NAMES:
            continue
        if child.is_dir():
            shutil.copytree(child, dst / child.name, dirs_exist_ok=True)
        else:
            shutil.copy2(child, dst / child.name)


def write_json(path: str | Path, data: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")