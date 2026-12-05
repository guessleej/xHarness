# xHarness OWASP ASVS 5.0 Level 2檢核表

> 版本：v1.0　日期：115年12月5日　依據：[SECURITY_PLAN](../../docs/SECURITY_PLAN.md) v1.0（防護等級中、ASVS L2）
> 每條三選一：符合（附證據）、不適用（附理由）、待補（附期限）。部分做到的寫「部分」並說明差距與期限。
> 證據中的測試都在CI每次執行；`tests/security/`指`tests/security/test_access_control.py`。

## V1編碼與架構

| 條 | 要求 | 做法 | 證據 | 狀態 |
|---|---|---|---|---|
| 1.1 | 有威脅模型並隨變更更新 | STRIDE威脅模型；動到信任邊界的PR同步更新 | `docs/THREAT_MODEL.md`、`docs/ssdlc.zh.md` | 符合 |
| 1.2 | 元件與依賴有清單 | syft產CycloneDX SBOM，原始碼與安裝後環境各一 | CI artifact `sbom-cyclonedx-<commit>` | 符合 |
| 1.3 | 安全控制集中實作 | 身分判定集中在`_guard`；管理權限集中在`_admin_only`；加密集中在`channels.encrypt`；遮罩集中在`redact.scrub` | `xharness/web.py`、`xharness/channels.py`、`xharness/redact.py` | 符合 |
| 1.4 | 不信任用戶端送來的身分 | 帳號與角色只來自權杖對應的帳號檔與設定檔 | `tests/security/`的`test_an_ordinary_account_cannot_reach_administrator_surfaces` | 符合 |

## V2驗證與V5輸入處理

| 條 | 要求 | 做法 | 證據 | 狀態 |
|---|---|---|---|---|
| 2.1 | 伺服端正向驗證 | 帳號名稱、角色、模型名稱、session id、檔名以正規表示式白名單驗證；數值欄位有上下限 | `xharness/identity.py`、`xharness/modelstore.py`、`xharness/session.py`、`xharness/workspace.py` | 符合 |
| 2.2 | JSON驗型別與長度 | body上限1 MB（訊息30 MB且須先登入）；非物件一律當空物件；文字欄位截斷 | `xharness/web.py`的`_body` | 符合 |
| 2.3 | 禁止整包寫入 | 管理動作逐欄取值，角色只接受設定中存在的名稱 | `xharness/web.py`的`_manage_user`、`_manage_model` | 符合 |
| 5.1 | 參數化查詢 | 唯一的SQL是任務看板的SQLite，全部用`?`佔位 | `xharness/board.py` | 符合 |
| 5.2 | 作業系統命令不接使用者輸入 | 系統自己呼叫的子行程argv固定、不經shell；bash工具執行模型選的指令屬設計本職，以審批與沙箱把關 | `docs/ssdlc.zh.md`的`# nosec`登錄；bandit 0筆 | 符合 |
| 5.3 | 路徑穿越防護 | 比對實際路徑，擋`../`與指向外面的符號連結 | `tests/security/`的`test_another_persons_files_cannot_be_listed_or_deleted`、`test_another_persons_transcript_cannot_be_read_searched_or_resumed` | 符合 |
| 5.4 | SSRF防護 | 模型網址只收http與https且只有管理者能設；`webfetch`工具預設關閉，開啟後可讀內網網頁屬設計用途（代理在機關內網查資料），需要時以沙箱斷網 | `tests/test_llm.py`、`xharness/tools/webfetch.py` | 符合（`webfetch`為接受的設計風險，寫在`docs/ssdlc.zh.md`） |

## V3網頁前端

| 條 | 要求 | 做法 | 證據 | 狀態 |
|---|---|---|---|---|
| 3.1 | 防XSS的輸出編碼 | 介面以DOM節點組出內容，模型與使用者文字一律當文字放入，不經HTML解析 | `xharness/web.py`的`md()`、`h()` | 符合 |
| 3.2 | CSP | 頁面：`default-src 'self'`、`connect-src 'self'`、`frame-ancestors 'none'`、`base-uri 'none'`、`form-action 'self'`，腳本與樣式仍為`'unsafe-inline'`；頁面以外的回應（API、錯誤）一律`default-src 'none'` | `xharness/web.py`的`PAGE_CSP`、`API_CSP`；`tests/security/test_access_control.py::test_every_response_carries_the_browser_hardening` | 部分：改nonce或拆出靜態檔，116年6月30日（威脅模型缺口第4項） |
| 3.3 | Cookie旗標；弱點掃描器能維持登入 | 登入另發登入cookie：`HttpOnly; SameSite=Strict; Path=/`，`X-Forwarded-Proto: https`時加`Secure`，不設效期；標頭優先、沒有標頭才認cookie；只靠cookie的POST必須帶本站`Origin`；登出撤銷權杖並刪cookie | `tests/security/test_access_control.py`（登入cookie四項） | 符合 |
| 3.4 | 防點擊劫持 | `frame-ancestors 'none'`＋`X-Frame-Options: DENY`，所有回應都帶 | `tests/security/`的`test_every_response_carries_the_browser_hardening` | 符合 |
| 3.5 | CORS與跨站請求 | 不送任何CORS標頭；POST必須帶`X-XHarness-Client`自訂標頭 | `tests/test_web.py::test_csrf_and_host_guards` | 符合 |
| 3.6 | 機密不進網址 | 權杖只走標頭；SSE用60秒一次性票證 | `audit-secrets.sh`結果（本資料夾`機密稽核結果.txt`） | 符合 |

## V6認證

| 條 | 要求 | 做法 | 證據 | 狀態 |
|---|---|---|---|---|
| 6.1 | 自管密碼的強度與雜湊 | PBKDF2-HMAC-SHA256、600,000輪、每人獨立鹽；最短8字元；不設組成規則 | `tests/test_identity.py` | 部分：最短長度改為12字元並擋常見外洩密碼，116年3月31日；學校部署建議改用LDAP沿用AD密碼政策 |
| 6.2 | 登入失敗節流 | 同一帳號連續失敗5次鎖5分鐘 | `tests/test_identity.py::test_lockout_after_repeated_failures` | 符合 |
| 6.3 | MFA | 本機帳號無MFA；LDAP帳號沿用學校AD的條件式存取 | `docs/SECURITY_PLAN.md`第4節 | 部分：政府與學校部署建議接LDAP；本機帳號TOTP列入116年規劃 |
| 6.4 | OAuth／OIDC | 系統不使用OAuth | `docs/SECURITY_PLAN.md`第4.3節 | 不適用 |
| 6.5 | 失敗訊息不區分帳號存在與否 | 帳號不存在與密碼錯誤回同一句話 | `tests/test_identity.py::test_unknown_user_refused_the_same_way`、`tests/test_e2e_report.py::test_bad_password_gives_nothing_away` | 符合 |
| 6.6 | 服務對服務認證 | A2A、艦隊節點、討論廳各自用權杖，存放在0600檔案或以檔案掛載；比對用constant-time | `tests/test_a2a.py`、`tests/test_fleet.py`、`tests/test_hall.py` | 符合 |

## V7會話管理

| 條 | 要求 | 做法 | 證據 | 狀態 |
|---|---|---|---|---|
| 7.1 | 會話有效期 | 權杖預設12小時（`session_hours`可調短）；不發長效refresh權杖 | `tests/test_identity.py::test_token_expiry` | 符合：權杖存在伺服端、可立即撤銷，與短效JWT等效 |
| 7.2 | 登出使權杖失效 | 登出即從伺服端刪除 | `tests/security/`的`test_a_forged_or_revoked_token_is_anonymous` | 符合 |
| 7.3 | 權限變更即時生效 | 改密碼、停用帳號即撤銷該人所有權杖；角色每次請求重新讀取 | `tests/test_identity.py::test_disable_keeps_history_and_kills_sessions`、`test_password_change_revokes_sessions` | 符合 |
| 7.4 | 權杖不放在XSS可讀的地方 | 登入cookie為HttpOnly，頁面腳本讀不到；網頁仍另存一份權杖在localStorage供`Authorization`標頭使用；以DOM組畫面、不解析HTML降低XSS機會 | `xharness/web.py` | 部分：網頁改為只靠cookie、移除localStorage副本，116年3月31日（威脅模型缺口第3項） |

## V8授權

| 條 | 要求 | 做法 | 證據 | 狀態 |
|---|---|---|---|---|
| 8.1 | 每個端點伺服端驗權、預設拒絕 | 全域登入閘門，除了`/api/login`與討論廳自己的憑證一律先驗身分 | `tests/security/`的`test_every_api_route_refuses_the_anonymous`（25條GET、13條POST） | 符合 |
| 8.2 | 物件層授權（防IDOR） | 對話依擁有者比對、紀錄與檔案在各帳號目錄；他人的一律404 | `tests/security/`的三項跨帳號測試 | 部分：代理記憶在開帳號後仍為全機共用，116年1月31日改為每人一份（威脅模型缺口第1項） |
| 8.3 | 管理端點只有管理者 | 帳號、頻道、模型、常駐代理、稽核、使用報告、機密防護檢查、`/api/notify`、節點操控逐一檢查 | `tests/security/`的`test_an_ordinary_account_cannot_reach_administrator_surfaces` | 符合 |
| 8.4 | 前端隱藏不等於授權 | 測試全部以HTTP直接呼叫，不經介面 | 同上 | 符合 |
| 8.5 | 租戶識別只來自權杖 | 同1.4 | 同1.4 | 符合 |

## V11加密

| 條 | 要求 | 做法 | 證據 | 狀態 |
|---|---|---|---|---|
| 11.1 | 只用核可演演算法 | AES-256-GCM（cryptography）、PBKDF2-HMAC-SHA256、`secrets`亂數 | `xharness/channels.py`、`xharness/identity.py` | 符合 |
| 11.2 | 需還原的機密加密落地 | 模型金鑰、頻道權杖、GitHub權杖一律`enc:v1:`；密文綁定用途（AAD），搬到別的欄位解不開 | `tests/test_modelstore.py`、`tests/test_model_admin.py::test_key_never_leaves_the_server` | 符合 |
| 11.3 | 金鑰不進程式碼與環境變數 | 主金鑰檔案掛載優先；`api_key_env`先讀`<VAR>_FILE`與`/run/secrets`；機密防護檢查標出環境變數金鑰 | `tests/test_seccheck.py`、`機密稽核結果.txt` | 符合 |
| 11.4 | 用CSPRNG | `secrets.token_bytes`、`secrets.token_hex` | `xharness/identity.py`、`xharness/web.py` | 符合 |

## V12安全通訊

| 條 | 要求 | 做法 | 證據 | 狀態 |
|---|---|---|---|---|
| 12.1 | 全程TLS與HSTS | xHarness只綁回環；對外放在xConsole或nginx的TLS前端後面，HSTS由前端設定 | `docs/SECURITY_PLAN.md`第4.3節 | 符合（由部署前端提供） |
| 12.2 | 對外呼叫驗證憑證 | 模型、LDAP（ldaps）、GitHub、通知頻道都用標準函式庫預設的憑證驗證，沒有關閉的地方 | `check-compliance.sh`「對外TLS驗證未關閉」 | 符合 |

## V13設定

| 條 | 要求 | 做法 | 證據 | 狀態 |
|---|---|---|---|---|
| 13.1 | 建置可重現、依賴鎖版 | 執行期零相依；CI工具以版本與SHA-256鎖定 | `.github/workflows/security.yml` | 符合 |
| 13.2 | 無預設帳密與除錯模式 | 不內建任何帳號；第一個管理者以`xharness users add`建立；範例設定只有註解 | `xharness.example.zh.toml` | 符合 |
| 13.3 | 錯誤回應不含堆疊 | 錯誤只回一句訊息；堆疊只寫伺服器端標準錯誤 | ZAP基線報告 | 符合 |
| 13.4 | 安全標頭齊全 | 所有回應帶`X-Frame-Options`、`X-Content-Type-Options`、`Referrer-Policy`、`Permissions-Policy`、`Cross-Origin-Opener-Policy`、`Cross-Origin-Resource-Policy`；`Server`不帶版本 | `tests/security/`、ZAP基線報告 | 符合 |
| 13.5 | 容器非root | 不交付容器映像 | `docs/SECURITY_PLAN.md`第4.3節 | 不適用 |
| 13.6 | 機密不在映像層與環境變數 | 同11.3；不交付映像 | `機密稽核結果.txt` | 符合 |

## V14資料保護

| 條 | 要求 | 做法 | 證據 | 狀態 |
|---|---|---|---|---|
| 14.1 | 資料分類表 | 11類資料的分級、位置、保護、保存與刪除 | `docs/SECURITY_PLAN.md`第2節 | 符合 |
| 14.2 | 敏感資料不進日誌、網址、快取 | API回應`Cache-Control: no-store`；稽核只記動作不記內文，寫前遮罩 | `tests/test_identity.py::test_audit_records_outcomes_without_secrets` | 符合 |
| 14.3 | 備份加密與還原演練 | `$XHARNESS_HOME`的備份由部署單位納入機關備份機制；主金鑰與資料分開存放 | `docs/SECURITY_PLAN.md`第2節 | 部分：部署手冊補備份與還原步驟，116年3月31日 |
| 14.4 | 保存期限與刪除 | 上傳檔案`retention_days`、記憶`expire_days`；對話紀錄保存期限由部署單位決定 | `docs/SECURITY_PLAN.md`第2節 | 部分：對話紀錄加可設定的保存天數，116年3月31日 |
| 14.5 | 個資不出境 | 雲端模型預設關閉；自動路由遇到個資、金鑰、本機內容排除外部模型；中國來源模型預設拒絕 | `tests/test_router.py`、`tests/test_model_admin.py` | 符合 |

## V15檔案處理

| 條 | 要求 | 做法 | 證據 | 狀態 |
|---|---|---|---|---|
| 15.1 | 類型白名單＋內容驗證 | 副檔名白名單；圖片只收PNG、JPEG、WebP、GIF並驗base64；一般檔案未驗magic bytes | `xharness/workspace.py` | 部分：116年3月31日加內容型態比對 |
| 15.2 | 大小與數量上限 | 單檔與每人總量上限、單次請求上限 | `xharness/workspace.py` | 符合 |
| 15.3 | 存放位置與改名 | 存在各帳號工作目錄，檔名白名單、同名自動改名；沒有對外下載端點 | `tests/security/`檔案測試 | 符合 |
| 15.4 | 惡意軟體掃描 | 未內建 | — | 待補：部署端可接ClamAV；116年6月30日提供上傳後掃描掛鉤 |
| 15.5 | 下載標頭 | 唯一的下載（紀錄匯出Markdown）帶`Content-Disposition: attachment`與`nosniff` | `xharness/web.py` | 符合 |

## V16日誌與稽核

| 條 | 要求 | 做法 | 證據 | 狀態 |
|---|---|---|---|---|
| 16.1 | 記錄認證、授權失敗、管理操作 | 登入成功、失敗、鎖定、登出，帳號、模型、頻道、常駐代理的每個管理動作 | `access-audit.jsonl`；`tests/test_model_admin.py` | 符合 |
| 16.2 | 日誌欄位 | 時間（UTC落地、台北時間呈現）、帳號、動作、結果、目標 | `xharness/identity.py`的`audit` | 符合 |
| 16.3 | 日誌不含機密與完整個資 | 寫前過`scrub`遮罩；不記內文與金鑰 | `tests/test_identity.py::test_audit_records_outcomes_without_secrets` | 符合 |
| 16.4 | 防竄改與保存期限 | 只附加寫入；保存至少6個月由部署單位歸檔 | `docs/SECURITY_PLAN.md`第2節 | 符合 |
| 16.5 | 異常告警 | 帳號鎖定寫稽核；常駐代理看門狗推播；通知頻道可推「任務失敗」 | `xharness/superagent/`、`xharness/channels.py` | 部分：連續登入失敗與管理者大量讀取的告警，116年3月31日 |

## V17 WebRTC、V9自含權杖、V10 OAuth

不適用：系統沒有WebRTC，不簽發給第三方的自含權杖，不使用OAuth。

## AI／LLM附加項

| 項 | 要求 | 做法 | 證據 | 狀態 |
|---|---|---|---|---|
| AI-1 | 提示注入防護 | 模型輸出與工具讀回的內容視為不受信任；有副作用的工具走審批；沙箱；角色只縮不放大；常駐代理的授權不看訊息內容 | `docs/THREAT_MODEL.md`第5、8節 | 符合 |
| AI-2 | 資料不出境 | 雲端模型預設關閉；路由排除規則；精簡系統提示、不帶MCP工具送外部模型 | `docs/THREAT_MODEL.md`第4節 | 符合 |
| AI-3 | 不用中國來源模型 | 來源國自動判定，中國來源標`cn`不能改、預設拒絕，設定檔可鎖定 | `tests/test_modelstore.py` | 符合 |
| AI-4 | 自動決策可追溯 | 工具呼叫、核准、路由決策、模型名稱寫進該帳號的session；討論逐字稿 | `tests/test_session.py`、`tests/test_router.py` | 符合 |
| AI-5 | 速率與費用上限 | token預算、呼叫次數上限、每人每日每月配額 | `tests/test_telemetry.py`、`tests/test_quota.py` | 符合 |
