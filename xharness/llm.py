"""OpenAI-compatible chat-completions adapter: urllib + SSE, standard library only.

Works against llama.cpp (llama-server), vLLM, Ollama, LiteLLM, and gateways.
Messages are plain dicts: {"role", "content", "tool_calls"?, "tool_call_id"?}.
Tool calls are {"id", "name", "arguments"} with arguments as a raw JSON string.
"""

from __future__ import annotations

import ipaddress
import json
import os
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from .context import Context, Plugin

#: Fields the adapter owns; extra_body may not touch them.
RESERVED_BODY_KEYS = frozenset({"model", "messages", "stream", "stream_options", "tools"})
DEFAULT_TIMEOUT_SECONDS = 600
#: 100.64.0.0/10 is carrier-grade NAT space, which is where a Tailscale network lives.
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
PRIVATE_PREFIXES = ("127.", "10.", "192.168.", "172.16.", "172.17.", "172.18.", "172.19.",
                    "172.20.", "172.21.", "172.22.", "172.23.", "172.24.", "172.25.",
                    "172.26.", "172.27.", "172.28.", "172.29.", "172.30.", "172.31.")
#: Statuses that mean "try again shortly", not "this request is wrong".
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
#: Waits before the 2nd and 3rd attempt. A llama-server behind a load balancer
#: answers 502 for the seconds it takes a backend to come back; failing the
#: whole task on that is worse than waiting.
RETRY_DELAYS = (2.0, 6.0)
MAX_RETRY_AFTER_SECONDS = 30.0


#: How long an agent that just got its reply keeps first claim on a busy engine. Its next request
#: normally follows within seconds of running a tool, while the engine still holds its prompt.
CLAIM_SECONDS = 15.0


class EngineGate:
    """At most `slots` requests at a time to one endpoint, handed out so one agent works through
    its steps before the next starts. Agents taking turns on a one-request engine evict each
    other's prompt cache, and every step then reads its whole conversation again."""

    def __init__(self, slots: int) -> None:
        self.slots = slots
        self.running: set[int] = set()
        self.ended: dict[int, float] = {}
        self.cond = threading.Condition()

    def _free_for(self, me: int, now: float) -> bool:
        if len(self.running) >= self.slots:
            return False
        if me in self.ended:
            return True
        held = sum(1 for at in self.ended.values() if now - at < CLAIM_SECONDS)
        return len(self.running) + held < self.slots

    @contextmanager
    def turn(self) -> Iterator[None]:
        me = threading.get_ident()
        with self.cond:
            while not self._free_for(me, time.monotonic()):
                self.cond.wait(CLAIM_SECONDS)
            self.ended.pop(me, None)
            self.running.add(me)
        try:
            yield
        finally:
            with self.cond:
                now = time.monotonic()
                self.running.discard(me)
                self.ended = {who: at for who, at in self.ended.items() if now - at < CLAIM_SECONDS}
                self.ended[me] = now
                self.cond.notify_all()


_gates: dict[str, EngineGate] = {}
_gates_lock = threading.Lock()


def engine_gate(base_url: str, slots: int) -> EngineGate:
    """One gate per endpoint, shared by every adapter that talks to it."""
    with _gates_lock:
        gate = _gates.get(base_url)
        if gate is None or gate.slots != slots:
            gate = _gates[base_url] = EngineGate(slots)
        return gate


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass
class AssistantTurn:
    content: str
    tool_calls: list[dict[str, str]] = field(default_factory=list)
    usage: Usage | None = None
    #: The reply in the endpoint's own block format, sent back as-is on the next request.
    #: Anthropic signs its thinking blocks against the conversation; rebuilding them from
    #: content and tool_calls would drop the reasoning.
    blocks: list[dict[str, Any]] | None = None


def _retry_after(value: str | None) -> float | None:
    """Seconds from a Retry-After header (the delta form), capped."""
    try:
        return min(max(float(value), 0.0), MAX_RETRY_AFTER_SECONDS) if value else None
    except ValueError:
        return None  # the HTTP-date form; the default delay is close enough


def resolve_key(api_key: str | None, api_key_env: str | None) -> str | None:
    """The key itself, a mounted file named by <ENV>_FILE or /run/secrets/<env>, else the variable.

    A file comes first: an environment variable shows up in docker inspect and /proc/<pid>/environ.
    """
    if api_key:
        if api_key.startswith("enc:v1:"):   # a model added on the web page (modelstore.py)
            from .modelstore import unseal

            return unseal(api_key)
        return api_key
    if not api_key_env:
        return None
    for path in (os.environ.get(f"{api_key_env}_FILE"), os.path.join("/run/secrets", api_key_env.lower())):
        if path and os.path.isfile(path):
            with open(path, encoding="utf-8") as handle:
                return handle.read().strip() or None
    return os.environ.get(api_key_env) or None


def endpoint_host(base_url: Any) -> str:
    """Host only: a base_url may carry a path or query that is nobody's business in a report."""
    return urllib.parse.urlsplit(str(base_url or "")).hostname or ""


def hosting_of(base_url: Any) -> str:
    """self-hosted vs bought-in, decided by where the endpoint lives."""
    host = endpoint_host(base_url)
    if not host:
        return "unknown"
    if host in ("localhost", "::1") or host.startswith(PRIVATE_PREFIXES):
        return "self-hosted"
    try:
        if ipaddress.ip_address(host) in _CGNAT:
            return "self-hosted"
    except ValueError:
        pass
    return "external"


class OpenAIAdapter:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None = None,
        api_key_env: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        extra_headers: dict[str, str] | None = None,
        extra_body: dict[str, Any] | None = None,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        context_tokens: int | None = None,
        vision: bool = False,
        api: str = "openai",
        ca_file: str | None = None,
        ca_pem: str | None = None,
        parallel: int | None = None,
        thinking_budget: int | None = None,
    ) -> None:
        if not base_url:
            raise ValueError("provider base_url is required")
        scheme = urllib.parse.urlsplit(base_url).scheme
        if scheme not in ("http", "https"):
            raise ValueError(f"provider base_url must be http or https, got: {scheme or '(none)'}")
        if not model:
            raise ValueError("provider model is required")
        self.base_url = base_url.rstrip("/")
        #: None: the module's RETRY_DELAYS. The router sets () on a model that has a stand-in
        #: waiting, so a dead one costs no time before the next takes over.
        self.retry_delays: tuple[float, ...] | None = None
        self.model = model
        self.api_key = api_key
        self.api_key_env = api_key_env
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.extra_headers = extra_headers or {}
        #: Endpoint-specific request fields. Reasoning models are the reason this
        #: exists: several of them put the answer in `reasoning_content` and leave
        #: `content` empty unless the request turns thinking off, and every family
        #: spells that differently (llama.cpp takes
        #: `chat_template_kwargs = { enable_thinking = false }`). Nothing here may
        #: overwrite the fields the adapter itself sets.
        self.extra_body = {
            key: value for key, value in (extra_body or {}).items() if key not in RESERVED_BODY_KEYS
        }
        self.timeout_seconds = timeout_seconds
        self.sleep: Callable[[float], None] = time.sleep  # replaced in tests
        #: How many tokens the endpoint accepts (llama-server -c). Unknown when
        #: None; compaction then only reacts to an overflow error.
        self.context_tokens = int(context_tokens) if context_tokens else None
        #: True when the endpoint accepts images (OpenAI image_url parts).
        self.vision = bool(vision)
        #: Wire format; make_adapter() picks the class from it.
        self.api = api
        self.ssl_context = peer_context(ca_file, ca_pem)
        #: How many requests the endpoint serves at once; None: as many as are sent.
        self.parallel = int(parallel) if parallel else None
        #: Most tokens one reply may spend thinking, sent as `reasoning_budget_tokens` (Strata cuts the
        #: thinking there); None: the server's own default.
        self.thinking_budget = int(thinking_budget) if thinking_budget else None

    @contextmanager
    def turn(self) -> Iterator[None]:
        """Hold one of the endpoint's request slots for the length of a request."""
        if not self.parallel:
            yield
            return
        with engine_gate(self.base_url, self.parallel).turn():
            yield

    def _open(self, request: urllib.request.Request) -> Any:
        """Send the request, retrying transient failures.

        Only failures before the response starts are retried: once tokens have
        streamed to the user, a second attempt would repeat them.
        """
        delays = RETRY_DELAYS if self.retry_delays is None else self.retry_delays
        for attempt in range(len(delays) + 1):
            last = attempt == len(delays)
            try:
                # Scheme is validated to http/https in __init__, so file:/ and
                # custom schemes cannot reach this call.
                trust = {"context": self.ssl_context} if self.ssl_context else {}
                return urllib.request.urlopen(request, timeout=self.timeout_seconds, **trust)  # nosec B310
            except urllib.error.HTTPError as error:
                detail = error.read().decode("utf-8", errors="replace")[:500]
                if last or error.code not in RETRYABLE_STATUS:
                    raise RuntimeError(f"LLM request failed: {error.code} {error.reason} {detail}") from error
                delay = _retry_after(error.headers.get("Retry-After") if error.headers else None)
                reason = f"{error.code} {error.reason}"
            except urllib.error.URLError as error:
                # Refused or reset: the server is restarting. A DNS failure or a
                # timeout will not fix itself in seconds, so those fail now.
                if last or not isinstance(error.reason, ConnectionError):
                    raise RuntimeError(
                        f"LLM request failed: cannot reach {self.base_url} ({error.reason})"
                    ) from error
                delay = None
                reason = str(error.reason)
            wait = delay if delay is not None else delays[attempt]
            print(f"[xharness] model request failed ({reason}); retrying in {wait:g}s", file=sys.stderr)
            self.sleep(wait)
        raise AssertionError("unreachable")

    def _wire_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        wire: list[dict[str, Any]] = []
        for message in messages:
            role = message["role"]
            if role == "assistant" and message.get("tool_calls"):
                wire.append(
                    {
                        "role": "assistant",
                        "content": message.get("content") or None,
                        "tool_calls": [
                            {
                                "id": call["id"],
                                "type": "function",
                                "function": {"name": call["name"], "arguments": call["arguments"]},
                            }
                            for call in message["tool_calls"]
                        ],
                    }
                )
            elif role == "tool":
                wire.append(
                    {
                        "role": "tool",
                        "content": message.get("content", ""),
                        "tool_call_id": message.get("tool_call_id", ""),
                    }
                )
            elif role == "user" and message.get("images"):
                wire.append({"role": "user", "content": self._with_images(message)})
            else:
                wire.append({"role": role, "content": message.get("content", "")})
        return wire

    def _with_images(self, message: dict[str, Any]) -> Any:
        """Images as content parts for a model that can see; a plain note otherwise."""
        from .vision import data_uri

        text = str(message.get("content") or "")
        paths = [str(p) for p in message.get("images") or []]
        if not self.vision:
            return text   # the agent already described them or said they cannot be seen
        parts: list[dict[str, Any]] = [{"type": "text", "text": text}]
        for path in paths:
            uri = data_uri(path)
            if uri:
                parts.append({"type": "image_url", "image_url": {"url": uri}})
            else:
                parts[0]["text"] += f"\n[image no longer available: {os.path.basename(path)}]"
        return parts

    def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_delta: Callable[[str], None] | None = None,
    ) -> AssistantTurn:
        key = resolve_key(self.api_key, self.api_key_env)
        headers = {"Content-Type": "application/json", **self.extra_headers}
        if key:
            headers["Authorization"] = f"Bearer {key}"

        body: dict[str, Any] = {
            **self.extra_body,
            "model": self.model,
            "messages": self._wire_messages(messages),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if self.thinking_budget:
            body["reasoning_budget_tokens"] = self.thinking_budget
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool["name"],
                        "description": tool["description"],
                        "parameters": tool["parameters"],
                    },
                }
                for tool in tools
            ]
        if self.temperature is not None:
            body["temperature"] = self.temperature
        if self.max_tokens is not None:
            body["max_tokens"] = self.max_tokens

        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with self.turn():
            return self._read_stream(self._open(request), on_delta)

    def _read_stream(self, response: Any, on_delta: Callable[[str], None] | None) -> AssistantTurn:
        content_parts: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        usage: Usage | None = None
        with response:
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    continue
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue  # tolerate keep-alive noise
                if chunk.get("usage"):
                    usage = Usage(
                        prompt_tokens=chunk["usage"].get("prompt_tokens", 0),
                        completion_tokens=chunk["usage"].get("completion_tokens", 0),
                    )
                choices = chunk.get("choices") or []
                delta = choices[0].get("delta") if choices else None
                if not delta:
                    continue
                text = delta.get("content")
                if text:
                    content_parts.append(text)
                    if on_delta:
                        on_delta(text)
                for piece in delta.get("tool_calls") or []:
                    slot = calls.setdefault(piece["index"], {"id": "", "name": "", "arguments": ""})
                    if piece.get("id"):
                        slot["id"] = piece["id"]
                    function = piece.get("function") or {}
                    if function.get("name"):
                        slot["name"] += function["name"]
                    if function.get("arguments"):
                        slot["arguments"] += function["arguments"]

        tool_calls = [
            {
                "id": slot["id"] or f"call_{index}",
                "name": slot["name"],
                "arguments": slot["arguments"],
            }
            for index, slot in sorted(calls.items())
        ]
        return AssistantTurn(content="".join(content_parts), tool_calls=tool_calls, usage=usage)


def peer_context(ca_file: str | None = None, ca_pem: str | None = None) -> ssl.SSLContext | None:
    """A server on its own CA is trusted by adding that CA, never by switching verification off."""
    if not ca_file and not ca_pem:
        return None
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if ca_file:
        context.load_verify_locations(cafile=os.path.expanduser(ca_file))
    if ca_pem:
        context.load_verify_locations(cadata=ca_pem)
    return context


def make_adapter(entry: dict[str, Any]) -> OpenAIAdapter:
    """The adapter for a provider entry: OpenAI-compatible unless `api = "anthropic"`."""
    if entry.get("api") == "anthropic":
        from .llm_anthropic import AnthropicAdapter

        return AnthropicAdapter(**entry)
    if entry.get("api", "openai") != "openai":
        raise ValueError(f"provider api must be openai or anthropic, got: {entry.get('api')}")
    return OpenAIAdapter(**entry)


def llm_plugin(adapter_config: dict[str, Any]) -> Plugin:
    """Mount the provider's adapter as the "llm" service."""

    def apply(ctx: Context, _config: Any) -> None:
        ctx.provide("llm", make_adapter(adapter_config))

    return Plugin("llm-openai", apply)
