# 設計說明

## 目錄結構

```text
config/      來源、預算與門檻設定
radar/       主程式
  fetch.py     抓取（ETag、Last-Modified、逾時、重試）
  parsers.py   各來源解析器
  dates.py     截止日期判讀
  analyze.py   分類、資格、風險、查證、評分
  dedupe.py    去重、跨來源合併、更新紀錄
  store.py     資料保存、過期與歸檔
  budget.py    資源預算
  notify.py    Slack 通知
  gemini.py    Gemini 佇列、匯出、匯入（人工）
  translate.py 英文說明翻譯（Gemini API 免費層，預設關閉）
  watchdog.py  未執行偵測（11:30 的獨立排程）
  security.py  秘密、個人資料與提交身分檢查
  pipeline.py  每日主流程
data/        公開資料（由每日流程更新）
site/        Dashboard
watchdog/    準時觸發與 Email 提醒（Google Apps Script，選用）
tests/       測試
private/     個人資料（不進版控）
```

## 來源

設定在 `config/sources.json`，每個來源都有存取依據（`access_basis`）。每次最多抓 10 個，每個來源只發一次請求（暫時性錯誤最多重試一次）。更新頻率不同的來源會輪流執行，等最久的優先。

- 某來源連續失敗 3 次，會暫停約 3 天再試。
- `reliability_score` 從 80 開始，成功時逐步上升，失敗時乘以 0.8。
- 停用來源：把 `enabled` 改為 `false`。
- free-for.dev 讀取清單全文，只收錄上次沒出現過的項目（`new_only`）。第一次執行只建立比對基準；一次多出超過 50 筆時視為格式改變，重新建立基準而不收錄。
- GamerPower、CheapShark 與文化部的 `robots.txt` 限制一般爬蟲存取 API 路徑。這三個端點是官方提供給程式使用的公開 API，因此依其 API 說明使用。若不接受這個判斷，請停用它們。
- Devpost 與 Superteam 的 JSON 沒有正式文件，`robots.txt` 沒有禁止，但格式可能改變。

實測後不採用的來源：free-for.dev 的 GitHub commits feed（`robots.txt` 不允許，且沒有服務用途，已改讀清單原文）、GitHub `label:bounty`（多為垃圾內容）、PTT 樂透板（博弈）、BetaList 官網舊 feed 網址（404）、青年署與中小企業署 RSS（逾時或 404）、Product Hunt（保留設定但停用，簡介太短無法判斷優惠）。

## 評分（滿分 100）

| 項目 | 配分 | 依據 |
|---|---:|---|
| 實際價值 | 30 | 原價或額度的金額。獎金池需競爭，最高 20 分；常態折扣打四折，免費遊戲打六折 |
| 參與門檻低 | 20 | 簡單 20、需條件 13、需作品 6；成本未知扣 4、需付費扣 5 |
| 時效性 | 15 | 21 天內截止 15；沒有截止日時依發布時間給 2～9 |
| 台灣可參與程度 | 15 | Taiwan 15、Global 12、Unknown 5、Restricted 0 |
| 稀有程度 | 10 | 近 30 天同來源、同類型的數量 |
| 執行便利性 | 10 | 是否線上、有步驟、可立即完成 |

50 分以上才收錄，60 分以上才推薦。同一來源每天最多推薦 2 筆，遊戲合計最多 1 筆（`max_games`），總共最多 5 筆。高風險與台灣不可參加的項目不收錄。

查證狀態：

- `verified`：官方來源直接公告，或兩個以上獨立來源一致（至少一個經人工或資料庫整理）
- `partially_verified`：平台、主辦方或清單維護者刊登，細節沒有逐項核對
- `unverified`：只有網友或產品方自己的說法

資格沒有明確依據時一律標為 `Eligibility Unknown`，不因網站能開啟就認定可參加。

## 外部內容的防護

外部網站的內容一律視為不可信的資料。

- 單次請求的總時限 20 秒，包含連線、轉址與下載，避免網站一直慢慢傳而拖住任務。
- 單一來源每次最多處理 200 筆，超過的部分略過並寫入執行紀錄；判斷下架仍使用完整清單。單一來源的去重時間上限 3 秒，超過後只略過該來源剩下的項目。
- 回應大小上限 3 MB，解壓縮後套用同一上限；單一文字欄位最多處理 10 萬字元，標題最多 200 字。
- 文字清理的時間與長度成正比，避免惡意內容拖慢執行。
- 每筆機會存檔前，用和提交前檢查相同的規則掃描。疑似含金鑰、Email 或本機路徑的只略過該筆，不影響當天其他資料；執行紀錄會顯示略過筆數。
- Dashboard 只以純文字顯示內容，連結只接受 `http` 與 `https`。

## 免費翻譯（預設關閉）

- 需要同時設定 `GEMINI_API_KEY` 並把 `translation.enabled` 改為 `true`，否則不會呼叫 Gemini API。
- 模型固定為 `gemini-3.5-flash-lite`，每天最多 1 次請求、每月 31 次，逾時 15 秒，失敗不重試。設定超出這些限制時，程式會拒絕執行。
- 在評分與挑選之後才執行，只影響顯示文字。英文原文保留在 `description` 與 `how_to_participate`，譯文存在 `translation`。
- 只送出待翻譯的文字與機會 ID。金鑰放在請求標頭，不寫入紀錄，也不跟隨轉址。
- 譯文的數字、日期、網址與幣別必須和原文一致，否則不採用。每筆最多嘗試 2 次。
- 推薦項目優先翻譯；程式已執行超過 30 秒時略過，保留通知與存檔的時間。
- 失敗時任務仍算成功，摘要會多一行說明；最近結果可在 Dashboard 的「來源與用量」查看。

## Slack 通知

| 通知 | 等級 | 時機 |
|---|---|---|
| 每日摘要 | INFO | 每天最多一則；先前推薦項目的重大更新也併入這則 |
| 每日摘要（一半以上來源失敗） | WARNING | 併入摘要，不另外發送 |
| 本月預算用完 | WARNING | 每次用完只通知一次 |
| 全部來源失敗、程式錯誤、設定不合規、流程失敗 | ERROR | 同一錯誤 24 小時內不重複 |
| 任務未執行或未完成 | ERROR | 11:30 檢查，當天還沒有成功執行；未恢復前每天提醒一次 |
| 恢復正常 | SUCCESS | 只在先前發過 ERROR 時 |

- 環境變數名稱：`SLACK_WEBHOOK_URL`
- 逾時 10 秒，總時間上限約 30 秒，並依任務剩餘時間縮短；發送失敗不影響任務結果
- 真的送出才算已通知；沒送出的錯誤，下次執行或 11:30 的檢查會再提醒
- 執行上限：程式 80 秒，Job 2 分鐘
- 每日任務：Apps Script 約 08:47 觸發，GitHub 10:17 備援；兩者相隔超過 60 分鐘的失敗冷卻，因此備援可以重試。全部來源失敗時不保存各來源的失敗紀錄，備援會重新抓取
- 避免重複執行：每日成功一次的限制、`concurrency` 排隊與每月上限；Apps Script 不使用 `force`
- Apps Script 只保管一個限定此 Repository、只有 Actions 寫入權限的 Token，不保管 Slack Webhook；觸發失敗以 Email 通知
- 未執行偵測：GitHub 的 `watchdog` 排程在 11:30 檢查；Apps Script 另外寄 Email（選用）
- 當天已成功通知過錯誤，或本月預算用完而停止時，未執行偵測不會重複通知
- 未執行偵測只有讀取權限、不保存狀態；是否發送恢復通知，由每日任務依上次成功時間推算
- 未執行通知送不出去時，檢查流程會標示失敗，GitHub 會依帳號的通知設定寄信

未完全遵守個人 App 通知規範的 SHOULD 項目：

| 項目 | 本專案 | 原因 |
|---|---|---|
| 任務重試 3 次，間隔 10／30／90 秒 | 重試 1 次，間隔 2 秒 | 需求限制重試 1 次，且 Job 只有 2 分鐘 |
| 失敗後冷卻 | 程式失敗後 60 分鐘內不自動重跑 | 避免連續消耗預算 |
| 未執行偵測使用不同平台 | 與每日任務同在 GitHub | Webhook 只能放在 GitHub Secrets；GitHub 整體故障時無法提醒，可用 Apps Script 的 Email 補足 |

資料無法推送時，當天可能收到 `WORKFLOW_FAILED` 和未執行兩則通知；`WORKFLOW_FAILED` 也可能重複，因為去重狀態也無法保存；依規範寧可重複，不漏報。

## Gemini 查證結果（2026-12-30）

| 問題 | 結論 |
|---|---|
| AI Pro 能用個人帳號登入 Gemini CLI 嗎？ | 不能。2026-06-18 起停止，改用 Antigravity CLI |
| 訂閱有較高額度嗎？ | 有，在 Antigravity 中每 5 小時更新，另有每週上限；官方沒有公布確切數字 |
| 本機使用方式 | 執行 `agy`，選擇 Continue with Google |
| Headless 模式 | 官方支援 `agy -p`，沿用本機已登入的憑證；沒登入的環境會失敗 |
| OAuth 限制 | 禁止把 OAuth 憑證拿到官方程式以外的第三方軟體或服務使用 |
| 第三方專案能用訂閱權益嗎？ | 只能透過未修改的官方程式與支援的介面，包括 headless |
| 官方支援的自動化 | 本機 headless 可行；本專案依需求仍只採人工觸發，不會自動啟動 |
| 額外費用 | AI Pro 可選擇用已購買的 AI credits 超額使用。請在 `agy` 的 `/config` 確認 **Use AI Credits** 為關閉 |

資料來源：[Gemini CLI README](https://github.com/google-gemini/gemini-cli)、[官方轉換公告](https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/)、[Antigravity 條款](https://antigravity.google/terms)、[方案說明](https://antigravity.google/docs/plans)、[Headless 說明](https://antigravity.google/docs/cli/headless/)

## 每月資源估計

| 項目 | 預估 | 上限 |
|---|---|---|
| 執行次數 | 28～31 次 | 31 次 |
| 內部計算分鐘數 | 28～31 分鐘 | 40 分鐘 |
| 未執行檢查 | 28～31 次，每次通常不到 1 分鐘 | 每次 2 分鐘；不計入上面的 40 分鐘 |
| 對外請求 | 約 250～310 次 | 每次 10 個來源 |
| Slack | 約 31 則 | 每天一則摘要，加上異常通知 |
| 免費翻譯請求 | 0（預設關閉）；開啟後約 28～31 次 | 每天 1 次、每月 31 次 |
| 付費 API | 0 | 0，設定成其他值會拒絕執行 |

達到上限後會停止抓取並通知一次，下個月 1 日恢復。`force` 可略過每日次數與冷卻，但不能略過每月上限；大量手動執行會提早用完當月次數。

## 可能產生費用的項目

目前設定下都是 NT$0。以下改變才可能產生費用：

1. Repository 改為 Private：Actions 會消耗帳戶共用的免費分鐘數。三個流程都會先檢查，不是 Public 就停止。
2. 改用 larger runner：即使是 Public 也要付費。測試會檢查 `runs-on`。
3. 使用 Codespaces、Git LFS、Packages 等其他 GitHub 服務：本專案都沒有使用。
4. 開啟 Antigravity 的 AI credits 超額使用。
5. 開啟翻譯後，`GEMINI_API_KEY` 所屬專案設定了帳單。程式無法偵測，請保持不綁帳單。
6. 參加機會本身的花費，例如試用到期自動扣款或雲端服務超額。

## 已知限制

- 翻譯預設關閉；沒有開啟、沒有設定金鑰、當天失敗或譯文未通過檢查時，維持英文原文。機會名稱不翻譯。
- Gemini 免費層的模型與額度可能改變；模型停用時翻譯會失敗，但不影響其他功能。
- 查證依來源類型與規則判斷，每個來源只有一次請求的預算，不會逐筆開啟官方頁面。
- PTT 優惠內容常以圖片呈現，程式讀不到，分數會偏低。
- 沒有台灣各品牌官網或跨平台比價來源；跨平台價格差異目前只涵蓋遊戲。
- Public Repository 連續 60 天沒有活動時，GitHub 會停用排程。每日流程會提交資料，正常運作時不會發生。
- GitHub 的執行環境可能被個別網站封鎖，需上線後觀察 `python3 -m radar sources`。
