# xHarness OWASP Top 10:2025對照表

> 版本：v1.0　日期：115年12月5日
> 本表從[ASVS檢核表](ASVS檢核表.md)抽出，給客戶與審查委員看；細節與證據以ASVS檢核表為準，兩邊不各自維護。

| # | 類別 | xHarness已實作的控制 | 對應ASVS | 證據 | 剩餘風險 |
|---|---|---|---|---|---|
| A01 | 存取控制失效 | 全域登入閘門；身分與角色只來自權杖；對話、紀錄、檔案依擁有者比對，他人的一律404；管理端點逐一檢查角色；不送CORS標頭 | V8 | `tests/security/test_access_control.py`：未登入打38條路由、一般帳號打13個管理動作、跨帳號讀寫刪對話紀錄與檔案 | 開帳號後代理記憶仍為全機共用，116年1月31日改為每人一份 |
| A02 | 安全設定錯誤 | 預設只綁回環；對外綁定沒有權杖或帳號就拒絕啟動；所有回應帶防護標頭；錯誤不回堆疊；不內建帳號 | V13、V3 | ZAP基線報告（CI artifact `zap-report-<commit>`）；`test_every_response_carries_the_browser_hardening` | CSP仍允許內嵌腳本，116年6月30日改nonce |
| A03 | 軟體供應鏈失效 | 執行期零相依（只有選配的cryptography）；pip-audit、osv-scanner、grype；SBOM每次CI產出；Dependabot每週；gitleaks掃全歷史；外部PR不進內網runner | V1 | CI artifact `sbom-cyclonedx-<commit>`；`.github/dependabot.yml` | 部分actions以主版本標籤引用，116年3月前全部釘SHA |
| A04 | 加密失效 | 模型金鑰、頻道與GitHub權杖AES-256-GCM加密落地並綁定用途；密碼PBKDF2 600,000輪；主金鑰檔案掛載；金鑰不進環境變數與網址 | V11 | `tests/test_modelstore.py`、`tests/test_model_admin.py`；`機密稽核結果.txt` | 無 |
| A05 | 注入 | 系統自己的子行程argv固定不經shell；SQL全參數化；介面以DOM組畫面不解析HTML；模型網址只收http與https；提示注入以審批、沙箱、角色只縮不放大把關 | V1、V5、V3、AI-1 | bandit 0筆；`docs/THREAT_MODEL.md`第5節 | `auto`審批模式下跑不受信任的任務不在保護範圍，已在`docs/ssdlc.zh.md`揭露 |
| A06 | 不安全設計 | STRIDE威脅模型涵蓋8條邊界；登入節流；token預算與每人配額；雲端模型與中國來源模型預設關閉 | V1 | `docs/THREAT_MODEL.md`、`docs/SECURITY_PLAN.md` | 見威脅模型第9節缺口清單 |
| A07 | 認證失效 | PBKDF2雜湊；失敗5次鎖5分鐘；帳號不存在與密碼錯誤同一訊息；權杖12小時、登出改密碼停用即撤銷；LDAP走ldaps驗憑證 | V6、V7 | `tests/test_identity.py`、`tests/security/` | 本機帳號無MFA、最短8字元；學校部署建議接LDAP，116年3月提高到12字元 |
| A08 | 軟體或資料完整性失效 | 不用`eval`或不安全的反序列化；session記錄只當資料解析；CI工具以SHA-256核對下載；變更走PR | V1、V13 | bandit 0筆；`.github/workflows/security.yml` | Release尚未附校驗檔、main分支保護待開啟 |
| A09 | 日誌與告警失效 | 存取稽核記登入、拒絕、鎖定與每個管理動作，寫前遮罩、只附加；服務使用報告的「健康與治理」揭露系統自己的問題 | V16 | `tests/test_identity.py::test_audit_records_outcomes_without_secrets`；`服務使用報告檢查結果.txt` | 連續登入失敗告警，116年3月31日 |
| A10 | 例外處理不當 | 信任邊界一律fail-closed：不明scheme、缺少的服務、壞掉的插件、金鑰解不開都拒絕而不降級；模型被收回的對話改回預設模型 | V1、V13 | `tests/test_model_admin.py::test_a_conversation_leaves_a_model_that_was_taken_away`；`docs/ssdlc.zh.md`階段二 | 無 |
