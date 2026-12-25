"""Model-provider front-end for ChangePilot.

The model is deliberately used for **one** job only: turning a natural-language
change request into the typed :class:`~changepilot.change.ChangeRequest` JSON
schema.  Every number, coordinate, library lookup and write is still decided by
the deterministic planner/executor and checked by the verifier.

Zero third-party dependencies: OpenAI-compatible ``/chat/completions`` calls
are made with ``urllib`` so the same code path works against cloud vendors,
local Ollama and llama.cpp servers.  API keys are read from environment
variables (or an untracked config file) and never written into run evidence.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .change import ALLOWED_INTENTS, ChangeRequest
from .intent import coerce_llm_output, parse_text, semantic_error

DEFAULT_MODELS_CONFIG = Path("models.yaml")
SYSTEM_PROMPT = """你是 ChangePilot 的硬件工程变更请求解析器。把用户的一句话变更需求转成严格 JSON 对象，只输出 JSON，不要 Markdown 代码块，不要解释。

允许的 intent 只有四种：
1. set_value：改位号的值/参数。字段 target（位号大写）、value（逐字目标值，保留 Ω/F 等单位）。
2. replace_part：换指定替代料。字段 target（位号大写）、lcsc（C 开头编号）或 query（型号搜索词）。
3. remove_component：移除器件。字段 target（位号大写）。
4. add_decoupling：新增去耦电容。字段 value（容值）、between（两个网络名数组，如 ["VCC","GND"]）、near（附近位号，可选）、designator（新位号，可选）、package（封装，可选）。

约束：位号 target/near/designator 用大写；数值只从用户原句提取，不得编造；不知道的可选字段用 null 或省略。

示例：
用户：把 R1 改成 10kΩ
输出：{"intent":"set_value","target":"R1","value":"10kΩ"}
用户：把 R1 换成 C144833
输出：{"intent":"replace_part","target":"R1","lcsc":"C144833"}
用户：删除 L1
输出：{"intent":"remove_component","target":"L1"}
用户：给 R1 加一颗 100nF 0402 去耦电容
输出：{"intent":"add_decoupling","value":"100nF","between":["VCC","GND"],"near":"R1","designator":null,"package":"0402"}
"""

# Built-in providers.  Keys are NEVER stored here, only the env var name.
BUILTIN_PROVIDERS: dict[str, dict[str, Any]] = {
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "api_key_env": "DEEPSEEK_API_KEY",
    },
    "dashscope": {
        "label": "阿里云百炼 DashScope (通义千问)",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "api_key_env": "DASHSCOPE_API_KEY",
    },
    "zhipu": {
        "label": "智谱 BigModel (GLM)",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4-flash",
        "api_key_env": "ZHIPU_API_KEY",
    },
    "moonshot": {
        "label": "月之暗面 Kimi / Moonshot",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
        "api_key_env": "MOONSHOT_API_KEY",
    },
    "siliconflow": {
        "label": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "Qwen/Qwen2.5-7B-Instruct",
        "api_key_env": "SILICONFLOW_API_KEY",
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "deepseek/deepseek-chat",
        "api_key_env": "OPENROUTER_API_KEY",
    },
    "ark": {
        "label": "火山方舟 Ark (豆包)",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "doubao-1-5-lite-32k-250115",
        "api_key_env": "ARK_API_KEY",
    },
    "zhihu": {
        "label": "知乎直答",
        "base_url": "https://developer.zhihu.com/v1",
        "model": "zhida-fast-1p5",
        "api_key_env": "ZHIHU_ACCESS_SECRET",
        "auth_style": "zhihu",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "api_key_env": "OPENAI_API_KEY",
    },
    "ollama": {
        "label": "本地 Ollama (OpenAI 兼容)",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:0.5b",
        "api_key_env": "",
    },
    "local": {
        "label": "本地 llama.cpp / OpenAI 兼容服务",
        "base_url": "http://127.0.0.1:8080/v1",
        "model": "qwen2.5-0.5b-instruct",
        "api_key_env": "",
    },
}


class LLMError(RuntimeError):
    """A model call or response failed; callers may fall back to rules."""


@dataclass
class ProviderConfig:
    name: str
    base_url: str
    model: str
    api_key_env: str = ""
    api_key: str = ""
    label: str = ""
    temperature: float = 0.0
    max_tokens: int = 256
    timeout_sec: float = 60.0
    extra_body: dict[str, Any] = field(default_factory=dict)
    auth_style: str = ""

    def resolved_api_key(self) -> str:
        if self.api_key:
            return self.api_key
        if self.api_key_env:
            return os.environ.get(self.api_key_env, "")
        return ""

    def public_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label or self.name,
            "base_url": self.base_url,
            "model": self.model,
            "api_key_env": self.api_key_env or None,
            "api_key_set": bool(self.resolved_api_key()),
            "auth_style": self.auth_style or "openai",
        }


def _config_paths(config_path: str | os.PathLike[str] | None = None) -> list[Path]:
    out: list[Path] = []
    if config_path:
        out.append(Path(config_path).expanduser())
    env = os.environ.get("CHANGEPILOT_MODELS_CONFIG")
    if env:
        out.append(Path(env).expanduser())
    # repo root models.yaml (untracked in normal use) and ~/.changepilot/models.yaml
    out.append(Path(__file__).resolve().parent.parent / "models.yaml")
    out.append(Path.home() / ".changepilot" / "models.yaml")
    return out


def _effective_auth_style(name: str, base_url: str, configured: str = "") -> str:
    """Pick the wire format: standard OpenAI chat/completions unless overridden."""
    if configured:
        return configured
    if name.strip().lower() == "zhihu" or "developer.zhihu.com" in (base_url or "").lower():
        return "zhihu"
    return ""


def load_provider_map(config_path: str | os.PathLike[str] | None = None) -> dict[str, ProviderConfig]:
    """Merge built-in providers with optional YAML overlay (no secrets needed)."""
    merged: dict[str, dict[str, Any]] = {k: dict(v) for k, v in BUILTIN_PROVIDERS.items()}
    path_used: Path | None = None
    for p in _config_paths(config_path):
        if p.is_file():
            path_used = p
            break
    if path_used:
        try:
            import yaml

            data = yaml.safe_load(path_used.read_text(encoding="utf-8-sig")) or {}
        except Exception as exc:  # pragma: no cover - config errors are surfaced below
            raise LLMError(f"读取模型配置文件失败 {path_used}: {exc}") from exc
        raw_providers = data.get("providers") if isinstance(data, dict) else None
        if isinstance(raw_providers, dict):
            for name, cfg in raw_providers.items():
                if not isinstance(cfg, dict):
                    continue
                merged[str(name)] = {**merged.get(str(name), {}), **cfg}
    out: dict[str, ProviderConfig] = {}
    for name, cfg in merged.items():
        if not cfg.get("base_url") or not cfg.get("model"):
            continue
        out[name] = ProviderConfig(
            name=name,
            base_url=str(cfg.get("base_url")),
            model=str(cfg.get("model")),
            api_key_env=str(cfg.get("api_key_env") or ""),
            api_key=str(cfg.get("api_key") or ""),
            label=str(cfg.get("label") or name),
            temperature=float(cfg.get("temperature", 0.0)),
            max_tokens=int(cfg.get("max_tokens", 256)),
            timeout_sec=float(cfg.get("timeout_sec", 60.0)),
            extra_body=dict(cfg.get("extra_body") or {}),
            auth_style=_effective_auth_style(
                str(name), str(cfg.get("base_url") or ""), str(cfg.get("auth_style") or "")
            ),
        )
    return out


def resolve_provider(
    name: str,
    *,
    config_path: str | os.PathLike[str] | None = None,
    base_url: str | None = None,
    model: str | None = None,
    api_key_env: str | None = None,
    timeout_sec: float | None = None,
) -> ProviderConfig:
    providers = load_provider_map(config_path)
    key = name.strip().lower()
    if key in providers:
        p = providers[key]
    else:
        # Unknown provider name is still usable if --base-url + --model given.
        p = ProviderConfig(name=key, base_url="", model="", label=key)
    if base_url:
        p.base_url = base_url.rstrip("/")
    if model:
        p.model = model
    if api_key_env is not None:
        p.api_key_env = api_key_env
    if timeout_sec:
        p.timeout_sec = float(timeout_sec)
    p.auth_style = _effective_auth_style(p.name, p.base_url, p.auth_style)
    if not p.base_url:
        raise LLMError(
            f"未知模型提供方 {name!r}。可用: {', '.join(sorted(providers))}；"
            "自定义服务请同时提供 --base-url 与 --model。"
        )
    if not p.model:
        raise LLMError(f"模型提供方 {name!r} 没有配置 model，请用 --model 指定。")
    return p


def list_models(config_path: str | os.PathLike[str] | None = None) -> list[dict[str, Any]]:
    providers = load_provider_map(config_path)
    return [providers[k].public_dict() for k in sorted(providers)]


def _extract_json(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    dec = json.JSONDecoder()
    start = raw.find("{")
    while start != -1:
        try:
            obj, _end = dec.raw_decode(raw[start:])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        start = raw.find("{", start + 1)
    raise LLMError(f"模型输出不是合法 JSON 对象: {raw[:300]!r}")


def chat_completion(
    provider: ProviderConfig,
    messages: list[dict[str, str]],
    *,
    timeout: float | None = None,
) -> dict[str, Any]:
    """POST a chat completion request; return text + usage + timing."""
    url = provider.base_url.rstrip("/") + "/chat/completions"
    if provider.auth_style == "zhihu":
        # Zhihu Zhida documents only model/messages/stream as supported fields.
        payload: dict[str, Any] = {
            "model": provider.model,
            "messages": messages,
            "stream": False,
        }
    else:
        payload = {
            "model": provider.model,
            "messages": messages,
            "temperature": provider.temperature,
            "max_tokens": provider.max_tokens,
            "stream": False,
        }
    payload.update(provider.extra_body or {})
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    key = provider.resolved_api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if provider.auth_style == "zhihu":
        headers["X-Request-Timestamp"] = str(int(time.time()))
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout or provider.timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        raise LLMError(f"{provider.name} HTTP {exc.code}: {detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise LLMError(f"{provider.name} 网络不可达: {exc.reason}") from exc
    except TimeoutError as exc:
        raise LLMError(f"{provider.name} 请求超时 ({timeout or provider.timeout_sec}s)") from exc
    latency = round(time.time() - t0, 2)
    try:
        data = json.loads(raw)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        content = msg.get("content")
        if isinstance(content, list):  # some gateways return content parts
            content = "".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
        text = str(content or "").strip()
        if not text and msg.get("reasoning_content"):
            # Thinking models can spend all tokens in reasoning; expose it so the
            # caller can report a useful error rather than an empty string.
            text = str(msg.get("reasoning_content") or "").strip()
        if not text:
            raise LLMError(f"{provider.name} 返回空内容: {raw[:300]}")
        return {
            "text": text,
            "model": str(data.get("model") or provider.model),
            "usage": data.get("usage") or {},
            "finish_reason": choice.get("finish_reason"),
            "latency_sec": latency,
            "raw_response": raw[:4000],
        }
    except json.JSONDecodeError as exc:
        raise LLMError(f"{provider.name} 返回非 JSON 响应: {raw[:300]!r}") from exc


def _request_messages(provider: ProviderConfig, text: str) -> list[dict[str, str]]:
    """Build chat messages; Zhida only reliably follows instructions in user content."""
    if provider.auth_style == "zhihu":
        return [
            {
                "role": "user",
                "content": f"{SYSTEM_PROMPT}\n\n用户请求：{text}\n现在只输出这一条 JSON，不要解释：",
            }
        ]
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": text},
    ]


def parse_change_request_with_llm(
    text: str,
    provider: ProviderConfig,
    *,
    timeout: float | None = None,
) -> tuple[ChangeRequest | None, dict[str, Any]]:
    """Ask one provider to parse a change request; return (request, evidence)."""
    messages = _request_messages(provider, text)
    info: dict[str, Any] = {
        "provider": provider.name,
        "label": provider.label or provider.name,
        "model": provider.model,
        "base_url": provider.base_url,
        "used_llm": False,
        "accepted": False,
        "latency_sec": None,
        "raw_response": None,
        "parsed": None,
        "error": None,
    }
    try:
        resp = chat_completion(provider, messages, timeout=timeout)
    except LLMError as exc:
        info["error"] = str(exc)
        return None, info
    info["latency_sec"] = resp.get("latency_sec")
    info["raw_response"] = resp.get("text")
    info["response_model"] = resp.get("model")
    info["usage"] = resp.get("usage")
    try:
        obj = _extract_json(resp.get("text") or "")
    except LLMError as exc:
        info["error"] = str(exc)
        return None, info
    info["parsed"] = obj
    req = coerce_llm_output(obj, raw_text=text)
    if req is None:
        info["error"] = f"模型输出未通过 ChangeRequest schema 校验（intent 必须是 {list(ALLOWED_INTENTS)} 之一）"
        return None, info
    if req.intent not in ALLOWED_INTENTS:
        info["error"] = f"不允许的 intent: {req.intent!r}"
        return None, info
    sem_err = semantic_error(req)
    if sem_err:
        info["error"] = f"模型输出未通过语义校验: {sem_err}"
        return None, info
    info["used_llm"] = True
    info["accepted"] = True
    req.notes = f"llm:{provider.name}:{provider.model}"
    return req, info


def parse_request(
    text: str,
    *,
    provider: str | ProviderConfig | None = None,
    config_path: str | os.PathLike[str] | None = None,
    base_url: str | None = None,
    model: str | None = None,
    api_key_env: str | None = None,
    timeout_sec: float | None = None,
    allow_fallback: bool = True,
) -> tuple[ChangeRequest, dict[str, Any]]:
    """Parse one request with an optional model provider and rule fallback.

    Returns ``(request, llm_info)``.  ``llm_info`` is safe to persist: it never
    contains API keys or Authorization headers.
    """
    if provider is None:
        req = parse_text(text)
        return req, {
            "mode": "rules",
            "used_llm": False,
            "fallback_used": False,
            "provider": None,
            "model": None,
            "error": None,
        }
    cfg = provider if isinstance(provider, ProviderConfig) else resolve_provider(
        provider,
        config_path=config_path,
        base_url=base_url,
        model=model,
        api_key_env=api_key_env,
        timeout_sec=timeout_sec,
    )
    llm_req, info = parse_change_request_with_llm(text, cfg, timeout=timeout_sec)
    info["mode"] = "llm"
    if llm_req is not None:
        info["fallback_used"] = False
        return llm_req, info
    if not allow_fallback:
        raise LLMError(info.get("error") or "模型解析失败")
    req = parse_text(text)
    info["fallback_used"] = True
    info["fallback_request"] = req.to_dict()
    return req, info


def provider_test_prompt() -> str:
    return "把 R1 改成 10kΩ"