"""Post-save repair for legacy orphan PCB attribute records.

Why this exists
---------------
`eda.pcb_Document.importChanges(..., true)` performs a full import.  On
projects saved by older EDA builds (observed on the real MIT typec-555 board),
existing PCB components are rebuilt with new primitive ids, but a set of legacy
`ATTR` records (Supplier Part / Manufacturer Part / Value) lives in the
`.epcb2` journal without being exposed by the current `PCB_PrimitiveAttribute`
API.  After the import those records point at component ids that no longer
exist and the official `lceda-pro format validate` reports `REF_DANGLING`.

This module is intentionally narrow and evidence-first:

1. Run the official `format validate --lenient true` first;
2. only proceed when the validator reports `REF_DANGLING` for `ATTR.parentId`;
3. delete only `ATTR` records in the PCB document whose `parentId` is one of
   the exact missing ids named by the validator (never touches components,
   nets, pads, geometry, or embedded library documents);
4. re-run the official validator and record before/after counts + every
   removed record id.

If anything does not match, the file is left byte-identical and the normal
verification gate decides what happens next.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .eda_cli import EdaCLI

_ATTR_ID_RE = re.compile(r'ATTR\.parentId.*?["“]([0-9a-fA-F]+)["”].*?不存在')


def _summary(raw: dict[str, Any] | None) -> dict[str, Any]:
    val = (raw or {}).get("value") if isinstance(raw, dict) else None
    val = val or {}
    problems = list(val.get("problems") or [])
    errors = [p for p in problems if p.get("severity") == "error"]
    return {
        "ok": bool(val.get("ok")),
        "errors": len(errors),
        "error_codes": sorted({str(p.get("code") or "?") for p in errors}),
        "problems": [
            {"code": str(p.get("code") or "?"), "message": str(p.get("message") or "")[:240]}
            for p in errors[:6]
        ],
    }


def _split_record(line: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Split one epcb2 journal line into (header, body); body may be None."""
    text = line.rstrip("\r\n")
    if "||" not in text:
        return None, None
    head_text, rest = text.split("||", 1)
    try:
        header = json.loads(head_text)
    except Exception:
        return None, None
    if not isinstance(header, dict):
        return None, None
    body_text = rest.strip()
    if body_text.endswith("|"):
        body_text = body_text[:-1].strip()
    if not body_text:
        return header, None
    try:
        body = json.loads(body_text)
    except Exception:
        body = None
    return header, body if isinstance(body, dict) else None


def cleanup_dangling_pcb_attrs(cli: EdaCLI, path: str | Path, *, root: str | Path | None = None) -> dict[str, Any]:
    path = Path(path)
    raw_before = cli.validate_format(path, lenient=True)
    before = _summary(raw_before)
    if "REF_DANGLING" not in before["error_codes"]:
        return {"file": path.as_posix(), "changed": False, "format_before": before}

    missing_parents: set[str] = set()
    val_before = (raw_before or {}).get("value") or {}
    for prob in val_before.get("problems") or []:
        if prob.get("severity") != "error" or prob.get("code") != "REF_DANGLING":
            continue
        msg = str(prob.get("message") or "")
        for m in _ATTR_ID_RE.finditer(msg):
            missing_parents.add(m.group(1))
    if not missing_parents:
        return {
            "file": path.as_posix(),
            "changed": False,
            "reason": "REF_DANGLING present but no ATTR.parentId ids parsed",
            "format_before": before,
        }

    with path.open("r", encoding="utf-8", newline="") as f:
        lines = f.readlines()

    # Restrict to the PCB document section (the file also embeds SYMBOL /
    # FOOTPRINT / DEVICE library documents whose ATTR.parentId semantics differ).
    pcb_head_idx = None
    for i, line in enumerate(lines):
        header, body = _split_record(line)
        if header and header.get("type") == "DOCHEAD" and body and body.get("docType") == "PCB":
            pcb_head_idx = i
    if pcb_head_idx is None:
        return {
            "file": path.as_posix(),
            "changed": False,
            "reason": "no PCB DOCHEAD section found",
            "format_before": before,
        }

    current_components: set[str] = set()
    for line in lines[pcb_head_idx + 1 :]:
        header, body = _split_record(line)
        if header and header.get("type") == "COMPONENT" and body is not None:
            cid = str(header.get("id") or "")
            if cid:
                current_components.add(cid)

    kept: list[str] = []
    removed: list[dict[str, Any]] = []
    for i, line in enumerate(lines):
        if i <= pcb_head_idx:
            kept.append(line)
            continue
        header, body = _split_record(line)
        if (
            header
            and header.get("type") == "ATTR"
            and body is not None
            and str(body.get("parentId") or "") in missing_parents
            and str(body.get("parentId") or "") not in current_components
        ):
            removed.append(
                {
                    "line": i + 1,
                    "attr_id": header.get("id"),
                    "parent_id": body.get("parentId"),
                    "key": body.get("key"),
                    "value": str(body.get("value"))[:80] if body.get("value") is not None else None,
                }
            )
            continue
        kept.append(line)

    if not removed:
        return {
            "file": path.as_posix(),
            "changed": False,
            "reason": "validator flagged dangling ATTR.parentId but no matching ATTR line found",
            "missing_parents": sorted(missing_parents),
            "format_before": before,
        }

    with path.open("w", encoding="utf-8", newline="") as f:
        f.write("".join(kept))
    after = _summary(cli.validate_format(path, lenient=True))
    rel = path.as_posix()
    if root is not None:
        try:
            rel = path.resolve().relative_to(Path(root).resolve()).as_posix()
        except Exception:
            pass
    return {
        "file": rel,
        "changed": True,
        "reason": "removed legacy ATTR records that official format validate flagged as dangling after editor full import",
        "dangling_parents": sorted(missing_parents),
        "current_components": len(current_components),
        "removed_count": len(removed),
        "removed": removed,
        "format_before": before,
        "format_after": after,
    }