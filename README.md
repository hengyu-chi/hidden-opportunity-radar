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
| Secrets | 觸發用的 GitHub Token（選填） | 只在自己的 Google Apps Script 指令碼屬性 | 否 |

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
只有 `site/` 會被發布。每日資料由網頁直接讀取公開 Repository，所以不用每天部署。目前只支援 `<帳號>.github.io/<repo>/` 網址，不支援自訂網域。

### 5. 啟用每日排程

到 **Actions → daily-radar → Run workflow** 手動執行一次；同一天已執行過時請勾選 `force`。之後每天自動執行：

- **約 08:47：** 由 Google Apps Script 觸發（選用，見步驟 7）。
- **10:17：** GitHub 排程備援。當天已成功就略過，漏跑或失敗才補跑；GitHub 忙碌時可能延遲。

沒有安裝 Apps Script 時，每天由 10:17 的排程執行。失敗後補跑會多用 1 次每月額度（上限 31 次）。

### 6. 確認安全與計費設定

- **Settings → Advanced Security**：確認 **Secret scanning** 與 **Push protection** 已開啟（Public Repository 免費）。
- 帳戶 **Settings → Billing and licensing → Budgets and alerts**：把 Actions 的預算設為 US$0，並啟用「達到上限就停止使用」。程式內的預算無法取代這項設定。

### 7. 準時觸發與未執行偵測

每天台灣時間 11:30，`watchdog` 排程會檢查今天的每日任務是否已成功；還沒成功就發 Slack。它沿用 `SLACK_WEBHOOK_URL`，不需要額外設定。

**選用：Google Apps Script。** 約 08:47 觸發每日任務（誤差約 15 分鐘），約 11:30 再獨立檢查一次。無法觸發或當天沒成功時，寄 Email 到你自己的 Google 信箱；GitHub 整體故障時也能提醒。

先在 GitHub 建立 Token（**Settings → Developer settings → Personal access tokens → Fine-grained tokens**）：

| 設定 | 值 |
|---|---|
| Expiration | 建議 90 天，不要選永久 |
| Repository access | **Only select repositories**，只選這一個 |
| Permissions | 只開 **Actions：Read and write**（Metadata 會自動加上） |

不要使用 classic token，也不要開啟 Contents、Secrets 或 Workflows 權限。接著安裝：

1. 用個人 Google 帳號到 <https://script.google.com> 建立專案，貼上 `watchdog/apps_script.gs`，確認 `REPO` 是自己的 Repository。
2. 到 **專案設定 → 指令碼屬性**，新增 `GH_DISPATCH_TOKEN`，值貼上 Token。不要寫進程式碼或貼到其他地方。
3. 執行一次 `install` 並授權。這一步只檢查設定並建立觸發器，不會啟動每日任務或寄信。

- **不要共用這個 Apps Script 專案**，能編輯的人就可能讀到 Token。
- **更換 Token：** 建立新的，更新指令碼屬性，再撤銷舊的。
- **懷疑外洩：** 立刻在 GitHub 撤銷。這個 Token 能觸發、取消或停用流程並刪除執行紀錄，但沒有授予修改程式碼或管理 Secrets 的權限。
- **停用：** 刪除 Apps Script 的觸發器並撤銷 Token，GitHub 的備援排程仍會執行。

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
