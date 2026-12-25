import json
import threading
import time
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from changepilot.llm import ProviderConfig, _extract_json, _request_messages, chat_completion, resolve_provider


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


def test_zhihu_provider_defaults():
    cfg = resolve_provider("zhihu")
    assert cfg.base_url == "https://developer.zhihu.com/v1"
    assert cfg.model == "zhida-fast-1p5"
    assert cfg.api_key_env == "ZHIHU_ACCESS_SECRET"
    assert cfg.auth_style == "zhihu"


def test_provider_public_dict_redacts_config_api_key(tmp_path):
    config = tmp_path / "models.yaml"
    config.write_text(
        "providers:\n  zhihu:\n    api_key: super-secret-value\n",
        encoding="utf-8",
    )
    cfg = resolve_provider("zhihu", config_path=config)
    assert cfg.resolved_api_key() == "super-secret-value"
    public = json.dumps(cfg.public_dict(), ensure_ascii=False)
    assert "super-secret-value" not in public
    assert cfg.public_dict()["api_key_set"] is True
    assert cfg.public_dict()["auth_style"] == "zhihu"


def test_zhihu_wire_protocol_sends_timestamp_and_supported_fields():
    captured = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("Content-Length", "0"))
            captured["path"] = self.path
            captured["headers"] = {k.lower(): v for k, v in self.headers.items()}
            captured["body"] = json.loads(self.rfile.read(n).decode("utf-8"))
            payload = {
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "model": "zhida-fast-1p5",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": '{"intent":"set_value","target":"R1","value":"10kΩ"}',
                        },
                        "finish_reason": "stop",
                    }
                ],
            }
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cfg = ProviderConfig(
            name="zhihu",
            base_url=f"http://127.0.0.1:{server.server_port}/v1",
            model="zhida-fast-1p5",
            api_key="test-secret",
            auth_style="zhihu",
        )
        out = chat_completion(cfg, [{"role": "user", "content": "hi"}], timeout=5)
    finally:
        server.shutdown()
        server.server_close()

    assert captured["path"] == "/v1/chat/completions"
    assert captured["headers"]["authorization"] == "Bearer test-secret"
    timestamp = captured["headers"].get("x-request-timestamp", "")
    assert timestamp.isdigit()
    assert abs(int(timestamp) - int(time.time())) <= 5
    assert set(captured["body"]) == {"model", "messages", "stream"}
    assert out["text"].startswith('{"intent"')


def test_zhihu_messages_merge_system_prompt_into_user_turn():
    cfg = ProviderConfig(
        name="zhihu",
        base_url="https://developer.zhihu.com/v1",
        model="zhida-fast-1p5",
        auth_style="zhihu",
    )
    messages = _request_messages(cfg, "把 R1 改成 10kΩ")
    assert len(messages) == 1
    assert messages[0]["role"] == "user"
    assert "只输出 JSON" in messages[0]["content"]
    assert "把 R1 改成 10kΩ" in messages[0]["content"]

    openai_cfg = ProviderConfig(name="deepseek", base_url="https://api.deepseek.com/v1", model="deepseek-chat")
    assert [m["role"] for m in _request_messages(openai_cfg, "把 R1 改成 10kΩ")] == ["system", "user"]