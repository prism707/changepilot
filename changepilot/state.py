"""Semantic model of a 嘉立创 EDA project snapshot.

`ProjectState` is built exclusively from an editor read-back (see
`js_templates.PROBE_JS`): the official netlist plus PCB primitive states and
ERC/DRC results.  No connectivity is invented on the Python side.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable


def _stable_hash(obj: Any) -> str:
    blob = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


@dataclass
class Pin:
    number: str
    name: str
    net: str

    def to_dict(self) -> dict[str, Any]:
        return {"number": self.number, "name": self.name, "net": self.net}


@dataclass
class Component:
    designator: str
    unique_id: str
    value: str
    footprint_name: str
    footprint_uuid: str
    device_name: str
    device_uuid: str
    symbol_name: str
    symbol_uuid: str
    properties: dict[str, Any] = field(default_factory=dict)
    pins: dict[str, Pin] = field(default_factory=dict)
    schematic_name: str = ""
    page_name: str = ""
    primitive_id: str = ""
    pin_geometry: list[dict[str, Any]] = field(default_factory=list)

    # -- views ---------------------------------------------------------
    @property
    def pin_to_net(self) -> dict[str, str]:
        return {n: p.net for n, p in sorted(self.pins.items(), key=lambda kv: _natkey(kv[0]))}

    @property
    def connected_nets(self) -> list[str]:
        return sorted({p.net for p in self.pins.values() if p.net})

    def connectivity_fingerprint(self) -> dict[str, Any]:
        """Electrical description that must not drift for locked parts."""
        return {
            "designator": self.designator,
            "unique_id": self.unique_id,
            "page": f"{self.schematic_name}/{self.page_name}",
            "footprint": self.footprint_name or self.footprint_uuid,
            "device": self.device_name or self.device_uuid,
            "symbol": self.symbol_name or self.symbol_uuid,
            "pins": self.pin_to_net,
        }

    def identity_hash(self) -> str:
        return _stable_hash(self.connectivity_fingerprint())

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Component":
        pins = {
            str(k): Pin(number=str(k), name=str(v.get("name") or k), net=str(v.get("net") or ""))
            for k, v in (d.get("pins") or {}).items()
        }
        return cls(
            designator=str(d.get("designator") or ""),
            unique_id=str(d.get("unique_id") or ""),
            value=str(d.get("value") or ""),
            footprint_name=str(d.get("footprint_name") or ""),
            footprint_uuid=str(d.get("footprint_uuid") or ""),
            device_name=str(d.get("device_name") or ""),
            device_uuid=str(d.get("device_uuid") or ""),
            symbol_name=str(d.get("symbol_name") or ""),
            symbol_uuid=str(d.get("symbol_uuid") or ""),
            properties=dict(d.get("properties") or {}),
            pins=pins,
            schematic_name=str(d.get("schematic_name") or ""),
            page_name=str(d.get("page_name") or ""),
            primitive_id=str(d.get("primitive_id") or ""),
            pin_geometry=list(d.get("pin_geometry") or []),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "designator": self.designator,
            "unique_id": self.unique_id,
            "value": self.value,
            "footprint_name": self.footprint_name,
            "footprint_uuid": self.footprint_uuid,
            "device_name": self.device_name,
            "device_uuid": self.device_uuid,
            "symbol_name": self.symbol_name,
            "symbol_uuid": self.symbol_uuid,
            "schematic_name": self.schematic_name,
            "page_name": self.page_name,
            "primitive_id": self.primitive_id,
            "pins": {k: v.to_dict() for k, v in sorted(self.pins.items())},
            "properties": dict(self.properties),
            "pin_geometry": list(self.pin_geometry),
        }


@dataclass
class PcbComponent:
    designator: str
    primitive_id: str
    x: float
    y: float
    rotation: float
    layer: Any
    pcb_uuid: str = ""
    pcb_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "designator": self.designator,
            "primitive_id": self.primitive_id,
            "x": self.x,
            "y": self.y,
            "rotation": self.rotation,
            "layer": self.layer,
            "pcb_name": self.pcb_name,
        }

    def placement_hash(self) -> str:
        return _stable_hash(
            {
                "x": round(float(self.x or 0), 4),
                "y": round(float(self.y or 0), 4),
                "rotation": round(float(self.rotation or 0), 3),
                "layer": self.layer,
            }
        )

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PcbComponent":
        return cls(
            designator=str(d.get("designator") or ""),
            primitive_id=str(d.get("primitive_id") or ""),
            x=float(d.get("x") or 0.0),
            y=float(d.get("y") or 0.0),
            rotation=float(d.get("rotation") or 0.0),
            layer=d.get("layer"),
            pcb_uuid=str(d.get("pcb_uuid") or ""),
            pcb_name=str(d.get("pcb_name") or ""),
        )


@dataclass
class DrcIssue:
    domain: str  # "erc" | "pcb_drc"
    rule: str
    severity: str
    objects: list[str]
    payload: dict[str, Any]
    page: str = ""

    def key(self) -> str:
        objs = ",".join(sorted(self.objects))
        return f"{self.domain}|{self.rule}|{self.severity}|{objs}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "rule": self.rule,
            "severity": self.severity,
            "objects": list(self.objects),
            "page": self.page,
            "payload": self.payload,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "DrcIssue":
        return cls(
            domain=str(d.get("domain") or "erc"),
            rule=str(d.get("rule") or "UNKNOWN"),
            severity=str(d.get("severity") or "error"),
            objects=[str(x) for x in (d.get("objects") or [])],
            payload=dict(d.get("payload") or {}),
            page=str(d.get("page") or ""),
        )


@dataclass
class ProjectState:
    project_uuid: str
    project_name: str
    pages: list[dict[str, Any]]
    components: dict[str, Component]
    nets: dict[str, list[str]]
    pcb_components: dict[str, PcbComponent]
    erc: list[DrcIssue]
    pcb_drc: list[DrcIssue]
    pcb_drc_state: str = "unknown"
    netlist_error: str | None = None

    # -- construction --------------------------------------------------
    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ProjectState":
        """Rebuild state from a persisted ``to_dict()`` snapshot."""
        proj = d.get("project") or {}
        return cls(
            project_uuid=str(proj.get("uuid") or ""),
            project_name=str(proj.get("name") or ""),
            pages=list(d.get("pages") or []),
            components={k: Component.from_dict(v) for k, v in (d.get("components") or {}).items()},
            nets={str(k): [str(x) for x in (v or [])] for k, v in (d.get("nets") or {}).items()},
            pcb_components={k: PcbComponent.from_dict(v) for k, v in (d.get("pcb_components") or {}).items()},
            erc=[DrcIssue.from_dict(v) for v in (d.get("erc") or [])],
            pcb_drc=[DrcIssue.from_dict(v) for v in (d.get("pcb_drc") or [])],
            pcb_drc_state=str(d.get("pcb_drc_state") or "unknown"),
            netlist_error=d.get("netlist_error"),
        )

    @classmethod
    def from_probe(cls, probe: dict[str, Any]) -> "ProjectState":
        netlist = probe.get("netlist") or {}
        raw_components = netlist.get("components") or {}
        placements = {str(p.get("designator", "")).strip(): p for p in probe.get("placements", []) if p.get("designator")}

        components: dict[str, Component] = {}
        nets_acc: dict[str, set[str]] = {}
        for _uid, raw in raw_components.items():
            props = dict(raw.get("props") or {})
            des = str(props.get("Designator", "")).strip()
            if not des:
                continue
            pins: dict[str, Pin] = {}
            for pnum, pinfo in (raw.get("pinInfoMap") or {}).items():
                pin = Pin(
                    number=str(pnum),
                    name=str(pinfo.get("name") or pnum),
                    net=str(pinfo.get("net") or ""),
                )
                pins[pin.number] = pin
                if pin.net:
                    nets_acc.setdefault(pin.net, set()).add(f"{des}.{pin.number}")
            placement = placements.get(des, {})
            comp = Component(
                designator=des,
                unique_id=str(props.get("Unique ID") or _uid),
                value=str(props.get("Value") or ""),
                footprint_name=str(props.get("FootprintName") or ""),
                footprint_uuid=str(props.get("Footprint") or ""),
                device_name=str(props.get("DeviceName") or ""),
                device_uuid=str(props.get("Device") or ""),
                symbol_name=str(props.get("SymbolName") or ""),
                symbol_uuid=str(props.get("Symbol") or ""),
                properties=props,
                pins=pins,
                schematic_name=str(placement.get("schematicName") or ""),
                page_name=str(placement.get("pageName") or ""),
                primitive_id=str(placement.get("primitiveId") or ""),
                pin_geometry=list(placement.get("pinGeometry") or []),
            )
            components[des] = comp

        pcb_components: dict[str, PcbComponent] = {}
        for raw in probe.get("pcbComponents", []):
            des = str(raw.get("designator", "")).strip()
            if not des:
                continue
            pcb_components[des] = PcbComponent(
                designator=des,
                primitive_id=str(raw.get("primitiveId") or ""),
                x=float(raw.get("x") or 0.0),
                y=float(raw.get("y") or 0.0),
                rotation=float(raw.get("rotation") or 0.0),
                layer=raw.get("layer"),
                pcb_uuid=str(raw.get("pcbUuid") or ""),
                pcb_name=str(raw.get("pcbName") or ""),
            )

        erc = [_erc_issue(v) for v in probe.get("erc", [])]
        pcb_drc = [_pcb_issue(v) for v in probe.get("pcbDrc", [])]
        return cls(
            project_uuid=str((probe.get("project") or {}).get("uuid") or ""),
            project_name=str((probe.get("project") or {}).get("name") or ""),
            pages=list(probe.get("pages") or []),
            components=components,
            nets={k: sorted(v, key=_natural_tuple) for k, v in sorted(nets_acc.items())},
            pcb_components=pcb_components,
            erc=erc,
            pcb_drc=pcb_drc,
            pcb_drc_state=str(probe.get("pcbDrcState") or "unknown"),
            netlist_error=probe.get("netlistError"),
        )

    # -- queries -------------------------------------------------------
    def pin_sets(self) -> dict[str, frozenset[str]]:
        return {net: frozenset(members) for net, members in self.nets.items()}

    def component_nets(self, designator: str) -> set[str]:
        comp = self.components.get(designator)
        return set(comp.connected_nets) if comp else set()

    def neighbors(self, designator: str) -> list[str]:
        out: set[str] = set()
        for net in self.component_nets(designator):
            for member in self.nets.get(net, []):
                other = member.split(".", 1)[0]
                if other != designator:
                    out.add(other)
        return sorted(out)

    def net_components(self, net: str) -> list[str]:
        return sorted({m.split(".", 1)[0] for m in self.nets.get(net, [])})

    def component_fingerprints(self) -> dict[str, str]:
        return {des: c.identity_hash() for des, c in sorted(self.components.items())}

    def placements(self) -> dict[str, str]:
        return {des: p.placement_hash() for des, p in sorted(self.pcb_components.items())}

    def drc_summary(self) -> dict[str, Any]:
        erc_errors = sum(1 for v in self.erc if v.severity in ("error", "fatalError"))
        erc_warns = sum(1 for v in self.erc if v.severity == "warn")
        by_rule: dict[str, int] = {}
        for v in self.pcb_drc:
            by_rule[f"{v.rule}:{v.severity}"] = by_rule.get(f"{v.rule}:{v.severity}", 0) + 1
        return {
            "erc_total": len(self.erc),
            "erc_errors": erc_errors,
            "erc_warnings": erc_warns,
            "pcb_drc_total": len(self.pcb_drc),
            "pcb_drc_by_rule": dict(sorted(by_rule.items())),
            "pcb_drc_state": self.pcb_drc_state,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "project": {"uuid": self.project_uuid, "name": self.project_name},
            "pages": self.pages,
            "components": {d: c.to_dict() for d, c in sorted(self.components.items())},
            "nets": self.nets,
            "pcb_components": {d: c.to_dict() for d, c in sorted(self.pcb_components.items())},
            "erc": [v.to_dict() for v in self.erc],
            "pcb_drc": [v.to_dict() for v in self.pcb_drc],
            "pcb_drc_state": self.pcb_drc_state,
            "netlist_error": self.netlist_error,
            "drc_summary": self.drc_summary(),
        }

    def summary(self) -> dict[str, Any]:
        return {
            "project": self.project_name or self.project_uuid,
            "pages": len(self.pages),
            "components": len(self.components),
            "nets": len(self.nets),
            "pcb_components": len(self.pcb_components),
            **self.drc_summary(),
        }


def _erc_issue(v: dict[str, Any]) -> DrcIssue:
    prims = v.get("primitives") or []
    objs: list[str] = []
    for p in prims:
        if isinstance(p, dict):
            objs.append(str(p.get("primitiveId") or p.get("name") or ""))
        else:
            objs.append(str(p))
    if not objs and v.get("rule") == "ERC_API_ERROR":
        objs = [str(v.get("message", ""))[:80]]
    return DrcIssue(
        domain="erc",
        rule=str(v.get("rule") or "UNKNOWN"),
        severity=str(v.get("type") or "error"),
        objects=objs,
        payload=v,
        page=str(v.get("page") or ""),
    )


def _pcb_issue(v: dict[str, Any]) -> DrcIssue:
    return DrcIssue(
        domain="pcb_drc",
        rule=str(v.get("ruleName") or v.get("rule") or "UNKNOWN"),
        severity=str(v.get("errorType") or v.get("explanation") or "violation"),
        objects=[str(x) for x in (v.get("obj1"), v.get("obj2")) if x],
        payload=v,
        page=str(v.get("pcbName") or ""),
    )


def _natkey(s: str) -> tuple[Any, ...]:
    return _natural_tuple(s)


def _natural_tuple(s: str) -> tuple[Any, ...]:
    # Tag each run with its kind so numeric and alphabetic pin names (e.g. "1"
    # vs "A1" on modules/connectors) stay mutually comparable when sorted.
    out: list[Any] = []
    buf = ""
    for ch in str(s):
        if ch.isdigit():
            buf += ch
        else:
            if buf:
                out.append((0, int(buf)))
                buf = ""
            out.append((1, ch))
    if buf:
        out.append((0, int(buf)))
    return tuple(out)