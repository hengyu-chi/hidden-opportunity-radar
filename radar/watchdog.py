"""未執行偵測：由另一個排程在 11:30 檢查每日任務是否成功。

只讀取 data/status.json，不寫入任何檔案，因此不會和每日任務互相覆蓋。
"""
import datetime as dt
from . import notify, util


def _due_day(t, settings):
    """最近一次檢查時間所屬的日期；還沒到今天的檢查時間時，以昨天為準。"""
    h, m = map(int, settings["watchdog_check_time"].split(":"))
    return (t - dt.timedelta(hours=h, minutes=m)).date()


def _late(last, day):
    """以日期判斷，不用經過的小時數；否則前一天延遲完成時，隔天沒執行會漏掉。"""
    return last is None or last.date() < day


def evaluate(status, settings, t):
    """回傳 (結果代碼, 最後成功時間)。只有 LATE 需要通知。"""
    last = util.parse_time(status.get("last_success_at"))
    if not _late(last, _due_day(t, settings)):
        return "OK", last
    err = status.get("active_error")
    if err:
        seen, notified = util.parse_time(err["last_at"]), util.parse_time(err.get("last_notified_at"))
        # 本月預算用完屬於預期的停止；當天已成功通知的錯誤也不再重複。
        if err["code"].startswith("MONTHLY_") and (seen.year, seen.month) == (t.year, t.month):
            return "STOPPED_BY_BUDGET", last
        if notified and notified.date() == t.date():
            return "ALREADY_REPORTED", last
    return "LATE", last


def was_alerted(status, settings, t):
    """每日任務成功時判斷先前是否發過未執行通知，用來決定要不要發恢復通知。

    檢查排程不保存狀態，因此改為推算：用同一套規則，重算最近一次 11:30 的檢查結果。
    """
    last = util.parse_time(status.get("last_success_at"))
    if last is None or not str(status.get("last_run_id", "")).isdigit():
        return False  # 從未在 GitHub 上執行過（例如本機建立的初始資料）
    h, m = map(int, settings["watchdog_check_time"].split(":"))
    check = dt.datetime.combine(_due_day(t, settings), dt.time(h, m), util.TPE)
    return evaluate(status, settings, check)[0] == "LATE"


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
