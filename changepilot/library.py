"""Device library lookup helpers executed inside the real EDA session."""

from __future__ import annotations

import json
import re
from typing import Any

from .eda_cli import EdaCLI

_SEARCH_TEMPLATE = r"""
const q = __QUERY__;
const r = await eda.lib_Device.search(q, undefined, undefined, undefined, __LIMIT__, 1);
return (r || []).map(d => ({
  uuid: d.uuid,
  library_uuid: d.libraryUuid,
  classification: d.classification,
  name: d.name,
  symbol_name: d.symbolName,
  symbol_uuid: d.symbolUuid,
  footprint_name: d.footprintName,
  footprint_uuid: d.footprintUuid,
  description: d.description,
  manufacturer: d.manufacturer,
  manufacturer_id: d.manufacturerId,
  supplier: d.supplier,
  supplier_id: d.supplierId,
  other_property: d.otherProperty || {},
  symbol: d.symbol || null,
}));
"""

_SYMBOL_GEOMETRY_TEMPLATE = r"""
const g = await eda.lib_Symbol.getGeometry(__SYMBOL_UUID__, __LIBRARY_UUID__);
if (!g) return null;
return {uuid: g.uuid, bodyBBox: g.bodyBBox, fullBBox: g.fullBBox, pins: g.pins || []};
"""


def search_devices(cli: EdaCLI, session_id: str, query: str, *, limit: int = 6) -> list[dict[str, Any]]:
    code = _SEARCH_TEMPLATE.replace("__QUERY__", json.dumps(query, ensure_ascii=False)).replace("__LIMIT__", str(int(limit)))
    value = cli.invoke(session_id, code, timeout=60)
    return list(value or [])


def symbol_geometry(cli: EdaCLI, session_id: str, symbol_uuid: str, library_uuid: str) -> dict[str, Any] | None:
    code = _SYMBOL_GEOMETRY_TEMPLATE.replace("__SYMBOL_UUID__", json.dumps(symbol_uuid)).replace(
        "__LIBRARY_UUID__", json.dumps(library_uuid)
    )
    return cli.invoke(session_id, code, timeout=30)


_UNIT_SCALES = {
    # resistance
    "Ω": 1.0,
    "ohm": 1.0,
    "ohms": 1.0,
    "k": 1e3,
    "kΩ": 1e3,
    "kohm": 1e3,
    "mΩ": 1e-3,
    "MΩ": 1e6,
    "meg": 1e6,
    # capacitance
    "f": 1.0,
    "mf": 1e-3,
    "uf": 1e-6,
    "μf": 1e-6,
    "nf": 1e-9,
    "pf": 1e-12,
    # inductance
    "h": 1.0,
    "mh": 1e-3,
    "uh": 1e-6,
    "μh": 1e-6,
    "nh": 1e-9,
}

_VALUE_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([A-Za-zμµΩΩ]+)?\s*$")


def parse_value(value: str | None) -> tuple[float, str] | None:
    """Parse common electrical values into (base SI number, dimension).

    ``10kΩ`` → (10000, 'Ω'); ``100nF`` → (1e-7, 'F'); ``4.7k`` → (4700, 'Ω').
    Case is preserved for resistance prefixes because ``mΩ`` (milliohm) and
    ``MΩ`` (megaohm) are different.
    """
    if not value:
        return None
    s = str(value).strip().replace(" ", "")
    m = _VALUE_RE.match(s)
    if not m:
        return None
    num = float(m.group(1))
    suffix = (m.group(2) or "").strip()
    if not suffix:
        return num, "Ω"
    low = suffix.replace("μ", "u").replace("µ", "u")
    low_l = low.lower()
    # --- resistance with Ω / ohm literal (keep case for m vs M) ---
    if suffix.endswith("Ω") or suffix.endswith("ω"):
        prefix = suffix[:-1]
        scale = {"": 1.0, "k": 1e3, "K": 1e3, "m": 1e-3, "M": 1e6, "G": 1e9, "meg": 1e6, "Meg": 1e6}.get(prefix)
        if scale is None:
            return None
        return num * scale, "Ω"
    if low_l in ("ohm", "ohms"):
        return num, "Ω"
    if low_l.endswith("ohm") or low_l.endswith("ohms"):
        body = low_l.replace("ohms", "").replace("ohm", "")
        scale = {"": 1.0, "k": 1e3, "m": 1e-3, "meg": 1e6, "g": 1e9}.get(body)
        if scale is None:
            return None
        return num * scale, "Ω"
    # --- capacitance (ends in f, but not "pf" ambiguity; standard MLCC) ---
    if low_l.endswith("f"):
        prefix = low_l[:-1]
        scale = {"": 1.0, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12}.get(prefix)
        if scale is not None:
            return num * scale, "F"
    # --- inductance ---
    if low_l.endswith("h"):
        prefix = low_l[:-1]
        scale = {"": 1.0, "m": 1e-3, "u": 1e-6, "n": 1e-9}.get(prefix)
        if scale is not None:
            return num * scale, "H"
    # --- bare SI prefix shorthand (e.g. 10k, 4k7 is rare and not supported) ---
    scale = {"k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12}.get(low_l)
    if scale is not None:
        return num * scale, "Ω"
    return None


def same_value(a: str | None, b: str | None) -> bool:
    pa, pb = parse_value(a), parse_value(b)
    if pa is None or pb is None:
        return (a or "").strip().lower() == (b or "").strip().lower()
    return pa[1] == pb[1] and abs(pa[0] - pb[0]) <= max(abs(pa[0]), abs(pb[0]), 1e-18) * 1e-6


def designator_kind(designator: str) -> str:
    prefix = re.sub(r"[0-9].*$", "", (designator or "").upper())
    return {
        "R": "resistor",
        "C": "capacitor",
        "L": "inductor",
        "D": "diode",
        "LED": "led",
        "U": "IC",
        "Q": "transistor",
        "J": "connector",
        "P": "connector",
        "Y": "crystal",
        "F": "fuse",
        "FB": "ferrite bead",
    }.get(prefix, "")


def _package_match(dev: dict[str, Any], package: str | None) -> bool:
    if not package:
        return True
    pkg = str(package).upper().replace(" ", "")
    fp = str(dev.get("footprint_name") or "").upper()
    other = dev.get("other_property") or {}
    supplier_fp = str(other.get("Supplier Footprint") or "").upper()
    return pkg in fp or pkg == supplier_fp.replace(" ", "") or pkg in supplier_fp


_MULTI_ELEMENT_FOOTPRINT_HINTS = ("ARRAY", "NETWORK")


def is_multi_element_device(dev: dict[str, Any]) -> bool:
    """True for resistor/capacitor arrays: one package carrying many identical elements.

    EDA library search (observed on 4.1.148) ranks ``CAP-ARRAY-SMD_0603-8P-...``
    ahead of single-chip MLCCs for a ``100nF 0603 capacitor`` query, so callers
    that need a two-terminal part must be able to filter these out.
    """
    fp = str(dev.get("footprint_name") or "").upper()
    return any(hint in fp for hint in _MULTI_ELEMENT_FOOTPRINT_HINTS)


def rank_value_candidates(
    devices: list[dict[str, Any]],
    *,
    desired_value: str,
    existing_footprint: str | None,
    package: str | None = None,
    lcsc: str | None = None,
    exclude_arrays: bool = False,
) -> list[dict[str, Any]]:
    """Every device matching value/package/footprint, best first (search rank kept)."""
    cands = list(devices)
    if lcsc:
        exact = [d for d in cands if str(d.get("supplier_id") or "").upper() == lcsc.upper()]
        if exact:
            return exact
    # filter by value
    by_val = [d for d in cands if same_value((d.get("other_property") or {}).get("Value"), desired_value)]
    if not by_val:
        # description may carry the value
        by_val = [d for d in cands if desired_value.lower() in (str(d.get("description") or "") + str(d.get("name") or "")).lower()]
    if not by_val:
        return []
    # prefer footprint name equal to existing footprint
    if existing_footprint:
        same_fp = [d for d in by_val if str(d.get("footprint_name") or "").lower() == existing_footprint.lower()]
        if same_fp:
            by_val = same_fp
    if package:
        by_pkg = [d for d in by_val if _package_match(d, package)]
        if by_pkg:
            by_val = by_pkg
    if exclude_arrays:
        by_val = [d for d in by_val if not is_multi_element_device(d)]
    # prefer parts with supplier/LCSC info and not "Basic" weird ones; stable order keeps search rank
    by_val.sort(key=lambda d: (0 if d.get("supplier_id") else 1, 0 if d.get("manufacturer_id") else 1))
    return by_val


def select_value_candidate(
    devices: list[dict[str, Any]],
    *,
    desired_value: str,
    existing_footprint: str | None,
    package: str | None = None,
    lcsc: str | None = None,
) -> dict[str, Any] | None:
    """Pick a device matching value, package/footprint, preferring exact LCSC."""
    ranked = rank_value_candidates(
        devices,
        desired_value=desired_value,
        existing_footprint=existing_footprint,
        package=package,
        lcsc=lcsc,
    )
    return ranked[0] if ranked else None


def select_device_for_replace(
    devices: list[dict[str, Any]], *, existing_footprint: str | None, lcsc: str | None = None
) -> dict[str, Any] | None:
    if lcsc:
        for d in devices:
            if str(d.get("supplier_id") or "").upper() == lcsc.upper():
                return d
    if existing_footprint:
        for d in devices:
            if str(d.get("footprint_name") or "").lower() == existing_footprint.lower():
                return d
    return devices[0] if devices else None