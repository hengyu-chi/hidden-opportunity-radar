"""Google Apps Script：觸發、重試、Token 保護與 Email 提醒（用 Node.js 模擬 Google 服務；沒有 node 時略過）。"""
import json
import shutil
import subprocess
import unittest
from tests import base
from radar import util

GS = base.REAL / "watchdog/apps_script.gs"
TOKEN = "fake-token-for-test"
HARNESS = r"""
const c = JSON.parse(process.argv[1]), RD = Date, out = {calls: [], mails: [], triggers: c.triggers || [], logs: [], error: null};
const props = Object.assign({}, c.props), codes = (c.codes || []).slice(), now = RD.parse(c.now);
global.Date = class extends RD { constructor(...a) { a.length ? super(...a) : super(now); } static now() { return now; } };
console.log = m => out.logs.push(String(m));
global.Utilities = {sleep() {}, formatDate: (d, tz) => new Intl.DateTimeFormat("en-CA", {timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit"}).format(d)};
global.PropertiesService = {getScriptProperties: () => ({getProperty: k => k in props ? props[k] : null, setProperty: (k, v) => { props[k] = v; }, deleteProperty: k => { delete props[k]; }})};
global.Session = {getEffectiveUser: () => ({getEmail: () => "self"})};
global.MailApp = {sendEmail: (to, subject, body) => out.mails.push({to, subject, body})};
global.UrlFetchApp = {fetch(url, o) {
  if (url.startsWith("https://raw.")) { out.rawHeaders = (o.headers || null); return {getResponseCode: () => 200, getContentText: () => JSON.stringify({last_success_at: c.last, active_error: c.err})}; }
  out.calls.push({url, method: o.method, auth: o.headers.Authorization, follow: o.followRedirects, body: o.payload || null});
  const code = codes.length > 1 ? codes.shift() : codes[0];
  if (code === "THROW") throw new Error("failed " + o.headers.Authorization);
  return {getResponseCode: () => code};
}};
global.ScriptApp = {getProjectTriggers: () => out.triggers.map(n => ({n, getHandlerFunction: () => n})), deleteTrigger: t => { out.triggers.splice(out.triggers.indexOf(t.n), 1); },
  newTrigger: n => { const b = {}; for (const k of ["timeBased", "atHour", "nearMinute", "everyDays", "inTimezone"]) b[k] = () => b; b.create = () => out.triggers.push(n); return b; }};
(0, eval)(require("fs").readFileSync(c.file, "utf8"));
try { (0, eval)(c.fn + "()"); } catch (e) { out.error = e.message; }
process.stdout.write(JSON.stringify(out));
"""


@unittest.skipUnless(shutil.which("node"), "需要 Node.js 才能模擬 Apps Script")
class AppsScript(unittest.TestCase):
    def go(self, fn, codes=(200,), last="2027-01-05T08:50:00+08:00", now="2027-01-05T11:30:00+08:00", props=None, triggers=(), err=None):
        c = dict(file=str(GS), fn=fn, codes=list(codes), last=last, now=now, props={"GH_DISPATCH_TOKEN": TOKEN} if props is None else props, triggers=list(triggers), err=err)
        r = subprocess.run(["node", "-e", HARNESS, json.dumps(c)], capture_output=True, check=True)
        out = json.loads(r.stdout)
        self.assertNotIn(TOKEN, json.dumps([out["mails"], out["logs"], out["error"]]))  # Token 不會出現在信件、紀錄或錯誤
        return out

    def test_trigger_success(self):
        for code in (200, 204):
            out = self.go("trigger", [code])
            self.assertEqual((len(out["calls"]), out["mails"]), (1, []))
            c = out["calls"][0]
            self.assertEqual((c["method"], c["follow"], json.loads(c["body"])), ("post", False, {"ref": "main"}))  # 不使用 force
            self.assertEqual(c["url"], "https://api.github.com/repos/hengyu-chi/hidden-opportunity-radar/actions/workflows/daily.yml/dispatches")
            self.assertEqual(c["auth"], "Bearer " + TOKEN)

    def test_trigger_retry_only_transient(self):
        for codes, calls, mails in [([500, 200], 2, 0), (["THROW", 429, 204], 3, 0), ([503], 3, 1), (["THROW"], 3, 1), ([401], 1, 1), ([403], 1, 1), ([404], 1, 1), ([422], 1, 1), ([302], 1, 1)]:
            out = self.go("trigger", codes)
            self.assertEqual((len(out["calls"]), len(out["mails"])), (calls, mails), codes)
        self.assertIn("10:17", out["mails"][0]["body"])
        self.assertIn("到期", self.go("trigger", [401])["mails"][0]["body"])

    def test_missing_token(self):
        out = self.go("trigger", props={})
        self.assertEqual((out["calls"], len(out["mails"])), ([], 1))
        self.assertIn("NO_TOKEN", self.go("install", props={})["error"])

    def test_install_is_repeatable_and_does_not_start_job(self):
        out = self.go("install", triggers=["trigger", "check", "other"])
        self.assertEqual(sorted(out["triggers"]), ["check", "other", "trigger"])
        self.assertEqual([c["method"] for c in out["calls"]], ["get"])
        self.assertEqual(self.go("install", [401])["triggers"], [])
        self.assertEqual(self.go("install", last=None)["mails"], [])  # 首次安裝還沒執行過，不誤寄警告

    def test_check_budget_stop_and_bad_date(self):
        def err(code, at):
            return {"code": code, "last_at": at + "T09:00:00+08:00"}
        old = "2026-12-20T09:00:00+08:00"
        for e, mails in ((err("MONTHLY_RUNS_EXCEEDED", "2027-01-04"), 0), (err("MONTHLY_RUNS_EXCEEDED", "2026-12-31"), 1), (err("ALL_SOURCES_FAILED", "2027-01-05"), 1)):
            self.assertEqual(len(self.go("check", last=old, err=e)["mails"]), mails, e)
        out = self.go("check", last="invalid-date")
        self.assertEqual((out["error"], len(out["mails"])), (None, 1))
        self.assertIn("無法讀取", out["mails"][0]["body"])

    def test_check_mails_once_per_day(self):
        for now, mails in (("2027-01-04T18:00:00+08:00", 0), ("2027-01-05T11:15:00+08:00", 1)):  # 隔天不滿 23 小時也要提醒
            alerted = str(util.parse_time("2027-01-04T12:20:00+08:00").timestamp() * 1000).split(".")[0]
            out = self.go("check", last="2027-01-01T08:50:00+08:00", now=now, props={"GH_DISPATCH_TOKEN": TOKEN, "alertedAt": alerted})
            self.assertEqual(len(out["mails"]), mails, now)

    def test_check(self):
        for last, now, want in [("2027-01-04T09:31:00+08:00", "2027-01-05T11:30:00+08:00", "🔴"), ("2027-01-05T10:20:00+08:00", "2027-01-05T11:16:00+08:00", None),
                                ("2027-01-04T12:00:00+08:00", "2027-01-05T08:00:00+08:00", None), (None, "2027-01-05T11:30:00+08:00", "🔴")]:
            out = self.go("check", last=last, now=now)
            self.assertEqual([m["subject"][:len(want)] for m in out["mails"]] if want else out["mails"], [want] if want else [], (last, now))
            self.assertIsNone(out["rawHeaders"])  # 讀取公開資料時不附 Token
        self.assertTrue(self.go("check", props={"alertedAt": "1"})["mails"][0]["subject"].startswith("🟢"))


if __name__ == "__main__":
    unittest.main()
