"""Configuration: xharness.toml discovery, provider resolution, env fallback."""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from typing import Any

from .modelstore import ModelError, ModelStore
from .providers import apply_preset
from .session import harness_home


#: How side-effectful calls are approved, from strictest to loosest.
APPROVAL_MODES = ("prompt", "review", "auto")


@dataclass
class ResolvedConfig:
    provider: dict[str, Any]
    provider_name: str
    system_prompt: str | None = None
    max_turns: int | None = None
    approval: str = "prompt"
    providers: dict[str, dict[str, Any]] = field(default_factory=dict)
    project_instructions: bool = True
    telemetry: dict[str, Any] = field(default_factory=dict)
    subagent: dict[str, Any] = field(default_factory=dict)
    memory: dict[str, Any] = field(default_factory=dict)
    fleet: dict[str, Any] = field(default_factory=dict)
    plugins: list[dict[str, Any]] = field(default_factory=list)
    sandbox: dict[str, Any] = field(default_factory=dict)
    mcp_servers: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: [[folders]] name, path, write, users: directories people may add to a conversation (see folders.py).
    folders: list[dict[str, Any]] = field(default_factory=list)
    #: [[machines]] name, host, port, dir, run, users: machines reached over SSH (see machines.py).
    machines: list[dict[str, Any]] = field(default_factory=list)
    #: [plugin_store] web_code, settings.<id> (see plugins.py)
    plugin_store: dict[str, Any] = field(default_factory=dict)
    webfetch: bool = False
    channels: dict[str, dict[str, Any]] = field(default_factory=dict)
    auth: dict[str, Any] = field(default_factory=dict)
    desktop: dict[str, Any] = field(default_factory=dict)
    files: dict[str, Any] = field(default_factory=dict)
    browser: str | None = None
    browser_approval: bool = True
    #: [tools] python (interpreter for python_run; default this one), python_memory_mb
    python: str | None = None
    python_memory_mb: int = 2048
    #: [mcp_serve] tools: what `xharness mcp-serve` offers (see mcp_serve.py)
    mcp_serve: dict[str, Any] = field(default_factory=dict)
    #: [a2a] port, token_file, approval -- see a2a.py
    a2a: dict[str, Any] = field(default_factory=dict)
    #: [tools] desktop_control: desktop_look / desktop_act on this machine's screen (macOS, Windows);
    #: desktop_approval = false puts them under the normal approval policy instead of asking every time
    desktop_control: bool = False
    desktop_approval: bool = True
    #: [skills] enabled, dirs, claude_home -- see skills.py
    skills: dict[str, Any] = field(default_factory=dict)
    #: [compaction] auto (bool), threshold (share of the context window)
    compaction: dict[str, Any] = field(default_factory=dict)
    #: [sessions] auto_title, auto_resume (bools)
    sessions: dict[str, Any] = field(default_factory=dict)
    #: [web] model_switch (bool): may people change the model of a conversation
    web: dict[str, Any] = field(default_factory=dict)
    #: [vision] provider: a model that describes images for models that cannot see
    vision: dict[str, Any] = field(default_factory=dict)
    #: [jobs] max_running, max_seconds; [tools] terminal
    jobs: dict[str, Any] = field(default_factory=dict)
    terminal: bool = True
    #: [terminal] enabled, shell: a shell in the browser for administrators (see webterm.py)
    web_terminal: dict[str, Any] = field(default_factory=dict)
    #: [hooks]: Claude Code hook protocol and Codex notify (see hooks.py)
    hooks: dict[str, Any] = field(default_factory=dict)
    #: [lsp.servers.<name>] command, extensions
    lsp: dict[str, Any] = field(default_factory=dict)
    #: [agents] enabled, dirs -- agent roles, see roles.py
    agents: dict[str, Any] = field(default_factory=dict)
    #: [discussion] enabled, max_rounds, max_tokens, speak_turns -- see discuss.py
    discussion: dict[str, Any] = field(default_factory=dict)
    #: [routing] enabled, models, prefer, external_sees, ... -- see router.py
    routing: dict[str, Any] = field(default_factory=dict)
    #: [board] enabled -- the shared task board, see board.py
    board: dict[str, Any] = field(default_factory=dict)
    #: [superagent] enabled -- the resident agent (Sources, tickets, workers), see superagent/
    superagent: dict[str, Any] = field(default_factory=dict)
    #: [models] cloud_enabled, deny_origins: pins the web model page's policies (see modelstore.py)
    models: dict[str, Any] = field(default_factory=dict)
    #: [auxiliary] title, compaction, review: a model of its own for a side job (see auxiliary.py)
    auxiliary: dict[str, Any] = field(default_factory=dict)
    #: [tools] run_code: offer the model programs that call its tools (see tools/run_code.py)
    run_code: bool = False
    #: Names in providers that came from the web model page, not from xharness.toml
    managed: set[str] = field(default_factory=set)


def _find_config_file(explicit_path: str | None) -> str | None:
    if explicit_path:
        if not os.path.exists(explicit_path):
            raise FileNotFoundError(f"config file not found: {explicit_path}")
        return explicit_path
    for candidate in ("xharness.toml", os.path.join(harness_home(), "config.toml")):
        if os.path.exists(candidate):
            return candidate
    return None


def _browser_url(value: Any) -> str | None:
    if not value:
        return None
    url = str(value)
    if not url.startswith(("http://", "https://")):
        raise ValueError("[tools] browser must be an http(s) URL of the camofox service, e.g. http://127.0.0.1:9377")
    return url


def load_config(
    explicit_path: str | None = None,
    provider_override: str | None = None,
    model_override: str | None = None,
) -> ResolvedConfig:
    path = _find_config_file(explicit_path)
    raw: dict[str, Any] = {}
    if path:
        with open(path, "rb") as handle:
            raw = tomllib.load(handle)

    toml_providers: dict[str, dict[str, Any]] = raw.get("providers", {})
    try:
        managed = ModelStore(raw.get("models") or {}, reserved=toml_providers).active()
    except ModelError as error:   # a damaged page file must not stop the models in xharness.toml
        print(f"xharness: {error}", file=sys.stderr)
        managed = {}
    providers = {**{name: apply_preset(entry) for name, entry in toml_providers.items()}, **managed}
    provider_name = provider_override or raw.get("default_provider") or next(iter(providers), "env")
    provider = providers.get(provider_name)
    if provider_override and provider is None:
        raise KeyError(f"provider not found in config: {provider_override}")
    if provider is None:
        base_url = os.environ.get("XHARNESS_BASE_URL")
        model = os.environ.get("XHARNESS_MODEL")
        if base_url and model:
            provider = {"base_url": base_url, "model": model, "api_key_env": "XHARNESS_API_KEY"}
    if provider is None:
        raise RuntimeError(
            "no provider configured: create xharness.toml (see xharness.example.toml) "
            "or set XHARNESS_BASE_URL and XHARNESS_MODEL"
        )
    provider = apply_preset(provider)
    if model_override:
        provider = {**provider, "model": model_override}
    if not provider.get("model"):
        raise ValueError(f"provider {provider_name!r} has no model; set model = \"...\" (presets never choose a model for you)")
    approval = raw.get("approval", "prompt")
    if approval not in APPROVAL_MODES:
        raise ValueError(f"approval must be one of {', '.join(APPROVAL_MODES)}")
    return ResolvedConfig(
        provider=provider,
        provider_name=provider_name,
        system_prompt=raw.get("system_prompt"),
        max_turns=raw.get("max_turns"),
        approval=approval,
        providers=providers,
        models=raw.get("models", {}) or {},
        managed=set(managed),
        project_instructions=bool(raw.get("project_instructions", True)),
        telemetry=raw.get("telemetry", {}) or {},
        subagent=raw.get("subagent", {}) or {},
        memory=raw.get("memory", {}) or {},
        fleet=raw.get("fleet", {}) or {},
        plugins=raw.get("plugins", []),
        sandbox=raw.get("sandbox", {}),
        mcp_servers=raw.get("mcp", {}).get("servers", {}),
        folders=raw.get("folders", []) or [],
        machines=raw.get("machines", []) or [],
        plugin_store=raw.get("plugin_store", {}) or {},
        webfetch=bool(raw.get("tools", {}).get("webfetch", False)),
        channels=raw.get("channels", {}) or {},
        auth=raw.get("auth", {}) or {},
        desktop=raw.get("desktop", {}) or {},
        files=raw.get("files", {}) or {},
        browser=_browser_url(raw.get("tools", {}).get("browser")),
        browser_approval=bool(raw.get("tools", {}).get("browser_approval", True)),
        python=(str(raw.get("tools", {}).get("python") or "") or None),
        python_memory_mb=int(raw.get("tools", {}).get("python_memory_mb", 2048)),
        mcp_serve=raw.get("mcp_serve", {}) or {},
        a2a=raw.get("a2a", {}) or {},
        desktop_control=bool(raw.get("tools", {}).get("desktop_control", False)),
        desktop_approval=bool(raw.get("tools", {}).get("desktop_approval", True)),
        skills=raw.get("skills", {}) or {},
        compaction=_compaction(raw.get("compaction", {}) or {}),
        sessions=raw.get("sessions", {}) or {},
        web=_web(raw.get("web", {}) or {}),
        vision=raw.get("vision", {}) or {},
        jobs=raw.get("jobs", {}) or {},
        terminal=bool(raw.get("tools", {}).get("terminal", True)),
        web_terminal=raw.get("terminal", {}) or {},
        hooks=raw.get("hooks", {}) or {},
        lsp=raw.get("lsp", {}) or {},
        agents=raw.get("agents", {}) or {},
        discussion=raw.get("discussion", {}) or {},
        routing=raw.get("routing", {}) or {},
        board=raw.get("board", {}) or {},
        superagent=raw.get("superagent", {}) or {},
        auxiliary=_auxiliary(raw.get("auxiliary", {}) or {}, providers),
        run_code=bool(raw.get("tools", {}).get("run_code", False)),
    )


def _web(settings: dict[str, Any]) -> dict[str, Any]:
    modes = settings.get("approval_modes", [])
    if not isinstance(modes, list) or not set(modes) <= set(APPROVAL_MODES):
        raise ValueError(f"[web] approval_modes must be a list of {', '.join(APPROVAL_MODES)}")
    return settings


def _auxiliary(settings: dict[str, Any], providers: dict[str, Any]) -> dict[str, str]:
    from .auxiliary import SLOTS

    for slot, name in settings.items():
        if slot not in SLOTS:
            raise ValueError(f"[auxiliary] has no job {slot!r}; there are: {', '.join(SLOTS)}")
        if name not in providers:
            raise ValueError(f"[auxiliary] {slot} = {name!r}: no such provider")
    return dict(settings)


def _compaction(settings: dict[str, Any]) -> dict[str, Any]:
    threshold = float(settings.get("threshold", 0.8))
    if not 0.3 <= threshold <= 0.95:
        raise ValueError("[compaction] threshold must be between 0.3 and 0.95 (share of the context window)")
    return {"auto": bool(settings.get("auto", True)), "threshold": threshold}
