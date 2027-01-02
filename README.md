# xHarness

中文 | [English](README.en.md)

[![CI](https://github.com/xCloudinfo-EnterpriseTeam/xHarness/actions/workflows/ci.yml/badge.svg)](https://github.com/xCloudinfo-EnterpriseTeam/xHarness/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-red.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)

云碩科技（xCloudinfo）開發的插件式 AI agent harness：**治理優先、零執行期相依**，接任何 OpenAI 相容端點，資料不離開你的機房。約 17,500 行 Python、519 個測試。

## 三步上手

![三步上手](docs/images/xharness_quickstart.png)

```sh
git clone https://github.com/xCloudinfo-EnterpriseTeam/xHarness.git && cd xHarness
python3 -m venv .venv && ./.venv/bin/pip install -e .
XHARNESS_BASE_URL=http://localhost:8080/v1 XHARNESS_MODEL=your-model ./.venv/bin/xharness web
```

## 架構

![xHarness 架構圖](docs/images/xharness_architecture.png)

五種入口共用同一個核心與同一套審批；核心只有約 150 行的 `Context`，其餘全是插件；每一步都被攔得下來、查得到。

## 怎麼用

![xHarness 使用者操作流程圖](docs/images/xharness_user_flow.png)

## 一次工具呼叫怎麼走

![一次工具呼叫](docs/images/xharness_toolcall.png)

## 多代理

![多代理](docs/images/xharness_agents.png)

## 調度台與規則

一位同仁帶好幾個群組做事：群組裡組長拆工作、派給組員同時進行，同仁在「調度台」看每件工作的進度，只回答組員拿不定主意的判斷。回答時勾「記成規則」，之後組員照規則辦、不再問；「規則與經驗」頁列出每條規則從哪次判斷來、用了幾次，可修改、停用，改動都寫稽核。

## 工作畫面

左邊列出交談，中間對話，右邊用到才開分頁：預覽Word、Excel、PowerPoint與PDF，看改了哪些檔案，看每一步花的時間。「程式審閱」集中GitHub與GitLab上等你審的變更，助理可以先看過並擬好留言。還可以用說的交代工作、把回覆唸出來、掃碼換到手機上繼續。介面有中文與英文。

## 自動路由

![自動路由](docs/images/xharness_routing.png)

## 多節點艦隊

![多節點艦隊](docs/images/xharness_fleet.png)

## 服務使用報告

![服務使用報告](docs/images/xharness_report.png)

## 通知頻道

任務完成、失敗或等人核准時，發訊息到 Telegram、LINE 或 Microsoft Teams。管理者在網頁「管理 > 通知頻道」新增，頁面上有每一種的取得步驟，存檔時會先向該服務驗證金鑰，再以 AES-256-GCM 加密保存（需要 `pip install 'xharness[secure]'`）。

- **Telegram** 是雙向的：授權的人可以在手機上下指令，網頁上的任務需要核准時也會收到「允許／拒絕」按鈕。新人先傳一句話給機器人，管理者在頁面上按「授權」。
- **LINE、Teams** 只通知。要能回話得有對外的 HTTPS 網址，內網節點沒有。預設不附回覆內容，只送標題與網頁連結；要附內容得逐一勾選，機密防護檢查頁會列出有勾的頻道。
- 每個頻道各自選要通知的事件，「任務完成」可設最短秒數，太快做完的不打擾。

## 常駐代理

節點上常駐一個代理（`[superagent] enabled = true`）。它自己聽 GitHub 存放庫與 Telegram 群組的事件，接下的工作交給各自隔離的工作代理去做，結果回到原本的話題或 PR；人只在要決定、要驗收時被叫。設計參考 DeepSeek 公開的 Super-agent 原型（MIT），保留 xHarness 的審批、沙箱與稽核。

- **誰能叫它由程式決定**：名單上的人點名代理，就是明確的要求。沒點名的訊息要符合團隊寫的主動規則，而且預設只「觀察」，記下本來會接的事供人核對。接單時把授權寫死在工單上，訊息內容改不了它。
- **主會話只分派，工作代理各做各的**：每張工單一個 git worktree。同一個 PR 或話題後續的訊息、CI 結果與審查留言，直接送給該工單的工作代理，不必再經過主會話。
- **PR 由系統代開**：工作代理拿不到 GitHub 權杖。系統先跑團隊的檢查指令，通過才推分支、開 PR；改了程式卻沒開 PR，不能回報完成。
- **對外寫入預設每一則都要核准**，在網頁或 Telegram 按。群組回覆上限 100 字。
- 網頁「常駐代理」頁上方是設定步驟，下面依序是待處理、工單、事件（每則訊息去了哪裡）與設定；看門狗在代理之外盯著卡住或繞圈的工作。

## 對話操作

- **分支**：每則回覆下面的「從這裡分支」，或輸入`/branch`。
- **側欄對話**：「檢視」的第一頁，或輸入`/side 問題`。側欄知道主對話說過的事，問的內容不會進到主對話。
- **重開後接著做**：服務重新啟動時自動接續做到一半的工作，最多兩次。`[sessions] auto_resume = false`可以關掉，改由人按「接著做」。
- **時間線**：「檢視」的第二頁，每一步的時間與token用量，以及待辦清單。
- **多個資料夾**：管理者在「管理 > 開放資料夾」登記（或寫在設定檔的`[[folders]]`），同仁在輸入框下面勾選；輸入`@名稱/`可以直接挑裡面的檔案。

- **其他機器**：管理者在「管理 > 連上其他機器」登記（或寫在設定檔的`[[machines]]`），同仁在輸入框下面勾選，助理就能用SSH在那台機器看檔案、改檔案、執行指令。用執行xHarness的帳號的SSH金鑰登入，第一次要先比對主機金鑰。

## 外掛

外掛是一個資料夾：`plugin.toml`寫代號與版本，`skills/`放技能，`agents/`放同事，`entry`指到要載入的Python程式。Claude Code的外掛也收，取用裡面的技能與同事。

- **網頁**：「管理 > 加裝外掛」。上傳zip或從市集安裝，看過內容再啟用；開著的交談從下一個請求開始套用。
- **命令列**：`xharness plugin list`、`install`、`enable`、`disable`、`remove`。含程式的外掛權限跟xHarness一樣大，要在伺服器上執行`enable`；想讓網頁也能啟用，設`[plugin_store] web_code = true`。
- **做自己的市集**：`xharness plugin pack 資料夾 --into 輸出資料夾`產生zip與`index.json`，放到內部網站，再把網址加進「市集」。

同一頁的「外部代理」可以把一件事交給伺服器上裝好並登入的Codex或Claude Code。預設關閉；內容會送到該公司的雲端服務。

## 在自己的程式裡使用（Python SDK）

```python
from xharness.sdk import XHarness

with XHarness("/srv/app", approve=lambda what: what.startswith("write")) as agent:
    done = agent.run("把README的安裝步驟補齊")
    print(done.text, done.session_id)
```

沒有給`approve`時，需要核准的動作一律拒絕。`run(..., session_id=)`接續以前的交談，`timeout=`限制時間。

## 接上外部工具（MCP）

GitHub、Notion這類系統的MCP伺服器可以接進來，工具名稱是`mcp__代號__工具`，有副作用的照樣走審批。

- **網頁**：「團隊」的「接外部工具」。常用服務按「加入」就好，其他的由管理者貼網址，也可以匯入Claude、Codex、Cursor設定過的；要登入的伺服器由每個人各自登入，做的事記在本人名下。
- **命令列**：`xharness mcp add 代號 https://…/mcp`、`list`、`test`、`login`、`logout`、`import`、`enable`、`disable`、`remove`。要在本機啟動指令的伺服器只能從這裡或設定檔加入。

公司以外的伺服器一律要https；金鑰與登入權杖加密存放，不會再顯示。新開的交談才會用到剛接好的工具。

## 把工具開給其他 agent（MCP）

`xharness mcp-serve` 以 stdio 的 MCP 伺服器提供瀏覽器、`python_run` 與桌面操作工具，Claude Code 等 MCP 用戶端可以直接呼叫。一般動作由用戶端自己的核准把關；送出、付款這類動作與桌面操作，會用 MCP 的 elicitation 再問一次人，用戶端不支援就拒絕。`[mcp_serve] tools = [...]` 可改要提供哪些工具。

```bash
claude mcp add xharness -- xharness mcp-serve
```

## 接受其他代理平台交辦（A2A）

`xharness a2a-serve` 以 A2A 0.3 協定接受其他代理平台的工作：代理名片在 `/.well-known/agent-card.json`，要 Bearer 權杖（`$XHARNESS_HOME/a2a-token`）。需要核准時任務會停在 `input-required`，回「允許」才繼續；要人親自做的動作（桌面、送出表單）在這裡一律不給。只聽本機，要從別台連請放在 TLS 前端後面。

## 內建工具

| 類別 | 工具 |
|---|---|
| 檔案與指令 | `read` `write` `edit` `apply_patch`（一次改多個檔，全部成功才寫入）`glob` `grep` `bash` `python_run`（算數字用程式算，不帶機密環境變數）`chart`（長條、橫條、折線圖，公司色盤）`terminal` `powershell` `job_*` |
| 代理 | `subagent` `subagent_batch` `ralph` `workflow`（皆可 `isolate` 獨立工作區＋`check` 整合閘門）`discussion` `list_agents` `send_message` `report` |
| 任務板（`[board]`） | `board_list` `board_add` `board_claim` `board_heartbeat` `board_release` `board_note` `board_notes` |
| 記憶與對話 | `memory_*` `session_search` `session_read` `todo_write` `skill` `schedule_*` |
| 與人互動 | `ask_user` `goal_done` |
| 程式碼 | `lsp` `security_scan` |
| 設定後才有 | `web_search` `image_search` `browser_open` `browser_view` `browser_click` `browser_type` `browser_press` `browser_scroll` `browser_tabs`（在背景瀏覽器裡點、填、送出；送出、付款、登入、刪除、下載一律先問人）`webfetch` `desktop_look` `desktop_act`（操作這台電腦，macOS 與 Windows，每次都問人）`run_code`（寫一支程式一次呼叫多個工具）與 MCP 工具 |

## 更多

[設定範例（含全部選項與註解）](xharness.example.zh.toml) · [架構說明](docs/architecture.zh.md) · [學校部署指南](docs/deployment-school.zh.md) · [docker compose部署](docs/deployment-compose.zh.md) · [資安開發流程](docs/ssdlc.zh.md) · [安全政策](SECURITY.zh.md) · [更新紀錄](CHANGELOG.md) · MIT 授權
