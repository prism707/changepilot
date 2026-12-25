"""Typed ChangeRequest schema shared by the rule parser, LLM front-end and CLI."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ALLOWED_INTENTS = ("set_value", "replace_part", "remove_component", "add_decoupling")
INTENT_LABELS_ZH = {
    "set_value": "改值/换参数",
    "replace_part": "兼容替代料替换",
    "remove_component": "移除器件",
    "add_decoupling": "新增去耦电容",
}


@dataclass
class ChangeRequest:
    intent: str
    target: str | None = None
    value: str | None = None
    lcsc: str | None = None
    query: str | None = None
    package: str | None = None
    between: list[str] = field(default_factory=list)
    near: str | None = None
    designator: str | None = None
    page: str | None = None
    request_id: str | None = None
    notes: str = ""
    raw_text: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, raw_text: str = "") -> "ChangeRequest":
        if not isinstance(data, dict):
            raise ValueError("变更请求必须是对象")
        known = {
            "intent",
            "target",
            "value",
            "lcsc",
            "query",
            "package",
            "between",
            "near",
            "designator",
            "page",
            "id",
            "request_id",
            "notes",
        }
        between = data.get("between") or []
        if isinstance(between, str):
            between = [p.strip() for p in between.replace("/", ",").split(",") if p.strip()]
        return cls(
            intent=str(data.get("intent") or "").strip(),
            target=(str(data.get("target")).strip().upper() if data.get("target") else None),
            value=(str(data.get("value")).strip() if data.get("value") is not None else None),
            lcsc=(str(data.get("lcsc")).strip().upper() if data.get("lcsc") else None),
            query=(str(data.get("query")).strip() if data.get("query") else None),
            package=(str(data.get("package")).strip().upper() if data.get("package") else None),
            between=[str(x).strip() for x in between if str(x).strip()],
            near=(str(data.get("near")).strip().upper() if data.get("near") else None),
            designator=(str(data.get("designator")).strip().upper() if data.get("designator") else None),
            page=(str(data.get("page")).strip() if data.get("page") else None),
            request_id=str(data.get("request_id") or data.get("id") or "").strip() or None,
            notes=str(data.get("notes") or ""),
            raw_text=raw_text,
            extra={k: v for k, v in data.items() if k not in known},
        )

    @classmethod
    def from_yaml_file(cls, path: str | Path) -> "ChangeRequest":
        p = Path(path)
        text = p.read_text(encoding="utf-8-sig")
        data = yaml.safe_load(text) or {}
        if isinstance(data, dict) and "change" in data and isinstance(data["change"], dict):
            data = data["change"]
        return cls.from_dict(data, raw_text=text)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "intent": self.intent,
            "target": self.target,
            "value": self.value,
            "lcsc": self.lcsc,
            "query": self.query,
            "package": self.package,
            "between": list(self.between),
            "near": self.near,
            "designator": self.designator,
            "page": self.page,
            "request_id": self.request_id,
            "notes": self.notes,
        }
        out.update(self.extra or {})
        return out

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.intent not in ALLOWED_INTENTS:
            errors.append(f"intent 必须是 {list(ALLOWED_INTENTS)} 之一，实际为 {self.intent!r}")
            return errors
        if self.intent in ("set_value", "replace_part", "remove_component"):
            if not self.target:
                errors.append(f"{self.intent} 需要 target 位号（例如 R1）")
        if self.intent == "set_value" and not self.value:
            errors.append("set_value 需要 value（目标阻值/容值/参数值）")
        if self.intent == "replace_part" and not (self.lcsc or self.query):
            errors.append("replace_part 需要 lcsc（如 C106225）或 query（器件搜索词）")
        if self.intent == "add_decoupling":
            if not self.value:
                errors.append("add_decoupling 需要 value（例如 100nF）")
            if len(self.between) != 2:
                errors.append("add_decoupling 需要 between: [电源网络, 地网络]，例如 [VCC, GND]")
        return errors

    def title(self) -> str:
        if self.request_id:
            return self.request_id
        if self.intent == "set_value":
            return f"set-value {self.target}={self.value}"
        if self.intent == "replace_part":
            return f"replace {self.target}<={self.lcsc or self.query}"
        if self.intent == "remove_component":
            return f"remove {self.target}"
        if self.intent == "add_decoupling":
            return f"add-decoupling {self.designator or 'C?'}={self.value} on {'/'.join(self.between)}"
        return f"{self.intent} {self.target or ''}".strip()