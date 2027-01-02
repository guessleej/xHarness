# 以docker compose部署

[English](deployment-compose.md)

一份`compose.yaml`拉起整組服務：

| 服務 | 埠 | 用途 | 預設啟動 |
|---|---|---|---|
| `node` | 3080 (https) | 機群節點：網頁介面、API、手機通道 | 是 |
| `demo` | 3081 (https) | 學校展示站：另一份資料目錄、另一組帳號 | 設`COMPOSE_PROFILES=demo`才啟動 |

兩個服務用同一個映像，各自有資料目錄（容器內的`/data`，即`XHARNESS_HOME`）與工作目錄（`/work`，代理在這裡讀寫檔案、找`xharness.toml`與`AGENTS.md`）。

需要Docker Engine 24以上與Compose v2（`docker compose version`）。

## 容器裡有什麼限制

- **非root執行**：容器內帳號`xharness`，UID與GID在建置時由`XHARNESS_UID`／`XHARNESS_GID`決定，要等於主機上擁有資料目錄與機密檔的帳號（`id -u`、`id -g`），主機上的檔案才能維持0600。
- **唯讀根目錄、拿掉全部capability、禁止提權**：只有`/data`、`/work`、`/tmp`與家目錄可寫，家目錄與`/tmp`是記憶體檔案系統，重啟就清空。
- **沙箱**：容器內沒有bwrap，`[sandbox] mode = "auto"`會退回不逐指令隔離。指令碰不到主機的其他檔案與程式，但碰得到掛進來的資料目錄、工作目錄與容器連得到的網路，同一個容器裡的對話彼此看得到。機密防護檢查頁會照實列成「待改善」。設`mode = "require"`會讓對話建不起來；需要逐指令隔離的環境請改用主機安裝並裝bwrap。
- **桌面操作工具停用**：`[tools] desktop_control`只在macOS與Windows有效，容器（Linux）裡會略過並在記錄印出一行說明。
- **代理只看得到容器**：bash工具在容器裡執行，主機上的指令（`nvidia-smi`、`rocm-smi`、`systemctl`）與沒有掛進來的目錄都不在。要代理直接管這台主機，請用主機安裝。
- **網頁終端機開的是容器**：`[terminal] enabled = true`打開後，管理者在網頁上用的是容器裡的shell，碰得到掛進來的資料與工作目錄，碰不到主機。
- **重啟會讓網頁登入失效**：登入權杖放在記憶體，`docker compose up -d`換新容器後，使用者要重新登入。

## HTTPS與憑證

兩個服務第一次啟動就是**https://**：還沒有憑證時，會在`<資料目錄>/tls/`產一張暫用自簽，涵蓋`XHARNESS_TLS_HOSTS`（在`.env`填使用者會打的主機名稱與IP）和`localhost`；換成正式憑證之前，瀏覽器會出現警告。同一個埠收到`http://`會以308轉到https；只有容器內的`http://127.0.0.1:<埠>/healthz`直接回應，給健康檢查用。

換憑證由管理者在網頁上做，**管理 → HTTPS與憑證**：

1. 確認使用者會打的網址。
2. 已有憑證就直接上傳；沒有就在這裡產生CSR交給憑證廠商（私鑰在伺服器上產生，加密保存）。
3. 上傳：PFX／P12（含Windows匯出的RC2／3DES舊式加密）、PEM／CER／CRT加私鑰與中繼憑證（順序不拘）、P7B。套用前先逐項檢查並用白話說明：私鑰成不成對、效期、網址涵蓋、憑證鏈、金鑰強度。
4. 套用：新連線立即使用，不必重新啟動；實際送出的不是新憑證就自動換回。「還原上一張」可換回前一張（保留10張）。
5. 開啟HSTS：只有已匯入、效期內、非自簽的憑證才能開。

每小時檢查一次到期日：剩30、14、7、1天（過期後每天）發給有勾「系統提醒」的通知頻道，管理者在頁面頂端看得到提醒條，機密防護檢查與服務使用報告也會列出；`/healthz`回傳`tls.daysLeft`。

`<資料目錄>/tls/`要跟其他資料一起備份，`key.pem`是私鑰（0600）。要用443，在`.env`把`XHARNESS_NODE_PORT`（或展示站的埠）設成443。

模型伺服器用自建CA時，照樣驗證對方：把對方的CA憑證貼到模型的「對方的CA憑證」欄位，或在`xharness.toml`的provider設`ca_file`。

## 全新安裝

```bash
git clone https://github.com/xCloudinfo-EnterpriseTeam/xHarness.git ~/xharness && cd ~/xharness
cp compose.env.example .env          # 依需要改埠、UID，要展示站就取消COMPOSE_PROFILES那行的註解
mkdir -p data/node work/node data/demo work/demo
(umask 077; mkdir -p secrets
 openssl rand -base64 32 > secrets/node-web-token
 openssl rand -base64 32 > secrets/node-channels.key
 openssl rand -base64 32 > secrets/demo-channels.key)
cp xharness.example.zh.toml work/node/xharness.toml   # 改成自己的模型位址
docker compose up -d --build
docker compose ps                    # STATUS要是healthy
```

`demo-channels.key`沒有啟用展示站時也要建立，compose檢查機密檔時不分服務。

### 機密

機密一律放`./secrets`底下0600的檔案，經compose secrets掛到容器的`/run/secrets/`，不寫進`.env`、`compose.yaml`或`environment`：環境變數會出現在`docker inspect`與`/proc/<pid>/environ`。

| 檔案 | 掛到 | 用途 |
|---|---|---|
| `secrets/node-web-token` | `/run/secrets/xharness_web_token` | 節點的Bearer權杖（機群hub與API用戶端） |
| `secrets/node-channels.key` | `/run/secrets/xharness_channels_key` | 加密網頁上設定的通知頻道與模型金鑰（AES-256-GCM） |
| `secrets/demo-channels.key` | 同上，展示站自己的一把 | 同上 |

模型API金鑰：設定檔寫`api_key_env = "OPENAI_API_KEY"`，金鑰檔掛到`/run/secrets/openai_api_key`（變數名稱轉小寫），程式會先讀檔案。也可以直接在網頁「模型」頁加入，金鑰以頻道金鑰加密存在資料目錄。

### 連同一台主機上的模型

容器裡的`127.0.0.1`是容器自己。主機上的模型、瀏覽器服務（camofox）等，設定檔改寫`http://host.docker.internal:<埠>`，而且那個服務要聽在`0.0.0.0`或主機網卡上，只聽`127.0.0.1`的連不到。主機開了防火牆時，要放行Docker網段連到那些埠。

### 用SSH連其他機器

映像裡有`ssh`。把這個站點專用的金鑰放在`./secrets/ssh/`（擁有者跟`XHARNESS_UID`相同、私鑰0600），在`compose.override.yaml`的`volumes`加一行`./secrets/ssh:/home/xharness/.ssh:ro`，公鑰加進對方機器，再到「管理 > 連上其他機器」登記。主機金鑰存在資料目錄的`known_hosts`。Codex與Claude Code沒有包在映像裡，用compose部署時「外部代理」會顯示沒有安裝。

### 站點自己的掛載與機密

多出來的機密、要掛進容器的目錄（例如MCP伺服器的程式），寫在同一個資料夾的`compose.override.yaml`，compose會自動合併；這個檔案與`.env`、`secrets/`、`data/`、`work/`都在`.gitignore`裡，不會被更新程式蓋掉。範例：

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

設定檔裡對應改成`[channels.telegram] token_file = "/run/secrets/telegram_token"`，MCP伺服器的`command`改用容器內的`python`、路徑改成`/opt/mcp/...`。MCP伺服器若靠主機venv裡的套件，用`env = { PYTHONPATH = "/opt/mcp/venv/lib/python3.12/site-packages" }`帶進去（主機與映像都是Python 3.12才行）。

## 更新版本

```bash
cd ~/xharness                         # 或從systemd搬過來的~/xharness-compose
git pull                              # 或把新版程式rsync進來，排除.env、secrets、data、work、compose.override.yaml
docker compose up -d --build
docker compose ps
```

## 從systemd服務搬過來

以原本`~/xharness`（程式與venv）、`~/.xharness`（資料）、`~/xharness-node`（工作目錄）、systemd user服務`xharness-node`的安裝為例；展示站同理（`~/.xharness-demo`、`~/xharness-demo-work`、`xharness-demo`）。新版程式放在另一個資料夾`~/xharness-compose`，舊的程式與venv原封不動留著回退用；資料目錄與工作目錄原地掛進容器，不搬檔案。

1. **比對機器上的修改**：把機器上正在跑的程式與它對應的發行版本比一次，有直接改在機器上、沒進repo的修改，先補進repo再搬。
   ```bash
   mkdir -p /tmp/xh-orig && git archive v2.0.0 | tar -x -C /tmp/xh-orig    # 在repo的clone裡執行
   diff -rq --exclude=.venv --exclude=__pycache__ --exclude='*.egg-info' /tmp/xh-orig ~/xharness
   ```
2. **備份**：
   ```bash
   D=$(date +%Y%m%d)
   tar -czf ~/xharness-data-$D.tgz -C ~ .xharness xharness-node     # 資料與工作目錄
   systemctl --user cat xharness-node > ~/xharness-backup-$D.service
   ```
3. **放程式與設定**：新版程式解到`~/xharness-compose`（`git archive`或clone）。`.env`照`compose.env.example`寫，`XHARNESS_NODE_HOME=/home/xcloud/.xharness`、`XHARNESS_NODE_WORK=/home/xcloud/xharness-node`。
4. **機密改成檔案掛載**：
   ```bash
   (umask 077; mkdir -p ~/xharness-compose/secrets)
   cp ~/.xharness/node-token ~/xharness-compose/secrets/node-web-token
   cp ~/.xharness/channels.key ~/xharness-compose/secrets/node-channels.key  # 沒有這個檔就用openssl產一把新的
   ```
   頻道金鑰一定要沿用舊的那一把，否則網頁上存過的頻道與模型金鑰解不開。
5. **改設定檔**：設定檔裡的`127.0.0.1`／`localhost`改成`host.docker.internal`；指到家目錄的路徑（`token_file = "~/..."`、hooks、MCP）改成容器內的路徑或`/run/secrets/...`；`[fleet] name`沒寫的要補上，否則節點名稱會變成容器ID。改之前先另存一份（例如`config.toml.bak-compose`）。
6. **停舊服務、起容器**：
   ```bash
   systemctl --user stop xharness-node
   cd ~/xharness-compose && docker compose up -d --build
   systemctl --user disable xharness-node
   ```
7. **驗證**：
   ```bash
   docker compose ps                                      # healthy
   curl -s http://127.0.0.1:3080/healthz                  # {"status": "ok", "tls": {...}}
   curl -s -H "Authorization: Bearer $(cat secrets/node-web-token)" -H "X-Requested-With: xharness" \
        --cacert data/node/tls/cert.pem https://127.0.0.1:3080/api/meta                    # 版本、模型正確
   docker compose exec node xharness providers probe      # 每個模型都是ok
   docker compose logs --tail 50 node
   ```
   再用瀏覽器登入、開一段對話跑一次工具、看機密防護檢查頁；有手機通道的，從手機傳一則訊息確認有回應；機群hub上`xharness fleet`看得到這個節點。
8. **回退**：
   ```bash
   cd ~/xharness-compose && docker compose down
   cp ~/.xharness/config.toml.bak-compose ~/.xharness/config.toml     # 第5步另存的設定檔，換回原本的位址
   systemctl --user enable --now xharness-node
   ```
   容器與舊服務用的是同一份資料目錄，回退後資料是容器停下那一刻的狀態，不會遺失；只有資料本身壞掉才需要解開`xharness-data-<日期>.tgz`。

確認穩定後，再刪掉舊的systemd單元檔與舊程式資料夾`~/xharness`。
