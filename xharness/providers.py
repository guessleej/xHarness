"""Provider catalog: presets for well-known OpenAI-compatible endpoints, and
a probe that asks each configured provider which models it serves.

A preset only fills in defaults (base_url, api_key_env); explicit keys in the
config always win, and `model` is always yours to choose. Local presets keep
xHarness on-prem; the hosted ones are opt-in and send prompts off-machine.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from .llm import make_adapter, peer_context, resolve_key
from .llm_anthropic import ANTHROPIC_VERSION

PLACEHOLDER = "YOUR-"
AZURE_PLACEHOLDER = "YOUR-RESOURCE"

#: base_url, api, api_key_env and local feed the adapter; origin and label only describe the
#: preset. origin is the vendor's country for a single-vendor API; an endpoint that serves
#: other people's models (gateways, local servers) leaves it empty and the model name decides.
PRESETS: dict[str, dict[str, Any]] = {
    "llama-cpp": {"label": "llama.cpp", "base_url": "http://127.0.0.1:8080/v1", "local": True, "notes": "llama-server --port 8080 (add --jinja for tool calls)"},
    "ollama": {"label": "Ollama", "base_url": "http://127.0.0.1:11434/v1", "local": True, "notes": "Ollama's OpenAI-compatible endpoint"},
    "vllm": {"label": "vLLM", "base_url": "http://127.0.0.1:8000/v1", "local": True, "notes": "vllm serve --enable-auto-tool-choice --tool-call-parser <parser>"},
    "lmstudio": {"label": "LM Studio", "base_url": "http://127.0.0.1:1234/v1", "local": True, "notes": "LM Studio local server"},
    "litellm": {"label": "LiteLLM", "base_url": "http://127.0.0.1:4000/v1", "api_key_env": "LITELLM_API_KEY", "local": True, "notes": "LiteLLM proxy / gateway"},
    "xstudio": {"label": "xStudio閘道", "base_url": "https://YOUR-XSTUDIO/v1", "api_key_env": "XSTUDIO_API_KEY", "local": True,
                "notes": "set base_url to your xStudio gateway; it keeps the vendor keys, quotas and billing"},
    "anthropic": {"label": "Anthropic", "base_url": "https://api.anthropic.com/v1", "api": "anthropic", "api_key_env": "ANTHROPIC_API_KEY",
                  "local": False, "origin": "us", "notes": "native Messages API: prompt caching and signed thinking blocks"},
    "azure-openai": {"label": "Azure OpenAI", "base_url": f"https://{AZURE_PLACEHOLDER}.openai.azure.com/openai/v1", "api_key_env": "AZURE_OPENAI_API_KEY",
                     "local": False, "origin": "us",
                     "notes": "set base_url to your resource (https://<resource>.openai.azure.com/openai/v1); model = your deployment name"},
    "gemini": {"label": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "api_key_env": "GEMINI_API_KEY",
               "local": False, "origin": "us", "notes": "Google's OpenAI-compatible endpoint"},
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1", "api_key_env": "OPENAI_API_KEY", "local": False, "origin": "us"},
    "mistral": {"label": "Mistral", "base_url": "https://api.mistral.ai/v1", "api_key_env": "MISTRAL_API_KEY", "local": False, "origin": "fr"},
    "openrouter": {"label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "api_key_env": "OPENROUTER_API_KEY", "local": False},
    "groq": {"label": "Groq", "base_url": "https://api.groq.com/openai/v1", "api_key_env": "GROQ_API_KEY", "local": False},
    "together": {"label": "Together", "base_url": "https://api.together.xyz/v1", "api_key_env": "TOGETHER_API_KEY", "local": False},
}

#: Every adapter keyword a provider table may set; anything else is dropped.
#: Keep in step with OpenAIAdapter.__init__ (tests/test_providers.py checks).
PROVIDER_KEYS = {"base_url", "model", "api_key", "api_key_env", "temperature", "max_tokens", "extra_headers", "extra_body",
                 "timeout_seconds", "context_tokens", "vision", "api", "ca_file", "ca_pem", "parallel",
                 "thinking_budget"}

#: Model families from Chinese vendors, matched in the model name. Government customers may not
#: run them; a miss lets one through, so the list leans wide.
CN_MODEL = re.compile(r"qwen|qwq|deepseek|glm|chatglm|kimi|moonshot|minimax|abab|hunyuan|doubao|baichuan|internlm|"
                      r"ernie|\byi-|step-\d|skywork|seed-oss|\bling-|\bring-", re.IGNORECASE)
ORIGINS = {"tw": "台灣", "us": "美國", "fr": "法國", "eu": "歐洲", "cn": "中國", "other": "其他"}


#: Other families by name; a gateway or local server can serve any of them, so the name decides.
NAMED_ORIGINS = (
    ("tw", re.compile(r"xvita|taide|xreadable|xgemable|breeze|formosa", re.IGNORECASE)),
    ("fr", re.compile(r"mistral|mixtral|codestral|ministral|magistral|devstral|pixtral", re.IGNORECASE)),
    ("us", re.compile(r"claude|gpt|\bo\d|gemma|gemini|llama|phi-?\d|granite|nemotron|inkling|olmo|command-?r|whisper",
                      re.IGNORECASE)),
)


def origin_of(preset: str | None, model: str | None) -> str:
    """Country code of the model's maker: "cn" by name first, then other names, then the preset's vendor, else ""."""
    if model and CN_MODEL.search(model):
        return "cn"
    for origin, pattern in NAMED_ORIGINS:
        if model and pattern.search(model):
            return origin
    return str((PRESETS.get(str(preset or "")) or {}).get("origin") or "")


def apply_preset(provider: dict[str, Any]) -> dict[str, Any]:
    """Merge a named preset under the provider's explicit keys."""
    name = provider.get("preset")
    if not name:
        return {key: value for key, value in provider.items() if key in PROVIDER_KEYS}
    preset = PRESETS.get(str(name))
    if preset is None:
        raise KeyError(f"unknown provider preset: {name} (available: {', '.join(sorted(PRESETS))})")
    merged = {key: value for key, value in preset.items() if key in PROVIDER_KEYS}
    merged.update({key: value for key, value in provider.items() if key in PROVIDER_KEYS})
    if PLACEHOLDER in str(merged.get("base_url") or ""):
        raise ValueError(f"provider preset {name}: set base_url to your own resource endpoint, "
                         f"not {merged.get('base_url')}")
    return merged


@dataclass
class ProbeResult:
    name: str
    base_url: str
    ok: bool
    models: list[str]
    detail: str = ""


def probe_provider(name: str, provider: dict[str, Any], timeout: float = 5.0) -> ProbeResult:
    """GET /models and report what the endpoint advertises."""
    base_url = str(provider.get("base_url") or "").rstrip("/")
    if not base_url:
        return ProbeResult(name, "", False, [], "no base_url")
    if not base_url.startswith(("http://", "https://")):
        return ProbeResult(name, base_url, False, [], "base_url must be http(s)")
    headers = {"Accept": "application/json"}
    key = resolve_key(provider.get("api_key"), provider.get("api_key_env"))
    if key and provider.get("api") == "anthropic":
        headers.update({"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION})
    elif key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(f"{base_url}/models", headers=headers)
    try:
        context = peer_context(provider.get("ca_file"), provider.get("ca_pem"))
        trust = {"context": context} if context else {}
        with urllib.request.urlopen(request, timeout=timeout, **trust) as response:  # nosec B310 - http(s) only, validated below
            data = json.loads(response.read().decode("utf-8", errors="replace") or "{}")
    except urllib.error.HTTPError as error:
        return ProbeResult(name, base_url, False, [], f"HTTP {error.code}")
    except (urllib.error.URLError, OSError, ValueError) as error:
        return ProbeResult(name, base_url, False, [], str(getattr(error, "reason", error))[:120])
    entries = data.get("data") or data.get("models") or []
    models = [str(entry.get("id") or entry.get("name") or "?") for entry in entries if isinstance(entry, dict)]
    return ProbeResult(name, base_url, True, models)


TEST_PROMPT = "Reply with the single word OK."
#: What an administrator can do about a failed test, by HTTP status.
FAILURES = {401: "金鑰不對或已失效", 403: "這把金鑰沒有使用這個模型的權限", 404: "網址或模型名稱不對",
            429: "服務限流或額度用完", 400: "服務不接受這個請求，多半是模型名稱不對"}


def explain(error: str) -> str:
    """The cause in words the model page can show, with the service's own message kept after it."""
    found = re.search(r"failed: (\d{3}) ", error)
    code = int(found.group(1)) if found else 0
    if code in FAILURES:
        head = f"{FAILURES[code]}（服務回{code}）"
    elif code >= 500:
        head = f"服務端出錯（{code}），稍後再試"
    elif "cannot reach" in error or "timed out" in error.lower():
        head = "連不到服務：確認網址、連接埠與防火牆"
    else:
        head = "測試失敗"
    return f"{head}。{error}"[:300]


def chat_test(provider: dict[str, Any], timeout: float = 60.0) -> tuple[bool, str, int]:
    """(ok, what came back, milliseconds) for one short question.

    /models alone is not enough: a server whose model crashed still lists it.
    """
    entry = {key: value for key, value in provider.items() if key in PROVIDER_KEYS}
    entry.update({"timeout_seconds": int(timeout), "max_tokens": 2048})
    adapter = make_adapter(entry)
    adapter.retry_delays = ()
    started = time.monotonic()
    try:
        reply = adapter.stream([{"role": "user", "content": TEST_PROMPT}], [])
    except (RuntimeError, ValueError, OSError) as error:
        return False, explain(str(error)), int((time.monotonic() - started) * 1000)
    took = int((time.monotonic() - started) * 1000)
    text = (reply.content or "").strip()
    return True, (text[:80] or "（有回應，但沒有文字）"), took
