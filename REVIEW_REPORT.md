# Hidden Opportunity Radar — 獨立 Code Review 報告（複審）

- **Review 對象**：`hidden-opportunity-radar`（HEAD commit `c025a62`）
- **Review 日期**：2026-12-31
- **審查角色**：資深 Staff Software Engineer（獨立審查，僅讀取分析，未修改任何程式碼、設定檔或 Workflow）
- **前次審查紀錄**：初審對象為 `a52605a`；原開發者已於 `c025a62` 依初審報告修正並記錄於 `docs/REVIEW_RESPONSE.md`。本次為針對 `c025a62` 的完整獨立複審，同時驗證前次修正並重新檢視全專案架構與新引入變更。

---

## 1. 專案架構摘要

本專案是一套零第三方套件相依（僅用 Python 標準函式庫 + 原生瀏覽器 JS + Google Apps Script）的自動化機會探索與通知系統，整體資料流與安全邊界分為三層：

```text
[觸發層]
  ├─ Google Apps Script (watchdog/apps_script.gs)：每日 ~08:47 觸發 daily.yml；~11:30 讀 status.json 寄 Email 提醒
  ├─ GitHub Actions daily.yml：10:17 (UTC 02:17) 備援排程，執行 python3 -m radar run 並提交 data/
  ├─ GitHub Actions watchdog.yml：11:30 (UTC 03:30) 唯讀檢查 data/status.json，逾時發 Slack
  └─ GitHub Actions pages.yml：site/ 變更時部署靜態前端至 GitHub Pages

[核心處理層 (radar/)]
  pipeline.py (主流程編排)
    ├─ budget.py      ：月/日執行次數、分鐘數、失敗冷卻、零成本設定驗證、檔案鎖 (.radar.lock)
    ├─ fetch.py       ：ThreadPoolExecutor(5) 抓取、ETag/Last-Modified/SHA-256、3MB 上限、20s 總時限、1 次重試
    ├─ parsers.py     ：11 種來源解析器 (JSON / RSS / Atom / Markdown) + dates.py 截止日解析
    ├─ analyze.py     ：固定規則分類、台灣資格、風險、查證狀態與滿分 100 評分（不使用 AI）
    ├─ dedupe.py      ：URL 正規化與標題相似度去重、跨來源合併、變更紀錄
    ├─ store.py       ：過期標記、active.json 與按月 archive-*.json 寫入
    ├─ translate.py   ：預設關閉之 Gemini 免費層批次翻譯（評分後執行，含忠實度檢查）
    ├─ notify.py      ：Slack Block Kit 摘要／錯誤去重／恢復通知（禁止轉址，依剩餘時間限縮等待）
    ├─ gemini.py      ：公開待分析佇列產生 + 本機 private/ 手動匯出與匯入驗證
    ├─ watchdog.py    ：唯讀判斷每日任務是否逾時，並以同一規則推算是否需發恢復通知
    └─ security.py    ：秘密、個資、禁止路徑與 Git 提交身分（noreply）檢查

[呈現與資料層]
  ├─ data/            ：公開 JSON/MD 狀態與機會資料（進 Git）
  ├─ site/            ：純靜態 Dashboard，從 GitHub Raw 讀取 data/，個人追蹤與 Gemini 結果僅存瀏覽器 localStorage
  └─ private/         ：本機個人資料與 Gemini 批次檔（.gitignore + pre-commit + FORBIDDEN_PATHS 排除）
```

### 初審（`a52605a`）關鍵問題修正驗證結果

在 `c025a62` 中，初審發現的 **1 項 Critical 與 4 項 High 阻斷問題** 均已獲得實質修復並經測試驗證：

| 初審項目 | 複審驗證結論 |
|---|---|
| 備援排程零抓取假恢復（原 Critical） | **已正確修復**：全來源失敗時不寫入各來源失敗冷卻、無到期來源時拋出 `NOTHING_DUE` 不算成功；`test_backup_run_after_primary` 與 `test_backup_still_failing_is_not_recovery` 已驗證真實 HTTP 請求與持續失敗行為 |
| `security.unsafe()` 與 `queue.md` 轉義不一致（原 High） | **已正確修復**：`_strings()` 遞迴掃描未轉義之原始字串葉節點，與 `queue.md` 原文檢查一致 |
| `http.client.HTTPException` 與不完整 gzip 未攔截（原 High） | **已正確修復**：`fetch.py`、`translate.py`、`notify.py` 均已補攔，且 `fetch.py` 補攔 `EOFError`/`zlib.error` 並允許重試 |
| Slack 逾時與 `daily.yml` 吞掉保存失敗通知（原 High） | **已大幅改善**：摘要與恢復通知改依剩餘時間動態傳入 `max_seconds`、`daily.yml` 加上 `id: save` 並於 `steps.save.outcome == 'failure'` 必發 `WORKFLOW_FAILED`（剩餘次要點見 [M-5]） |
| Slack 失敗仍記錄 `last_notified_at` 導致整日靜音（原 High） | **已正確修復**：僅在 `notify.send() == "SENT"` 時寫入 `last_notified_at`，`watchdog.was_alerted()` 亦重用 `evaluate()` 保持一致 |
| 同來源貼文震盪、GamerPower `null`、XML 全檔檢查、Apps Script 預算停止與無效日期、7 支解析器與歸檔測試（原 Medium） | **均已修復並補齊測試**；惟部分修正存在新發現的邊界漏洞或殘留問題（詳見第 4 節） |

---

## 2. Review 範圍

本次針對 commit `c025a62` 進行全專案審查（共 50 個追蹤檔案）：

- **文件與設定**：`README.md`、`docs/DESIGN.md`、`docs/REVIEW_RESPONSE.md`、`config/*.json`、`.gitignore`、`.githooks/pre-commit`
- **Python 核心程式**：`radar/` 全部 16 支模組
- **前端 Dashboard**：`site/index.html`、`site/app.js`、`site/style.css`
- **外部觸發與監控**：`watchdog/apps_script.gs`
- **CI/CD 與部署**：`.github/workflows/daily.yml`、`.github/workflows/watchdog.yml`、`.github/workflows/pages.yml`
- **測試與已提交資料**：`tests/` 全部 9 支檔案（含新增之 `tests/test_parsers.py`）、`data/` 快照與全部 6 筆 Git 歷史提交

---

## 3. 執行過的測試及結果

所有檢查皆以唯讀方式執行（搭配 `PYTHONDONTWRITEBYTECODE=1`，未改動任何程式碼或設定）：

| 檢查項目 | 指令 / 方式 | 結果 | 備註 |
|---|---|---|---|
| 完整單元與整合測試 | `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -t . -v` | **通過（122 / 122，耗時 14.99s）** | 較初審新增 31 項測試；仍有 `ResourceWarning: unclosed file`（`radar/gemini.py:167`）與 `unclosed socket`（`tests/base.py`） |
| 專案內建安全檢查 | `PYTHONDONTWRITEBYTECODE=1 python3 -m radar check` | **通過** | 輸出「安全檢查通過」 |
| Git 全歷史秘密與個資掃描 | 以 `radar.security` 掃描全部 6 筆 commit 之所有追蹤檔案 | **通過（0 筆告警）** | 所有 commit 皆使用 GitHub noreply 信箱 |
| JS / Apps Script 語法驗證 | `node --check site/app.js`、`new Function(...)` 檢查 `watchdog/apps_script.gs`（Node v26.15.1） | **通過** | 無語法錯誤 |
| 邊界缺陷重現驗證 | 以唯讀 Python 腳本實測 `dates.py`、`parsers.py`、`pipeline.py`、`security.py` | **重現多項 Medium 問題** | 詳見第 4 節各問題之重現證據 |

> 註：本機未安裝 `ruff`、`flake8`、`mypy`、`bandit`、`shellcheck`，靜態分析係以逐行人工審查搭配語法驗證與針對性驗證腳本完成。

---

## 4. 問題清單及嚴重程度

在 `c025a62` 上，所有 Critical 與 High 阻斷問題皆已解除。本次複審共確認 **10 項** 有實證之問題：**Critical 0 項、High 0 項、Medium 6 項、Low 4 項**（包含 `c025a62` 修正中發現的新邊界問題與前次延後項目）。

---

### Critical（0 項）

無。

---

### High（0 項）

無。

---

### Medium（6 項）

#### [M-1] `dates.py` 仍將常見百分比、折數與倍數小數誤判為截止日期，會直接把 PTT 信用卡／省錢貼文誤判過期丟棄

1. **問題描述**：
   `c025a62` 雖然把 `ZH_DASH` 中的 `.` 移除，但 **`ZH`（`radar/dates.py:11`）、`ZH_RANGE`（`:13`）與 `ZH_BEFORE`（`:15`）仍使用允許 `.` 作為月日分隔符的 `ZH_DATE`**。
   在 PTT 信用卡板（`ptt_creditcard`）與省錢板（`ptt_lifeismoney`）極常出現「最高回饋到 3.5%」、「最低至 2.5 折」、「調降至 1.5%」、「回饋 1.5 ~ 2.5 倍」、「評分 1.2 - 3.4 分」、「滿 3.5 前往領取」等語句，上述正則會將 `3.5`、`2.5`、`1.5`、`3.4` 直接解析為 **3 月 5 日、2 月 5 日、1 月 5 日、3 月 4 日**。
   更嚴重的是：當貼文發布時間落在「偽日期」之後 60 天內（例如 4 月發布「某信用卡 2027 年新權益，最高回饋到 3.5%」），`dates._build()` 會推算出過去的日期 `2027-03-05`，接著 `pipeline.process()` 在第 136 行判定 `c["deadline"] < t`，**直接把這篇完全有效的新情報當成「已過期」靜默丟棄**！
2. **相關檔案及行數**：
   - `radar/dates.py:10-15`（`ZH_DATE`、`ZH`、`ZH_RANGE`、`ZH_BEFORE`）
   - `radar/pipeline.py:136-138`（`c["deadline"] < t` 直接略過候選）
3. **發生條件**：
   任何來源（尤其是 `ptt_creditcard`、`ptt_lifeismoney`）標題或內文出現「到/至 + 1～12 之間的小數」（如 `3.5%`、`2.5 折`）或「小數 - 小數」（如 `1.5 ~ 2.5 倍`、`1.2 - 3.4 分`）。
4. **可能造成的影響**：
   - 正常且高價值的信用卡回饋／省錢情報被誤判為已過期而直接丟棄（資料遺失）；
   - 若偽日期落在未來，則會憑空加上錯誤截止日，扭曲時效性分數並在錯誤日期自動標記過期。
5. **建議修正方式**：
   - 在 `ZH_DATE` 的日欄位後加上負向前瞻，排除緊接（含空白）百分比／折數／倍數／版本／分數等非日期單位：`(?![\d.%％折倍分元萬億公里])`；
   - 對以 `.` 作為月日分隔符且無年份的日期，要求不位於小數／版本語境（例如 `ZH_RANGE` 若兩側皆用 `.`，應避免匹配單純 `1.5 ~ 2.5 倍` 或僅接受緊接 `日`／星期括號／句尾的 `.` 格式），且 `ZH_BEFORE` 的「前」需排除「前往／前提／前瞻」等雙字詞（例如 `(?<!\w)前(?![往提瞻景面段])`）。
6. **是否有測試可以重現**：
   **是（已實測重現）**。實測於 `2027-04-01` 解析 PTT 貼文 `[情報] XX 信用卡最高回饋到 3.5%`，`parsers.ptt()` 解析出 `deadline = 2027-03-05 23:59:59+08:00`，經 `pipeline.process()` 後輸出 `Stored items: 0, stats: {'candidates': 1, 'expired': 1, 'new': 0}`。另實測 `"最低至 2.5 折"` → `2027-02-05`、`"回饋 1.5 ~ 2.5 倍"` → `2027-02-05`、`"評分 1.2 - 3.4 分"` → `2027-03-04`、`"滿 3.5 前往領取"` → `2027-03-05`。

---

#### [M-2] `site/app.js` 歸檔載入失敗後，每次搜尋打字皆觸發併發重試風暴；另未處理跨檔去重與 6 個月以上本地追蹤呈現

1. **問題描述**：
   `c025a62` 為修正歸檔載入失敗鎖死，在 `site/app.js:147-155` 改為 `data.archiveLoaded = got.every(Boolean)`，但引入了兩個實務問題，並殘留一項體驗缺口：
   1. **無進行中鎖定（in-flight lock）與按鍵重試風暴**：`render()` 同時綁定於 `#q` 的 `input` 事件與 4 個篩選下拉選單（`site/app.js:193`）。當使用者處於「歷史」或「我的追蹤」檢視且有任一份歸檔載入失敗（`!data.archiveLoaded`）時，**每敲一個搜尋字元都會立即重新發起 `Promise.all(6 份歸檔)`**——包含已經載入成功的檔案，且前一批請求尚未返回時不會去重，快速輸入 10 字會瞬間打出 60 個並行請求至 `raw.githubusercontent.com`。
   2. **`ids` 集合未隨迴圈更新且錯誤訊息互蓋**：`site/app.js:149-150` 在 `got.forEach` 內推入項目時未呼叫 `ids.add(o.id)`；且 `showError(failed)` 會覆蓋初始載入顯示的「超過 26 小時沒有成功更新」警告，待重試成功後直接將 `#error` 隱藏。
   3. **超過 6 個月的已歸檔追蹤紀錄仍無法顯示**：`data.archives.slice(-6)` 以外的舊歸檔未載入，即使 `mine.tracking[id]` 在 `localStorage` 中仍保留 `title`、`status`、`note`，在「我的追蹤」頁仍完全看不見。
2. **相關檔案及行數**：
   - `site/app.js:145-156`（`render()` 歸檔載入邏輯）
   - `site/app.js:193`（`input` 事件綁定）
3. **發生條件**：
   使用者在「歷史」或「我的追蹤」頁籤下，遇短暫離線或某歸檔 404/逾時後，在搜尋框輸入文字或切換篩選器。
4. **可能造成的影響**：
   - 對 `raw.githubusercontent.com` 產生大量不必要的重複並行請求，並造成畫面多次閃爍重繪；
   - 覆蓋掉資料過舊（>26h）的系統警示；
   - 超過半年的個人申請／領取紀錄在 UI 中隱形。
5. **建議修正方式**：
   - 以 `Set`（如 `data.loadedArchives`）逐檔記錄已成功載入的歸檔檔名，並加上 `archiveLoading` 旗標防止重複並行；僅在切換檢視（而非搜尋打字）時觸發重試，且 `got.forEach` 內同步執行 `ids.add(o.id)`；
   - 將歸檔錯誤提示與資料過舊提示分開顯示，避免互相覆蓋；
   - 在「我的追蹤」檢視中，對於 `mine.tracking` 存在但不在 `data.items` 的舊紀錄，可於列表底部以簡易卡片顯示本地保存的 `title`、`status`、`note`。
6. **是否有測試可以重現**：
   **是（可由瀏覽器或 Node/jsdom 模擬連續 `input` 事件重現）**。

---

#### [M-3] `translate.py` 忠實度檢查對常見合法繁中譯文過度拒收，且重試時 `u["items"]` 會重複計數（延後項目）

1. **問題描述**：
   `docs/REVIEW_RESPONSE.md` 將此項延後至開啟翻譯前處理，目前仍在程式碼中：
   1. `translate.faithful()`（`radar/translate.py:56-78`）以原始字串集合比對數字與網址，導致 4 種完全忠實的繁體中文譯文遭到拒收：前導補零日期（`2027-01-05` vs `2027 年 1 月 5 日`）、句尾網址緊接英文句點（`https://example.com/a.` vs `https://example.com/a。`）、小數尾零金額（`$20.00` vs `$20`）、以及千位縮寫（`$50k` vs `$50,000`）。
   2. `translate.py:156`：`u["items"] += any(f in tr for f in FIELDS)`。當項目有兩個待譯欄位且第 1 次僅成功 1 欄，第 2 次重試另一欄就算失敗，因第 1 欄已存在於 `tr`，仍會重複把 `u["items"]` 加 1。
   3. `translate.py:117`：僅檢查 `"timed out" in str(e)`，未如 `fetch.py:59` 檢查 `isinstance(getattr(e, "reason", e), TimeoutError)`。
2. **相關檔案及行數**：
   - `radar/translate.py:56-78, 117, 150-156`
3. **發生條件**：
   將 `config/resource_budget.json` 的 `translation.enabled` 改為 `true` 並設定 `GEMINI_API_KEY` 後。
4. **可能造成的影響**：
   目前因翻譯預設關閉無立即影響；但一旦開啟，會造成大量合法譯文被丟棄並隔天重複佔用每日 1 次的免費翻譯配額，且用量統計失真。
5. **建議修正方式**：
   - 啟用翻譯前，先將 `_numbers()` 正規化為數值（去除前導零與無意義小數尾零），網址比對前去除尾端英文句點等標點；改用本輪實際新增譯文旗標遞增 `u["items"]`；補上 `TimeoutError` 型別判斷。
6. **是否有測試可以重現**：
   **是（已實測重現）**。4 種忠實譯文傳入 `translate.faithful()` 均回傳 `False`。

---

#### [M-4] `parsers.culture()` 的「萬」獎金負向排除清單過窄，仍將非獎金數量詞誤判為百萬級獎金

1. **問題描述**：
   `c025a62` 將 `culture()` 的獎金正規式改為 `r"(\d{1,3})\s*萬(?!\s*[人次名件份張位])"`（`radar/parsers.py:168`）。由於採用黑名單負向前瞻，只要「萬」後面不是那 7 個單字（例如「200 萬**市民**」、「50 萬**字**劇本」、「10 萬**點閱**」、「30 萬**冊**」、「20 萬**觀眾**」、「10 萬**家**企業」），依然會被直接解析為 NT\$2,000,000、NT\$500,000、NT\$100,000 的最高獎金。
2. **相關檔案及行數**：
   - `radar/parsers.py:168-169`
3. **發生條件**：
   文化部競賽說明文出現「數字 + 萬 + 非 `[人次名件份張位]` 單位」（如市民、字、筆、冊、觀眾、點閱、家）。
4. **可能造成的影響**：
   無現金獎金或低獎金的文化競賽獲得不實的百萬獎金標示與最高 20 分的價值分數，誤導使用者並擠壓真正高價值機會的推薦名額。
5. **建議修正方式**：
   - 改採**正向白名單**匹配獎金語境：例如 `r"(?:獎金|總獎|首獎|金獎|銀獎|銅獎|特優|優選|佳作|最高|NT\$?|新台幣)[^\d]{0,8}(\d{1,3})\s*萬"` 或 `r"(\d{1,3})\s*萬\s*(?:元|獎金|新台幣)"`。
6. **是否有測試可以重現**：
   **是（已實測重現）**。輸入「全台灣超過 200 萬市民共同參與的攝影競賽」、「募集 50 萬字劇本創作徵件活動」、「累積突破 10 萬點閱與討論」，`parsers.culture()` 分別輸出「最高獎金約 NT\$2,000,000」、「NT\$500,000」、「NT\$100,000」。

---

#### [M-5] `pipeline.py` 之 `report()` 未傳入剩餘時間上限，且提早截止活動無法更新既有紀錄

1. **問題描述**：
   1. **`report()` 缺少 `max_seconds` 限制**：`c025a62` 已為正常流程的摘要與恢復通知傳入 `max_seconds=soft_end - 5 - time.monotonic()`，但 `radar/pipeline.py:196` 的 `report()` 仍呼叫預設 `max_seconds=30` 的 `notify.send()`。若任務在執行後期（例如第 55 秒後）才觸發 `INTERNAL_ERROR`，`report()` 遇 Slack 異常最多等待 30 秒，總耗時超過 `daily.yml` 的 `timeout 80`，會先被 `SIGTERM` 終止而**來不及執行第 200 行 `util.write_json(status_path(), status)`**。
   2. **提早截止的活動更新被丟棄（延後項目）**：`radar/pipeline.py:136` 在 `dedupe.find()` 之前即以 `if c["deadline"] and c["deadline"] < t: continue` 略過候選。若非 `full_snapshot` 來源（例如 Devpost、Superteam、DEV）將既有未過期活動提早結束，系統不會更新或標記過期，該機會會維持過時的未來截止日直到原期限到期。
2. **相關檔案及行數**：
   - `radar/pipeline.py:136-138`
   - `radar/pipeline.py:194-200`
3. **發生條件**：
   - 流程後半段發生 `INTERNAL_ERROR` 且 Slack 同時逾時／5xx；
   - 非 `full_snapshot` 來源將進行中活動的截止日提早改至過去時間。
4. **可能造成的影響**：
   - `INTERNAL_ERROR` 狀態未能寫入 `status.json`（改由 `daily.yml` 補發 `WORKFLOW_FAILED`）；
   - 已提早關閉的活動在 Dashboard 與推薦中仍顯示有效。
5. **建議修正方式**：
   - 在 `report()` 內傳入 `max_seconds=soft_end - 5 - time.monotonic()`（當 `budget` 尚未載入時使用預設 `soft_runtime_seconds=75`）；
   - 視需求評估在 `c["deadline"] < t` 時先檢查是否存在對應之未過期既有紀錄，若有則標記為 `Expired`。
6. **是否有測試可以重現**：
   **是（可由單元測試重現）**。

---

#### [M-6] `site/app.js` 與 `radar/__main__.py` 仍缺乏自動化測試覆蓋

1. **問題描述**：
   `c025a62` 已補齊 7 支解析器、歸檔、`HTTPException`、不完整 gzip 與轉址測試（測試總數 91 → 122，進步顯著），但以下兩塊使用者直接互動的元件仍為 **0 自動化測試**：
   - **`site/app.js`**：包含 `visible()` 篩選與排序、`statusOf()` 狀態覆寫、`mergePrivate()` 個人資料合併驗證、`render()` 歸檔載入與失敗重試（正是本次 [M-2] 未被自動化測試攔截的區域）；
   - **`radar/__main__.py`**：包含 CLI 參數分派、`alert` 指令與本機 `serve()` 的路徑穿越防護（確保 `/../private/` 與符號連結無法讀出 `private/`）。
2. **相關檔案及行數**：
   - `site/app.js:1-225`
   - `radar/__main__.py:1-112`
3. **發生條件**：
   未來維護或擴充前端篩選、個人資料匯入格式或本機伺服器路由時。
4. **可能造成的影響**：
   前端資料合併／歸檔重試或本機 `serve()` 存取控制若發生迴歸錯誤，不會在測試階段被攔截。
5. **建議修正方式**：
   - 沿用 `tests/test_apps_script.py` 的模式，以 Node 測試 `site/app.js` 的純邏輯函式（`mergePrivate`、`statusOf`、`safeUrl`、`base`、`dueText` 與歸檔重試狀態）；
   - 新增針對 `radar/__main__.py` `serve()` 的本機 HTTP 測試，驗證 `/site/`、`/data/` 回傳 200，而 `/private/`、`/../private/`、`/.env`、`/.git/config` 均回傳 404。
6. **是否有測試可以重現**：
   目前確實無任何測試檔匯入 `radar.__main__` 或執行 `site/app.js`。

---

### Low（4 項）

#### [L-1] `watchdog/apps_script.gs` 仍以經過小時數（`> 23h`）而非日曆日期做告警去重

1. **問題描述**：
   `radar/watchdog.py` 已全面改用台北時區日曆日期判定避免排程飄移漏報，但 `watchdog/apps_script.gs:84` 仍使用 `Date.now() - alerted > 23 * 3600 * 1000`。若第 1 天因 Google Apps Script 系統延遲或手動執行 `check()` 落於 `12:20`，而第 2 天觸發於 `11:15`（`nearMinute(30)` 合法誤差範圍內），間隔僅 22 小時 55 分鐘（`< 23h`），第 2 天的真實告警會被靜默跳過。
2. **相關檔案及行數**：
   - `watchdog/apps_script.gs:83-87`
3. **發生條件**：
   前一天 `check()` 執行時間比隔天晚超過 1 小時，且兩天任務皆處於逾期狀態。
4. **可能造成的影響**：
   連續故障時漏寄隔天的 Email 提醒。
5. **建議修正方式**：
   - 改為比對台北日曆日期：`day(alerted) !== day(Date.now())`（`alerted` 為 `0` 時 `day(0)` 為 `1970-01-01`，必定不等於今日）。
6. **是否有測試可以重現**：
   **是**（可在 `tests/test_apps_script.py` 傳入 `props={"alertedAt": String(Date.parse("2027-01-04T12:20:00+08:00"))}` 與 `now="2027-01-05T11:15:00+08:00"` 重現漏寄）。

---

#### [L-2] `security.py` 對 `REVIEW_REPORT.md` 整檔豁免路徑檢查，且網址查詢參數含 `/home/` 或 `/Users/` 會觸發假陽性

1. **問題描述**：
   1. `radar/security.py:22, 57-58` 設定 `EXAMPLE_PATHS = {"REVIEW_REPORT.md"}`，直接略過該檔案全部的「本機使用者路徑」掃描。若未來有人在該報告中不小心貼入真實本機絕對路徑，提交前檢查不會攔截。
   2. `radar/security.py:21` 的 `(?<![\w.])/(?:Users|home)/[A-Za-z][\w.-]*/` 雖正確放行 `https://a.example/home/deals/1`，但對於查詢參數中帶有路徑的外部網址（例如 `https://example.com/?next=/home/app/`）仍會觸發假陽性，導致該外部機會被 `security.unsafe()` 誤略過（不會阻斷提交，但會漏收該筆機會）。
2. **相關檔案及行數**：
   - `radar/security.py:21-22, 57-58`
3. **發生條件**：
   外部機會網址或描述含 `=/home/.../`，或 `REVIEW_REPORT.md` 意外寫入真實本機路徑。
4. **可能造成的影響**：
   極少數合法外部機會被誤篩掉；對 `REVIEW_REPORT.md` 的路徑防線失效。
5. **建議修正方式**：
   - 在 `REVIEW_REPORT.md` 中避免書寫形似真實路徑的字面字串並移除 `EXAMPLE_PATHS` 豁免；路徑正則可補上排除 `=`（`(?<![\w.=])`）以降低 URL 查詢參數假陽性。
6. **是否有測試可以重現**：
   **是（已實測重現）**。`security.scan_text("data/x", "https://example.com/?next=/home/app/")` 回傳 `['data/x:1 疑似 本機使用者路徑']`。

---

#### [L-3] 資源未關閉警告與次要邊界瑕疵（延後項目彙整）

1. **問題描述**：
   1. `radar/gemini.py:167`：`open(path, encoding="utf-8").read()` 未使用 `with`，每次執行 `unittest` 均觸發 `ResourceWarning: unclosed file`；
   2. `tests/base.py:70-71`：測試用 `ThreadingHTTPServer` 未於結束時關閉，觸發多則 `ResourceWarning: unclosed socket`；
   3. `radar/gemini.py:10`：`PRIVATE = util.ROOT / "private"` 在模組匯入期固定，與其他模組動態讀取 `util.ROOT` 不一致；
   4. `radar/gemini.py:131-133`：`_extract()` 遞迴解析第一個含 `'"results"'` 子字串的值失敗時直接拋出例外，不會繼續嘗試同一 dict 的後續欄位；
   5. `radar/fetch.py:47`：`r.headers.get("Content-Encoding") == "gzip"` 區分大小寫，若遠端回傳 `GZIP` 或 `gzip ` 會直接當成未壓縮內容交給解析器。
2. **相關檔案及行數**：
   - `radar/gemini.py:10, 131-133, 167`
   - `radar/fetch.py:47`
   - `tests/base.py:70-71`
3. **發生條件**：
   測試執行、CLI 匯入含多欄位外層 JSON 的 Gemini 回覆、或來源回應標頭 `Content-Encoding` 大小寫不標準時。
4. **可能造成的影響**：
   測試輸出噪音、極少數手動匯入失敗或解析失敗。
5. **建議修正方式**：
   - `gemini.py:167` 改用 `Path(path).read_text(encoding="utf-8")`，`PRIVATE` 改為函式，`_extract()` 遞迴捕捉 `GeminiError` 後繼續迴圈；
   - `fetch.py:47` 改為 `(r.headers.get("Content-Encoding") or "").strip().lower() == "gzip"`；
   - `tests/base.py` 透過 `atexit` 註冊 `httpd.shutdown()` / `httpd.server_close()`。
6. **是否有測試可以重現**：
   檔案與 socket 警告於每次 `unittest` 皆直接輸出。

---

#### [L-4] 文件／文案與次要維護性細節（延後項目彙整）

1. **問題描述**：
   1. `radar/analyze.py:147`：`convenience` 評分說明在 `o["how_to_participate"]` 為空（得 0 分）時仍硬寫輸出「有參與步驟」；
   2. `radar/pipeline.py:34`：`due_sources()` docstring 描述「先看優先度，再看最久沒成功的」，實際排序鍵是先看逾期倍率 `-hours / interval_hours`；
   3. `radar/notify.py:89-91`：`worth = sum(1 for o in new if o in picks)` 搭配 `max(worth, len(picks))` 恆等於 `len(picks)`，`worth` 計算為冗餘；
   4. `.github/workflows/daily.yml:60-63`：第 3 次 `git push` 失敗後仍多執行一次 `git pull -q --rebase` 才 `exit 1`；
   5. `config/resource_budget.json` 的 `discovery.max_requests_per_source`、`github_actions.max_runtime_per_job_minutes`、`translation.provider` 僅為文件展示欄位，未在 `budget.load_budget()` 強制校驗。
2. **相關檔案及行數**：
   - `radar/analyze.py:146-148`、`radar/pipeline.py:34-41`、`radar/notify.py:89-91`、`.github/workflows/daily.yml:60-63`、`config/resource_budget.json:5, 11, 27`
3. **發生條件**：
   閱讀評分明細、調整設定檔或維護排程時。
4. **可能造成的影響**：
   文案與實際行為輕微落差，不影響核心執行正確性。
5. **建議修正方式**：
   於後續維護時順手對齊文案、移除冗餘計算，並僅在 `n < 3` 時執行 `git pull --rebase`。
6. **是否有測試可以重現**：
   可直接由程式碼靜態確認。

---

## 5. 各問題修正建議總覽

- **日期與獎金解析準確度（M-1、M-4）**：為 `dates.py` 補上小數／折數／百分比／倍數的負向前瞻排除，避免誤殺 PTT 信用卡與省錢情報；將 `culture()` 的「萬」獎金由負向黑名單改為正向獎金關鍵字白名單。
- **前端歸檔載入穩定性（M-2）**：在 `site/app.js` 加入逐檔載入紀錄與 in-flight 鎖定，避免搜尋打字觸發重試風暴，並補上 `ids.add()` 與錯誤訊息隔離。
- **翻譯啟用前準備（M-3）**：啟用 Gemini 免費翻譯前，改善 `faithful()` 數值與句尾網址正規化、修正 `u["items"]` 計數與 `TimeoutError` 型別判斷。
- **邊界穩定性與測試補齊（M-5、M-6、L-1～L-4）**：為 `report()` 補上 `max_seconds` 上限、補寫 `site/app.js` 與 `radar/__main__.py` 自動化測試、將 `apps_script.gs` 去重改為日曆日期，並清理檔案／socket 警告與文案小瑕疵。

---

## 6. 沒有發現問題的檢查項目

經全專案複查，以下項目實作嚴謹且經本次變更進一步強化，未發現問題：

- **備援補跑與未執行偵測狀態機**：`ALL_SOURCES_FAILED` 不寫入單源冷卻、`NOTHING_DUE` 不算成功、`last_notified_at` 僅於實際送達 Slack 後寫入、`watchdog.was_alerted()` 與 `evaluate()` 共用同一判斷邏輯、`MONTHLY_*` 預算耗盡不誤發恢復通知。
- **零成本與 AI 呼叫防呆**：預設不呼叫任何 AI API；`budget.load_budget()` 嚴格鎖死付費上限為 0 與手動 Gemini 模式；三個 GitHub Actions Workflow 均鎖定 `ubuntu-latest`、`timeout-minutes: 2` 且第一步先驗證 Repository 為 `public`。
- **憑證隔離與提交安全**：全部 6 筆歷史 commit 掃描結果為 0 筆敏感資訊；所有提交均採 GitHub noreply 信箱；`security.unsafe()` 同時檢查 JSON 與原始字串葉節點；`FORBIDDEN_PATHS` 已與 `.gitignore` 對齊（含 `.gemini/`、`.antigravity/`、`.claude/`、`.clasp*.json`）；`git show` 失敗即中止提交；Slack Webhook 與 Gemini API 均禁用 HTTP 轉址。
- **網路容錯與過載防護**：來源端具備 3 MB 壓縮前後上限、20 秒單請求總時限、每來源 200 筆處理上限（下架比對保留完整 URL）、3 秒去重時限、XML 全檔（含 UTF-16）`<!ENTITY` 攔截、以及 `HTTPException`／不完整 gzip 攔截重試。
- **前端防 XSS 與隱私隔離**：全程 DOM API 渲染（無 `innerHTML`）、嚴格 CSP 與 `no-referrer`、`safeUrl()` 限制 `http:`/`https:`、`mergePrivate()` 阻擋 Prototype Pollution、`radar serve` 僅綁定 `127.0.0.1` 並以 `Path.resolve()` 防範路徑穿越。
- **Workflow 權限與時區**：最小權限、40 碼 SHA 鎖定、`concurrency` 防併發、`daily.yml` 保存步驟失敗必觸發 `WORKFLOW_FAILED`、排程時區（10:17／11:30 台北時間）正確。

---

## 7. 尚未驗證或無法確認的項目

以下項目因屬線上外部服務或帳戶設定，未能於本機離線環境實測，上線後請實際觀察確認：

1. **GitHub Actions 實機排程與外部來源封鎖情形**：13 個啟用來源（特別是 PTT、文化部、CheapShark、Devpost、Superteam）在 GitHub Actions Azure Runner IP 上是否會被限流或封鎖，需上線後觀察 `python3 -m radar sources`。
2. **Gemini API 免費層（`gemini-3.5-flash-lite`）實際請求相容性**：因預設關閉且無 API Key，未實測 `generationConfig.responseFormat.text` 與 15 秒逾時在真實 API 上的表現；開啟前務必先手動單次驗證並確認專案未綁定帳單。
3. **GitHub Actions 鎖定 SHA 與最新官方發行版本對應關係**：未連線 GitHub API 核對 4 個 40 碼 commit SHA。
4. **GitHub 帳戶與第三方平台外部設定**：Secret scanning / Push protection、帳戶 US\$0 預算硬上限、Slack Incoming Webhook 投遞、GitHub Pages 發布及 Google Apps Script 授權與 Token 最小權限範圍。
5. **跨瀏覽器／行動裝置實機 Dashboard 體驗**：未於實體 Safari／Chrome 行動裝置測試操作與匯出匯入流程。

---

## 8. 整體風險評估

| 面向 | 風險等級 | 摘要評價 |
|---|---|---|
| 1. 功能正確性 | **低～中** | 初審 Critical 備援假恢復與多數解析 Bug 已修復；剩餘最明顯功能問題為 `dates.py` 誤判百分比／折數小數（M-1）與 `culture()` 非獎金「萬」字（M-4） |
| 2. 安全性 | **低** | 三層隔離、憑證防護、`unsafe()` 原文掃描、XML 全檔檢查、Slack 禁轉址、CSP 與最小權限均完善；無高風險漏洞 |
| 3. 穩定性 | **低** | 網路例外、不完整 gzip、過載時限、Slack 等待上限與未送達告警重試均已到位；僅剩 `report()` 未傳 `max_seconds`（M-5）與前端離線打字重試風暴（M-2） |
| 4. 架構與維護性 | **低** | 結構精簡清晰、零外部套件相依、變更回應紀錄完整；僅有少量文案與資源關閉細節可改善（L-3、L-4） |
| 5. 效能與成本 | **低** | 零成本防呆嚴謹，已具備時間、筆數與容量上限；若未來開啟翻譯須先處理 M-3 以免浪費免費配額 |
| 6. 測試品質 | **低～中** | 122 項測試全數通過且涵蓋 11 支解析器、備援故障、歸檔與斷網情境；僅剩 `site/app.js` 與 `radar/__main__.py` 尚未自動化測試（M-6） |
| 7. 部署與 GitHub Actions | **低** | 三個 Workflow 皆檢查 Public、鎖定 SHA、最小權限且保存失敗必告警；排程與時區正確 |

---

## 9. 是否建議進入正式使用

**建議：可以進入正式使用（有條件通過）**。

經過 `c025a62` 修正後，本專案已無任何 Critical 或 High 等級的安全性、穩定性或核心流程阻斷問題，122 項自動化測試覆蓋完整，具備良好的上線品質。

**上線附帶條件**：
1. 保持 `translation.enabled: false`（預設關閉），待完成 [M-3] 並以真實 API Key 實測後再考慮開啟免費翻譯；
2. 建議上線初期儘速優先修補 **[M-1]**（避免 PTT 信用卡／省錢貼文因 `3.5%`、`2.5 折` 被誤判過期丟棄）與 **[M-2]**（前端歸檔失敗時避免打字觸發請求風暴）；
3. 首次上線後觀察前 2～3 天的 `daily-radar`、`watchdog` 與 Apps Script 執行紀錄，確認各來源於 GitHub Runner 環境皆可正常存取。

---

## 10. 優先修正清單

### P1 — 建議上線初期優先修正（Medium）

1. **[M-1] 修正 `dates.py` 將百分比／折數／倍數小數誤判為截止日**（`radar/dates.py:10-15`）
   - 避免 PTT 信用卡板「最高回饋到 3.5%」、省錢板「最低至 2.5 折」被解析成假日期甚至直接當作已過期丟棄。
2. **[M-2] 修正 `site/app.js` 歸檔失敗後搜尋打字觸發併發重試風暴**（`site/app.js:145-156, 193`）
   - 加入逐檔快取與進行中鎖定，僅於切換檢視重試，並修正 `ids.add()` 與不覆蓋 26h 過舊提示。
3. **[M-4] 改寫 `parsers.culture()` 獎金「萬」正則為正向白名單**（`radar/parsers.py:168`）
   - 避免「200 萬市民」「50 萬字」「10 萬點閱」誤判為百萬獎金。
4. **[M-5] 為 `pipeline.py` 的 `report()` 補上 `max_seconds` 剩餘時間上限**（`radar/pipeline.py:194-200`）；並視需求評估是否處理提早截止更新（`radar/pipeline.py:136`）。
5. **[M-6] 補齊 `site/app.js` 與 `radar/__main__.py`（含 `serve()` 路徑穿越）自動化測試**。
6. **[M-3] 開啟免費翻譯前修正 `translate.faithful()` 與 `u["items"]` 計數**（`radar/translate.py:56-78, 117, 156`）。

### P2 — 後續維護排程改善（Low）

7. **[L-1]** 將 `watchdog/apps_script.gs:84` 告警去重由 `> 23h` 改為台北日曆日期比對。
8. **[L-2]** 移除 `security.py` 對 `REVIEW_REPORT.md` 的整檔路徑豁免（`EXAMPLE_PATHS`），並微調正則減少查詢參數 `=/home/` 假陽性。
9. **[L-3]** 修正 `gemini.py:167` 未關檔、`gemini.py:10` 匯入期路徑、`gemini.py:131` `_extract()` 過早中止、`fetch.py:47` 大小寫 `Content-Encoding` 與 `tests/base.py` 未關 socket 警告。
10. **[L-4]** 整理 `analyze.py:147` 文案、`pipeline.py:34` docstring、`notify.py:89` 冗餘 `worth` 與 `daily.yml:60` 第 3 次多餘 `git pull --rebase`。
