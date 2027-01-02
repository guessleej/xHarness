# xHarness 架構

[English](architecture.md) | 中文

給貢獻者的設計說明。設定選項見[設定範例](../xharness.example.zh.toml)；本文講設計。

![xHarness 架構圖](images/xharness_architecture.png)

圖的三段對應下面的章節：入口共用同一個核心；核心是 `Context` 加上掛在它上面的一切插件；治理與稽核包住每一步。

## 核心：Context、Plugin、Harness

`xharness/context.py` 就是整個核心，約 150 行：

- **`Context`** 持有三個註冊表：具名**服務**（`provide`/`get`/`optional`）、**事件監聽**（`on`/`emit`，失敗被攔下並記錄）、以及可攔截呼叫的**中介層鏈**（`intercept`/`invoke`）。
- **`Plugin`** 是一個名字加上 `apply(ctx, config)`。任何東西要進入 context，唯一的路就是套用插件。
- **`Harness`** 依序套用插件。插件套用期間，每筆註冊的 disposer 都收進該插件的 scope；`unload(id)` 反序執行 scope，插件的貢獻剛好完整回捲。`apply` 中途拋錯的插件會立即回捲，什麼都不掛載。

沒有特權核心：模型 adapter、每個工具、session 記錄、agent 的工具接線，掛載方式與使用者插件完全相同。`presets.build_harness()` 只是預設組裝順序，不是特殊機制。

## 接縫

| 接縫 | 類型 | 契約 |
|---|---|---|
| `llm` | 服務 | `stream(messages, tools, on_delta) -> AssistantTurn`。任何符合此形狀的物件都能服務；測試就掛假的。 |
| `tools` | 服務 | `ToolRegistry`：`register`（回傳 disposer）、`list`、`get`。 |
| `session` | 服務（可選） | `SessionLog.append(event)`。不存在就是不落地；agent 用 `ctx.optional` 檢查。 |
| `llm/stream` | 中介層 | 包住每次模型呼叫。payload 是 `{"messages", "tools"}`；terminal 執行真正的請求。快取、記錄、路由、請求改寫都住在這裡。 |
| `agent/task-start`、`agent/task-end`、`plugin/loaded`、`plugin/unloaded` | 事件 | 觀測用；監聽者失敗絕不拖垮宿主。 |

## Agent 迴圈

`Agent.run(task)` 是一個直白的迴圈：附加使用者訊息、經 `llm/stream` 呼叫模型、由註冊表執行 tool calls、附加工具結果、重複直到模型不再呼叫工具或達到 `max_turns`。格式錯誤的 tool call（不明名稱、非法 JSON 參數）會變成錯誤結果回饋給模型而不是當機，讓模型能自我修正。

審批是策略不是工具邏輯：有副作用的工具動手前呼叫 `tool_ctx.approve(summary)`，其意義由 agent 決定（`auto` 通過、`prompt` 問人、`prompt` 但沒有詢問器就拒絕）。工具永遠不直接讀策略。

## Session

`SessionLog` 是 `$XHARNESS_HOME/sessions/` 底下每個 session 一個的只增不改 JSONL 檔。事件是帶 ISO 時間戳的 `message` 與 `tool-result` 記錄。`--resume` 以 `messages_from_events` 重建訊息串；損毀的行會被跳過而不是整個 session 報廢。只增不改代表當機最多丟掉正在寫的那筆事件，永遠不會改寫歷史。

## Adapter

`OpenAIAdapter` 講 OpenAI chat-completions 線上格式（`stream: true`），用標準函式庫（`urllib` + 逐行迭代）解析 SSE。tool-call 增量依 index 累積；伺服器送 `stream_options.include_usage` 時從最後一個 chunk 取得用量。憑證每次請求時才從設定檔指名的環境變數（`api_key_env`）解析，設定檔裡不放任何密鑰。

## 與DeepSeek Harness的對照

功能與操作介面以DeepSeek Harness（dsh）為對標對象。下表以dsh 0.4.1-alpha.1為準，依據是它的原始碼與發行說明；兩套沒有做過效能比較。

| | dsh | xHarness |
|---|---|---|
| 語言 | TypeScript | Python 3.11以上，執行期只用標準函式庫 |
| 規模 | 約213萬行TypeScript（含測試與產生檔） | 約3.8萬行，另有測試約1.5萬行 |
| 一次呼叫多個工具 | `run_code` | `run_code`，程式裡每個呼叫各自走審批、掛鉤與稽核 |
| 動作審批 | 手動（逐次詢問）、自動（由模型審查）、完全不問 | 相同；自動審查由模型分類、由程式裡的對照表決定，高風險一定問人 |
| 修改檔案 | `apply_patch`等 | `write`、`edit`、`apply_patch`（多檔，全部成功才寫入） |
| 雜務模型 | 各自指定 | 取名、整理、審查各自指定 |
| 找以前的交談 | 全文索引 | SQLite索引，含工具輸出；只看得到自己的 |
| MCP | 本機指令、遠端、OAuth、匯入設定、resources | 相同；OAuth登入按人分開 |
| 分支與側欄對話 | 有 | 有；側欄只有本人能開，問的內容不進主對話 |
| 重開後續跑 | 有 | 有；最多自動兩次，做過的工具不重做，沒有結果的交代模型先查證 |
| 任務時間線 | 有 | 有；每步的時間與用量 |
| 多個資料夾 | 使用者自己加 | 管理者開放、使用者勾選，由程式與沙箱一起擋 |
| 外掛 | 管理頁、市集、熱更新 | 相同；含程式的外掛要在伺服器上啟用，也收Claude Code外掛的技能與同事 |
| 常用服務 | 內建連接器 | 九個預填網址的遠端MCP；不列中國廠商的服務 |
| 交給其他代理 | Codex、Claude Code | 相同；預設關閉，每次核准 |
| 遠端機器 | SSH，遠端要安裝執行程式 | SSH，遠端只需要POSIX shell |
| SDK | TypeScript | Python |
| 工作畫面 | 左側交談清單、右側分頁 | 相同；團隊、機器、管理是編號步驟 |
| 檔案預覽 | Office、PDF、圖片、程式碼 | 相同；文件在伺服器讀成純資料，網頁不執行文件裡的任何東西 |
| 程式審閱 | GitHub、GitLab | 相同；權杖按人分開並加密，助理只擬稿，送出由本人決定 |
| 網頁終端機 | 有 | 有；預設關閉，只給管理者，不帶服務本身的環境變數 |
| 語音 | 輸入與朗讀 | 相同；接OpenAI格式的服務，可以全在地端 |
| 手機配對 | 掃碼 | 掃碼後還要在電腦上按允許；裝置可逐台登出 |
| 介面語言 | 多國語言 | 中文、英文；其他語言加一份翻譯檔 |
| 介面 | 網頁 | 網頁、命令列、桌面視窗、編輯器（ACP）、Telegram |

刻意不做的：把使用資料送回廠商的功能。地端部署不該有這條路。

## 介面語言

介面以中文寫成，`xharness/ui/en.json`放英文：`page`是頁面上的字，`server`是後端回的句子，會變的地方寫`{}`。伺服器送出頁面時就換好，回應只換系統自己的欄位；交談、檔名、人名不會被翻譯。

- 改了或加了介面上的中文，要同時補`en.json`，`tests/test_lang.py`會指出漏掉與多餘的句子。
- 加一種語言：放一份同樣結構的`<語言>.json`，在`xharness/lang.py`的`LANGUAGES`加上代號與日期格式。登入頁與選單目前是中英兩種互換，第三種語言要改成選單。

## 已知限制

- `bash` 沙箱需要後端（macOS `sandbox-exec`、Linux `bwrap`）；`auto` 模式下沒有後端時，審批策略是唯一防線。要硬保證就設 `mode = "require"`，且不要在無沙箱的主機上用 `--approve auto` 跑不受信任的任務。
- 模型可以在對話中途切換（`/model`），也可以開自動路由讓每個請求自己挑；但一個請求只會送給一個模型，不會把同一題同時問多個。
- 每個代理是同步單執行緒：一次一個模型呼叫、一個工具；多個代理（子代理、背景子代理、討論參與者）各用自己的執行緒平行跑。
- `resume` 只重放記錄裡的內容；粒度就是整則訊息。
