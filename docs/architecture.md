# xHarness architecture

English | [中文](architecture.zh.md)

Notes for contributors. Every setting is in the [config example](../xharness.example.toml); this file covers design.

![xHarness architecture](images/xharness_architecture_en.png)

The three tiers in the picture match the sections below: the entrances share one core; the core is `Context` plus every plugin hung on it; governance and audit wraps each step.

## The kernel: Context, Plugin, Harness

`xharness/context.py` is the whole kernel, about 150 lines:

- **`Context`** holds three registries: named **services** (`provide`/`get`/`optional`), **event listeners** (`on`/`emit`, failures contained and logged), and **middleware chains** (`intercept`/`invoke`) for interceptable calls.
- **`Plugin`** is a name plus `apply(ctx, config)`. Applying a plugin is the only way anything enters the context.
- **`Harness`** applies plugins in order. While a plugin applies, every registration's disposer is collected into that plugin's scope; `unload(id)` runs the scope in reverse, so a plugin's contribution unwinds exactly. A plugin that raises during `apply` is unwound immediately and mounts nothing.

There is no privileged core: the model adapter, every tool, the session log, and the agent's tool wiring are mounted the same way user plugins are. `presets.build_harness()` is just a default composition order, not special machinery.

## Seams

| Seam | Kind | Contract |
|---|---|---|
| `llm` | service | `stream(messages, tools, on_delta) -> AssistantTurn`. Any object with this shape serves; tests mount a fake. |
| `tools` | service | `ToolRegistry`: `register` (returns disposer), `list`, `get`. |
| `session` | service (optional) | `SessionLog.append(event)`. Absent means no persistence; the agent checks with `ctx.optional`. |
| `llm/stream` | middleware | Wraps every model call. Payload is `{"messages", "tools"}`; the terminal performs the real request. Caching, logging, routing, and request rewriting all live here. |
| `agent/task-start`, `agent/task-end`, `plugin/loaded`, `plugin/unloaded` | events | Observational; listener failures never break the host. |

## The agent loop

`Agent.run(task)` is a plain loop: append the user message, call the model through `llm/stream`, execute any tool calls through the registry, append tool results, repeat until the model answers without tool calls or `max_turns` hits. Malformed tool calls (unknown name, invalid JSON arguments) become error results fed back to the model rather than crashes, so the model can self-correct.

Approval is policy, not tool logic: mutating tools call `tool_ctx.approve(summary)` before acting, and the agent decides what that means (`auto` approves, `prompt` asks the human, `prompt` without a prompter denies). Tools never read the policy directly.

## Sessions

`SessionLog` is an append-only JSONL file per session under `$XHARNESS_HOME/sessions/`. Events are `message` and `tool-result` records with ISO timestamps. `--resume` rebuilds the message list with `messages_from_events`; corrupt lines are skipped rather than failing the whole session. Append-only means a crash can lose at most the event being written, never rewrite history.

## The adapter

`OpenAIAdapter` speaks the OpenAI chat-completions wire format with `stream: true`, parsing SSE with the standard library (`urllib` + line iteration). Tool-call deltas are accumulated by index; usage comes from the final chunk when the server sends `stream_options.include_usage`. Credentials resolve per request from an environment variable named in config (`api_key_env`), so no secret lives in the config file.

## Compared with DeepSeek Harness

DeepSeek Harness (dsh) is the reference for features and for how the interface works. The table is based on the source and release notes of dsh 0.4.1-alpha.1; no performance comparison has been made.

| | dsh | xHarness |
|---|---|---|
| Language | TypeScript | Python 3.11+, standard library only at run time |
| Size | ~2.13M lines of TypeScript (tests and generated files included) | ~38,000 lines, plus ~15,000 of tests |
| Several tools in one call | `run_code` | `run_code`; each call inside a program has its own approval, hooks and audit entry |
| Approval | ask each time, automatic review, allow all | the same; for a review the model classifies and a table in code decides, and high risk always goes to the person |
| Changing files | `apply_patch` and others | `write`, `edit`, `apply_patch` (several files, all or nothing) |
| Models for side jobs | one each | one each for titles, compaction and review |
| Finding earlier conversations | full-text index | an SQLite index that includes tool output; people see only their own |
| MCP | local commands, remote servers, OAuth, importing settings, resources | the same; OAuth sign-in is per person |
| Branches and side conversations | yes | yes; only the owner can open one, and nothing asked there enters the main conversation |
| Resuming after a restart | yes | yes; at most twice by itself, finished tool calls are not repeated, and the model is told to check the ones without a result |
| Task timeline | yes | yes; time and usage of every step |
| Several folders | added by the user | opened by an administrator, ticked by the user, enforced by the program and the sandbox |
| Plugins | management page, market, hot reload | the same; a plugin with code is enabled on the server, and Claude Code plugins are accepted for their skills and agents |
| Common services | built-in connectors | nine remote MCP servers with the address filled in; none run by companies in China |
| Handing work to other agents | Codex, Claude Code | the same; off by default, approved each time |
| Other machines | SSH, with a runtime installed there | SSH; the far side only needs a POSIX shell |
| SDK | TypeScript | Python |
| Work area | conversations on the left, tabs on the right | the same; Team, Machines and Administration are numbered steps |
| File previews | Office, PDF, images, code | the same; the server turns documents into plain data, and nothing in them runs in the page |
| Code review | GitHub, GitLab | the same; tokens are per person and sealed, and the assistant only drafts: the person sends |
| Terminal in the browser | yes | yes; off by default, administrators only, without the service's own environment |
| Voice | dictation and reading aloud | the same, over OpenAI-format services that may all be on-premises |
| Pairing a phone | QR code | QR code, then Allow on the computer; devices can be signed out one by one |
| Interface languages | several | Chinese and English; another language is one more file |
| Interfaces | web | web, command line, desktop window, editors (ACP), Telegram |

Left out on purpose: anything that sends usage data back to a vendor. An on-prem installation should not have that path.

## Interface languages

The interface is written in Chinese, and `xharness/ui/en.json` holds the English: `page` for the words on the page, `server` for sentences the backend returns, with `{}` where a value goes. The server swaps them as the page is sent. In replies only the product's own fields are touched, so conversations, file names and people's names stay as they are.

- Whoever changes Chinese text in the interface also updates `en.json`; `tests/test_lang.py` names what is missing or left over.
- To add a language, put a `<language>.json` of the same shape beside it and add its code and date format to `LANGUAGES` in `xharness/lang.py`. The sign-in page and the account menu switch between two languages; a third needs a list there.

## Known limitations

- The `bash` sandbox needs a backend (`sandbox-exec` on macOS, `bwrap` on Linux); in `auto` mode without one, approval policy is the only guard. Use `mode = "require"` for a hard guarantee, and do not run untrusted tasks with `--approve auto` on an unsandboxed host.
- A model can be switched mid-conversation (`/model`), or routing can pick one per request; but a request goes to one model, never to several at once.
- Each agent is synchronous and single-threaded: one model call and one tool at a time; several agents (subagents, background subagents, discussion participants) each run on their own thread.
- `resume` replays what the log holds; nothing more granular than whole messages.
