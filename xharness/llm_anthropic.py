"""Anthropic Messages API adapter: urllib + SSE, standard library only.

Same contract as OpenAIAdapter.stream(): plain-dict messages in, AssistantTurn out, so routing,
usage and approvals do not care which wire format a model speaks. The native API is used instead
of Anthropic's OpenAI-compatible endpoint because only the native one caches prompts, and a group
conversation resends a long, mostly unchanged history on every turn.

Thinking blocks come back in AssistantTurn.blocks and are replayed verbatim. They are signed
against the conversation, so if the history was edited (compaction, pruned tool results) the API
rejects them; the request is then sent once more without any thinking blocks, which the API
documents as always valid.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Callable

from .llm import AssistantTurn, OpenAIAdapter, Usage, resolve_key

ANTHROPIC_VERSION = "2026-10-21"
DEFAULT_MAX_TOKENS = 64000
RESERVED_KEYS = frozenset({"model", "messages", "stream", "tools", "system"})
#: Models that accept server-side refusal fallback; others reject the field.
FALLBACK_MODELS = frozenset({"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"})
FALLBACK_BETA = "server-side-fallback-2026-07-01"
THINKING_TYPES = frozenset({"thinking", "redacted_thinking"})
REPLAY_TYPES = THINKING_TYPES | {"text", "tool_use"}
REFUSAL_NOTE = "（模型拒絕回答這個請求）"


def _image_block(path: str) -> dict[str, Any] | None:
    from .vision import data_uri

    uri = data_uri(path)
    if not uri or not uri.startswith("data:") or ";base64," not in uri:
        return None
    head, data = uri[5:].split(";base64,", 1)
    return {"type": "image", "source": {"type": "base64", "media_type": head, "data": data}}


def _tool_input(arguments: str) -> dict[str, Any]:
    try:
        value = json.loads(arguments or "{}")
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def strip_thinking(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The history without thinking blocks; an assistant turn left with nothing is dropped."""
    kept: list[dict[str, Any]] = []
    for message in messages:
        content = message["content"]
        if message["role"] == "assistant" and isinstance(content, list):
            content = [block for block in content if block.get("type") not in THINKING_TYPES]
            if not content:
                continue
        kept.append({**message, "content": content})
    return kept


class AnthropicAdapter(OpenAIAdapter):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.extra_body = {key: value for key, value in self.extra_body.items() if key not in RESERVED_KEYS}

    def wire(self, messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
        """(system prompt, messages) in the Messages API shape."""
        system: list[str] = []
        wire: list[dict[str, Any]] = []
        for message in messages:
            role = message["role"]
            text = str(message.get("content") or "")
            if role == "system":
                if wire:
                    wire.append({"role": "user", "content": f"System note: {text}"})
                else:
                    system.append(text)
            elif role == "tool":
                result = {"type": "tool_result", "tool_use_id": message.get("tool_call_id", ""), "content": text}
                last = wire[-1] if wire else None
                if last and last["role"] == "user" and isinstance(last["content"], list) \
                        and all(block.get("type") == "tool_result" for block in last["content"]):
                    last["content"].append(result)   # parallel calls answer in one message
                else:
                    wire.append({"role": "user", "content": [result]})
            elif role == "assistant":
                blocks = message.get("blocks")
                if not blocks:
                    blocks = [{"type": "text", "text": text}] if text else []
                    blocks += [{"type": "tool_use", "id": call["id"], "name": call["name"],
                                "input": _tool_input(call.get("arguments", ""))}
                               for call in message.get("tool_calls") or []]
                if blocks:
                    wire.append({"role": "assistant", "content": blocks})
            else:
                wire.append({"role": "user", "content": self._user_content(message, text)})
        if wire and wire[0]["role"] != "user":
            wire.insert(0, {"role": "user", "content": "(continue)"})
        return "\n\n".join(part for part in system if part), wire

    def _user_content(self, message: dict[str, Any], text: str) -> Any:
        paths = [str(p) for p in message.get("images") or []]
        if not paths or not self.vision:
            return text or "(empty)"
        blocks: list[dict[str, Any]] = []
        for path in paths:
            block = _image_block(path)
            if block:
                blocks.append(block)
            else:
                text += f"\n[image no longer available: {path.rsplit('/', 1)[-1]}]"
        return blocks + [{"type": "text", "text": text or "(image)"}]

    def _request(self, body: dict[str, Any]) -> urllib.request.Request:
        headers = {"Content-Type": "application/json", "anthropic-version": ANTHROPIC_VERSION, **self.extra_headers}
        key = resolve_key(self.api_key, self.api_key_env)
        if key:
            headers["x-api-key"] = key
        if body.get("fallbacks") is not None and FALLBACK_BETA not in headers.get("anthropic-beta", ""):
            headers["anthropic-beta"] = ",".join(filter(None, [headers.get("anthropic-beta"), FALLBACK_BETA]))
        return urllib.request.Request(f"{self.base_url}/messages", data=json.dumps(body).encode("utf-8"),
                                      headers=headers, method="POST")

    def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_delta: Callable[[str], None] | None = None,
    ) -> AssistantTurn:
        system, wire = self.wire(messages)
        # temperature is not sent: API version 2026-10-21 rejects sampling parameters.
        body: dict[str, Any] = {
            **self.extra_body,
            "model": self.model,
            "max_tokens": self.max_tokens or DEFAULT_MAX_TOKENS,
            "messages": wire,
            "stream": True,
        }
        body.setdefault("cache_control", {"type": "ephemeral"})
        if self.model in FALLBACK_MODELS:
            body.setdefault("fallbacks", "default")
        if system:
            body["system"] = system
        if tools:
            body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                             for t in tools]
        with self.turn():
            try:
                response = self._open(self._request(body))
            except RuntimeError as error:
                stripped = strip_thinking(wire)
                if "signature" not in str(error) or stripped == wire:
                    raise
                response = self._open(self._request({**body, "messages": stripped}))
            return self._read(response, on_delta)

    def _read(self, response: Any, on_delta: Callable[[str], None] | None) -> AssistantTurn:
        blocks: dict[int, dict[str, Any]] = {}
        partial: dict[int, str] = {}
        prompt = completion = 0
        stop = ""
        with response:
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                kind = event.get("type")
                if kind == "message_start":
                    usage = (event.get("message") or {}).get("usage") or {}
                    prompt = sum(int(usage.get(k) or 0) for k in
                                 ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                    completion = int(usage.get("output_tokens") or 0)
                elif kind == "content_block_start":
                    index = event.get("index", len(blocks))
                    blocks[index] = dict(event.get("content_block") or {})
                    partial[index] = ""
                    if blocks[index].get("type") == "text" and blocks[index].get("text") and on_delta:
                        on_delta(blocks[index]["text"])
                elif kind == "content_block_delta":
                    index, delta = event.get("index", 0), event.get("delta") or {}
                    block = blocks.setdefault(index, {"type": "text", "text": ""})
                    step = delta.get("type")
                    if step == "text_delta":
                        block["text"] = block.get("text", "") + delta.get("text", "")
                        if on_delta and delta.get("text"):
                            on_delta(delta["text"])
                    elif step == "input_json_delta":
                        partial[index] = partial.get(index, "") + delta.get("partial_json", "")
                    elif step == "thinking_delta":
                        block["thinking"] = block.get("thinking", "") + delta.get("thinking", "")
                    elif step == "signature_delta":
                        block["signature"] = block.get("signature", "") + delta.get("signature", "")
                elif kind == "message_delta":
                    stop = str((event.get("delta") or {}).get("stop_reason") or stop)
                    completion = int((event.get("usage") or {}).get("output_tokens") or completion)
                elif kind == "error":
                    error = event.get("error") or {}
                    raise RuntimeError(f"LLM request failed: {error.get('type', 'error')} {error.get('message', '')}"[:500])

        replay: list[dict[str, Any]] = []
        calls: list[dict[str, str]] = []
        texts: list[str] = []
        for index in sorted(blocks):
            block = blocks[index]
            kind = block.get("type")
            if kind == "tool_use":
                arguments = partial.get(index) or "{}"
                calls.append({"id": block.get("id", f"call_{index}"), "name": block.get("name", ""), "arguments": arguments})
                block = {"type": "tool_use", "id": block.get("id"), "name": block.get("name"), "input": _tool_input(arguments)}
            elif kind == "text":
                texts.append(block.get("text", ""))
                block = {"type": "text", "text": block.get("text", "")}
            if kind in REPLAY_TYPES and not (kind == "text" and not block["text"]):
                replay.append(block)
        if any(block.get("type") == "fallback" for block in blocks.values()):
            # The declining model's reasoning is not the answering model's; send the turn back without it.
            replay = [block for block in replay if block["type"] not in THINKING_TYPES]
        content = "".join(texts)
        if stop == "refusal":
            content = f"{content}\n{REFUSAL_NOTE}".strip()
        return AssistantTurn(content=content, tool_calls=calls, usage=Usage(prompt, completion), blocks=replay or None)
