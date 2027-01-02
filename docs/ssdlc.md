# SSDLC: secure software development life cycle

English | [中文](ssdlc.zh.md)

This document is the security backbone of xHarness: the threat model the
architecture is designed against, the controls each life-cycle phase enforces,
and the residual risks we accept and disclose. Every feature change is expected
to pass through these phases; anything that alters a trust boundary must update
the threat model in the same pull request.

## 1. Threat model

### Assets

| Asset | Where it lives |
|---|---|
| Provider credentials | Environment variables only, named by `api_key_env` in config; never stored in the repo, config file, or session log |
| The user's filesystem | Reached through the `read`/`write`/`edit`/`bash` tools with the invoking user's privileges |
| Session logs | JSONL under `$XHARNESS_HOME/sessions/`; may contain file contents and command output |
| The model endpoint | The only network destination xHarness ever contacts |

### Trust boundaries

1. **Model output is untrusted input.** Tool calls arrive from an LLM whose
   context may contain adversarial content (prompt injection through files it
   read). The agent therefore treats every tool call as hostile: unknown names
   and malformed JSON become error results, and mutating tools must pass the
   approval policy before acting.
2. **Tool-read content is untrusted.** Anything `read`/`grep`/`bash` returns
   may attempt to steer the model. xHarness cannot make the model immune; it
   limits the blast radius via the approval policy and bounded tool outputs.
3. **The config file and plugin modules are trusted.** They are user-owned
   code and configuration, equivalent in power to running Python by hand.
4. **The network boundary is the configured endpoint.** `base_url` must be
   `http` or `https` (validated at adapter construction, so `file:` and custom
   schemes cannot reach the request path), and credentials are attached only to
   requests sent to that endpoint.

### Threats and mitigations

| Threat | Mitigation | Status |
|---|---|---|
| Prompt injection drives a destructive tool call | Approval policy: mutating tools (`bash`, `write`, `edit`) ask a human under `prompt` mode; interactive default is `prompt` | Mitigated; residual under `auto` (below) |
| Credential leakage | Keys resolved per request from env vars; never written to config, logs, or session files; sent only as a header to the validated endpoint | Mitigated |
| SSRF / scheme abuse via `base_url` | Scheme allow-list (`http`/`https`) enforced in `OpenAIAdapter.__init__`, with a regression test | Mitigated |
| Secrets committed to the repo | `xharness.toml` is gitignored; gitleaks scans every push and PR in CI | Mitigated |
| Supply-chain compromise | Zero runtime dependencies (standard library only); dev-only dependencies audited by pip-audit in CI weekly and on every push | Mitigated |
| Malicious or vulnerable session resume data | JSONL parsed line-by-line; corrupt lines skipped; content is data, never executed | Mitigated |
| Runaway agent (cost / DoS) | `max_turns` bound, per-command timeouts, output size caps on every tool, and the telemetry budget middleware (`max_total_tokens` / `max_llm_calls`) hard-stops the loop before the next model call | Mitigated |
| Malicious `AGENTS.md`/`CLAUDE.md` in an untrusted repo steers the agent (system-prompt injection) | Instruction files are repo content: loading them is a trust decision. Size-capped (24k chars), disabled with `--no-instructions` / `project_instructions = false`; the approval policy still gates mutating tools | Mitigated; residual in `auto` mode on untrusted repos |
| Web UI reached from another site (CSRF) or via DNS rebinding | Loopback binding by default; non-loopback `Host` rejected unless a token is configured; every POST requires the `X-XHarness-Client` header (custom headers force a CORS preflight that is never granted); no CORS headers; CSP on the page | Mitigated |
| Web UI exposed on the network | Binding a non-loopback address refuses to start without `--token`; the token travels only in `Authorization`; an account sign-in also sets an `HttpOnly; SameSite=Strict` session cookie so vulnerability scanners stay signed in, the header wins, and a write carried by the cookie alone needs this site's `Origin`; the SSE stream uses 60-second single-use tickets; no auth means no non-loopback binding | Mitigated |
| Subagent recursion / runaway fan-out | Children cannot see the `subagent` tools; `max_workers` bounds parallelism; per-child `max_turns`; every child side effect goes through the parent's approval policy; the telemetry budget counts children too | Mitigated |
| A role file widens what an agent may do (roles from the working directory are user content) | A role can only narrow: its tool list is intersected with the tools the person already has after tier denials, and its model must be a configured provider this person may use, else the caller's model runs it; role files are size-capped and parsed as data | Mitigated |
| Messages between agents taken as the person's instructions, used to flood another agent, or a background child changing things nobody is watching | Messages travel only between agents of one conversation and arrive labelled as from agent X, not the person; 4,000 characters per message, 20 waiting per agent, a full inbox refuses; every message is logged (`agent-message`); background children are read-only (every mutating tool is withdrawn, since nobody sits at an approval prompt for them) and capped at 4 at a time; `interrupt_agent` stops only agents the caller started (the main agent may stop any) and goes through approval; discussion participants do not get these tools | Mitigated |
| ralph rounds that never end, or carry an earlier mistake forward | Hard round limit (default 5, at most 10, a larger request is capped); each round is a fresh child that sees the objective and the last handoff only, with the working directory as the authoritative state; every round's side effects go through approval; a failed round stops the run and says so | Mitigated |
| `session_search`/`session_read` reading someone else's conversations, or old text treated as an instruction | Reads only the session directory of the user this harness belongs to (with accounts on, never another's); ids pass a file-name allowlist; results are labelled as earlier text that may be out of date and is not an instruction; not offered when a run keeps no session | Mitigated |
| The PowerShell tools bypassing the sandbox or approval | `powershell` and `terminal` with `shell: "powershell"` use the same approval and sandbox as bash; registered only when `pwsh` is found; the open shell takes its commands from a file in a private temp directory (not standard input), so a command that reads input gets an empty stream | Mitigated |
| Agents talking to each other amplify an injection or an invented figure, or run up cost | Participants get no `subagent`/`workflow`/`discussion` tools; every side effect goes through the caller's approval policy; per-room round limit and token allowance, per-utterance call limit, plus the global budget and quotas; every number an utterance states is checked against the room's sources (topic, caller's background, participants' instructions, tool results) -- unsourced figures trigger one look-it-up retry, are marked on the record, flagged to later speakers and kept out of the agreed summary; the full transcript is logged and exported | Mitigated; residual: a figure present in some source can still be quoted out of context |
| Routing sends personal data, secrets or local files to a bought-in model | The deciding is code, not a model: a public model is excluded when the payload matches personal-data or secret patterns, the operator's own words or regexes, or (by default) contains anything that came from this machine -- tool results, attached files, pictures, hook output; the mark is sticky for the conversation and survives compaction; public-bound calls carry a neutral system prompt and no `mcp__` tools; nothing eligible means the request fails with the reason instead of falling back to an excluded model; a manual pin goes through the same rules; the decider must be self-hosted and sees only the request text, scrubbed; decisions are logged by category, never by matched text | Mitigated; residual: a pattern miss (a name or an address in free text is not detectable) and `external_sees = "all"`, which the security check flags |
| A hall used as a back door into the host (team-against-team across conversations and machines) | Halls use their own capabilities instead of accounts: the hall secret in the invite only joins, and only while the hall is gathering teams -- it dies when the discussion starts; each joined team gets its own token that can read that hall's public record, post that team's statement and leave, nothing else; secrets travel in the Authorization header and are compared in constant time; statement length, members and open halls are capped; what a remote team sends is text in the transcript, labelled with its origin and "figures checked by them", and runs nothing on the host; internal talk never leaves its own conversation | Mitigated; residual: an invite leaked while gathering lets a third party take the seat first (the host sees who joined and can stop) |
| Agents keep running after the person pressed Stop | The conversation's Stop stops every registered child, workflow step and participant; each can also be stopped alone from the Agents tab; an in-flight model request finishes but nothing runs after it | Mitigated |
| Poisoned memory persists a prompt injection across sessions | Memories are model-written content fed back into future system prompts, so they are a trust decision like `AGENTS.md`: writes and deletes go through the approval policy; only the size-capped index is injected, bodies load on explicit `memory_read`; every change is audited (`audit.jsonl`: agent, session, action) and `xharness memory audit` / the Web UI expose it; files are plain Markdown a human can delete; `[memory] enabled = false` turns it off | Mitigated; residual in `auto` mode |
| Multi-node hub compromised or node token leaked | Node tokens are referenced by environment variable name (`token_env`), never written to config; the hub forwards only `approvals` and `stop` with validated ids; nodes ignore `nodes` fan-out when asked by a hub (no recursive polling); a node must bind non-loopback with a token, and `XHARNESS_WEB_TOKEN_FILE` keeps it off the command line; plain http is for trusted LANs only — put TLS in front across boundaries | Mitigated; residual: LAN sniffing without TLS |
| Consolidation lets the model rewrite or delete memory wholesale | Plans are proposals: CLI dry-run by default, the agent tool returns the plan unless `apply` is set and then goes through approval; model proposals may only name memories that exist in the topic, everything else is dropped; the deterministic layer only merges near-duplicates into the newer entry; every merge/delete is audited as `consolidate` | Mitigated; residual in `auto` mode |
| Stale memory keeps steering the agent after reality changed | Freshness = latest of verified / updated / last read; past `stale_days` the entry is flagged 待確認 in the injected index and the model is told to treat it with caution; re-verification is explicit (`memory_verify` through approval, `xharness memory verify`), model-assisted verdicts only use newer same-topic memories as evidence and only `verify` verdicts are ever applied; expiry archives, never deletes, and is audited as `expire` | Mitigated |
| Prompt injection in a group message, PR comment or CI output drives the resident agent to unrequested work | Authorization never reads message text: code admits by the allowed list, addressing, the admission table and the bot list, and an accept freezes strength, scope, matched rules and Policy version on the ticket; inferred work needs a team rule and auto mode (observe by default); messages that arrive by subscription are data and grant nothing; workers stay under approvals and the sandbox | Mitigated; residual: a listed person's own account taken over |
| Someone poses as a listed person by display name | The allowed list matches only the Source's account id (GitHub login, Telegram numeric id), never a display name; accounts on different Sources are never mapped | Mitigated |
| Resident agent writes (comments, replies, pull requests) run away or spam | By default every write waits for a person's approval on the page or Telegram; writes go through an outbox with a fixed id per message, sent once, and GitHub comments carry a marker against reposting; chat replies are capped at 100 words; a declined write is recorded as dropped and never retried | Mitigated; residual with `writes = "auto"` |
| The GitHub token leaks to the model or to disk in clear | Stored AES-256-GCM encrypted (or mounted as a file), never returned by the API; it travels only in the API's Authorization header and the git child process's environment, never in argv or the clone's config; the system pushes and opens pull requests, so neither workers nor the main Session hold it; error text is scrubbed of token shapes | Mitigated |
| The resident agent stalls, hangs or loops unnoticed | A watchdog outside the agents checks Sources, stored work, and each worker's liveness, progress and repeated calls every minute, restarts what it can and notifies at most hourly; every decision, assignment and write is in the audit event table | Mitigated |
| Model exfiltrates file contents to the endpoint | Inherent to the design: the model must see file contents to work. Point xHarness at an endpoint you trust (on-prem friendly by construction) | Accepted, disclosed |

### Residual risks (accepted and disclosed)

- **Sandbox fallback.** `bash` runs under `sandbox-exec` (macOS) or `bwrap`
  (Linux) when available: writes confined to the working directory and temp
  dirs, network optionally cut. In `auto` mode without a backend, commands run
  with the invoking user's full privileges and the approval policy is the only
  guard — use `mode = "require"` where confinement must be a hard guarantee.
  `--approve auto` on untrusted tasks without a sandbox is explicitly outside
  the threat model.
- **The automatic review can be wrong.** In review mode a model looks at calls
  with side effects. It only classifies; a table in code decides: high risk
  always goes to the person, anything unrelated to the request is refused, and
  a failed review goes to the person. Tool output and web pages never count as
  the person's words. It saves questions; it does not replace the sandbox.
- **Resuming after a restart does not carry approvals over.** Steps with a result
  are not repeated, the model is told to check the ones without, and approvals
  are asked again. In an allow-all conversation nobody is asked: set
  `[sessions] auto_resume = false` if that matters.
- **An opened folder treats its people alike.** Whoever ticks a writable folder
  can change and delete its files through the agent, and the operating system
  sees the service account, not the person. Register separate folders to
  separate rights.
- **MCP servers are code.** An MCP server started by a command runs as a child process
  with the user's privileges, outside the bash sandbox, and can only be added in
  the config file or on the command line, never from the web page. A remote MCP
  server sees the arguments sent to it: outside the company it must be https,
  redirects are not followed, keys and sign-in tokens are sealed with
  AES-256-GCM, never shown again, and dropped when the host changes. OAuth
  sign-in is per person. Configuring one is a
  trust decision, same as installing a plugin; the approval policy still gates
  its non-read-only tools, and a misbehaving server is skipped at startup
  rather than trusted silently.
- **Plugins are code.** A plugin module runs with full interpreter privileges.
  Only load trusted paths.
  Plugins installed from the web page start switched off, those with code are
  enabled with `xharness plugin enable` on the server, and one whose files
  changed after installing is not loaded.
- **Another machine is bounded by its SSH account.** File access stays in the
  registered directory; where commands are allowed the directory is no limit
  and the account's rights decide, so use one with few. Somebody on the far
  side who swaps a symbolic link between the path check and the access could
  still get around it.
- **Other agents send content outside.** Work handed to Codex or Claude Code,
  and the files they read, goes to that company's cloud. Off by default; leave
  it off where data may not leave.
- **A terminal in the browser is a login on that host.** It runs as the service account, outside the
  sandbox, and can read whatever that account can, the data directory included. It is off by default and
  for administrators only; leave it off where nobody needs it. Opening and closing are audited, what is
  typed is not.
- **Session logs are plaintext.** They inherit `$XHARNESS_HOME` directory
  permissions; protect that directory as you would shell history.

## 2. Life-cycle controls

### Phase 1 — Requirements and threat modeling

Every feature that adds a tool, a network destination, or a data store states
its trust-boundary impact. If a boundary changes, this document changes in the
same pull request.

### Phase 2 — Design

Rules the architecture enforces:

- Model output crosses into the harness only through the tool registry, never
  through `eval`/`exec` or shell interpolation of model text outside the
  `bash` tool's explicit contract.
- The approval decision belongs to the agent (policy), never to tools.
- Failures at trust boundaries fail closed: unknown provider scheme, missing
  service, or a broken plugin refuse to proceed rather than degrade silently.

### Phase 3 — Implementation

- **Standard library only** at runtime. Adding a runtime dependency requires a
  documented justification here and a supply-chain review.
- No secrets in the repository: credentials are env-var references
  (`api_key_env`), and the working config `xharness.toml` is gitignored.
- **Secrets at rest.** Passwords are never recoverable: accounts keep a
  PBKDF2-HMAC-SHA256 hash (600k iterations, per-account salt) in a 0600 file,
  and the LDAP backend keeps no password material at all. The only value the
  harness itself writes that must be readable again is a node's bearer token,
  and it goes to a 0600 file. Encrypting that file would move the problem
  rather than solve it: the key would have to live on the same machine, with
  the same permissions, so the protection would still be the file mode. What
  this does not cover is an attacker who already reads the harness user's
  files -- at that point the session transcripts are the bigger loss. Should
  the harness ever store a third-party credential it must replay (it does not
  today: provider keys are read from the environment or a file the operator
  owns), that value gets AES-256-GCM with an `enc:v1:` prefix before it lands.
- **One redaction path.** `redact.py` masks bearer tokens, secrets in URL query
  strings, `sk-`/`hf_`/`ghp_` key shapes and connection-string passwords.
  Access-audit details, error messages returned to the browser and the `error`
  events appended to transcripts all pass through it, so a leak has one place
  to be fixed rather than one per call site.
- **Identity trust boundaries** (1.4.0): sign-in refusals are worded
  identically whether or not the account exists; repeated failures lock the
  account for five minutes; session tokens are revoked on password change and
  on disable; SSE tickets are single-use, expire in 60 seconds and carry the
  identity that redeemed them; admin-only routes (`usage-report`,
  `security-check`, `users`, `access-audit`, node forwarding) check the
  principal, not just authentication; a user name that reaches a filesystem
  path or an LDAP DN is validated against a strict character set first.
- Input validation at boundaries: URL scheme allow-list, tool-argument JSON
  validation, session JSONL tolerant parsing, bounded outputs and timeouts.
- Every `# nosec` suppression carries a justification comment at the site and
  a corresponding entry in this document (current: `B404`/`B603`/`B607` in
  `tools/bash.py` — running commands is that tool's purpose; `B404`/`B603` in
  `tools/run_code.py` — running an approved program is that tool's purpose, fixed argv, no shell;
  `B404`/`B603` in `mcp.py` — starts the MCP command an administrator configured, no shell;
  `B310` in `mcp.py` and `mcp_oauth.py` — addresses checked by `clean_server_url` and `check_url`;
  `B105` in `mcp_oauth.py` — the OAuth field value `none` of a public client, not a password;
  `B608` in `searchindex.py` — only the number of placeholders varies, values are bound; `B404`/`B603` in `office.py` — LibreOffice run on a copy with a fixed argv, no shell, an empty profile with macros and links off, and a time limit; `B405` there — the XML goes through a reader that refuses a DTD; `B310` in
  `llm.py` — scheme validated at construction; `B404`/`B603` in `tools/security.py` —
  invoking the scanners is that tool's purpose, with fixed argv and timeouts; `B404`/`B603` in `evals.py` — `command` checks are case-author code run in a throwaway workspace; `B110` in `desktop.py` — destroying an already-closed native window on shutdown is expected and has nothing to recover; `B104`/`B105` in `desktop.py` — a fleet node is meant to be reachable and is protected by its bearer token, and `DEFAULT_TOKEN_FILE` is a file name rather than a credential; `B105` in `cli.py` and `channels.py` — `WEB_TOKEN_SECRET` and `KEY_SECRET_PATH` are the paths where compose mounts the token and the key, not their values; `B110` in `ldap.py` — the bind result is already decoded when the socket is closed, so a failing close changes nothing; `B404`/`B603`/`B310` in `scripts/report/build_usage_report.py` — the optional LibreOffice conversion uses a fixed argv and the report fetch validates its scheme; `B404`/`B603`/`B108` in `sandbox.py` — backend
  functional probes and the bwrap /tmp bind target, fixed probe argv; `B404`/`B603` in
  `tools/jobs.py` and `tools/terminal.py` — running an approved command (in the background, or in a shell
  kept open) is those tools' purpose, under the same approval and sandbox as bash; `B110` in
  `tools/jobs.py` — a failing UI listener must not take a running job down with it; `B404`/`B602`/`B603` in
  `hooks.py` — hooks are the operator's own commands from the operator's own configuration, and shell syntax is
  part of the Claude Code hook protocol (a repository can never register one); `B404`/`B603`/`B110` in `lsp.py` —
  a configured or well-known language server binary with fixed argv, and a failing shutdown of a server being
  stopped changes nothing; `B404`/`B603`/`B108` in `tools/powershell.py` — running an approved command is that tool's purpose, the command file lives in a private directory under /tmp (the only writable place in the sandbox); `B110` in `schedule.py` — a failing UI listener must not stop reminders; `B404`/`B603` in `winlow.py` — the system icacls.exe (full path, fixed argv, timeout) labels the working directory Low integrity; `B404`/`B603` in `tools/chart.py` — the SVG it just wrote is converted by rsvg-convert with a fixed argv, no shell and a timeout, the path already confined to the working directory; `B404`/`B603` in `tools/python_run.py` — running an approved Python snippet is that tool's purpose, with a fixed argv, no shell, a timeout and a memory ceiling, and secret environment variables are not passed down; `B310` in `tools/browser.py` — the camofox address is set by the operator and limited to http or https when the config is read, and page URLs must be http or https too; `B310` in `hall.py` — the joining side
  opens the host URL from an invite, checked to be http or https in `parse_invite`; `B404`/`B603` in `tools/desktop_control.py` (`tools/desktop_win.py` starts no process and has no nosec)
  and `tools/desktop_mac.py` — they run this package's own backend and fixed system tools (osascript, screencapture,
  sips, open) with a fixed argv, no shell and a timeout, and every action is approved by the person first; `B404`/`B603`/`B607` in `isolation.py` and
  `board.py` — git with a fixed argv and no shell, and the `check`/`verify` commands are approved, sandboxed and timed
  out exactly like the bash tool; `B404`/`B603`/`B607` in `superagent/github.py` — git with a fixed argv and no shell
  (clone, fetch, worktree, push), the token only in the child's environment; `B310` there — the GitHub API address is
  restricted to https when configured, and every request URL is checked to stay under it).

### Phase 4 — Verification

CI gates on every push and pull request (`.github/workflows/`):

| Gate | Tool | Workflow |
|---|---|---|
| Unit tests, 3 Python versions | pytest | `ci.yml` |
| SAST | bandit (fails on any finding) | `security.yml` |
| Dependency audit | pip-audit | `security.yml` (also weekly, scheduled) |
| Secret scan, full history | gitleaks | `security.yml` |
| Cross-account access control (anonymous, ordinary account on admin routes, IDOR) | pytest `tests/security/` | `ci.yml` |
| SBOM (source and installed environment, CycloneDX) | syft | `security.yml` |
| SBOM vulnerabilities (fail on critical) | grype | `security.yml` |
| DAST baseline (warnings fail too) | OWASP ZAP | `security.yml` |
| Dependency and Actions updates | Dependabot (weekly) | `.github/dependabot.yml` |

Protection level, data classification, incident response and the STRIDE threat model are in [SECURITY_PLAN.md](SECURITY_PLAN.md) and [THREAT_MODEL.md](THREAT_MODEL.md) (Traditional Chinese); the delivery checklists are in `手冊/資安證據/`.

A pull request that reduces coverage of a trust boundary (removing a
validation, widening a permission) must say so explicitly in its description.

### Phase 5 — Release

- Version bump in `pyproject.toml` and `xharness/__init__.py`, annotated tag.
- All CI gates green on the release commit; no suppressed findings without a
  documented justification.

### Phase 6 — Operations and response

- Vulnerabilities are reported privately per [SECURITY.md](../SECURITY.md):
  acknowledgement within 3 business days, fix or mitigation plan within 14
  days for confirmed issues.
- Security fixes land on `main` and are called out in the release notes with
  affected versions.

### Web UI

The UI runs conversations with the configured approval policy; `prompt` mode surfaces an approval card and blocks the tool for up to ten minutes waiting for a human, then denies. There is no user model: whoever can reach the port and pass the guards above is the operator. Do not expose it beyond a trusted network even with a token; put a reverse proxy with real authentication in front for anything shared.

The fleet view adds an operator brake: stopping a conversation sets the agent's stop flag (honoured before the next model call and before each remaining tool call) and denies every pending approval. An in-flight model request completes; nothing else runs after it.

Provider presets change no network posture by themselves: local presets stay on loopback, hosted presets are explicit opt-ins whose endpoints receive prompts and tool output. `xharness providers probe` only issues `GET /models` over http(s).

### Requests that carry files, images and long-running work (1.10-1.11)

- **Message bodies** may be up to 30 MB because they can carry four 5 MB images; that limit applies only after the caller is authenticated, so an anonymous request is refused before its body is read (every other route keeps 1 MB). Images must be PNG, JPEG, WebP or GIF, valid base64, and are stored by hash under `.xharness/images` in the caller's working directory; the session log records paths, not pixels.
- **`@path` mentions** resolve only to files inside the working directory (real paths compared, so `../` and symlinks out are refused), text only, size-capped.
- **Background jobs and the terminal** start under the same approval and sandbox as bash. Jobs are capped in number and run time, run in their own process group, and are killed when the conversation ends; the terminal shell is killed with it.
- **Plan mode** withdraws every mutating tool and the subagent tools from the model's list and refuses a call to them anyway; **goal mode** only re-prompts within a hard round limit.
- **Human commands** never reach the model; a bare `/word` that is not a command is answered locally, because a model handed one as a request was seen to report work it never did.
- **Ratings** are logged for the usage report and never returned to the model.
- **Hooks** (1.12) run the operator's commands with the server's privileges, so they come only from the operator's configuration (`[hooks]` tables and settings files it names); a repository the agent works on cannot register one, unlike tools that read `.claude/settings.json` from the project. Hook runs are logged; a hook may block or vouch for a tool call but cannot widen the sandbox.
- **ACP** (`xharness acp`) speaks only on the stdio of the editor that started it; approvals become the editor's permission prompts, client-provided MCP servers are refused, and the session cwd must be an absolute existing directory.
- **Reminders** fire only as ordinary requests of the conversation that set them, marked as reminders, at most 20 pending and 7 days ahead.

### Eval subsystem

Eval cases run the agent with automatic approval in a throwaway temp workspace, because a benchmark cannot pause for a human. Case files (prompts, setup files, `command` checks) are author-trusted, like test code; the model output they exercise is not. Evaluate untrusted models with the sandbox enabled, and never point a suite at a workspace you care about — the runner only ever creates and deletes its own temp directories.

## 3. Secure-usage guidance for deployers

- Interactive work: keep `approval = "prompt"`.
- Headless automation: run under a dedicated low-privilege account, in a
  container or VM, with the working directory scoped to the task.
- Point `base_url` at an endpoint you operate or trust; xHarness never
  contacts anything else.
- Treat `$XHARNESS_HOME` as sensitive; rotate provider keys through your
  normal secret-management process (they live only in env vars).
