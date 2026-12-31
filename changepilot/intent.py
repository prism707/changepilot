"""Natural-language → ChangeRequest front-end.

The deterministic parser is for offline/reproducible operation and covers the
common revision phrasings in Chinese and English.  When an LLM provider is
configured, ``llm.parse_change_request`` is tried first and its JSON is
validated against the same schema; the rule parser remains the fallback and
the safety net (the executor never trusts free-form model output).
"""

from __future__ import annotations

import re
from typing import Any

from .change import ALLOWED_INTENTS, ChangeRequest

_VALUE = r"[0-9]+(?:\.[0-9]+)?\s*(?:[kKmM]?Ω|[kKmM]?[oO][hH][mM][sS]?|[pnuμmµ]?[fF]|[pnuμmµ]?[hH]|[kKmM])"
_DES = r"[A-Za-z]{1,4}\d{1,3}"
_LCSC = r"C\d{4,}"
# Python treats CJK characters as \w, so `\b` fails between `R1` and `改`.
_LB = r"(?<![A-Za-z0-9])"
_RB = r"(?![A-Za-z0-9])"


def _des_re() -> str:
    return rf"{_LB}({_DES}){_RB}"

_ADD_VERBS = r"(?:加|添加|新增|增加|放置|补|add|place|put)"
_REMOVE_VERBS = r"(?:删掉|删除|删去|移除|去掉|去除|remove|delete|drop)"
_CHANGE_VERBS = r"(?:改成|改为|改成|设为|设置为|调成|调到|变成|换为|换成|替换为|替换成|改到|set\s+to|change\s+to|change|to)"


def _clean_value(v: str) -> str:
    return re.sub(r"\s+", "", v.strip())


def parse_text(text: str) -> ChangeRequest:
    """Best-effort rule-based parsing of a one-line change request."""
    raw = (text or "").strip()
    t = raw
    # Normalise full-width punctuation but keep value symbols intact.
    t = t.replace("，", ",").replace("：", ":").replace("；", ";")

    # 1) add decoupling capacitor -------------------------------------
    if re.search(_ADD_VERBS, t, re.I) and re.search(r"(?:去耦|旁路|滤波|decoupl|bypass|电容|capacitor)", t, re.I):
        mval = re.search(rf"({_VALUE})", t, re.I)
        value = _clean_value(mval.group(1)) if mval else None
        between: list[str] = []
        mnet = re.search(
            r"(?:between|在)\s*([A-Za-z0-9_+\-]+)\s*(?:和|与|and|/|,)\s*([A-Za-z0-9_+\-]+)",
            t,
            re.I,
        )
        if mnet:
            between = [mnet.group(1).upper(), mnet.group(2).upper()]
        else:
            # "VCC 对 GND 加 100nF" / "add 100nF on VCC/GND"
            mnet2 = re.search(rf"{_LB}([A-Z][A-Z0-9_+\-]{{1,10}}){_RB}\s*(?:对|到|to|on|和|与|/|-)\s*{_LB}([A-Z][A-Z0-9_+\-]{{1,10}}){_RB}", t)
            if mnet2 and mnet2.group(1).upper() not in ("ADD", "NEAR", "CAP", "PUT", "ON"):
                between = [mnet2.group(1).upper(), mnet2.group(2).upper()]
            else:
                mon = re.search(r"\bon\s+([A-Z][A-Z0-9_+]*)\s*[/\-]\s*([A-Z][A-Z0-9_+]*)", t)
                if mon:
                    between = [mon.group(1).upper(), mon.group(2).upper()]
        # designator for the new capacitor: prefer Cxx near add verb/capacitor
        des = None
        mdes = re.search(_LB + r"(C\d{1,3})" + _RB, t)
        if mdes:
            des = mdes.group(1).upper()
            # "在 C4 旁边加..." means C4 is the anchor part, not a new designator.
            if re.search(_LB + re.escape(des) + r"\s*(?:旁边|附近|旁)", t, re.I):
                des = None
        near = None
        mnear = re.search(rf"(?:near|靠近|在|给)\s*({_DES})\s*(?:附近|旁边|旁)?", t, re.I)
        if mnear and mnear.group(1).upper() != (des or ""):
            near = mnear.group(1).upper()
        if near is None:
            # "给 R1 加 ..." / "在 R1 旁边加 ..."
            mnear2 = re.search(rf"(?:给|在|靠近|near)\s*({_DES})", t, re.I)
            if mnear2 and mnear2.group(1).upper() != (des or ""):
                near = mnear2.group(1).upper()
        package = None
        mpkg = re.search(_LB + r"(0201|0402|0603|0805|1206|1210|SOT-?23|SOP-?8|QFN\d+)" + _RB, t, re.I)
        if mpkg:
            package = mpkg.group(1).upper()
        else:
            mpkg2 = re.search(r"(0201|0402|0603|0805|1206)\s*(?:封装|package)", t)
            if mpkg2:
                package = mpkg2.group(1).upper()
        # Optional explicit LCSC part number for the new capacitor, e.g. "... C1713".
        # The lookarounds keep MPNs such as C2012X5R1A106KT000E from matching.
        lcsc = None
        mlcsc = re.search(_LB + rf"({_LCSC})" + _RB, t)
        if mlcsc:
            lcsc = mlcsc.group(1).upper()
        return ChangeRequest(
            intent="add_decoupling",
            value=value,
            between=between,
            near=near,
            designator=des,
            package=package,
            lcsc=lcsc,
            raw_text=raw,
            notes="rule-parsed",
        )

    # 2) remove component ----------------------------------------------
    if re.search(_REMOVE_VERBS, t, re.I):
        m = re.search(_des_re(), t)
        if m:
            # avoid matching a removal verb's own latin prefix; _DES requires trailing digit
            return ChangeRequest(intent="remove_component", target=m.group(1).upper(), raw_text=raw, notes="rule-parsed")

    # 3) replacement by LCSC/MPN ---------------------------------------
    mlcsc = re.search(_LB + rf"({_LCSC})" + _RB, t)
    replace_words = r"(?:换料|替代|替换|替换料|replace|substitute|alternate|second[- ]source)"
    if mlcsc and (re.search(replace_words, t, re.I) or re.search(r"换成|换为|改用|用.*替换", t)):
        mdes = re.search(_des_re(), t)
        return ChangeRequest(
            intent="replace_part",
            target=mdes.group(1).upper() if mdes else None,
            lcsc=mlcsc.group(1).upper(),
            raw_text=raw,
            notes="rule-parsed",
        )
    # "把 R1 换成 RC0201FR-0710KL" — model/MPN without C-code
    mrep = re.search(rf"({_DES})[^,;]*?(?:换成|换为|替换为|替换成|改用|replace\s+with)\s*([A-Za-z0-9][A-Za-z0-9._\-/]{{3,}})", t, re.I)
    if mrep:
        token = mrep.group(2)
        if not re.match(rf"^{_VALUE}$", token):
            return ChangeRequest(
                intent="replace_part",
                target=mrep.group(1).upper(),
                query=token,
                raw_text=raw,
                notes="rule-parsed",
            )

    # 4) set value ------------------------------------------------------
    mdes = re.search(_des_re(), t)
    # Prefer the value after a change verb ("从 4.7kΩ 改为 10kΩ" → 10kΩ).
    mval_after = re.search(rf"(?:{_CHANGE_VERBS})\s*({_VALUE})", t, re.I)
    mval = mval_after or re.search(rf"({_VALUE})", t, re.I)
    if mdes and mval:
        # Optional explicit LCSC part number, e.g. "把 R7 改成 1.5kΩ 0603 C22843".
        mlcsc = re.search(_LB + rf"({_LCSC})" + _RB, t)
        return ChangeRequest(
            intent="set_value",
            target=mdes.group(1).upper(),
            value=_clean_value(mval.group(1)),
            lcsc=(mlcsc.group(1).upper() if mlcsc else None),
            raw_text=raw,
            notes="rule-parsed",
        )
    # English "R1 = 10k"
    m = re.search(rf"{_LB}({_DES}){_RB}\s*(?:=|->|=>|to|:)\s*({_VALUE})", t, re.I)
    if m:
        return ChangeRequest(intent="set_value", target=m.group(1).upper(), value=_clean_value(m.group(2)), raw_text=raw, notes="rule-parsed")

    return ChangeRequest(intent="", raw_text=raw, notes="unparsed")


def semantic_error(req: ChangeRequest) -> str | None:
    """Reject schema-valid model JSON that is clearly not a usable request.

    Keeps the LLM on a short leash: free-form hallucinated fields (package codes
    in a net list, ``0603`` as a designator, values with trailing package text)
    fall back to the deterministic rule parser instead of reaching the planner.
    """
    des_ok = re.compile(rf"^{_DES}$", re.I)
    net_ok = re.compile(r"^[A-Za-z][A-Za-z0-9_+\-]{0,20}$")
    pkg_ok = re.compile(r"^(?:0201|0402|0603|0805|1206|1210|SOT-?23|SOP-?8|QFN\d+)$", re.I)

    def _is_designator_like(s: str) -> bool:
        return bool(re.match(r"^[A-Za-z]{1,4}\d{1,3}$", s))

    def _bad_value(v: str | None) -> bool:
        return not v or bool(re.search(r"\s", v))

    if req.intent == "set_value":
        if not req.target or not des_ok.match(req.target):
            return f"set_value.target 不是位号: {req.target!r}"
        if _bad_value(req.value):
            return f"set_value.value 为空或夹杂多余文本: {req.value!r}"
        if req.lcsc and not re.match(r"^C\d{4,}$", req.lcsc, re.I):
            return f"set_value.lcsc 不是 C 编号: {req.lcsc!r}"
        return None
    if req.intent == "remove_component":
        if not req.target or not des_ok.match(req.target):
            return f"remove_component.target 不是位号: {req.target!r}"
        return None
    if req.intent == "replace_part":
        if not req.target or not des_ok.match(req.target):
            return f"replace_part.target 不是位号: {req.target!r}"
        if req.lcsc and not re.match(r"^C\d{4,}$", req.lcsc, re.I):
            return f"replace_part.lcsc 不是 C 编号: {req.lcsc!r}"
        if req.query and (len(req.query) < 2 or re.search(r"\s", req.query)):
            return f"replace_part.query 不合法: {req.query!r}"
        if not req.lcsc and not req.query:
            return "replace_part 需要 lcsc 或 query"
        return None
    if req.intent == "add_decoupling":
        if _bad_value(req.value):
            return f"add_decoupling.value 为空或夹杂多余文本: {req.value!r}"
        if req.between:
            if len(req.between) != 2:
                return "add_decoupling.between 必须是两个网络名"
            for n in req.between:
                if not net_ok.match(n) or _is_designator_like(n):
                    return f"add_decoupling.between 含非网络名: {n!r}"
        if req.near and not des_ok.match(req.near):
            return f"add_decoupling.near 不是位号: {req.near!r}"
        if req.designator and not re.match(r"^C\d{1,3}$", req.designator, re.I):
            return f"add_decoupling.designator 必须是 C 加数字: {req.designator!r}"
        if req.package and not pkg_ok.match(req.package):
            return f"add_decoupling.package 不合法: {req.package!r}"
        if req.lcsc and not re.match(r"^C\d{4,}$", req.lcsc, re.I):
            return f"add_decoupling.lcsc 不是 C 编号: {req.lcsc!r}"
        return None
    return f"未知 intent: {req.intent!r}"


def coerce_llm_output(obj: Any, raw_text: str = "") -> ChangeRequest | None:
    """Accept a dict from a model and produce a ChangeRequest if schema-valid."""
    if not isinstance(obj, dict):
        return None
    # tolerate common wrapper key
    if "change" in obj and isinstance(obj["change"], dict):
        obj = obj["change"]
    if obj.get("intent") not in ALLOWED_INTENTS:
        return None
    try:
        req = ChangeRequest.from_dict(obj, raw_text=raw_text)
    except Exception:
        return None
    return req