from dataclasses import asdict

from changepilot.llm import _extract_json, resolve_provider


def test_extract_json_plain():
    assert _extract_json('{"intent":"set_value","target":"R1","value":"10kΩ"}') == {
        "intent": "set_value", "target": "R1", "value": "10kΩ",
    }


def test_extract_json_fenced_and_prose():
    text = '好的，结果如下：\n```json\n{"intent":"remove_component","target":"L1"}\n```\n完成'
    assert _extract_json(text) == {"intent": "remove_component", "target": "L1"}


def test_extract_json_invalid_raises():
    try:
        _extract_json("not json at all")
    except Exception as exc:
        assert "JSON" in str(exc) or "json" in str(exc).lower()
    else:
        raise AssertionError("expected exception")


def test_resolve_provider_local_defaults():
    cfg = resolve_provider("local")
    assert cfg.name == "local"
    assert cfg.base_url.startswith("http://127.0.0.1")
    assert cfg.model


def test_provider_api_key_never_stored_in_plaintext():
    cfg = resolve_provider("deepseek")
    assert cfg.api_key_env == "DEEPSEEK_API_KEY"
    assert "sk-" not in str(asdict(cfg))