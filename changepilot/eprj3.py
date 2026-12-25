"""Reader for the public EasyEDA Pro v3 folder format (`.eprj3`).

The editor is always the source of truth for connectivity.  This module is a
non-authoritative inspection helper used for:
  * reading the `.eprj3` index (pages, schematics, pcbs),
  * summarizing record streams for format evidence / tests,
  * listing active schematic components from `.esch2` files without opening
    an editor (used by offline unit tests and `inspect --files-only`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from .project import project_root_of, resolve_project_file


@dataclass
class Record:
    line_no: int
    ticket: int
    outer: dict[str, Any]
    inner: dict[str, Any]
    raw: str


@dataclass
class SourceDoc:
    doc_type: str
    uuid: str
    meta: dict[str, Any] = field(default_factory=dict)
    atoms: dict[str, tuple[int, str, dict[str, Any]]] = field(default_factory=dict)
    """atom id -> (ticket, type, data), latest ticket wins."""

    def add_atom(self, ticket: int, atom_id: str, atom_type: str, data: dict[str, Any]) -> None:
        prev = self.atoms.get(atom_id)
        if prev is None or ticket >= prev[0]:
            self.atoms[atom_id] = (ticket, atom_type, data)

    def get_atoms(self, atom_type: str) -> list[dict[str, Any]]:
        return [data for _t, typ, data in self.atoms.values() if typ == atom_type]


def load_project_index(eprj3_file: str | Path) -> dict[str, Any]:
    path = resolve_project_file(eprj3_file)
    return json.loads(path.read_text(encoding="utf-8-sig"))


def project_profile(eprj3_file: str | Path) -> dict[str, Any]:
    return dict(load_project_index(eprj3_file).get("profile") or {})


def iter_records(source_file: str | Path) -> Iterator[Record]:
    path = Path(source_file)
    with path.open("r", encoding="utf-8-sig", errors="replace") as f:
        for line_no, raw_line in enumerate(f, 1):
            raw = raw_line.rstrip("\r\n")
            if not raw.strip():
                continue
            if "||" not in raw:
                continue
            left, right = raw.split("||", 1)
            right = right.rstrip()
            if right.endswith("|"):
                right = right[:-1]
            try:
                outer = json.loads(left)
                inner = json.loads(right) if right else {}
            except json.JSONDecodeError:
                continue
            if not isinstance(outer, dict) or not isinstance(inner, dict):
                continue
            yield Record(
                line_no=line_no,
                ticket=int(outer.get("ticket") or 0),
                outer=outer,
                inner=inner,
                raw=raw,
            )


def read_source_documents(source_file: str | Path) -> list[SourceDoc]:
    docs: list[SourceDoc] = []
    current: SourceDoc | None = None
    for rec in iter_records(source_file):
        if rec.outer.get("type") == "DOCHEAD":
            current = SourceDoc(
                doc_type=str(rec.inner.get("docType") or ""),
                uuid=str(rec.inner.get("uuid") or ""),
                meta=dict(rec.inner),
            )
            docs.append(current)
            continue
        if current is None:
            continue
        atom_type = str(rec.outer.get("type") or "")
        atom_id = str(rec.outer.get("id") or "")
        if not atom_id:
            continue
        if atom_type == "META":
            current.meta.update(rec.inner)
            continue
        current.add_atom(rec.ticket, atom_id, atom_type, rec.inner)
    return docs


def page_designator_map(project_dir: str | Path) -> dict[str, dict[str, str]]:
    """Return ``designator -> {page, schematic, x, y}`` from `.esch2` sources."""
    root = Path(project_dir)
    eprj3 = resolve_project_file(root)
    profile = project_profile(eprj3)
    sheets = profile.get("sheets") or {}
    schematics = profile.get("schematics") or {}
    sch_files: dict[str, Path] = {}
    for sch_uuid, sch in schematics.items():
        name = sch.get("name") or ""
        # folder layout: sch/<schematicName>/<pageName>.esch2
        for p in (root / "sch" / name).glob("*.esch2"):
            sch_files[str(p.stem)] = p
        # fallback index by page file name anywhere under sch/
    if not sch_files:
        for p in (root / "sch").rglob("*.esch2"):
            sch_files[str(p.stem)] = p

    out: dict[str, dict[str, str]] = {}
    for sheet_uuid, sheet in sheets.items():
        title = str(sheet.get("title") or "")
        sch_uuid = str(sheet.get("schematic_uuid") or "")
        sch_name = str((schematics.get(sch_uuid) or {}).get("name") or "")
        candidates = list((root / "sch" / sch_name).glob("*.esch2")) if sch_name else []
        if not candidates:
            candidates = list((root / "sch").rglob(f"{title}.esch2"))
        for f in candidates:
            for doc in read_source_documents(f):
                if doc.doc_type != "SCH_PAGE":
                    continue
                comps = doc.get_atoms("COMPONENT")
                comp_ids = {str(c.get("id") or "") for c in []}
                # atoms are keyed by id, data has no id; collect attrs by parentId
                attrs: dict[str, dict[str, Any]] = {}
                for atom_id, (_t, typ, data) in doc.atoms.items():
                    if typ != "ATTR":
                        continue
                    parent = str(data.get("parentId") or "")
                    key = str(data.get("key") or "")
                    if parent and key:
                        attrs.setdefault(parent, {})[key] = data.get("value")
                for atom_id, (_t, typ, data) in doc.atoms.items():
                    if typ != "COMPONENT":
                        continue
                    d = attrs.get(atom_id, {})
                    des = str(d.get("Designator") or "").strip()
                    if not des:
                        continue
                    out[des] = {
                        "designator": des,
                        "page": title,
                        "schematic": sch_name,
                        "x": data.get("x"),
                        "y": data.get("y"),
                        "rotation": data.get("rotation"),
                    }
    return out


def summarize_project(eprj3_file: str | Path) -> dict[str, Any]:
    eprj3 = resolve_project_file(eprj3_file)
    root = project_root_of(eprj3)
    idx = load_project_index(eprj3)
    profile = idx.get("profile") or {}
    source_files = sorted(
        list(root.rglob("*.esch2")) + list(root.rglob("*.epcb2")) + list(root.rglob("*.epan2"))
    )
    docs_by_type: dict[str, int] = {}
    records = 0
    for p in source_files:
        docs = read_source_documents(p)
        records += sum(1 for _ in iter_records(p))
        for d in docs:
            docs_by_type[d.doc_type] = docs_by_type.get(d.doc_type, 0) + 1
    return {
        "eprj3": str(eprj3),
        "name": idx.get("name") or "",
        "format": idx.get("format") or "",
        "profile": {
            "boards": len(profile.get("boards") or {}),
            "schematics": len(profile.get("schematics") or {}),
            "sheets": len(profile.get("sheets") or {}),
            "pcbs": len(profile.get("pcbs") or {}),
        },
        "source_files": [p.relative_to(root).as_posix() for p in source_files],
        "records": records,
        "documents_by_type": dict(sorted(docs_by_type.items())),
    }