"""資源預算：每月／每日次數、分鐘數、失敗冷卻、付費服務防呆與執行鎖。"""
import datetime as dt
import math
import os
from . import util
from .translate import FREE_MODELS

# 每次 Job 在本程式以外的固定開銷（checkout、git push），以保守值計入。
JOB_OVERHEAD_SECONDS = 15


class BudgetExceeded(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def load_budget():
    b = util.read_json(util.ROOT / "config/resource_budget.json")
    paid = b["external_paid_services"]
    if paid["allowed"] or paid["max_monthly_cost"] != 0:
        raise BudgetExceeded("PAID_SERVICE_FORBIDDEN", "設定允許付費服務，已停止執行")
    if b["gemini"]["api_calls"] != 0 or b["gemini"]["mode"] != "manual" or b["gemini"]["enabled"]:
        raise BudgetExceeded("GEMINI_AUTOMATION_FORBIDDEN", "Gemini 只允許手動模式，已停止執行")
    tr = b.get("translation") or {}
    if tr.get("enabled") and not (
            tr["model"] in FREE_MODELS and tr["max_monthly_cost"] == 0 and tr["max_retries"] == 0 and
            tr["max_requests_per_day"] == 1 and tr["max_requests_per_month"] <= 31 and tr["timeout_seconds"] <= 15):
        raise BudgetExceeded("TRANSLATION_CONFIG_FORBIDDEN", "翻譯設定超出免費用量的限制，已停止執行")
    return b


def usage_path(t):
    return util.ROOT / "data/resource_usage" / (t.strftime("%Y-%m") + ".json")


def load_usage(t):
    return util.read_json(usage_path(t)) or {
        "month": t.strftime("%Y-%m"), "runs": 0, "minutes": 0, "requests": 0, "slack_messages": 0, "log": []}


def check(budget, usage, t, force=False):
    """超出預算就丟出 BudgetExceeded。force 只略過每日次數與冷卻，不能略過每月上限。"""
    g = budget["github_actions"]
    if usage["runs"] >= g["max_runs_per_month"]:
        raise BudgetExceeded("MONTHLY_RUNS_EXCEEDED", "本月執行次數已達 %d 次上限" % g["max_runs_per_month"])
    if usage["minutes"] + 1 > g["monthly_runtime_budget_minutes"]:
        raise BudgetExceeded("MONTHLY_MINUTES_EXCEEDED", "本月執行分鐘數已達 %d 分鐘上限" % g["monthly_runtime_budget_minutes"])
    if force:
        return
    today = [r for r in usage["log"] if r["at"][:10] == t.strftime("%Y-%m-%d")]
    if sum(1 for r in today if r["result"] == "ok") >= g["max_runs_per_day"]:
        raise BudgetExceeded("DAILY_RUNS_EXCEEDED", "今天已成功執行過")
    if usage["log"] and usage["log"][-1]["result"] != "ok":
        wait = dt.timedelta(minutes=g["failure_cooldown_minutes"])
        if t - util.parse_time(usage["log"][-1]["at"]) < wait:
            raise BudgetExceeded("FAILURE_COOLDOWN", "上次執行失敗，仍在冷卻時間內")


def record(usage, t, seconds, result, requests, slack, errors):
    """分鐘數無條件進位，與 GitHub 的計費方式一致。"""
    minutes = max(1, math.ceil((seconds + JOB_OVERHEAD_SECONDS) / 60))
    usage["runs"] += 1
    usage["minutes"] += minutes
    usage["requests"] += requests
    usage["slack_messages"] += slack
    usage["log"].append({"at": util.iso(t), "result": result, "seconds": round(seconds, 1),
                         "minutes": minutes, "requests": requests, "errors": errors})
    util.write_json(usage_path(t), usage)


class RunLock:
    """避免本機重複執行；GitHub Actions 端另有 concurrency 群組。"""

    def __init__(self):
        self.path = util.ROOT / ".radar.lock"
        self.handle = None

    def __enter__(self):
        import fcntl
        self.handle = open(self.path, "w")
        try:
            fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.handle.close()
            raise BudgetExceeded("ALREADY_RUNNING", "已有另一個執行程序")
        self.handle.write(str(os.getpid()))
        return self

    def __exit__(self, *_):
        self.handle.close()
