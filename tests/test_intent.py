from changepilot.change import ChangeRequest
from changepilot.intent import coerce_llm_output, parse_text, semantic_error


def test_parse_set_value_chinese():
    req = parse_text("把 R1 改成 10kΩ")
    assert req.intent == "set_value"
    assert req.target == "R1"
    assert req.value == "10kΩ"


def test_parse_set_value_prefers_new_value():
    req = parse_text("把 R1 从 4.7kΩ 改为 10kΩ")
    assert req.intent == "set_value"
    assert req.value == "10kΩ"


def test_parse_replace_part_by_lcsc():
    req = parse_text("把 R1 替换为 C25744 0603 电阻")
    assert req.intent == "replace_part"
    assert req.target == "R1"
    assert req.lcsc == "C25744"


def test_parse_replace_part_by_mpn():
    req = parse_text("把 R1 换成 RC0603FR-0710KL")
    assert req.intent == "replace_part"
    assert req.target == "R1"
    assert req.query == "RC0603FR-0710KL"


def test_parse_remove_component():
    req = parse_text("删除 L1")
    assert req.intent == "remove_component"
    assert req.target == "L1"


def test_parse_add_decoupling():
    req = parse_text("在 C4 旁边加一颗 100nF 0603 去耦电容，连接 VCC 和 GND")
    assert req.intent == "add_decoupling"
    assert req.value == "100nF"
    assert req.package == "0603"
    assert req.near == "C4"
    assert req.between == ["VCC", "GND"]


def test_parse_add_decoupling_real_board():
    req = parse_text("给 U1 加一颗 100nF 0603 去耦电容")
    assert req.intent == "add_decoupling"
    assert req.near == "U1"
    assert req.value == "100nF"
    assert req.package == "0603"
    assert req.between == []


def test_parse_unknown_is_empty():
    req = parse_text("帮我看看这个板子好不好")
    assert req.intent == ""


def test_coerce_llm_output_accepts_wrapped_change():
    req = coerce_llm_output({"change": {"intent": "set_value", "target": "R1", "value": "10kΩ"}}, raw_text="x")
    assert req is not None
    assert req.target == "R1"


def test_coerce_llm_output_rejects_unknown_intent():
    assert coerce_llm_output({"intent": "redesign_board", "target": "U1"}) is None


def test_semantic_error_rejects_package_in_value():
    req = ChangeRequest(intent="set_value", target="R1", value="4.7kΩ 0603")
    assert semantic_error(req) is not None


def test_semantic_error_rejects_designator_as_net_or_new_designator():
    req = ChangeRequest(intent="add_decoupling", value="100nF", between=["U1", "GND"], designator="0603")
    err = semantic_error(req)
    assert err is not None


def test_semantic_error_accepts_clean_add_decoupling():
    req = ChangeRequest(intent="add_decoupling", value="100nF", between=["VCC", "GND"], near="U1", package="0603")
    assert semantic_error(req) is None


def test_semantic_error_replace_part_requires_lcsc_or_query():
    assert semantic_error(ChangeRequest(intent="replace_part", target="R1")) is not None
    assert semantic_error(ChangeRequest(intent="replace_part", target="R1", lcsc="10kΩ")) is not None
    assert semantic_error(ChangeRequest(intent="replace_part", target="R1", lcsc="C144833")) is None


def test_parse_set_value_with_explicit_lcsc():
    req = parse_text("把 R7 改成 1.5kΩ 0603 C22843")
    assert req.intent == "set_value"
    assert req.target == "R7"
    assert req.value == "1.5kΩ"
    assert req.lcsc == "C22843"


def test_parse_add_decoupling_with_designator_and_lcsc():
    req = parse_text("在 R13 附近给 VBAT_ADC 和 GND 加一颗 1uF 0603 去耦电容 C21 (C95843)")
    assert req.intent == "add_decoupling"
    assert req.value == "1uF"
    assert req.between == ["VBAT_ADC", "GND"]
    assert req.near == "R13"
    assert req.designator == "C21"
    assert req.package == "0603"
    assert req.lcsc == "C95843"
    assert semantic_error(req) is None


def test_parse_add_decoupling_ignores_mpn_codes():
    req = parse_text("给 U6 加一颗 10uF 0805 去耦电容 C20")
    assert req.intent == "add_decoupling"
    assert req.designator == "C20"
    assert req.lcsc is None