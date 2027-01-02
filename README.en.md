# xHarness

[中文](README.md) | English

[![CI](https://github.com/xCloudinfo-EnterpriseTeam/xHarness/actions/workflows/ci.yml/badge.svg)](https://github.com/xCloudinfo-EnterpriseTeam/xHarness/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-red.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)

A plugin-based AI agent harness by xCloudinfo: **governance first, zero runtime dependencies**, any OpenAI-compatible endpoint, your data stays in your own room. About 17,500 lines of Python and 519 tests.

## Three steps

![Three steps](docs/images/xharness_quickstart_en.png)

```sh
git clone https://github.com/xCloudinfo-EnterpriseTeam/xHarness.git && cd xHarness
python3 -m venv .venv && ./.venv/bin/pip install -e .
XHARNESS_BASE_URL=http://localhost:8080/v1 XHARNESS_MODEL=your-model ./.venv/bin/xharness web
```

## Architecture

![xHarness architecture](docs/images/xharness_architecture_en.png)

Five entrances share one core and one approval path; the core is a roughly 150-line `Context` and everything else is a plugin; every step can be stopped and traced.

## How people use it

![xHarness user flow](docs/images/xharness_user_flow_en.png)

## One tool call

![One tool call](docs/images/xharness_toolcall_en.png)

## Multiple agents

![Multiple agents](docs/images/xharness_agents_en.png)

## Dispatch desk and rules

One person runs several groups: in each group the lead splits the work and hands the pieces to members who work at the same time. The person watches progress on the dispatch desk and answers only the judgement calls members cannot settle. Ticking "keep as a rule" turns an answer into a rule members follow from then on; the rules page shows where each rule came from and how often it was used, and every edit is audited.

## The work area

Conversations on the left, the current one in the middle, and tabs on the right when you need them: Word, Excel, PowerPoint and PDF previews, the files that changed, the time each step took. Code review gathers the changes waiting for you on GitHub and GitLab, and the assistant can look first and draft the comments. You can also dictate a task, have replies read aloud, and scan a code to carry on from your phone. The interface comes in Chinese and English.

## Model routing

![Model routing](docs/images/xharness_routing_en.png)

## Multi-node fleet

![Multi-node fleet](docs/images/xharness_fleet_en.png)

## Service usage report

![Service usage report](docs/images/xharness_report_en.png)

## Notification channels

When a task finishes, fails or waits for an approval, a message goes to Telegram, LINE or Microsoft Teams. An admin adds them on the web page, Admin > Notification channels, which walks through getting each key; saving checks the key with the service, then stores it AES-256-GCM encrypted (needs `pip install 'xharness[secure]'`).

- **Telegram** works both ways: authorised people give the node tasks from their phone, and approvals for tasks started on the web arrive with Allow and Deny buttons. A newcomer sends the bot one message; the admin presses Authorise on the page.
- **LINE and Teams** only notify. Talking back would need a public HTTPS address, which a node on an internal network does not have. By default they carry the title and a link, not the answer; carrying the answer is a per-channel tick, and the security check page lists the channels that have it.
- Each channel picks its events, and "task finished" can wait for a minimum duration, so a four-second answer does not buzz a phone.

## Resident agent

An agent that stays up on the node (`[superagent] enabled = true`). It listens to a GitHub repository and Telegram groups, hands the work it accepts to workers in isolated directories, and answers in the topic or pull request where it was asked; people are called only for decisions and reviews. The design follows DeepSeek's open Super-agent prototype (MIT) and keeps xHarness's approvals, sandbox and audit.

- **Code decides who may ask**: an allowed person who addresses the agent makes an explicit request. Anything else needs a rule the team wrote, and by default the agent only observes, recording what it would have accepted. An accept freezes its Mandate on the ticket, which message text cannot change.
- **The main Session routes; workers work**, each in its own git worktree. Later messages, CI results and reviews on the same pull request or topic go straight to that ticket's worker.
- **The system opens pull requests**: workers never hold the GitHub token. The team's check runs first; a code change without a pull request cannot be reported ready.
- **Every outside write waits for approval** by default, on the page or Telegram. Chat replies stay under 100 words.
- The "常駐代理" page shows the setup steps, then inbox, tickets, events (where each message went) and settings; a watchdog outside the agents watches for stalled or looping work.

## Working in a conversation

- **Branch**: the branch button under any reply, or `/branch`.
- **Side conversations**: the first tab of the review panel, or `/side QUESTION`. They know what the main conversation said; nothing asked there goes into it.
- **After a restart**, work that was cut off carries on by itself, at most twice. With `[sessions] auto_resume = false` a person presses the button instead.
- **Timeline**: the second tab, with the time and tokens of every step, and the to-do list.
- **Several folders**: administrators open them under Administration (or as `[[folders]]` in the config file), people tick them below the message box; typing `@name/` picks a file inside.

- **Other machines**: administrators register them under Administration (or as `[[machines]]`), people tick them below the message box, and the agent can read, change and run things there over SSH. It signs in with the SSH key of the account that runs xHarness, after the host key has been compared once.

## Plugins

A plugin is a folder: `plugin.toml` with its id and version, `skills/`, `agents/`, and an `entry` naming the Python file to load. Claude Code plugins are accepted for their skills and agents.

- **On the web**: Administration > plugins. Upload a zip or install from a market, look at what it holds, then switch it on; open conversations use it from their next request.
- **On the command line**: `xharness plugin list`, `install`, `enable`, `disable`, `remove`. A plugin with code has the same rights as xHarness, so it is enabled on the server; `[plugin_store] web_code = true` lets the page do it too.
- **A market of your own**: `xharness plugin pack FOLDER --into DIR` writes the zip and `index.json`; put them on an internal site and add its address as a source.

The same page can hand work to Codex or Claude Code, when they are installed and signed in on the server. Off by default; the content goes to that company's cloud service.

## In your own program (Python SDK)

```python
from xharness.sdk import XHarness

with XHarness("/srv/app", approve=lambda what: what.startswith("write")) as agent:
    done = agent.run("complete the install steps in the README")
    print(done.text, done.session_id)
```

Without `approve`, everything that needs approval is refused. `run(..., session_id=)` takes up an earlier conversation and `timeout=` limits the time.

## Connecting outside tools (MCP)

MCP servers of systems such as GitHub or Notion can be connected; their tools are named `mcp__server__tool` and those with side effects still need approval.

- **On the web**: Team > external tools. Common services are added with one button; for others an administrator pastes an address, or imports what was set up in Claude, Codex or Cursor. Where a server wants a sign-in, everybody signs in for themselves and acts under their own name.
- **On the command line**: `xharness mcp add NAME https://…/mcp`, `list`, `test`, `login`, `logout`, `import`, `enable`, `disable`, `remove`. Servers that start a local command can only be added here or in the config file.

Servers outside the company must be https; keys and sign-in tokens are stored encrypted and never shown again. New conversations pick up newly connected tools.

## Offering the tools to other agents (MCP)

`xharness mcp-serve` is a stdio MCP server for the browser, `python_run` and the desktop tools, so Claude Code and other MCP clients can call them. Ordinary calls are gated by the client's own approval; sending, paying and the desktop tools are put to the person again through MCP elicitation, and refused when the client does not support it. `[mcp_serve] tools = [...]` picks what is offered.

```bash
claude mcp add xharness -- xharness mcp-serve
```

## Taking work from other agent platforms (A2A)

`xharness a2a-serve` takes tasks over A2A 0.3: the agent card is at `/.well-known/agent-card.json`, calls need the Bearer token in `$XHARNESS_HOME/a2a-token`. An approval stops the task at `input-required` until the caller answers 允許 / allow; what needs a person (the desktop, sending a form) is never offered here. Loopback only; put it behind a TLS front end to reach it from another machine.

## Built-in tools

| Group | Tools |
|---|---|
| Files and commands | `read` `write` `edit` `apply_patch` (several files at once, all or nothing) `glob` `grep` `bash` `python_run` (numbers are computed by code; secret environment variables are left out) `chart` (bar, horizontal bar, line, company palette) `terminal` `powershell` `job_*` |
| Agents | `subagent` `subagent_batch` `ralph` `workflow` (all with `isolate` workspaces and a `check` gate) `discussion` `list_agents` `send_message` `report` |
| Task board (`[board]`) | `board_list` `board_add` `board_claim` `board_heartbeat` `board_release` `board_note` `board_notes` |
| Memory and history | `memory_*` `session_search` `session_read` `todo_write` `skill` `schedule_*` |
| Talking to people | `ask_user` `goal_done` |
| Code | `lsp` `security_scan` |
| Once configured | `web_search` `image_search` `browser_open` `browser_view` `browser_click` `browser_type` `browser_press` `browser_scroll` `browser_tabs` (click, fill in and submit in a background browser; sending, paying, signing in, deleting and downloading always go to the person first) `webfetch` `desktop_look` `desktop_act` (use this computer, macOS and Windows, asks every time) `run_code` (a program that calls several tools at once) and MCP tools |

## More

[Config example (every option, commented)](xharness.example.toml) · [Architecture notes](docs/architecture.md) · [Deploying with docker compose](docs/deployment-compose.md) · [SSDLC](docs/ssdlc.md) · [Security policy](SECURITY.md) · [Changelog](CHANGELOG.md) · MIT licence
