# xHarness資安證據包

> 版本：v1.0　日期：115年12月5日　防護等級：中（ASVS L2）
> 交付前由`check-compliance.sh --level 中`檢查；CI產出的報告從最近一次main分支的GitHub Actions執行下載，放進本資料夾再交付。

| # | 項目 | 位置 | 說明 |
|---|---|---|---|
| 1 | 安全計畫 | [docs/SECURITY_PLAN.md](../../docs/SECURITY_PLAN.md) | 防護等級、資料分類、角色、信任邊界、事件應變 |
| 2 | 威脅模型 | [docs/THREAT_MODEL.md](../../docs/THREAT_MODEL.md) | STRIDE，8條邊界，含缺口清單 |
| 3 | SSDF對照表 | [SSDF對照表.md](SSDF對照表.md) | NIST SP 800-218 v1.1 |
| 4 | ASVS檢核表 | [ASVS檢核表.md](ASVS檢核表.md) | OWASP ASVS 5.0 L2，含AI附加項 |
| 5 | OWASP Top 10對照 | [OWASP-Top10對照.md](OWASP-Top10對照.md) | 從ASVS抽出，對外用 |
| 6 | SBOM | GitHub Actions artifact `sbom-cyclonedx-<commit>` | `sbom-source.cdx.json`（原始碼）、`sbom-installed.cdx.json`（安裝後環境），CycloneDX JSON；不交付容器映像，故無映像SBOM |
| 7 | 掃描報告 | 同上artifact的`grype-*.txt`；`zap-report-<commit>`；`security`工作流程的bandit、pip-audit、gitleaks記錄 | bandit任何發現即失敗、grype critical即失敗、ZAP警告即失敗 |
| 8 | 弱點通報政策 | [SECURITY.zh.md](../../SECURITY.zh.md) | 通報管道、3個工作天回覆、critical 7天、high 30天、medium 90天 |
| 9 | 滲透測試 | `tests/security/`（每次CI執行）＋ZAP基線＋年度人工走查 | 中級每年自測一次；第一次人工走查排在116年1月，報告完成後放入本資料夾 |
| 10 | 機密防護稽核 | [機密稽核結果.txt](機密稽核結果.txt) | `audit-secrets.sh`：0項高風險 |
| 11 | 服務使用報告 | [服務使用報告檢查結果.txt](服務使用報告檢查結果.txt)；`xharness report`產出樣本 | 四項齊全；交付時附一份客戶環境實際產出的報告 |

## 需要儲存庫管理者處理

- main分支保護尚未開啟（要求PR、至少一位審查、CI全綠才能合併）。在本儲存庫目錄執行`bash ~/.claude/skills/ssdlc-compliance/scripts/protect-branch.sh`，或到GitHub的Settings > Branches設定。開啟前先確認必過檢查的工作名稱：`test (3.11)`、`test (3.12)`、`test (3.13)`、`SAST (bandit)`、`Dependency audit (pip-audit)`、`Secret scan (gitleaks, full history)`、`SBOM (syft) + Vulns (grype)`、`DAST (OWASP ZAP baseline)`。
