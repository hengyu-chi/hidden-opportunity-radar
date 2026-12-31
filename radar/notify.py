"""Slack 通知：遵循個人 App 的 Slack 通知規範（Block Kit、分級、去重、遮蔽）。"""
import datetime as dt
import http.client
import json
import os
import time
import urllib.error
import urllib.request
from . import util
from .analyze import CATEGORIES, RESTRICTED, UNKNOWN
from .translate import _opener, localized

APP = "hidden-opportunity-radar"
ICON = {"SUCCESS": "🟢", "INFO": "🔵", "WARNING": "🟡", "ERROR": "🔴"}
# 只發送事先寫好的說明，不轉送原始例外內容。
ERRORS = {
    "ALL_SOURCES_FAILED": ("所有來源抓取失敗", "全部來源都沒有回應或格式改變，今天沒有新資料。", "多個網站同時失敗，可能是執行環境的網路異常", "查看執行紀錄；若只是網路異常，下次排程會自動再試"),
    "INTERNAL_ERROR": ("程式發生錯誤，今日未完成", "執行過程發生未預期的錯誤，任務已停止。", "原因不明", "從執行紀錄的錯誤類型查起，修正後手動執行一次"),
    "WORKFLOW_FAILED": ("執行流程失敗，資料可能未保存", "GitHub Actions 的某個步驟失敗，今天的資料可能沒有保存。", "可能是推送衝突、逾時或安全檢查未通過", "開啟執行紀錄查看失敗的步驟，再手動執行一次"),
    "NOT_EXECUTED": ("任務未執行或未完成", "已超過預定時間，每日任務仍未成功完成，資料沒有更新。", "排程沒有啟動、延遲過久，或執行中途失敗", "到 GitHub 的 Actions 查看 daily-radar，確認排程沒有被停用，再手動執行一次"),
    "CONFIG_INVALID": ("設定不符合零成本限制", "資源預算設定超出零成本的允許範圍，任務已停止。", "config/resource_budget.json 被改成不允許的值", "還原該檔案的設定"),
    "MONTHLY_RUNS_EXCEEDED": ("本月執行次數已用完", "已達本月執行次數上限，下個月 1 日自動恢復。", "手動執行次數較多", "不需處理；若要提早恢復，可調整預算設定"),
    "MONTHLY_MINUTES_EXCEEDED": ("本月執行時間已用完", "已達本月執行分鐘數上限，下個月 1 日自動恢復。", "單次執行時間變長或手動執行較多", "查看資源使用量，確認是否有來源變慢"),
}


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def link(url, text):
    return "<%s|%s>" % (url.replace("|", "%7C").replace(">", "%3E").replace("<", "%3C"), esc(text))


def section(text):
    return {"type": "section", "text": {"type": "mrkdwn", "text": text[:2900]}}


def message(level, title, blocks, t, run_id=None, seconds=None):
    context = "%s｜%s" % (APP, t.strftime("%Y-%m-%d %H:%M"))
    if run_id:
        context += "｜ID %s" % run_id
    if seconds is not None:
        context += "｜耗時 %d 秒" % round(seconds)
    return {"text": "%s %s｜%s｜%s" % (ICON[level], level, APP, title),
            "blocks": [{"type": "header", "text": {"type": "plain_text", "emoji": True, "text": ("%s %s｜%s" % (ICON[level], level, title))[:150]}}]
            + blocks + [{"type": "context", "elements": [{"type": "mrkdwn", "text": context}]}]}


def run_url():
    e = os.environ
    if e.get("GITHUB_RUN_ID") and e.get("GITHUB_REPOSITORY"):
        return "https://github.com/%s/actions/runs/%s" % (e["GITHUB_REPOSITORY"], e["GITHUB_RUN_ID"])


def recommendable(o, settings, t):
    if o["opportunity_score"] < settings["min_score_to_notify"] or o["status"] == "Expired" or o["notified_at"]:
        return False
    if o["risk_level"] == "high" or o["eligibility"] == RESTRICTED:
        return False
    if o["deadline"] and util.parse_time(o["deadline"]) - t < dt.timedelta(hours=6):
        return False
    return t - util.parse_time(o["discovered_at"]) <= dt.timedelta(days=settings["notify_window_days"])


def pick(items, settings, t):
    """依分數挑選推薦，同一來源最多 max_per_source 筆、遊戲合計最多 max_games 筆，避免洗版。"""
    out, per_source, games = [], {}, 0
    for o in sorted((o for o in items if recommendable(o, settings, t)),
                    key=lambda o: (-o["opportunity_score"], o["deadline"] or "9", o["id"])):
        n = per_source.get(o["source_id"], 0)
        game = o["kind"].startswith("game_")
        if game and games >= settings["max_games"]:
            continue
        if n < settings["max_per_source"] and len(out) < settings["max_recommendations"]:
            out.append(o)
            games += game
            per_source[o["source_id"]] = n + 1
    return out


VERIFY = {"verified": "已確認", "partially_verified": "部分確認", "unverified": "未確認"}
RISK = {"low": "低", "medium": "中", "high": "高"}


def daily_summary(new, picks, updated, failed, attempted, t, run_id, seconds, translated=""):
    degraded = failed and len(failed) * 2 >= attempted
    title = "今日推薦 %d 個機會" % len(picks) if picks else "今天沒有值得推薦的機會"
    worth = sum(1 for o in new if o in picks)
    head = "*【Hidden Opportunity Radar】*\n日期：%s\n本日發現：%d\n值得關注：%d\n已確認：%d" % (
        t.strftime("%Y-%m-%d"), len(new), max(worth, len(picks)), sum(o["verification_status"] == "verified" for o in new))
    if degraded:
        head += "\n*原因：* %d 個來源中有 %d 個抓取失敗，今天的結果可能不完整\n*建議：* 暫時不用處理；若連續多天出現，再查看紀錄" % (attempted, len(failed))
    if translated.startswith(("HTTP_", "TIMEOUT", "NETWORK", "BAD_", "INVALID_")):
        head += "\n翻譯：今天沒有完成，保留英文原文（%s）" % translated
    blocks = [section(head)]
    if picks:
        blocks.append(section("*【今日推薦】*"))
    for n, o in enumerate(picks, 1):
        risk = RISK[o["risk_level"]] + ("（%s）" % "、".join(o["risk_reasons"][:2]) if o["risk_level"] != "low" else "")
        elig = o["eligibility"] + ("（參加前請先確認）" if o["eligibility"] == UNKNOWN else "")
        due = util.parse_time(o["deadline"]).strftime("%Y-%m-%d %H:%M") if o["deadline"] else "未標示"
        blocks.append(section("\n".join([
            "*%d. %s*" % (n, esc(o["title"])),
            "分類：%s｜評分：%d" % (CATEGORIES[o["category"]], o["opportunity_score"]),
            "風險：%s｜查證：%s" % (esc(risk), VERIFY[o["verification_status"]]),
            "台灣參與資格：%s" % elig,
            "預估成本：%s｜可得到：%s" % (esc(o["required_cost"]["text"]), esc(o["benefit"])),
            "機會說明：%s" % esc(util.clean(localized(o, "description"), 160)),
            "推薦原因：%s" % esc(o["why_notable"]),
            "參與方式：%s" % esc(util.clean(localized(o, "how_to_participate"), 160)),
            "截止日期：%s" % due,
            "原始來源：%s" % link(o["source_url"], o["source_name"])])))
    if updated:
        names = {"deadline": "截止日", "estimated_value": "價值", "required_cost": "成本"}
        lines = ["• %s：%s" % (link(o["source_url"], o["title"]), "、".join(
            "%s改為 %s" % (names[f], esc(str(new_v)[:16])) for f, _, new_v in ch)) for o, ch in updated[:5]]
        blocks.append(section("*【先前推薦的更新】*\n" + "\n".join(lines)))
    if run_url() and degraded:
        blocks.append(section(link(run_url(), "查看執行紀錄")))
    return message("WARNING" if degraded else "INFO", title, blocks, t, run_id, seconds)


def alert(code, t, run_id=None, count=1, detail=""):
    title, summary, why, action = ERRORS[code]
    level = "WARNING" if code.startswith("MONTHLY_") else "ERROR"
    if detail:
        summary += "\n" + detail
    body = "%s\n*原因：* %s（%s）\n*建議：* %s" % (summary, why, code, action)
    if count > 1:
        body += "\n此問題已累計發生 %d 次" % count
    blocks = [section(body)]
    if run_url():
        blocks.append(section(link(run_url(), "查看執行紀錄")))
    return message(level, title, blocks, t, run_id)


def recovered(code, t, run_id):
    return message("SUCCESS", "已恢復正常執行", [section("先前的問題已排除：%s（%s）。" % (ERRORS[code][0], code))], t, run_id)


def track_error(status, code, t, cooldown_hours):
    """更新錯誤狀態並回傳是否要發送。同一錯誤在冷卻時間內只累計次數。

    last_notified_at 由呼叫端在真的送出後才填入；還沒成功通知過的錯誤，下次一定再試。
    """
    cur = status.get("active_error")
    if not cur or cur["code"] != code:
        status["active_error"] = {"code": code, "count": 1, "first_at": util.iso(t), "last_notified_at": None, "last_at": util.iso(t)}
        return True
    cur["count"] += 1
    cur["last_at"] = util.iso(t)
    notified = util.parse_time(cur["last_notified_at"])
    # 每月額度用完只需要通知一次。
    return notified is None or not code.startswith("MONTHLY_") and t - notified >= dt.timedelta(hours=cooldown_hours)


def send(payload, retries=3, timeout=10, max_seconds=30):
    """回傳結果代碼。任何失敗都不拋出例外，也不記錄 Webhook 網址。"""
    url = os.environ.get("SLACK_WEBHOOK_URL", "").strip()
    if not url:
        return "SKIPPED_NO_WEBHOOK"
    if not url.startswith("https://hooks.slack.com/"):
        if not (os.environ.get("RADAR_TEST_WEBHOOK") == "1" and url.startswith("http://127.0.0.1:")):
            return "INVALID_WEBHOOK"
    data, start = json.dumps(payload).encode(), time.monotonic()
    max_seconds = max(1, min(30, max_seconds))
    timeout = min(timeout, max_seconds)
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
            with _opener.open(req, timeout=timeout):  # 不轉址：轉址後 Slack 沒收到，卻會被當成成功
                return "SENT"
        except urllib.error.HTTPError as e:
            code = "HTTP_%d" % e.code
            if e.code != 429 and e.code < 500:
                return code
        except (OSError, ValueError, http.client.HTTPException):
            code = "NETWORK_ERROR"
        delay = 2 ** (attempt + 1)
        if attempt == retries or time.monotonic() - start + delay + timeout > max_seconds:
            return code
        time.sleep(delay)
