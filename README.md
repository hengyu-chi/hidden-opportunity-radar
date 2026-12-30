# Hidden Opportunity Radar

每天自動探索網路上值得參與的機會（免費福利、搶先體驗、開發者資源、競賽與懸賞），用固定規則查證與評分，再以 Slack 摘要和 Dashboard 呈現。

- 只用 Python 標準函式庫，沒有任何套件相依
- 不使用付費服務；分類、評分、風險與查證都不使用 AI
- 不呼叫任何 AI API；另有預設關閉的 Gemini API 免費層翻譯，可自行開啟
- 每筆機會都保留原始來源與評分依據

## 資料分三層

| 層級 | 內容 | 存放位置 | 是否公開 |
|---|---|---|---|
| Public data | 機會、來源狀態、待分析佇列、資源用量 | `data/` | 是 |
| Private personal data | 追蹤狀態、備註、Gemini 分析紀錄 | 自己瀏覽器的 localStorage、本機 `private/` | 否，已被 `.gitignore` 排除 |
| Secrets | Slack Webhook、Gemini API Key（選填） | 只在 GitHub Secrets | 否 |

個人資料要跨裝置使用時，在 Dashboard 的「個人資料」頁匯出，再到另一台匯入。
提醒：同一帳號的所有 `*.github.io` 網頁共用同一個瀏覽器儲存空間，因此備註不要寫密碼或帳號。

防線共四道：`.gitignore`、提交前檢查（`.githooks/pre-commit`，包含提交身分）、每日流程提交前再檢查一次、GitHub secret scanning 與 push protection。

## 首次設定

### 1. 設定提交身分並啟用提交前檢查

提交紀錄的名稱與信箱會永久公開。沒有設定時，Git 可能自動使用電腦的帳號姓名與主機名稱，因此請先設定 GitHub 提供的 noreply 信箱（在 GitHub 的 **Settings → Emails** 查看）。以下設定只影響這個專案：

```bash
git config user.name "<GitHub 帳號>"
```

```bash
git config user.email "<編號>+<GitHub 帳號>@users.noreply.github.com"
```

```bash
git config user.useConfigOnly true
```

```bash
git config core.hooksPath .githooks
```

不是 noreply 信箱時，提交前檢查會中止提交。

### 2. 建立 Public Repository 並推送

名稱建議用 `hidden-opportunity-radar`，預設分支必須是 `main`（Dashboard 從 `main` 讀取資料）。

### 3. 設定 Slack

1. 到 <https://api.slack.com/apps> 按 **Create New App → From scratch**，建立專用的 App。Slack 免費版最多 10 個 App，請先確認剩餘數量。
2. 開啟 **Incoming Webhooks**，按 **Add New Webhook**，選擇專用頻道。
3. 在 GitHub Repository 開啟 **Settings → Secrets and variables → Actions → New repository secret**。
4. 名稱填 `SLACK_WEBHOOK_URL`，值貼上 Webhook 網址。不要貼到其他地方。

沒有設定時，系統仍會正常收集資料，只是不發通知。

### 4. 啟用 GitHub Pages

**Settings → Pages → Source** 選 **GitHub Actions**，再到 **Actions → deploy-dashboard → Run workflow**。
只有 `site/` 會被發布。每日資料由網頁直接讀取公開 Repository，所以不用每天部署。

### 5. 啟用每日排程

到 **Actions → daily-radar → Run workflow** 手動執行一次；同一天已執行過時請勾選 `force`。之後每天台灣時間 08:47 自動執行（避開 GitHub 最忙的整點），GitHub 忙碌時可能延遲。

### 6. 確認安全與計費設定

- **Settings → Advanced Security**：確認 **Secret scanning** 與 **Push protection** 已開啟（Public Repository 免費）。
- 帳戶 **Settings → Billing and licensing → Budgets and alerts**：把 Actions 的預算設為 US$0，並啟用「達到上限就停止使用」。程式內的預算無法取代這項設定。

### 7. 未執行偵測

每天台灣時間 11:30，`watchdog` 排程會檢查每日任務是否成功；超過 26 小時沒成功就發 Slack。它沿用 `SLACK_WEBHOOK_URL`，不需要額外設定。

GitHub 整體故障，或所有排程都被停用時，這個檢查也不會執行。想連這種情況都收到提醒，可以另外安裝 Email 版（選用）：

1. 到 <https://script.google.com> 建立專案，貼上 `watchdog/apps_script.gs`。
2. 把 `STATUS_URL` 裡的帳號改成自己的。
3. 執行一次 `install` 並授權。

Email 版只讀取公開的 `data/status.json`，寄信給你自己的 Google 信箱，不需要 Slack Webhook。

### 8. 啟用免費翻譯（選填）

把英文的機會說明翻成繁體中文。**預設關閉，不會呼叫 Gemini API。** 要開啟時，下列步驟都要完成。

1. 到 <https://aistudio.google.com/projects> 建立一個**專用專案**。
2. **不要按 Set up billing。** 沒有綁帳單時，超過額度只會被拒絕，不會扣款。程式無法檢查金鑰有沒有綁帳單，這一步只能由你確認。
3. 到 <https://aistudio.google.com/api-keys> 在該專案建立 API Key。Google 可能要求用手機掃 QR Code 驗證。
4. 在 GitHub 的 **Settings → Secrets and variables → Actions** 新增 `GEMINI_API_KEY`。不要貼到其他地方。
5. 把 `config/resource_budget.json` 的 `translation.enabled` 改為 `true`。

免費層的內容會用來改進 Google 產品，也可能有人工審閱。這裡只送出公開的機會文字，不包含任何個人資料。
要停用時，刪除這個 Secret，並把 `translation.enabled` 改回 `false`。

## 常用指令

```bash
python3 -m radar run --dry-run   # 實際抓取但不寫檔、不發送，並印出 Slack 內容
python3 -m radar run             # 正式執行（每天一次）
python3 -m radar serve           # 在本機開啟 Dashboard
python3 -m radar sources         # 來源狀態
python3 -m radar usage           # 本月用量
python3 -m radar watchdog        # 檢查每日任務是否逾時
python3 -m radar check           # 秘密與個人資料檢查
python3 -m unittest discover -s tests -t .   # 測試
```

## Gemini 人工分析

**原規劃的 Gemini CLI 已不適用。** Google 官方說明：Google AI Pro／Ultra 與免費個人帳號從 2026-06-18 起不能再使用 Gemini CLI，已移到 Antigravity CLI（`agy`）。詳見 [docs/DESIGN.md](docs/DESIGN.md)。

```bash
python3 -m radar gemini list
python3 -m radar gemini export <ID> [<ID> …]
```

1. 匯出後開啟 `private/gemini_batches/<批次>/prompt.md`。
2. 自行擇一使用：
   - **Gemini 網頁版或 App**：貼上全文，不用安裝任何東西。
   - **Antigravity CLI**：自行執行 `agy`，用自己的 Google 帳號登入後貼上全文。
3. 把回覆存成 `private/result.json`，再匯入：

```bash
python3 -m radar gemini import private/result.json
```

4. 要在 Dashboard 查看時，到「個人資料」頁匯入 `private/dashboard-import.json`。

每批最多 5 筆，每月最多 4 批、20 筆，超過會拒絕匯出。沒有附來源網址的結果會被拒絕匯入。

## 授權與資料來源

- **程式：** 目前沒有附開源授權，著作權由作者保留。可以瀏覽，但重製、修改或再散布前請先取得同意。
- **`data/` 的內容：** 機會的名稱、摘要與連結來自第三方網站，權利屬於各原作者或網站，不在本專案的授權範圍。這裡只保存簡短摘要，每筆都標示來源名稱並附原始連結。
- **來源清單：** 見 [config/sources.json](config/sources.json)。
- **權利人要求移除：** 請在這個 Repository 開 Issue，並附上機會名稱或連結。

本專案與各來源網站沒有合作或代言關係。

## 更多說明

評分規則、來源清單、通知設定、費用與已知限制都在 [docs/DESIGN.md](docs/DESIGN.md)。
