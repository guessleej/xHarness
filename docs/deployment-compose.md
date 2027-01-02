# Deploying with docker compose

[繁體中文](deployment-compose.zh.md)

One `compose.yaml` starts the whole set:

| Service | Port | Purpose | Started by default |
|---|---|---|---|
| `node` | 3080 (https) | Fleet node: web UI, API, phone channels | yes |
| `demo` | 3081 (https) | School demo site: its own data directory and accounts | only with `COMPOSE_PROFILES=demo` |

Both run the same image. Each has a data directory (`/data` in the container, i.e. `XHARNESS_HOME`) and a working directory (`/work`, where the agent reads and writes files and where `xharness.toml` and `AGENTS.md` are found).

Requires Docker Engine 24 or later and Compose v2 (`docker compose version`).

## What the container restricts

- **Non-root**: the account inside is `xharness`, with the UID and GID set at build time from `XHARNESS_UID` / `XHARNESS_GID`. Make them match the host account that owns the data directories and secret files (`id -u`, `id -g`) so those files can stay 0600 on the host.
- **Read-only root, all capabilities dropped, no privilege escalation**: only `/data`, `/work`, `/tmp` and the home directory are writable; home and `/tmp` are in memory and cleared on restart.
- **Sandbox**: there is no bwrap in the image, so `[sandbox] mode = "auto"` runs commands without per-command isolation. Commands cannot reach the host's other files and programs, but they can reach the mounted data and working directories and any network the container can, and conversations in one container can see each other. The security check page lists this as a warning. `mode = "require"` stops conversations from starting; where per-command isolation is required, install on the host with bwrap instead.
- **Desktop tools are off**: `[tools] desktop_control` works on macOS and Windows only; in the (Linux) container it is skipped with one line in the log.
- **The agent sees the container only**: the bash tool runs inside it, so host commands (`nvidia-smi`, `rocm-smi`, `systemctl`) and unmounted directories are not there. For an agent that manages the host itself, use a host install.
- **The browser terminal is a shell in the container**: with `[terminal] enabled = true` administrators reach the mounted data and working directories, not the host.
- **A restart signs everyone out of the web UI**: sign-in tokens live in memory, so after `docker compose up -d` replaces a container users sign in again.

## HTTPS and certificates

Both services answer on **https://** from the first start: with no certificate yet, a temporary self-signed one is made in `<data>/tls/` covering `XHARNESS_TLS_HOSTS` (set it in `.env` to the names and IPs users type) plus `localhost`. Browsers warn about it until it is replaced. Plain `http://` on the same port is redirected (308) to https; only `http://127.0.0.1:<port>/healthz` from inside the container is answered, for the healthcheck.

Replacing the certificate is done on the web page, **管理 → HTTPS與憑證**, by an administrator:

1. Confirm the addresses users type.
2. Upload an existing certificate, or generate a CSR there for the certificate vendor (the private key is made and kept, encrypted, on the server).
3. Upload: PFX/P12 (Windows exports with RC2/3DES included), PEM/CER/CRT with the key and intermediates in any order, P7B. The checks (key pair, validity, names covered, chain, key strength) are shown in plain words before anything changes.
4. Apply: new connections use it at once, no restart; if the served certificate is not the new one it is swapped back. "還原上一張" restores the previous one (10 are kept).
5. Turn on HSTS, allowed only with an imported, valid, non-self-signed certificate.

Expiry is checked hourly; at 30, 14, 7 and 1 days left (and daily once expired) a message goes to the notification channels that have 系統提醒 on, administrators see a bar at the top of the page, and the security check and the usage report list it. `/healthz` reports `tls.daysLeft`.

Back up `<data>/tls/` with the other data: `key.pem` is the private key (0600). To serve on 443, set `XHARNESS_NODE_PORT=443` (or the demo's port) in `.env`.

A model server on a private CA is connected to with verification on: paste that server's CA certificate into the model's 「對方的CA憑證」 field, or set `ca_file` on the provider in `xharness.toml`.

## Fresh install

```bash
git clone https://github.com/xCloudinfo-EnterpriseTeam/xHarness.git ~/xharness && cd ~/xharness
cp compose.env.example .env          # ports, UID; uncomment COMPOSE_PROFILES for the demo site
mkdir -p data/node work/node data/demo work/demo
(umask 077; mkdir -p secrets
 openssl rand -base64 32 > secrets/node-web-token
 openssl rand -base64 32 > secrets/node-channels.key
 openssl rand -base64 32 > secrets/demo-channels.key)
cp xharness.example.toml work/node/xharness.toml   # point it at your models
docker compose up -d --build
docker compose ps                    # STATUS should read healthy
```

Create `demo-channels.key` even without the demo site: compose checks every secret file regardless of service.

### Secrets

Every secret is a 0600 file under `./secrets`, mounted through compose secrets into `/run/secrets/` in the container, never written into `.env`, `compose.yaml` or `environment`: environment variables show up in `docker inspect` and `/proc/<pid>/environ`.

| File | Mounted at | Used for |
|---|---|---|
| `secrets/node-web-token` | `/run/secrets/xharness_web_token` | The node's bearer token (fleet hub and API clients) |
| `secrets/node-channels.key` | `/run/secrets/xharness_channels_key` | Encrypts channels and model keys set on the web pages (AES-256-GCM) |
| `secrets/demo-channels.key` | same, the demo site's own key | same |

Model API keys: write `api_key_env = "OPENAI_API_KEY"` in the config and mount the key at `/run/secrets/openai_api_key` (the variable name in lower case); the file is read first. Keys added on the web "Models" page are encrypted with the channels key and kept in the data directory.

### Models on the same host

`127.0.0.1` inside the container is the container. For models, the browser service (camofox) and anything else on the host, write `http://host.docker.internal:<port>` in the config, and make that service listen on `0.0.0.0` or a host interface; one bound to `127.0.0.1` only is unreachable. With a host firewall on, allow the Docker network to those ports.

### Reaching other machines over SSH

The image contains `ssh`. Put a key made for this site in `./secrets/ssh/` (owned by `XHARNESS_UID`, private key 0600), add `./secrets/ssh:/home/xharness/.ssh:ro` to `volumes` in `compose.override.yaml`, add the public key on the far machine, then register the machine under Administration. Host keys are kept in `known_hosts` in the data directory. Codex and Claude Code are not part of the image, so they show as not installed in a compose deployment.

### Site-specific mounts and secrets

Extra secrets and directories to mount (an MCP server's code, say) go in `compose.override.yaml` next to `compose.yaml`, which compose merges automatically. It is listed in `.gitignore` with `.env`, `secrets/`, `data/` and `work/`, so updates never overwrite it. Example:

```yaml
services:
  node:
    volumes:
      - /home/xcloud/xharness-mcp:/opt/mcp:ro
    secrets:
      - source: telegram_token
        target: telegram_token
      - source: mcp_env
        target: mcp_env
secrets:
  telegram_token:
    file: ./secrets/telegram-token
  mcp_env:
    file: ./secrets/mcp.env
```

In the config, set `[channels.telegram] token_file = "/run/secrets/telegram_token"`, and give the MCP server `command = "python"` with paths under `/opt/mcp/`. An MCP server that relies on packages in a host venv can get them through `env = { PYTHONPATH = "/opt/mcp/venv/lib/python3.12/site-packages" }` (only when host and image are both Python 3.12).

## Updating

```bash
cd ~/xharness                         # or ~/xharness-compose after a move from systemd
git pull                              # or rsync the new code in, excluding .env, secrets, data, work, compose.override.yaml
docker compose up -d --build
docker compose ps
```

## Moving from the systemd service

The example is an install with the program and venv in `~/xharness`, data in `~/.xharness`, the working directory `~/xharness-node` and the systemd user service `xharness-node`; the demo site is the same with `~/.xharness-demo`, `~/xharness-demo-work` and `xharness-demo`. The new version goes in a separate folder, `~/xharness-compose`, leaving the old program and venv untouched for rollback; the data and working directories are mounted where they are, nothing is moved.

1. **Compare the machine against its release**: anything changed on the machine but never committed has to go into the repo before the move.
   ```bash
   mkdir -p /tmp/xh-orig && git archive v2.0.0 | tar -x -C /tmp/xh-orig    # inside a clone of the repo
   diff -rq --exclude=.venv --exclude=__pycache__ --exclude='*.egg-info' /tmp/xh-orig ~/xharness
   ```
2. **Back up**:
   ```bash
   D=$(date +%Y%m%d)
   tar -czf ~/xharness-data-$D.tgz -C ~ .xharness xharness-node     # data and working directory
   systemctl --user cat xharness-node > ~/xharness-backup-$D.service
   ```
3. **Code and settings**: unpack the new version into `~/xharness-compose` (`git archive` or a clone). Write `.env` from `compose.env.example` with `XHARNESS_NODE_HOME=/home/xcloud/.xharness` and `XHARNESS_NODE_WORK=/home/xcloud/xharness-node`.
4. **Secrets become mounted files**:
   ```bash
   (umask 077; mkdir -p ~/xharness-compose/secrets)
   cp ~/.xharness/node-token ~/xharness-compose/secrets/node-web-token
   cp ~/.xharness/channels.key ~/xharness-compose/secrets/node-channels.key  # if missing, make a new one with openssl
   ```
   Keep the existing channels key: with a new one, channels and model keys saved on the web pages no longer decrypt.
5. **Edit the config** (save a copy first, e.g. `config.toml.bak-compose`): replace `127.0.0.1` / `localhost` with `host.docker.internal`; change paths into the home directory (`token_file = "~/..."`, hooks, MCP) to paths inside the container or `/run/secrets/...`; add `[fleet] name` if it is missing, or the node is named after the container ID.
6. **Stop the service, start the containers**:
   ```bash
   systemctl --user stop xharness-node
   cd ~/xharness-compose && docker compose up -d --build
   systemctl --user disable xharness-node
   ```
7. **Verify**:
   ```bash
   docker compose ps                                      # healthy
   curl -s http://127.0.0.1:3080/healthz                  # {"status": "ok", "tls": {...}}
   curl -s -H "Authorization: Bearer $(cat secrets/node-web-token)" -H "X-Requested-With: xharness" \
        --cacert data/node/tls/cert.pem https://127.0.0.1:3080/api/meta                    # right version and model
   docker compose exec node xharness providers probe      # every model ok
   docker compose logs --tail 50 node
   ```
   Then sign in from a browser, run a tool in a conversation and open the security check page; with a phone channel, send it a message and check the reply; on the fleet hub, `xharness fleet` lists the node.
8. **Roll back**:
   ```bash
   cd ~/xharness-compose && docker compose down
   cp ~/.xharness/config.toml.bak-compose ~/.xharness/config.toml     # the copy from step 5, with the original addresses
   systemctl --user enable --now xharness-node
   ```
   Containers and the old service share the same data directory, so after a rollback the data is as the container left it; unpack `xharness-data-<date>.tgz` only if the data itself is damaged.

Once it has run stably, remove the old systemd unit file and the old program folder `~/xharness`.
