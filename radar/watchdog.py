"""未執行偵測：由另一個排程在 11:30 檢查每日任務是否成功。

只讀取 data/status.json，不寫入任何檔案，因此不會和每日任務互相覆蓋。
"""
import datetime as dt
from . import notify, util


def _late(last, at, hours):
    return last is None or at - last > dt.timedelta(hours=hours)


def evaluate(status, settings, t):
    """回傳 (結果代碼, 最後成功時間)。只有 LATE 需要通知。"""
    last = util.parse_time(status.get("last_success_at"))
    if not _late(last, t, settings["watchdog_max_age_hours"]):
        return "OK", last
    err = status.get("active_error")
    if err:
        seen = util.parse_time(err.get("last_at") or err["last_notified_at"])
        # 本月預算用完屬於預期的停止；當天已回報的錯誤也不再重複通知。
        if err["code"].startswith("MONTHLY_") and (seen.year, seen.month) == (t.year, t.month):
            return "STOPPED_BY_BUDGET", last
        if seen.date() == t.date():
            return "ALREADY_REPORTED", last
    return "LATE", last


def was_alerted(status, settings, t):
    """每日任務成功時判斷先前是否發過未執行通知，用來決定要不要發恢復通知。

    檢查排程不保存狀態，因此改為推算：上次成功之後，是否有某個 11:30 已超過寬限時間。
    """
    last = util.parse_time(status.get("last_success_at"))
    if last is None or not str(status.get("last_run_id", "")).isdigit():
        return False  # 從未在 GitHub 上執行過（例如本機建立的初始資料）
    h, m = map(int, settings["watchdog_check_time"].split(":"))
    check = t.replace(hour=h, minute=m, second=0, microsecond=0)
    if check > t:
        check -= dt.timedelta(days=1)
    return check > last and _late(last, check, settings["watchdog_max_age_hours"])


def run():
    """回傳結束代碼。通知送不出去時回傳 1，讓 GitHub 依帳號設定寄出失敗通知。"""
    t = util.now()
    settings = util.read_json(util.ROOT / "config/settings.json")
    status = util.read_json(util.ROOT / "data/status.json") or {}
    code, last = evaluate(status, settings, t)
    when = last.strftime("%Y-%m-%d %H:%M") if last else "沒有紀錄"
    print("檢查結果：%s（最後成功：%s）" % (code, when), flush=True)
    if code != "LATE":
        return 0
    import os
    sent = notify.send(notify.alert("NOT_EXECUTED", t, os.environ.get("GITHUB_RUN_ID"), detail="最後成功時間：" + when))
    print("Slack：" + sent, flush=True)
    return 0 if sent == "SENT" else 1
