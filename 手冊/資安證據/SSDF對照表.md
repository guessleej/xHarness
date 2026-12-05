# xHarness NIST SSDF（SP 800-218 v1.1）對照表

> 版本：v1.0　日期：115年12月5日　依據：[SECURITY_PLAN](../../docs/SECURITY_PLAN.md) v1.0
> 狀態只有三種：符合、部分（寫差多少與何時補）、不適用（寫理由）。「證據」欄的路徑都在本儲存庫，CI證據在GitHub Actions每次執行的artifact。

## PO：準備組織

| 條號 | 實務 | 證據 | 狀態 |
|---|---|---|---|
| PO.1.1 | 定義內部安全需求 | `docs/SECURITY_PLAN.md`第1、4節；`docs/ssdlc.zh.md`第二節（架構強制規則） | 符合 |
| PO.1.2 | 定義對第三方元件的安全需求 | 執行期只用標準函式庫，唯一選配相依是`cryptography`（`secure`）；新增執行期相依須在`docs/ssdlc.zh.md`寫理由；pip-audit、grype、Dependabot | 符合 |
| PO.1.3 | 將安全需求傳達給開發者 | `CONTRIBUTING.zh.md`、`docs/ssdlc.zh.md`、`docs/SECURITY_PLAN.md`；PR需說明信任邊界影響 | 符合 |
| PO.2.1 | 定義SSDLC角色與責任 | `docs/SECURITY_PLAN.md`第3節 | 符合 |
| PO.2.2 | 提供角色訓練 | 開發規範文件如上；尚無訓練紀錄 | 部分：116年度複查時補一次內部訓練並留紀錄 |
| PO.2.3 | 管理層承諾 | 公司規定所有交付系統走SSDLC中級流程；`docs/SECURITY_PLAN.md`負責單位為云碩科技產品部 | 符合 |
| PO.3.1 | 選定工具鏈 | `.github/workflows/security.yml`（bandit、pip-audit、gitleaks、syft、grype、ZAP）、`ci-standard.yml`（semgrep、gitleaks、osv-scanner）、`ci.yml`（pytest含`tests/security/`） | 符合 |
| PO.3.2 | 安全使用工具鏈 | workflow設`permissions: contents: read`；syft、grype以版本加SHA-256核對下載；gitleaks映像釘版本；外部fork的PR不在內網執行。部分actions仍以主版本標籤引用 | 部分：Dependabot每週更新actions，116年3月前改為全部釘commit SHA |
| PO.3.3 | 工具產生證據 | Actions artifact：`sbom-cyclonedx-<commit>`（SBOM與grype報告，保留90天）、`zap-report-<commit>` | 符合 |
| PO.4.1 | 定義安全檢查準則 | bandit任何發現即失敗；pip-audit有已知弱點即失敗；grype critical即失敗；ZAP警告即失敗；gitleaks任一即失敗（`docs/ssdlc.zh.md`階段四） | 符合 |
| PO.4.2 | 蒐集並保護檢查資訊 | artifact保留90天；交付時下載放進本資料夾 | 符合 |
| PO.5.1 | 分離並保護開發環境 | CI在內網自建runner的沙盒裡執行，與正式服務的Docker分開；外部PR留在GitHub代管機器；main分支保護 | 部分：main分支保護待儲存庫管理者在GitHub開啟 |
| PO.5.2 | 強化開發端點 | `docs/SECURITY_PLAN.md`附錄 | 符合 |

## PS：保護軟體

| 條號 | 實務 | 證據 | 狀態 |
|---|---|---|---|
| PS.1.1 | 保護程式碼不被未授權存取與竄改 | GitHub帳號MFA；寫入權限只有維護者；變更走PR | 部分：main分支保護待開啟 |
| PS.2.1 | 提供驗證軟體完整性的機制 | 版本以附註tag標記；安裝檔從GitHub Release下載 | 部分：116年3月前Release附SHA-256校驗檔 |
| PS.3.1 | 保存每個版本的來源與資訊 | git tag（`v2.0.0`等）、`CHANGELOG.md`、GitHub Release | 符合 |
| PS.3.2 | 提供SBOM | CI每次產出`sbom-source.cdx.json`與`sbom-installed.cdx.json`（CycloneDX JSON） | 符合 |

## PW：產出安全軟體

| 條號 | 實務 | 證據 | 狀態 |
|---|---|---|---|
| PW.1.1 | 以威脅模型評估設計 | `docs/THREAT_MODEL.md`（STRIDE，8條邊界）、`docs/ssdlc.zh.md`第一節 | 符合 |
| PW.1.2 | 追蹤安全需求與設計決策 | 兩份文件版控；動到信任邊界的PR同步更新 | 符合 |
| PW.1.3 | 重用既有安全元件 | 加密共用`channels.encrypt`（模型金鑰、頻道、GitHub權杖同一套）；遮罩共用`redact.scrub`；授權集中在`_guard`與`_admin_only` | 符合 |
| PW.2.1 | 設計審查 | 每個PR審查；地端AI審查（`ai-review.yml`） | 符合 |
| PW.4.1 | 取得並維護安全的第三方元件 | 執行期零相依；`cryptography`由PyCA維護 | 符合 |
| PW.4.2 | 自建元件也套同樣標準 | 本儲存庫沒有另外的內部共用套件，所有程式走同一條CI | 符合 |
| PW.4.4 | 驗證第三方元件 | pip-audit、grype、osv-scanner | 符合 |
| PW.5.1 | 遵循安全編碼實務 | [ASVS檢核表](ASVS檢核表.md)；`docs/ssdlc.zh.md`的`# nosec`登錄 | 符合 |
| PW.6.1 | 設定建置工具的安全功能 | 純Python，不經編譯；打包只用setuptools | 不適用：沒有編譯步驟可設定 |
| PW.6.2 | 確實啟用上述功能 | 同上 | 不適用 |
| PW.7.1 | 決定程式碼審查與分析範圍 | 所有PR；bandit掃`xharness`與`scripts`全部 | 符合 |
| PW.7.2 | 執行審查與分析並修正 | bandit 0筆；每個`# nosec`附理由並登錄 | 符合 |
| PW.8.1 | 決定測試範圍 | 單元與整合測試、`tests/security/`、ZAP基線 | 符合 |
| PW.8.2 | 執行測試並修正 | `ci.yml`在Python 3.11、3.12、3.13各跑一次，必須全綠 | 符合 |
| PW.9.1 | 定義安全預設 | 只綁回環；審批預設`prompt`；雲端模型預設關閉；中國來源模型預設拒絕；對外綁定沒有權杖或帳號就拒絕啟動 | 符合 |
| PW.9.2 | 以安全預設交付並說明如何調整 | `docs/deployment-school.zh.md`、`xharness.example.zh.toml`、`docs/ssdlc.zh.md`第三節 | 符合 |

## RV：回應弱點

| 條號 | 實務 | 證據 | 狀態 |
|---|---|---|---|
| RV.1.1 | 持續蒐集弱點資訊 | Dependabot每週；`security.yml`每週排程重掃 | 符合 |
| RV.1.2 | 審查並確認弱點 | `SECURITY.zh.md`：3個工作天內回覆 | 符合 |
| RV.1.3 | 弱點揭露政策 | `SECURITY.md`、`SECURITY.zh.md` | 符合 |
| RV.2.1 | 分析並排定優先 | CVSS 3.1；critical 7天、high 30天、medium 90天 | 符合 |
| RV.2.2 | 修補並發布 | PR→CI→發版，`CHANGELOG.md`標明安全修補與受影響版本 | 符合 |
| RV.3.1 | 根因分析 | `docs/SECURITY_PLAN.md`第5節：7天內RCA | 符合 |
| RV.3.2 | 找同類問題 | RCA後全儲存庫搜尋同模式，補`tests/security/` | 符合 |
| RV.3.3 | 回饋到流程 | 更新威脅模型與`docs/ssdlc.zh.md` | 符合 |
| RV.3.4 | 檢討SSDLC流程 | `docs/SECURITY_PLAN.md`第6節，每年12月 | 符合 |
