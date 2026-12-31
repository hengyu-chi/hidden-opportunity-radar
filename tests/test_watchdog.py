"""未執行偵測：逾時通知、避免重複、恢復通知（使用假伺服器）。"""
import json
import os
import unittest
from tests import base
from tests.test_pipeline import SRV, giveaways, src
from radar import pipeline, util, watchdog

STATUS = base.TMP / "data/status.json"


class Watchdog(unittest.TestCase):
    def setUp(self):
        base.reset()
        SRV.routes.clear(), SRV.posts.clear()
        SRV.routes["/ok"], SRV.routes["/bad"] = (200, giveaways(), {}), (404, b"", {})
        base.set_sources([src("gamerpower", "/ok")])
        os.environ.update(SLACK_WEBHOOK_URL=SRV.url + "/hook", GITHUB_RUN_ID="123")

    def tearDown(self):
        os.environ.pop("SLACK_WEBHOOK_URL", None)
        os.environ.pop("GITHUB_RUN_ID", None)

    def at(self, when):
        os.environ["RADAR_NOW"] = when + ":00+08:00"

    def levels(self):
        return [p["text"].split("｜")[0] for p in SRV.posts]

    def test_on_time_is_silent(self):
        pipeline.run()
        SRV.posts.clear()
        for when in ("2026-12-30T11:30", "2026-12-31T10:59"):
            self.at(when)
            self.assertEqual(watchdog.run(), 0)
        self.assertEqual(SRV.posts, [])

    def test_missed_then_recovered(self):
        pipeline.run()
        SRV.posts.clear()
        self.at("2026-12-31T11:30")
        before = STATUS.read_bytes()
        self.assertEqual(watchdog.run(), 0)
        self.assertEqual(self.levels(), ["🔴 ERROR"])
        text = json.dumps(SRV.posts[0], ensure_ascii=False)
        for x in ("任務未執行或未完成", "最後成功時間：2026-12-30 09:00", "NOT_EXECUTED", "建議"):
            self.assertIn(x, text)
        self.assertEqual(before, STATUS.read_bytes())  # 只讀，不寫
        self.at("2027-01-01T09:00")
        pipeline.run()
        self.assertEqual(self.levels(), ["🔴 ERROR", "🔵 INFO", "🟢 SUCCESS"])
        self.at("2027-01-02T09:00")
        pipeline.run()
        self.assertEqual(self.levels()[3:], ["🔵 INFO"])  # 恢復通知只發一次

    def test_previous_delay_does_not_hide_a_miss(self):
        cfg = util.read_json(base.TMP / "config/settings.json")
        for done in ("00:30", "08:47", "09:31", "10:30", "11:45", "23:50"):  # 前一天不論多晚完成，今天沒執行都要提醒
            s = {"last_success_at": "2027-01-04T%s:00+08:00" % done, "last_run_id": "1"}
            self.assertEqual(watchdog.evaluate(s, cfg, util.parse_time("2027-01-05T11:30:00+08:00"))[0], "LATE", done)
            self.assertEqual(watchdog.evaluate(s, cfg, util.parse_time("2027-01-05T08:00:00+08:00"))[0], "OK", done)  # 還沒到檢查時間
            self.assertTrue(watchdog.was_alerted(s, cfg, util.parse_time("2027-01-05T12:00:00+08:00")), done)
            self.assertFalse(watchdog.was_alerted(s, cfg, util.parse_time("2027-01-05T08:47:00+08:00")), done)
        s["last_success_at"] = "2027-01-05T11:29:00+08:00"
        self.assertEqual(watchdog.evaluate(s, cfg, util.parse_time("2027-01-05T11:30:00+08:00"))[0], "OK")

    def test_late_start_before_check_has_no_recovery(self):
        pipeline.run()
        self.at("2026-12-31T11:20")
        pipeline.run()
        self.assertEqual(self.levels(), ["🔵 INFO", "🔵 INFO"])

    def test_reported_error_not_repeated_same_day(self):
        pipeline.run()
        SRV.posts.clear()
        base.set_sources([src("gamerpower", "/bad")])
        self.at("2026-12-31T09:00")
        self.assertEqual(pipeline.run(), 3)
        self.at("2026-12-31T11:30")
        self.assertEqual(watchdog.run(), 0)
        self.assertEqual(len(SRV.posts), 1)
        self.at("2027-01-01T11:30")  # 隔天連啟動都沒有
        watchdog.run()
        self.assertEqual(len(SRV.posts), 2)

    def test_unsent_error_is_not_treated_as_reported(self):
        pipeline.run()
        SRV.posts.clear()
        base.set_sources([src("gamerpower", "/bad")])
        SRV.routes["/hook"] = (400, b"", {})  # Slack 沒收到
        self.at("2026-12-31T09:00")
        self.assertEqual(pipeline.run(), 3)
        self.assertIsNone(util.read_json(STATUS)["active_error"]["last_notified_at"])
        del SRV.routes["/hook"]
        SRV.posts.clear()
        self.at("2026-12-31T11:30")
        watchdog.run()
        self.assertEqual(self.levels(), ["🔴 ERROR"])
        self.at("2027-01-01T08:47")
        pipeline.run()  # 還沒通知過，冷卻時間內也要再發
        self.assertEqual(self.levels(), ["🔴 ERROR"] * 2)

    def test_budget_stop_is_expected(self):
        s = {"last_success_at": "2026-12-20T09:00:00+08:00", "active_error": {"code": "MONTHLY_RUNS_EXCEEDED", "last_at": "2026-12-21T09:00:00+08:00", "last_notified_at": "2026-12-21T09:00:00+08:00"}}
        cfg = util.read_json(base.TMP / "config/settings.json")
        self.assertEqual(watchdog.evaluate(s, cfg, util.parse_time("2026-12-30T03:30:00Z"))[0], "STOPPED_BY_BUDGET")
        self.assertEqual(watchdog.evaluate(s, cfg, util.parse_time("2027-01-01T03:30:00Z"))[0], "LATE")

    def test_no_status_and_local_seed(self):
        self.assertEqual(watchdog.run(), 0)
        self.assertIn("沒有紀錄", json.dumps(SRV.posts, ensure_ascii=False))
        SRV.posts.clear()
        del os.environ["GITHUB_RUN_ID"]
        pipeline.run()  # 本機建立的初始資料
        os.environ["GITHUB_RUN_ID"] = "124"
        self.at("2027-01-03T09:00")
        pipeline.run()
        self.assertNotIn("🟢 SUCCESS", self.levels())  # 首次上線不誤發恢復通知

    def test_unsent_alert_fails_job(self):
        del os.environ["SLACK_WEBHOOK_URL"]
        self.assertEqual(watchdog.run(), 1)


if __name__ == "__main__":
    unittest.main()
