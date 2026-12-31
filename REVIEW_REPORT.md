# Hidden Opportunity Radar — 獨立 Code Review 報告

- **Review 對象**：`hidden-opportunity-radar`（HEAD commit `a52605a`）
- **Review 日期**：2026-12-31
- **審查角色**：資深 Staff Software Engineer（獨立審查，僅讀取分析，未修改任何專案原始檔）

---

## 1. 專案架構摘要

本專案是一套零第三方套件相依（僅使用 Python 標準函式庫 + 原生瀏覽器 JS + Google Apps Script）的自動化機會探索與通知系統，整體資料流與安全邊界分為三層：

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
    ├─ notify.py      ：Slack Block Kit 摘要／錯誤去重／恢復通知
    ├─ gemini.py      ：公開待分析佇列產生 + 本機 private/ 手動匯出與匯入驗證
    ├─ watchdog.py    ：唯讀判斷每日任務是否逾時與推算是否需發恢復通知
    └─ security.py    ：秘密、個資、禁止路徑與 Git 提交身分（noreply）檢查

[呈現與資料層]
  ├─ data/            ：公開 JSON/MD 狀態與機會資料（進 Git）
  ├─ site/            ：純靜態 Dashboard，從 GitHub Raw 讀取 data/，個人追蹤與 Gemini 結果僅存瀏覽器 localStorage
  └─ private/         ：本機個人資料與 Gemini 批次檔（.gitignore + pre-commit + FORBIDDEN_PATHS 排除）
```

整體設計思維相當清晰：零付費防呆、外部內容不可信假設、三層資料隔離、以及提交前身分與秘密防護都有明確考量。然而在獨立深挖邊界條件、失敗恢復路徑與跨模組互動後，仍發現數項被現有測試遮蔽的重要缺陷。

---

## 2. Review 範圍

本次針對 commit `a52605a` 全專案進行全量閱讀與靜態／動態驗證（共 47 個追蹤檔案）：

- **文件與設定**：`README.md`、`docs/DESIGN.md`、`config/*.json`、`.gitignore`、`.githooks/pre-commit`
- **Python 核心程式**：`radar/` 全部 16 支模組
- **前端 Dashboard**：`site/index.html`、`site/app.js`、`site/style.css`
- **外部觸發與監控**：`watchdog/apps_script.gs`
- **CI/CD 與部署**：`.github/workflows/daily.yml`、`.github/workflows/watchdog.yml`、`.github/workflows/pages.yml`
- **測試與已提交資料**：`tests/` 全部 8 支檔案、`data/` 現行快照與全部 5 筆 Git 歷史提交

---

## 3. 執行過的測試及結果

所有指令均採唯讀方式執行（搭配 `PYTHONDONTWRITEBYTECODE=1`，未改動任何既有檔案）：

| 檢查項目 | 指令 / 方式 | 結果 | 備註 |
|---|---|---|---|
| 既有單元與整合測試 | `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -t . -v` | **通過（91 / 91，耗時 7.99s）** | 出現 `ResourceWarning: unclosed file`（`radar/gemini.py:167`）與 `unclosed socket`（`tests/base.py` / `radar/fetch.py:72`） |
| 專案內建安全檢查 | `PYTHONDONTWRITEBYTECODE=1 python3 -m radar check` | **通過** | 輸出「安全檢查通過」 |
| Git 全歷史秘密與個資掃描 | 以 `radar.security` 掃描全部 5 筆 commit 之所有追蹤檔案 | **通過（0 筆告警）** | 所有 commit 皆使用 GitHub noreply 信箱 |
| Python 語法 AST 檢查 | `ast.parse` 檢查 `radar/*.py` 與 `tests/*.py`（Python 3.9.9） | **通過** | 無語法錯誤 |
| JS / Apps Script 語法檢查 | `node --check site/app.js` 與 `new Function(...)` 驗證 `watchdog/apps_script.gs`（Node v26.15.1） | **通過** | 無語法錯誤 |
| 設定檔鍵值使用率比對 | 比對 `config/*.json` 與 `radar/`、`site/` 程式碼 | **發現未使用設定** | `settings.json` 的 `usd_to_twd` 等鍵值未被程式碼讀取（見問題 L-1） |
| 針對性缺陷重現驗證 | 執行唯讀 Python 驗證腳本重現多項邊界情境 | **成功重現多項缺陷** | 詳見第 4 節各問題之「是否有測試可以重現」 |

> 註：本機未安裝 `ruff`、`flake8`、`mypy`、`bandit`、`shellcheck`，因此靜態分析係以人工逐行審查搭配 Python AST 與自訂驗證腳本完成。

---

## 4. 問題清單及嚴重程度

總計發現 **16 項** 有實證之問題：**Critical 1 項、High 4 項、Medium 9 項、Low 2 項（含多項細部程式碼品質改善）**。

---

### Critical（1 項）

#### [C-1] 08:47 全來源失敗後，10:17 備援排程不會重試任何失敗來源，反而「零抓取」並誤判恢復成功

1. **問題描述**：
   系統設計（`README.md`、`docs/DESIGN.md`）預期當 08:47 主要任務因暫時性網路異常失敗（`ALL_SOURCES_FAILED`）時，相隔 90 分鐘（超過 60 分鐘冷卻期）的 10:17 GitHub 備援排程會自動重試。
   但實際上，08:47 全來源失敗時，`pipeline._run()` 會先執行 `update_state()` 把所有失敗來源的 `last_attempt_at` 寫成 `08:47`、`consecutive_failures` 設為 `1` 並存進 `state.json`。等到 10:17 備援排程以 `force=False` 執行時：
   - `budget.check()` 通過（已超過 60 分鐘冷卻）；
   - 但 `due_sources()` 判斷 `need = 20`（失敗 1 次需等 20 小時），而 `hours = 1.5 < 20`，因此**把 08:47 失敗的來源全部略過**。
   - 若此時沒有其他到期來源（`due == []`），`if due and len(failed) == len(due):` 為 `False`，程式不會回報失敗，反而以 **0 筆請求** 繼續往下執行：發出「今天沒有值得推薦的機會」、清除 `active_error`、發出錯誤的 **`🟢 SUCCESS｜已恢復正常執行`**、更新 `last_success_at` 為今日，連帶讓 11:30 的 Watchdog 與 Google Apps Script 全部靜默。
   - 若當時恰好有 1～3 個未輪到的低優先來源到期，備援排程也只會抓這幾個低優先來源，完全不會重試 08:47 失敗的主要來源，卻直接清除全來源失敗狀態。
2. **相關檔案及行數**：
   - `radar/pipeline.py:33-42`（`due_sources` 以 `last_attempt_at` 與 `need=20` 濾掉剛失敗來源）
   - `radar/pipeline.py:229-245`（`ALL_SOURCES_FAILED` 寫入 `state.json`，且 `due == []` 不視為失敗）
   - `radar/pipeline.py:278-291`（誤發 `recovered` 並寫入 `last_success_at`）
   - `tests/test_pipeline.py:65-77`（`test_backup_run_after_primary` 未斷言 HTTP 命中數與來源 `last_success_at`，因此完全沒測出此問題）
3. **發生條件**：
   08:47 主要排程發生全來源失敗（或部分來源失敗）後，10:17 備援排程（非 `--force`）執行時，即使目標網站依然完全故障（例如持續 HTTP 404/503）。
4. **可能造成的影響**：
   - 核心的「備援補跑」機制實質完全失效；
   - 故障尚未排除卻發送「已恢復正常執行」與空摘要，誤導使用者；
   - `last_success_at` 被更新為今日，導致 GitHub `watchdog` 與 Google Apps Script `check()` 雙重失明一整天；
   - 白白消耗 1 次每月執行額度。
5. **建議修正方式**：
   - 區分「上次整批失敗（`ALL_SOURCES_FAILED`）」與單一來源連續失敗退避：例如當 `status.get("active_error", {}).get("code") == "ALL_SOURCES_FAILED"`（或 `ALL_SOURCES_FAILED` 分支不將整批失敗寫入 `last_attempt_at` / 單源退避，僅記錄在 `status` 與 `usage`），使 10:17 備援排程能真正重新抓取原先應抓的來源；
   - 當 `not due`（本次沒有任何啟用來源被安排抓取）時，不應視為「成功恢復」並清除 `active_error` 或更新 `last_success_at`（若所有啟用來源都未到期，應略過發摘要與清除錯誤）；
   - 補強 `test_backup_run_after_primary`，同時斷言 10:17 確實發出 HTTP 請求、且在來源仍回 404 時 10:17 必須繼續回傳退出碼 `3` 而非誤報恢復。
6. **是否有測試可以重現**：
   **是（已實測重現）**。實測於 `08:47` 讓唯一來源回 404（退出碼 3、HTTP 1 次），來源維持 404 不變，於 `10:17` 呼叫 `pipeline.run()`，結果回傳退出碼 `0`、**新增 HTTP 請求數為 `0`**、發送 `🔵 INFO｜今天沒有值得推薦的機會` 與 `🟢 SUCCESS｜已恢復正常執行`，且 `status.json` 的 `last_success_at` 更新為 `10:17`。

---

### High（4 項）

#### [H-1] `security.unsafe(o)` 掃描 JSON 轉義字串，與 `queue.md` 原文寫入不一致，單筆外部資料即可癱瘓每日提交

1. **問題描述**：
   為了防止單筆可疑外部內容阻擋整天資料提交，`pipeline.py` 在存檔前先以 `security.unsafe(o)` 過濾每一筆機會。但 `security.unsafe(obj)` 掃描的是 `json.dumps(obj, ensure_ascii=False)` 的輸出：字串中的雙引號 `"` 會被轉義為 `\"`（例如 `secret: \"supersecret123\"`），導致 `SECRETS` 中「寫死的密碼或金鑰」規則（要求 `[:=]\s{0,5}["']`）因前面多了一個反斜線 `\` 而**完全無法匹配**。
   然而後續 `gemini.build_queue()` 會把同一筆機會的 `title` 以**未轉義的純文字**寫入 `data/gemini_queue/queue.md`。接著 `.github/workflows/daily.yml` 執行 `python3 -m radar check --staged` 掃描 `queue.md` 時立刻命中規則並中斷提交。
2. **相關檔案及行數**：
   - `radar/security.py:58-60`（`unsafe()` 僅掃描 `json.dumps(obj, ensure_ascii=False)`）
   - `radar/security.py:18-19`（`寫死的密碼或金鑰` 正規表示式未考量 JSON `\"`）
   - `radar/gemini.py:42-48`（`build_queue()` 將 `title` 原文寫入 `queue.md`）
   - `.github/workflows/daily.yml:50-65`（`radar check --staged` 失敗導致整日資料無法提交）
3. **發生條件**：
   任何高分且進入 Gemini 佇列的外部機會標題（例如 Hackathon、開發者工具或 PTT 貼文標題）包含關鍵字（`secret`、`password`、`api_key` 等）後接冒號／等號與 8 字元以上雙引號字串（例如 `secret` + `: "<8 字元以上無空白字串>"`）。
4. **可能造成的影響**：
   - 外部資料可造成單筆毒化（Denial of Service），讓 `daily.yml` 每天在 `radar check --staged` 步驟失敗並觸發 `WORKFLOW_FAILED`；
   - 因 Slack 摘要已在 `git commit` 之前送出，且 `status.json` 無法推送回 Repo，會導致備援排程重複執行並重複寄送 Slack 摘要，直到該外部項目從來源消失。
5. **建議修正方式**：
   - 修改 `security.unsafe(obj)`：除掃描 `json.dumps(obj, ensure_ascii=False)` 外，應遞迴取出 `obj` 中所有原始 `str` 葉節點（未經 JSON 轉義）逐一交給 `scan_text("data/", s)` 檢查，確保與 Markdown/純文字檔的檢查結果完全一致。
6. **是否有測試可以重現**：
   **是（已實測重現）**。將標題設為 `Hackathon ` + `"secret"` + `: "` + `"x" * 12` + `" challenge` 並以 `{"title": ...}` 呼叫 `security.unsafe(o)` 回傳 `False`，但將同一標題寫入 `queue.md` 格式後呼叫 `security.scan_text(...)` 回傳 `['data/gemini_queue/queue.md:1 疑似 寫死的密碼或金鑰']`。

---

#### [H-2] 未攔截 `http.client.HTTPException` 與損毀 gzip 的 `EOFError`/`zlib.error`，破壞「翻譯／通知不中斷任務」保證與重試機制

1. **問題描述**：
   Python 標準函式庫中，`http.client.IncompleteRead`、`http.client.BadStatusLine`、`http.client.LineTooLong` 等例外繼承自 `http.client.HTTPException`（`Exception` 子類），**並非 `OSError` 或 `ValueError` 子類**（僅 `RemoteDisconnected` 多重繼承自 `ConnectionResetError`）。此外，中斷或損毀的 gzip 回應在解壓時可能拋出 `EOFError` 或 `zlib.error`（同樣非 `OSError`）。
   目前三個網路呼叫點皆未攔截上述例外：
   - `radar/translate.py:116` 僅 `except (OSError, urllib.error.URLError)`：與函式註解「不拋出例外」及設計文件「翻譯失敗時任務仍算成功」矛盾，一旦 Gemini 回應中途斷流（`IncompleteRead`）即直接拋出未預期例外，導致整支 `pipeline.run()` 進入 `INTERNAL_ERROR` 失敗；
   - `radar/notify.py:173` 僅 `except (OSError, ValueError)`：與函式註解「任何失敗都不拋出例外」矛盾，若 Slack 回應異常（`BadStatusLine`/`IncompleteRead`），會直接中斷 `pipeline._run()`，導致後續 `store.save()`、`state.json` 與 `status.json` 全部未寫入；
   - `radar/fetch.py:45-59` 僅 `except (urllib.error.URLError, OSError)`：來源網站發生 `IncompleteRead`/`BadStatusLine` 或截斷 gzip 時不會觸發暫時性重試，而是落入 `pipeline.collect()` 被誤記為 `PARSE_INCOMPLETEREAD` / `PARSE_EOFERROR`。
2. **相關檔案及行數**：
   - `radar/fetch.py:45-59`
   - `radar/translate.py:111-119`
   - `radar/notify.py:165-175`
3. **發生條件**：
   任何遠端伺服器（資料來源、Gemini API、Slack Webhook）在傳送 HTTP 狀態行或 chunked/gzip 回應中途斷線、回傳畸形狀態行或超長標頭。
4. **可能造成的影響**：
   - 翻譯或 Slack 通知的暫時性連線異常反而導致整個每日任務崩潰（`INTERNAL_ERROR`）且遺失當日抓取成果；
   - 來源端可重試的網路截斷錯誤無法重試，誤扣來源可靠度並加速觸發 3 天暫停。
5. **建議修正方式**：
   - 在 `fetch.py`、`translate.py`、`notify.py` 匯入 `http.client`（以及 `fetch.py` 的 `zlib`），將 `http.client.HTTPException` 加入網路錯誤攔截（`fetch.py` 另加 `(EOFError, zlib.error)` 並視為暫時性 `NETWORK_ERROR`）。
6. **是否有測試可以重現**：
   **是（可由單元測試重現）**。透過 mock `urlopen` 拋出 `http.client.IncompleteRead(b"partial")` 或由本機假伺服器宣告 `Content-Length: 1000` 卻只送 10 bytes 後關閉連線，即可直接重現 `translate._call()` 與 `notify.send()` 拋出未捕捉例外。

---

#### [H-3] 執行時間上限不匹配（最高可達 >100s vs `timeout 80`）加上 `daily.yml` 在被中斷時仍提交殘缺 `data/`，且 `alerted=true` 會吞掉推送失敗通知

1. **問題描述**：
   `daily.yml` 與 `pipeline.py` 之間存在三項連動穩定性與一致性缺陷：
   1. **逾時窗口過大**：`daily.yml:45` 以 `timeout 80` 強制終止 Python 程序。但程式內部的最壞路徑為：抓取耗時 29 秒（未超過 30 秒門檻）+ 翻譯逾時 15 秒（累計 44 秒）+ `notify.send(summary)` 上限 30 秒（累計 74 秒）+ `notify.send(recovered)` 上限 30 秒（累計 104 秒）+ 檔案寫入，總計可達 **104 秒以上**，直接撞上 `timeout 80` 被 `SIGTERM` 擊殺。
   2. **半套寫入仍被提交推送**：`daily.yml:51` 的條件為 `if: ${{ !cancelled() && steps.radar.outcome != 'skipped' }}`。當 `radar` 步驟因 `timeout 80`（退出碼 124）中途死亡時，此步驟仍會執行 `git add data && git commit && git push`。但 `pipeline.py` 是在流程中段就先寫入 `usage.json`（於 `translate.run` 的 `save_usage`），發送 Slack 之後才依序寫入 `archive-*.json`、`active.json`、`index.json`、`queue.*`、`state.json`、`status.json`、`usage.json`。一旦在 Slack 送出後、寫完 `status.json` 前被擊殺，會出現「Slack 已送出、但 `last_summary_date` 與 `last_success_at` 未保存」或「`archive-*.json` 已寫但 `active.json` 未移除、或翻譯次數已加但 `runs` 未加」的不一致提交，並使備援排程重複發送 Slack 摘要。
   3. **推送失敗告警被靜音**：當 `radar` 步驟回傳退出碼 `3`（例如 `ALL_SOURCES_FAILED`）時，會寫入 `alerted=true`。若緊接著的「安全檢查並保存資料」步驟因 `git push` 失敗或 `radar check --staged` 失敗而中斷，最後一步 `流程失敗通知`（`daily.yml:66`）因條件為 `failure() && steps.radar.outputs.alerted != 'true'` 而被跳過，導致使用者完全不知道錯誤狀態與用量沒有成功寫回 Repository。
2. **相關檔案及行數**：
   - `.github/workflows/daily.yml:45-68`
   - `radar/pipeline.py:217-293`
   - `radar/store.py:41-56`
   - `radar/notify.py:156-179`
3. **發生條件**：
   - Slack 發生暫時性逾時／5xx 重試（尤其同時需要發摘要與恢復通知時）；
   - 或 `radar` 以退出碼 3 結束後，發生 `git push` 衝突／權限失敗或 `radar check --staged` 失敗。
4. **可能造成的影響**：
   - 公開 Repository 被提交半殘、不一致的 `data/` 狀態；
   - 重複發送當日 Slack 摘要；
   - 錯誤狀態未持久化且不發 `WORKFLOW_FAILED`，導致冷卻與去重機制失效。
5. **建議修正方式**：
   - 在 `pipeline._run()` 為 `notify.send()` 傳入依剩餘時間動態計算的 `max_seconds`（例如距離 `soft_runtime_seconds` 預留 5 秒寫檔時間，確保摘要 + 恢復總耗時絕不超過剩餘預算）；
   - 調整順序：先完成 `active.json` / `archive` / `state.json` 寫入或在發送 Slack 前後控制寫檔邊界，並在 `daily.yml` 僅於 `steps.radar.outputs.exit_code` 為 `0` 或 `3` 時才提交 `data/`（退出碼 `124` 逾時或非預期崩潰不應無條件提交殘缺 `data/`，除非是刻意落盤的 `usage.json`）；
   - `daily.yml` 的 `流程失敗通知` 條件應改為 `failure() && (steps.radar.outputs.alerted != 'true' || steps.save.outcome == 'failure')`（給保存步驟加上 `id: save`），確保保存失敗一定會通知。
6. **是否有測試可以重現**：
   **是（可重現）**。在測試中讓假 Slack 伺服器延遲回應並搭配 `recovered` 分支，可觀察到單次 `_run()` 超過 80 秒；另檢視 `daily.yml` 條件表達式即可靜態驗證退出碼 124 仍執行提交及 `alerted=true` 吞掉保存失敗通知。

---

#### [H-4] `report()` 不管 Slack 是否發送成功就先寫入 `last_notified_at`，單次 Slack 失敗會靜音整天告警（連帶抑制 Watchdog）

1. **問題描述**：
   在 `radar/pipeline.py:189-193`：
   ```python
   def report(code):
       """錯誤通知：先記錄狀態再發送，套用去重。"""
       if notify.track_error(status, code, t, settings["error_cooldown_hours"]):
           log("Slack：" + notify.send(notify.alert(code, t, run_id, status["active_error"]["count"])))
       util.write_json(status_path(), status)
   ```
   `notify.track_error()` 在發送前就直接把 `active_error["last_notified_at"]` 與 `last_at` 設為現在時間 `t`，接著即使 `notify.send()` 回傳 `NETWORK_ERROR`、`HTTP_500` 或 `SKIPPED_NO_WEBHOOK`（Slack 根本沒收到），程式依然將該 `active_error` 寫入 `data/status.json`。
   結果造成兩重後果：
   1. 24 小時內再次失敗時，`track_error()` 誤以為已通知過而跳過發送；
   2. 11:30 `watchdog.evaluate()` 讀到 `active_error` 的 `seen.date() == t.date()`，判定為 `ALREADY_REPORTED` 而**也不發通知**。
2. **相關檔案及行數**：
   - `radar/pipeline.py:189-193`
   - `radar/notify.py:141-153`
   - `radar/watchdog.py:24-31`
3. **發生條件**：
   每日任務觸發 `ALL_SOURCES_FAILED`、`INTERNAL_ERROR`、`CONFIG_INVALID` 或 `MONTHLY_*` 錯誤，且當下 Slack Webhook 暫時無法連線、回傳 5xx 或未正確設定。
4. **可能造成的影響**：
   在最需要故障告警的情境下（例如全網異常同時影響來源與 Slack），系統反而把該錯誤標記為「今日已通報」，導致後續備援與 11:30 Watchdog 全面靜音，漏報整個故障日。
5. **建議修正方式**：
   - 在 `status["active_error"]` 中區分「錯誤發生時間（`last_at`）」與「實際成功通知時間（`last_notified_at`，僅在 `notify.send(...) == "SENT"` 時寫入／更新）」；
   - `notify.track_error()` 判斷是否需通知時檢查 `last_notified_at` 是否為空或超過冷卻期；
   - `watchdog.evaluate()` 判斷 `ALREADY_REPORTED` 時僅檢查 `err.get("last_notified_at")`（而非 fallback 到未送出成功的 `last_at`）。
6. **是否有測試可以重現**：
   **是（可由單元測試重現）**。在 `test_watchdog.py` 情境中，讓 `09:00` 來源 404 且 Slack 回 503，記錄 `status.json` 後，於 `11:30` 讓 Slack 恢復 200 並執行 `watchdog.run()`，結果 `watchdog` 回傳 `ALREADY_REPORTED` 且不發任何告警。

---

### Medium（9 項）

#### [M-1] 同來源、不同網址的近似標題重複項目會導致數值每天來回震盪並重複洗版「先前推薦的更新」

1. **問題描述**：
   `dedupe.merge(e, o, t)` 判斷是否允許覆寫既有紀錄的 `deadline`、`estimated_value`、`required_cost` 時，使用的條件是 `same_source = o["source_id"] == e["source_id"]`，而非比對來源網址（`canonical_url`）。
   當同一個社群來源（例如 `ptt_lifeismoney`）有兩篇不同網址的貼文分享同一活動（標題近似被去重合併），且兩篇貼文解析出的金額或截止日略有差異（例如一篇 NT$64、一篇 NT$160）：
   - 第一天存檔時，Post 2 覆寫了 Post 1 的值（成為 NT$160），但 `e["sources"]` 只保留 Post 1 的網址；
   - 之後每一天只要該 RSS feed 有新文章（導致 `content_hash` 變動而重新解析），Post 1 會先把 `e` 改回 NT$64 並產生 1 筆更新通知，緊接著 Post 2 又把 `e` 改回 NT$160 並產生第 2 筆矛盾的更新通知。
2. **相關檔案及行數**：
   - `radar/dedupe.py:58-68`
   - `radar/pipeline.py:142-160`
3. **發生條件**：
   同一來源（特別是 PTT 等多作者社群來源）的 feed 窗口內，同時存在 2 篇以上標題近似但金額／成本／截止日解析結果不同的貼文，且該機會已被推薦（`notified_at` 非空）。
4. **可能造成的影響**：
   - Slack 每日摘要連續多天出現同一筆機會互相矛盾的「先前推薦的更新」（例如同一天同時顯示「價值改為 約 NT$64」與「價值改為 約 NT$160」）；
   - `active.json` 的 `updates` 陣列被假更新填滿，並造成無意義的每日 Git diff。
5. **建議修正方式**：
   - 將 `dedupe.merge()` 的 `same_source` 改為比對主紀錄網址：`same_item = canonical_url(o["source_url"]) == canonical_url(e["source_url"])`，只有同一網址內容更新時才覆寫 `estimated_value` / `required_cost` / 已存在的 `deadline`。
6. **是否有測試可以重現**：
   **是（已實測重現）**。實測建立兩篇不同網址、同標題但金額各為 NT$64 與 NT$160 的 PTT 候選資料，第 2 天再次執行 `pipeline.process()` 即回傳 2 筆互相覆寫的假更新：`[('estimated_value', '約 NT$160', '約 NT$64')]` 與 `[('estimated_value', '約 NT$64', '約 NT$160')]`。

---

#### [M-2] `parsers.gamerpower()` 在 JSON 欄位為 `null` 時拋出 `TypeError`，導致整份來源資料全數作廢

1. **問題描述**：
   `radar/parsers.py:85, 88` 寫法為：
   - `i["title"] + i.get("instructions", "")`
   - `parse_time(i["end_date"] + "+08:00") if i.get("end_date", "N/A") != "N/A" else None`
   在 Python 中，當 JSON 物件明確包含 `"end_date": null` 或 `"instructions": null` 時，`dict.get(key, default)` 會回傳 **`None`** 而非預設值。`None != "N/A"` 為 `True`，接著執行 `None + "+08:00"` 或 `title + None` 直接拋出 `TypeError`。
   因 `pipeline.collect()` 是在整個來源層級捕捉例外，單一筆 giveaway 含 `null` 就會讓整個 GamerPower 來源報 `PARSE_TYPEERROR`、當日 0 筆入庫。
2. **相關檔案及行數**：
   - `radar/parsers.py:85, 88`
3. **發生條件**：
   GamerPower API 回傳清單中，任一筆 `status == "Active"` 的項目帶有 `"end_date": null` 或 `"instructions": null`（或 `"title": null`）。
4. **可能造成的影響**：
   單筆資料缺值即拖垮整個 GamerPower 來源，損失當日全部限免遊戲與 DLC 情報並拉低來源可靠度。
5. **建議修正方式**：
   - 改寫為 `(i.get("instructions") or "")`、以 `end = i.get("end_date")` 檢查 `if end and end != "N/A"`，並對 `i.get("title")` 做防空值檢查（或於單筆迴圈內保護必要欄位）。
6. **是否有測試可以重現**：
   **是（已實測重現）**。傳入含 `"end_date": null, "instructions": null` 的 Active JSON 給 `parsers.gamerpower()`，直接拋出 `TypeError: can only concatenate str (not "NoneType") to str`。

---

#### [M-3] `parsers.culture()` 與 `dates.py` 截止日期解析邏輯有多項缺陷，會錯失真正報名截止日或把小數誤判為日期

1. **問題描述**：
   1. **`culture()` 傳錯 `ref` 參考基準日**：`radar/parsers.py:179` 呼叫了三次 `find_deadline(desc, end)`，把活動結束日 `end` 當作 `ref`。但 `dates._build()` 的跨年推算規則是「若無年份且比 `ref` 早超過 60 天，視為隔年（`ref.year + 1`）」。因此當文化部活動結束日為 `2027-06-30`，而內文寫「報名至 2/15 截止」時，`(end - 2027-02-15) = 135 > 60`，被誤推成 **`2028-02-15`**，進而不滿足 `<= end`，最終丟棄真正的報名截止日，回傳晚了 4.5 個月的活動結束日 `2027-06-30`！
   2. **中文日期正規式誤判小數點**：`dates.py:9-10` 允許 `-\s*` 後接 `m.d`，導致諸如「範圍 - 1.5 倍」、「差額 - 3.2」等文字被誤判成 `1 月 5 日`、`3 月 2 日`。
   3. **不支援 ISO `YYYY-MM-DD` 截止日**：`ZH_DATE` 月日分隔只允許 `[月/.]`，不含 `-`，因此「截止日期：2027-01-15」完全解析失敗回傳 `None`。
   4. **跨年閏日 `2/29` 必定失敗**：若於 2027-12-30 解析「活動至 2/29 止」（指 2028-02-29），`dates._build()` 先執行 `dt.datetime(2027, 2, 29)` 即觸發 `ValueError` 回傳 `None`，永遠走不到 `ref.year + 1` 的跨年邏輯。
2. **相關檔案及行數**：
   - `radar/parsers.py:179`
   - `radar/dates.py:9-28`
3. **發生條件**：
   - 文化部競賽活動的徵件報名截止日早於活動結束日超過 60 天且未寫年份；
   - 任何 PTT／部落格內文出現 `- 1.5` 類型的數字或 `YYYY-MM-DD` 截止日；
   - 閏年前一年底出現無年份的 `2/29` 截止日。
4. **可能造成的影響**：
   - 競賽活動顯示錯誤的過晚截止日，使用者錯過報名時間；
   - 原本無截止日的優惠被塞入虛構截止日，造成錯誤的時效性加分或提前過期。
5. **建議修正方式**：
   - `culture()` 應以 `startDate` 或 `now()` 作為 `find_deadline()` 的 `ref`（且僅呼叫一次存入變數）；
   - `ZH_DATE` 支援 `YYYY-MM-DD`（有年份時允許 `-`），並限制以 `.` 作為月日分隔時不得接在單純減號之後（或要求前後語境／年分）以避免小數誤判；
   - `_build()` 在無年份時先判斷 `(month, day)` 是否需跨年，再建立 `dt.datetime(target_year, month, day, ...)`，以正確處理閏年 `2/29`。
6. **是否有測試可以重現**：
   **是（4 項均已實測重現）**：
   - `find_deadline("報名至 2/15 截止", 2027-06-30)` → `2028-02-15`；
   - `find_deadline("範圍 - 1.5 倍", 2026-12-30)` → `2027-01-05`；
   - `find_deadline("截止日期：2027-01-15", 2026-12-30)` → `None`；
   - `find_deadline("活動至 2/29 止", 2027-12-30)` → `None`。

---

#### [M-4] `parsers._xml()` 的 `<!ENTITY` 防護僅檢查前 5,000 bytes，可被空白／註解或 UTF-16 編碼繞過

1. **問題描述**：
   `radar/parsers.py:19-20` 以 `if b"<!ENTITY" in body[:5000].upper(): raise ParseError("UNSAFE_XML")` 作為 XML 實體攻擊防護。
   但若惡意或異常 XML 回應在 `<!DOCTYPE ... [ <!ENTITY ...> ]>` 之前填入超過 5,000 bytes 的空白或註解（`<!-- ... -->`），或使用 UTF-16 編碼（`<\x00!\x00E\x00N\x00T\x00I\x00T\x00Y`），此檢查即可直接繞過並交由 `ET.fromstring(body)` 解析。
2. **相關檔案及行數**：
   - `radar/parsers.py:19-24`
3. **發生條件**：
   外部 RSS/Atom 來源遭入侵或回傳帶有前導填充／UTF-16 編碼且含 `<!ENTITY>` 的 XML（在 3 MB 回應上限內）。
4. **可能造成的影響**：
   雖然 Python 內建 Expat 不會自動載入外部實體，且新版 Expat（≥2.4.1）有 Billion Laughs 放大倍數限制，但該明確宣告的安全防線實質可輕易繞過；若環境使用較舊 Expat 或精心設計之非指數型大量內部實體展開，仍可能造成記憶體／CPU 消耗。
5. **建議修正方式**：
   - 直接檢查完整 `body`（因 `fetch.py` 已將 `body` 限制在 3 MB 以內，掃描整個 `body` 僅需數毫秒），並同時攔截 `<!DOCTYPE` 與 UTF-16 形式（或於解析前先轉為 UTF-8 / 檢查 `xml.parsers.expat` 的 `EntityDeclHandler` 拒絕任何實體宣告）。
6. **是否有測試可以重現**：
   **是（已實測重現）**。將 `b" " * 5005 + b'<!DOCTYPE a [<!ENTITY b "c">]><rss/>'` 傳入 `parsers._xml()`，成功繞過 `UNSAFE_XML` 檢查並回傳 `<Element 'rss'>`。

---

#### [M-5] `watchdog/apps_script.gs` 忽略預算停止與已回報錯誤，會在額度用完後每日誤寄告警；且無法容錯畸形日期

1. **問題描述**：
   對照 `radar/watchdog.py` 與 `watchdog/apps_script.gs` 可見三處行為落差與缺陷：
   1. `apps_script.gs:check()` 僅讀取 `status.json` 的 `last_success_at`，完全忽略 `active_error`。當本月執行次數或分鐘數用完（`MONTHLY_RUNS_EXCEEDED` / `MONTHLY_MINUTES_EXCEEDED`，屬於預期停止）或當日已發生並回報過錯誤時，GitHub `watchdog.py` 會靜默，但 Apps Script 仍會**每天寄送 `🔴 ERROR｜任務未執行或未完成` 信件**直到下個月；
   2. 若 `last_success_at` 欄位因故為非合法日期字串，`new Date(last).getTime()` 會得到 `NaN`，導致 `Utilities.formatDate(new Date(NaN), ...)` 拋出未捕捉例外，使 `check()` 直接崩潰而不寄出提醒；
   3. `install()` 最後一行直接呼叫 `check()`：若使用者在上午 11:00 後於剛建立、尚未執行過 `daily-radar` 的專案安裝 Apps Script，`install()` 會立刻寄出一封 `🔴 ERROR` 誤報信並寫入 `alertedAt`，若隔天 `check()` 觸發時間距離不到 23 小時，反而會抑制隔天的真實告警。
2. **相關檔案及行數**：
   - `watchdog/apps_script.gs:18-26`（`install()` 直接執行 `check()`）
   - `watchdog/apps_script.gs:69-89`（`check()` 忽略 `active_error`、未防 `NaN` 日期）
3. **發生條件**：
   - 手動執行較多導致當月預算提早用完；
   - `status.json` 寫入異常時間字串；
   - 11:00 後首次執行 `install()`。
4. **可能造成的影響**：
   - 額度耗盡期間每日收到誤報 Email，造成告警疲勞；
   - `status.json` 異常時監控腳本靜默崩潰；
   - 首次安裝體驗不佳且可能吃掉隔日首次告警。
5. **建議修正方式**：
   - `check()` 解析完整 `status` 物件，比照 `radar/watchdog.py` 處理當月 `MONTHLY_*` 預算停止狀態；
   - 檢查 `const ts = last ? new Date(last).getTime() : NaN; const late = !Number.isFinite(ts) || day(ts) < ...`；
   - `install()` 改為只驗證可存取 `STATUS_URL`（或僅印出狀態），不觸發寄信與寫入 `alertedAt`。
6. **是否有測試可以重現**：
   **是（可於 `tests/test_apps_script.py` 擴充重現）**。傳入 `last="invalid-date"` 可重現未捕捉例外；傳入含 `active_error: {code: "MONTHLY_RUNS_EXCEEDED", ...}` 的 `status.json` 可重現誤寄 `🔴 ERROR`。

---

#### [M-6] `translate.faithful()` 對常見合法譯文過度拒收，且重試成功／失敗時 `u["items"]` 會重複計數

1. **問題描述**：
   1. `translate.faithful()` 以純字串集合比對原文與譯文的數字及網址，導致多種完全忠實的繁體中文譯文被系統拒絕採用：
      - 前導補零日期：原文 `2027-01-05`（數字集合含 `"01"`, `"05"`），譯文「2027 年 1 月 5 日」（含 `"1"`, `"5"`）→ **拒收**；
      - 句尾網址含句點：原文 `Visit https://example.com/a.`（正則把英文 `.` 吃進 URL），譯文「前往 https://example.com/a。」（中文句號 `。` 不在 URL 內）→ **拒收**；
      - 金額尾數零：原文 `$20.00`，譯文 `$20` → **拒收**；
      - 千位縮寫：原文 `$50k`，譯文 `$50,000` → **拒收**。
   2. `translate.py:155`：`u["items"] += any(f in tr for f in FIELDS)`。若某項目第 1 天 `description` 翻譯成功、`how_to_participate` 失敗（`u["items"] += 1`），第 2 天針對 `how_to_participate` 重試即使再次失敗，因 `tr["description"]` 已存在，`any(f in tr ...)` 仍為 `True`，導致 `u["items"]` 重複加 1。
   3. `translate.py:116`：`("TIMEOUT" if "timed out" in str(e) else "NETWORK_ERROR")` 未像 `fetch.py:58` 檢查 `isinstance(reason, TimeoutError)`，在不同 Python 版本或例外訊息下可能把逾時誤歸類為 `NETWORK_ERROR`。
2. **相關檔案及行數**：
   - `radar/translate.py:55-78`（`_numbers`、`faithful`）
   - `radar/translate.py:116`（`_call` 逾時判斷）
   - `radar/translate.py:148-156`（`u["items"]` 統計）
3. **發生條件**：
   啟用免費翻譯功能且英文原文含 `YYYY-MM-DD` 日期、句尾 URL、`.00` 金額、`$50k` 獎金，或單一項目有兩個待譯欄位且僅一個於首次成功。
4. **可能造成的影響**：
   - 大量合法翻譯被白白丟棄並於隔天重試，浪費每日 1 次的免費翻譯額度與字元預算；
   - Dashboard 的「已翻譯筆數」統計偏高。
5. **建議修正方式**：
   - `_numbers()` 將數字正規化為數值（如 `Decimal` 或去除整數前導零與小數尾零），網址比對前剝除尾端英文標點（`.,;:!?`）；
   - `run()` 改為追蹤本輪實際新增譯文的布林值 `added = False`，僅在 `added` 為 `True` 時遞增 `u["items"]`；
   - `_call()` 比照 `fetch.py` 檢查 `isinstance(getattr(e, "reason", e), TimeoutError)`。
6. **是否有測試可以重現**：
   **是（已實測重現）**。4 種忠實譯文傳入 `translate.faithful()` 全數回傳 `False`。

---

#### [M-7] `pipeline.py` 多處評分、恢復判定與 `--dry-run` 邏輯缺陷

1. **問題描述**：
   `radar/pipeline.py` 存在四處獨立的邏輯不一致：
   1. **同批合併寫死 `frequency=1`**：`pipeline.py:160` 在同一批候選跨來源合併後呼叫 `analyze.finalize(twin, 1, t)`，強行把近 30 天同來源同類型數量改為 `1`，使 `rarity` 分數直接灌水至滿分 10 分（最多虛增 +8 分，並輸出錯誤依據「近 30 天同來源、同類型約 1 筆」）。同樣地，`pipeline.py:147` 跨來源合併進既有項目時傳入的是新來源 `o` 的 `freq`，而非主項目 `old` 所屬來源的頻率。
   2. **`--dry-run` 仍可能寫檔與發 Slack**：`pipeline.py:196-200` 在 `load_budget()` 失敗時直接呼叫 `report("CONFIG_INVALID")`，沒有檢查 `if not dry_run:`，違反 `--dry-run`「不寫檔、不發送」承諾。
   3. **預算用完（WARNING）恢復時誤發恢復通知**：`pipeline.py:278-282` 在隔月 1 日恢復執行時，會把前月留下的 `MONTHLY_RUNS_EXCEEDED` / `MONTHLY_MINUTES_EXCEEDED` 從 `active_error` 取出並發送 `🟢 SUCCESS｜已恢復正常執行`，違反 `docs/DESIGN.md:104` 明確規範（「恢復正常：只在先前發過 ERROR 時」，而 `MONTHLY_*` 屬 `WARNING`）。
   4. **提早結束的活動無法透過更新觸發過期**：`pipeline.py:127-129` 在 `dedupe.find()` 之前就先丟棄 `c["deadline"] < t` 的候選。若某非 `full_snapshot` 來源（例如 Devpost、Superteam）將原定下週截止的活動提早改成昨天截止，該更新會被提前略過，既有紀錄永遠保持舊的未來截止日直到原期限到期。
2. **相關檔案及行數**：
   - `radar/pipeline.py:127-129, 147, 160`
   - `radar/pipeline.py:196-200`
   - `radar/pipeline.py:278-282`
3. **發生條件**：
   - 同批出現跨來源重複項目；
   - 設定不合規時執行 `python3 -m radar run --dry-run`；
   - 上月預算用完後於隔月 1 日恢復執行；
   - 來源將進行中活動的截止日提早至過去時間。
4. **可能造成的影響**：
   - 跨來源合併的遊戲／優惠評分異常偏高並附錯誤評分依據；
   - `--dry-run` 測試設定變更時意外污染 `data/status.json` 並發送 Slack 告警；
   - 每月初出現與規範不符的恢復通知；
   - 提早結束的活動仍顯示為有效並可能被推薦。
5. **建議修正方式**：
   - 計算並保存每個來源類型的 `freq` 查表，合併後以 `twin["source_id"]`/`old["source_id"]` 對應的真實頻率呼叫 `analyze.finalize()`；
   - `CONFIG_INVALID` 分支加上 `if not dry_run:`；
   - `pipeline.py:278` 若取出的 `code` 以 `"MONTHLY_"` 開頭，僅清除 `active_error` 不發 `recovered` 通知；
   - 將 `c["deadline"] < t` 過濾移至確認「不是既有未過期項目的更新」之後，若是既有項目的提早截止則直接標記過期。
6. **是否有測試可以重現**：
   **是（可由單元測試重現）**。

---

#### [M-8] 前端 Dashboard：「我的追蹤」漏載已歸檔項目、歸檔載入失敗會永久鎖死、`base()` 不相容自訂網域

1. **問題描述**：
   1. **已歸檔的追蹤紀錄在「我的追蹤」中消失**：`site/app.js:146` 只有在 `view === "history"` 時才會載入 `archive-*.json`。若使用者將某筆機會標記為 `Applied` 或 `Claimed` 並寫下備註，過期 14 天被移入月歸檔後，使用者點選「我的追蹤」完全看不到這些項目（除非先點過「歷史」頁籤觸發載入；且超過 6 個月的歸檔紀錄即便仍存在 `localStorage`，也永遠無法顯示）。
   2. **歸檔載入失敗永久鎖死**：`site/app.js:147` 在 `await Promise.all(...)` 之前就先設 `data.archiveLoaded = true`。若載入歸檔時遇短暫網路中斷，`get(..., true)` 回傳 `null`，但 `archiveLoaded` 已為 `true`，使用者切換檢視再切回「歷史」永遠不會重試，只能整頁重新整理。
   3. **`base()` 網址推算限制**：`site/app.js:60-64` 僅支援 `<user>.github.io/<repo>/`。若部署於自訂網域（會回退為 `../`，但 `pages.yml` 只發布 `site/` 不含 `data/`，必然 404）或 `<user>.github.io/` 根站點（會拼出 `raw.githubusercontent.com/<user>//main/`）。
2. **相關檔案及行數**：
   - `site/app.js:60-64`（`base()`）
   - `site/app.js:145-151`（`render()` 歸檔載入條件與旗標時機）
3. **發生條件**：
   - 使用者追蹤的機會過期超過 14 天後直接查看「我的追蹤」；
   - 瀏覽器在網路不穩時點選「歷史」；
   - 為 GitHub Pages 綁定自訂網域。
4. **可能造成的影響**：
   - 使用者誤以為自己過去標記為 `Applied` / `Claimed` 的追蹤與備註遺失；
   - 網路瞬斷後歷史紀錄永久空白；
   - 綁定自訂網域後整個 Dashboard 無法載入資料。
5. **建議修正方式**：
   - 當 `view === "history" || view === "mine"` 時皆觸發載入歸檔，且僅在至少所有請求成功（或改為逐檔記錄已載入清單）時才標記完成，失敗可重試；對於超過 6 個月仍存在 `mine.tracking` 的紀錄，亦可在「我的追蹤」底部以存於 `localStorage` 的 `title`/`status`/`note` 簡要呈現；
   - 若預期支援自訂網域，可在 `site/index.html` 的 meta 或小設定中提供可選的 repo fallback（或於 README 明確標註僅支援 `*.github.io/<repo>/`）。
6. **是否有測試可以重現**：
   **是（可由前端單元測試或手動開啟本機 `radar serve` 重現）**。

---

#### [M-9] 縱深防禦與測試覆蓋盲區：Slack 轉址未禁、SSRF 轉址目標未驗、安全規則與 `.gitignore` 脫節、7/11 解析器零測試

1. **問題描述**：
   彙整安全性縱深防禦與測試品質上數項具實質風險的缺口：
   1. **`notify.send()` 未禁止 HTTP 轉址**：相較 `translate.py`（使用 `_NoRedirect`）與 `apps_script.gs`（`followRedirects: false`），`radar/notify.py:168` 直接使用 `urllib.request.urlopen()`，預設會跟隨 3xx 轉址。
   2. **`fetch._Redirect` 未阻擋轉址至內網／私網 IP 與大小寫繞過**：`radar/fetch.py:29-32` 僅比對 `newurl.startswith("https://")`（區分大小寫），未阻擋遭入侵來源將 `https://...` 轉址至 `https://127.0.0.1`、`https://169.254.169.254` 或私有網段（SSRF 縱深防禦缺口）。
   3. **`security.py` 防線與 `.gitignore` 不一致且忽略 `git show` 錯誤**：
      - `.gitignore` 排除了 `.gemini/`、`.antigravity/`、`.claude/` 與所有 `*cookies*`，但 `security.FORBIDDEN_PATHS` 未納入 `.gemini/`、`.antigravity/`、`.claude/`，且 cookies 只限 `.txt/.json`；
      - `security.PERSONAL` 的 macOS 路徑正則為 `/Users/[a-z][\w.-]+/`（漏掉大寫開頭使用者名與 Linux `/home/<user>/`）；
      - `security.content()`（`radar/security.py:39`）呼叫 `git show :path` 未檢查 `returncode`，若命令失敗會靜默回傳空位元組並視為安全通過。
   4. **測試覆蓋重大盲區**：
      - 11 支解析器中有 **7 支完全沒有單元測試**（`cheapshark`、`devpost`、`culture`、`devto`、`hn`、`vendor_feed`、`superteam`），直接導致 [M-3] 未被發現；
      - `test_backup_run_after_primary` 缺少關鍵斷言，掩蓋 [C-1]；
      - `store.save()` 歸檔流程與 `load_history()`、`fetch._Redirect`（`INSECURE_REDIRECT` / 308）、`radar/__main__.py`（含 `serve` 路徑穿越防護）、以及 `site/app.js` 皆為 **0 自動化測試**。
2. **相關檔案及行數**：
   - `radar/notify.py:168`
   - `radar/fetch.py:29-32`
   - `radar/security.py:21-25, 38-42`
   - `tests/test_rules.py`、`tests/test_pipeline.py`、`tests/base.py`
3. **發生條件**：
   - 外部來源被劫持進行轉址攻擊；
   - 開發者本機誤用 `git add -f` 加入 `.gemini/` 或大寫使用者路徑；
   - 修改無測試保護的解析器、歸檔邏輯或前端程式時發生迴歸錯誤。
4. **可能造成的影響**：
   - 縱深防禦出現不一致缺口；
   - 核心解析器、歸檔與前端缺乏迴歸測試保護，未來維護易引入靜默錯誤。
5. **建議修正方式**：
   - `notify.send()` 改用 `_NoRedirect` opener；
   - `fetch._Redirect` 對 `newurl` 採大小寫不敏感檢查，並封鎖明顯的 loopback／link-local／private IP 主機（如 `localhost`、IP literal 經 `ipaddress.ip_address` 驗證）；
   - 同步補齊 `security.FORBIDDEN_PATHS`（加入 `\.gemini/`、`\.antigravity/`、`\.claude/`）、`PERSONAL` 改不區分大小寫並涵蓋 `/home/`，且檢查 `git show` 回傳碼（非 0 時直接報錯而非回傳空內容）；
   - 補齊 7 支解析器、歸檔與歷史去重、`_Redirect`、`serve` 路徑穿越及 `site/app.js`（可用 Node 測試純邏輯函式）的單元測試。
6. **是否有測試可以重現**：
   **是**（可檢視覆蓋範圍及以簡單單元測試驗證 `security.scan_text` 漏報 `/Users/Henry/file` 與 `FORBIDDEN_PATHS` 漏報 `.gemini/oauth.json`）。

---

### Low（2 項，含多項程式碼品質與維護性建議）

#### [L-1] 設定檔與程式碼脫節（未使用之設定鍵與文件註解不一致）

1. **問題描述**：
   - `config/settings.json:12` 定義 `"usd_to_twd": 32`，但全專案完全未讀取，反而於 `radar/parsers.py:180` 與 `341` 寫死 `/ 32`。使用者修改設定檔匯率不會生效。
   - `config/resource_budget.json` 的 `discovery.max_requests_per_source`、`github_actions.max_runtime_per_job_minutes`、`translation.provider` 僅作文件／展示用，程式碼未讀取或驗證（例如 `budget.load_budget()` 未驗證 `translation.provider == "gemini_api_free_tier"` 或 `timeout_seconds > 0`）。
   - `radar/pipeline.py:34` `due_sources()` 的 docstring 寫「先看優先度，再看最久沒成功的」，實際排序鍵是先看逾期倍率 `-hours / interval_hours`，再看 `priority`。
   - `radar/analyze.py:144` `convenience` 評分說明在 `o["how_to_participate"]` 為空（得 0 分）時，仍寫死輸出「有參與步驟」。
   - `radar/notify.py:88-90` `worth = sum(1 for o in new if o in picks)` 後接 `max(worth, len(picks))`，因 `worth <= len(picks)` 恆成立，`worth` 運算為冗餘（若原意為「本日新發現且達推薦門檻的總筆數」，應統計 `opportunity_score >= min_score_to_notify`）。
2. **相關檔案及行數**：
   - `config/settings.json:12`、`radar/parsers.py:180, 341`
   - `config/resource_budget.json:5, 11, 27`、`radar/budget.py:17-29`
   - `radar/pipeline.py:34-41`
   - `radar/analyze.py:143-145`
   - `radar/notify.py:88-90`
3. **發生條件**：
   使用者調整匯率設定、檢視評分依據或閱讀程式碼維護時。
4. **可能造成的影響**：
   設定修改無效、評分文案與實際得分不符，增加後續維護誤判成本。
5. **建議修正方式**：
   將 `usd_to_twd` 傳入解析器（或從設定移除）、對齊 docstring 與評分文案、釐清 `worth` 統計語意。
6. **是否有測試可以重現**：
   可透過調整 `settings.json` 的 `usd_to_twd` 驗證 `culture()`/`ptt()` 輸出不變。

---

#### [L-2] 資源未關閉、啟發式誤判與次要邊界瑕疵

1. **問題描述**：
   1. **檔案與 Socket 未關閉警告**：`radar/gemini.py:167` 使用 `open(path, encoding="utf-8").read()` 未用 `with`（測試時直接噴出 `ResourceWarning: unclosed file`）；`tests/base.py:71` 的 `Server` 未在結束時呼叫 `httpd.shutdown()` / `server_close()`（產生 `ResourceWarning: unclosed socket`）。
   2. **模組匯入期固定路徑**：`radar/gemini.py:10` 將 `PRIVATE = util.ROOT / "private"` 寫死在匯入期，與 `store.py`、`budget.py`、`pipeline.py` 動態讀取 `util.ROOT` 的慣例不一致。
   3. **`gemini._extract()` 過早中止**：`radar/gemini.py:131-133` 遇到外層 JSON 第一個含 `'"results"'` 子字串的值就直接 `return _extract(v)`，若較早的欄位（例如 prompt 回顯）提及 `"results"` 而真正的回覆在後面的欄位，會直接報錯失敗。
   4. **`analyze.RX_RESTRICT` 誤排除「排除美國居民」的全球懸賞**：`radar/analyze.py:12-16` 匹配 `US residents` 未排除 `not` / `excluding` / `non-`，導致許多寫著 `"Excluding US residents"`（實則台灣可參加）的加密貨幣懸賞被誤判為 `Taiwan Restricted` 並排除。
   5. **獎金／省錢金額啟發式瑕疵**：`radar/parsers.py:163` 的 `culture()` 會把內文任何「`(\d{1,3})\s*萬`」（如「吸引 50 萬人次」）誤判為 NT$500,000 獎金；`radar/parsers.py:333` 的 `ptt()` 用 `max(amounts) <= 20000`，若同篇文章同時有「折 100 元」與「抽 100,000 元」，會整筆丟棄 `100` 元而非先濾掉 `> 20000` 再取最大值。
   6. **`RunLock` 競態截斷 PID**：`radar/budget.py:81` 在 `flock()` 之前以 `"w"` 開檔，當另一個程序正在執行時會先把對方的 PID 檔案清空。
   7. **`daily.yml` 推送迴圈多餘 pull**：`.github/workflows/daily.yml:59-62` 在第 3 次 `git push` 失敗後仍多執行一次 `git pull --rebase` 才 `exit 1`。
2. **相關檔案及行數**：
   - `radar/gemini.py:10, 131-133, 167`
   - `radar/analyze.py:12-16`
   - `radar/parsers.py:163, 333`
   - `radar/budget.py:80-89`
   - `.github/workflows/daily.yml:59-62`
   - `tests/base.py:69-72`
3. **發生條件**：
   對應之特定輸入格式（如含 `"Excluding US residents"` 的懸賞、含「萬人次」的文化部說明、同時啟動兩支 `radar run` 等）。
4. **可能造成的影響**：
   少數合法機會被誤排除或評分偏誤、測試噪音與輕微維護成本。
5. **建議修正方式**：
   - `gemini.py:167` 改用 `Path(path).read_text(encoding="utf-8")`，`PRIVATE` 改為函式 `_private()`；`_extract()` 在遞迴失敗時改為 `continue` 繼續嘗試其他欄位；
   - `RX_RESTRICT` 加上否定前瞻排除 `excluding` / `not open to` / `except`；
   - `culture()` 限制「萬」前須有獎金／總獎／首獎／NT 等關鍵字；`ptt()` 先過濾 `[a for a in amounts if a <= 20000]` 再取 `max`；
   - `RunLock` 改用 `"a+"` 開檔，取得 `flock` 後再 `seek(0); truncate(); write(...)`；
   - `daily.yml` 迴圈改為僅在 `n < 3` 時執行 `git pull --rebase`。
6. **是否有測試可以重現**：
   部分可直接由既有 `unittest` 警告重現，其餘可透過 1～3 行單元測試重現。

---

## 5. 各問題修正建議總覽

為方便快速檢索，各問題具體修正方向彙整如下（詳見第 4 節各條第 5 點）：

- **排程與狀態機（C-1、H-3、H-4）**：將「整批失敗」與「單源退避」解耦並禁止零來源誤判恢復；依剩餘時間收緊 Slack `max_seconds` 且僅在明確完成狀態下提交 `data/`，保存失敗必觸發 `WORKFLOW_FAILED`；僅於 `notify.send() == "SENT"` 後才更新 `last_notified_at` 供去重與 Watchdog 判斷。
- **外部內容與網路容錯（H-1、H-2、M-2、M-4、M-9）**：`security.unsafe()` 同時掃描原始字串與 JSON；三處 HTTP 客戶端補攔 `http.client.HTTPException`（與 gzip `EOFError`/`zlib.error`）；防範 GamerPower `null` 欄位；`_xml()` 改全檔檢查實體宣告；`notify.send()` 停用轉址並同步補強 `security.py` 規則與 `git show` 錯誤處理。
- **資料正確性與前端（M-1、M-3、M-5、M-6、M-7、M-8）**：`dedupe.merge()` 改以規範化網址判斷同一項目更新；修正 `culture()` 參考日與 `dates.py` 解析；補齊 `apps_script.gs` 對預算停止與無效日期的處理；放寬 `translate.faithful()` 的數值／句尾網址正規化並修正 `u["items"]` 計數；修正 `pipeline.py` 合併頻率、`dry_run` 與 `MONTHLY_*` 恢復通知；`site/app.js` 於「我的追蹤」同步載入歸檔並修正失敗鎖死。
- **測試與品質（M-9、L-1、L-2）**：補齊 7 支解析器、備援重試真實請求、歸檔、轉址、前端與 CLI 測試，清理未使用設定與未關閉資源。

---

## 6. 沒有發現問題的檢查項目

經逐檔檢查，以下項目實作紮實，未發現重大缺陷：

- **零付費與 AI 呼叫防呆**：`translation.enabled` 與 `gemini.enabled` 預設皆為 `false`；`budget.load_budget()` 嚴格阻擋 `external_paid_services.allowed`、非 0 費用上限與非白名單模型；三個 GitHub Actions Workflow 皆鎖定 `ubuntu-latest`、`timeout-minutes: 2`，且第一步皆檢查 Repository 是否為 `public`（commit `a52605a` 已補上 `pages.yml`）。
- **Secrets 與 Git 憑證隔離**：全專案（含 5 筆歷史 commit）未發現任何寫死金鑰、Token、密碼或個人 Email；所有提交皆使用 GitHub noreply 信箱；GitHub Secrets 僅以環境變數注入必要步驟；`watchdog.yml` 與 `pages.yml` 皆設 `persist-credentials: false` 且採最小權限；所有第三方 GitHub Actions 皆鎖定 40 碼完整 commit SHA。
- **前端 XSS 與隱私邊界**：`site/app.js` 全程以 DOM API (`createElement` / TextNode) 渲染，完全未使用 `innerHTML`，外部連結一律經 `safeUrl()` 限制 `http:`/`https:`；`site/index.html` 設有嚴格 CSP（`default-src 'none'`、`base-uri 'none'`、`form-action 'none'`）與 `referrer: no-referrer`；`mergePrivate()` 以 `/^[0-9a-f]{12}$/` 驗證 key，阻擋 Prototype Pollution；本機 `radar serve` 僅綁定 `127.0.0.1` 並以 `Path.resolve()` 防範路徑穿越至 `private/`。
- **反 ReDoS 與過載保護**：`util.clean()` 搭配 `MAX_TEXT` 與線性正規式避免災難性回溯；`fetch.py` 對壓縮前後均套用 3 MB 上限並以 `_limited()` 設 20 秒總時限；`pipeline.py` 對單來源設 200 筆上限與 3 秒去重時限，且在截斷前保留完整 URL 集合供下架判斷；`util.write_text()` 使用同目錄暫存檔 + `os.replace()` 原子寫入且內容不變時不觸動檔案。
- **時區與排程設定**：`daily.yml`（`17 2 * * *` = 台灣 10:17）、`watchdog.yml`（`30 3 * * *` = 台灣 11:30）與 `apps_script.gs`（`Asia/Taipei` 08:47 / 11:30）時區換算皆正確，且具備 `concurrency` 排隊設定。

---

## 7. 尚未驗證或無法確認的項目

以下項目受限於本機離線／無憑證審查環境，無法在本次 Review 中實測，建議上線前另行驗證：

1. **所有 13 個啟用外部來源之即時可用性與 GitHub Actions Runner IP 是否被封鎖**：特別是 PTT、文化部、CheapShark、Devpost 與 Superteam 在 GitHub Actions（Azure IP 段）的實際回應狀態與格式穩定性。
2. **Gemini API 免費層（`gemini-3.5-flash-lite`）實際請求格式與回應行為**：`radar/translate.py:103-105` 使用 `v1beta/models/gemini-3.5-flash-lite:generateContent` 搭配 `generationConfig.responseFormat.text` 及小寫 JSON Schema 型別（`"object"`/`"array"`/`"string"`），因無實際 API Key 且預設關閉，未能端對端驗證實際回傳格式與 15 秒逾時在預設 thinking 模式下的表現（建議開啟前先以單筆手動實測）。
3. **GitHub Actions Pinned SHA 對應版本真實性**：`daily.yml`、`pages.yml`、`watchdog.yml` 所鎖定的 4 個 40 碼 SHA 未透過網路向 GitHub API 核對是否確為註解所稱版本。
4. **GitHub 帳戶層級設定與外部平台設定**：Repository 的 Secret scanning / Push protection、帳戶 US\$0 預算硬上限、Slack Incoming Webhook 實際投遞效果，以及 Google Apps Script 專案權限與 Token 範圍，均屬系統外部設定，需由維護者自行確認。
5. **真實瀏覽器跨裝置相容性**：未在實際行動裝置／Safari／Chrome 執行 Dashboard 視覺與匯入匯出互動測試。

---

## 8. 整體風險評估

| 面向 | 風險等級 | 摘要評價 |
|---|---|---|
| 1. 功能正確性 | **高** | 核心的「08:47 失敗 → 10:17 備援補跑」機制有嚴重失效（C-1）；另有同源去重震盪（M-1）、文化部與日期解析錯誤（M-3）、翻譯忠實度過嚴（M-6）與前端歸檔追蹤遺失（M-8） |
| 2. 安全性 | **低～中** | 憑證隔離、前端防 XSS/CSP 與提交身分防線設計良好；主要風險為 `security.unsafe()` 與 `queue.md` 不一致造成外部資料阻斷提交（H-1）及若干縱深防禦缺口（M-4、M-9） |
| 3. 穩定性 | **高** | `HTTPException`/gzip 例外未攔截（H-2）、逾時與半寫入提交視窗（H-3）、Slack 失敗後錯誤靜音（H-4）及 GamerPower `null` 崩潰（M-2），在真實網路異常情境下會導致任務中斷或漏報 |
| 4. 架構與維護性 | **低** | 模組切分清楚、無第三方相依、程式精簡好讀；僅有少數未使用設定（L-1）與註解／慣例不一致（L-2） |
| 5. 效能與成本 | **低** | 零成本防呆嚴謹，已具備大小上限、總時限、筆數與去重時限；僅翻譯重試拒收會造成少許免費額度浪費（M-6） |
| 6. 測試品質 | **中～高** | 雖有 91 個測試且全數通過，但關鍵備援測試缺少核心斷言（掩蓋 C-1），且 7/11 解析器、歸檔、前端與 CLI 缺乏自動化測試（M-9） |
| 7. 部署與 GitHub Actions | **中** | 權限最小化、SHA 鎖定、Public 檢查與時區皆正確；但 `daily.yml` 在逾時仍提交殘缺 `data/` 且 `alerted=true` 會遮蔽保存失敗告警（H-3） |

---

## 9. 是否建議進入正式使用

**建議：暫緩正式啟用（有條件通過）**。

本專案在安全架構、零成本保護與資料分層上已具備相當高水準的基礎，但目前仍存在 **1 項 Critical（備援排程假恢復）與 4 項 High（單筆外部資料阻斷提交、網路例外未捕捉、逾時提交殘缺資料、Slack 失敗靜音告警）** 問題，這些問題在平常網路順暢時不會顯露，一旦遇上真實外部異常就會造成漏報、假恢復或資料不一致。

建議至少先修正 **P0（Critical + High，共 5 項）** 並補上對應回歸測試後，即可安心進入正式使用；若計畫啟用翻譯功能或長期依賴文化部／PTT／Apps Script，則建議一併完成 **P1（Medium）** 修正。

---

## 10. 優先修正清單

### P0 — 上線前必須修正（Critical / High）

1. **[C-1] 修正 08:47 全來源失敗後 10:17 備援排程零抓取與假恢復**（`radar/pipeline.py`、`tests/test_pipeline.py`）
   - 解耦整批失敗與單源 20 小時退避，禁止 `due == []` 誤清除錯誤並發送恢復通知，補齊 HTTP 命中數與失敗持續情境的測試。
2. **[H-1] 修正 `security.unsafe()` 與 `queue.md` 純文字掃描不一致**（`radar/security.py`）
   - 遞迴掃描物件內所有未轉義字串值，避免單筆含雙引號的外部標題通過過濾卻卡死 `radar check --staged`。
3. **[H-2] 補攔 `http.client.HTTPException` 與 gzip `EOFError`/`zlib.error`**（`radar/fetch.py`、`radar/translate.py`、`radar/notify.py`）
   - 確保翻譯與 Slack 通知確實不拋出例外，且來源端傳輸中斷可正常觸發重試。
4. **[H-3] 收緊執行總時間預算並修正 `daily.yml` 逾時提交與失敗告警條件**（`radar/pipeline.py`、`.github/workflows/daily.yml`）
   - 依剩餘時間動態限制 `notify.send()` 總耗時，避免 `timeout 80` 半途斬殺後提交殘缺 `data/`；修正 `流程失敗通知` 條件避免吞掉保存失敗告警。
5. **[H-4] 僅在 Slack 實際發送成功後才記錄 `last_notified_at`**（`radar/pipeline.py`、`radar/notify.py`、`radar/watchdog.py`）
   - 避免單次 Slack 故障導致當日 `daily-radar` 與 `watchdog` 雙重靜音。

### P1 — 建議於正式使用初期完成（Medium）

6. **[M-1] `dedupe.merge()` 改依規範化網址判定同項目更新**（`radar/dedupe.py`），消除社群多篇貼文造成之每日數值震盪與假更新洗版。
7. **[M-2] 修正 `parsers.gamerpower()` 對 `null` 欄位崩潰**（`radar/parsers.py`）。
8. **[M-3] 修正 `parsers.culture()` 的 `ref` 參數與 `dates.py` 解析漏洞**（`radar/parsers.py`、`radar/dates.py`）。
9. **[M-5] 強化 `watchdog/apps_script.gs`**：尊重 `MONTHLY_*` 預算停止、防護無效日期字串、避免 `install()` 誤寄告警。
10. **[M-7] 修正 `pipeline.py` 合併頻率灌水、`--dry-run` 副作用、`MONTHLY_*` 誤發恢復通知及提早截止更新**（`radar/pipeline.py`）。
11. **[M-8] 修正 `site/app.js`「我的追蹤」漏載歸檔與歸檔失敗永久鎖死**（`site/app.js`）。
12. **[M-4] 補強 `parsers._xml()` 實體檢查範圍**（`radar/parsers.py`）。
13. **[M-6] 改善 `translate.faithful()` 數值與句尾網址比對並修正 `u["items"]` 計數**（`radar/translate.py`）— 若打算啟用免費翻譯，建議提升至啟用前必改。
14. **[M-9] 補齊縱深防禦與測試盲區**：`notify.send()` 禁轉址、`fetch._Redirect` 私網 IP 防護、`security.py` 規則對齊 `.gitignore` 並檢查 `git show` 錯誤；補寫 7 支解析器、歸檔、前端與 CLI 測試。

### P2 — 排入後續維護改善（Low）

15. **[L-1] 清理未使用設定與文案不一致**：套用 `settings.json` 的 `usd_to_twd`、修正 `convenience` 評分文案、`due_sources` docstring 與 `notify.py` 冗餘計算。
16. **[L-2] 修正資源未關閉與次要邊界問題**：`gemini.py` 檔案關閉／動態 `PRIVATE`／`_extract` 容錯、`RX_RESTRICT` 排除否定句、`culture()`/`ptt()` 金額正則改善、`RunLock` 開檔模式與 `daily.yml` 推送迴圈。
