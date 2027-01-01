"""主流程、預算、Slack、來源隔離與持久化（使用本機假伺服器）。"""
import datetime as dt
import json
import os
import time
import unittest
from unittest import mock
from tests import base
from tests.test_rules import make
from radar import budget as bud, fetch as fetch_mod, notify, pipeline, store, util

SRV = base.Server()


def giveaways(n=3, **kw):
    names = ["Calico", "Dire Echo", "Rulebound", "Courier", "Bunnyhop", "Maze Burrow", "Nightbell", "Hotdog", "Sunset Kart", "Ivory Tower"]
    return json.dumps([dict({"id": i, "title": names[i] + " (Epic Games) Giveaway", "worth": "$19.99", "description": "Free game", "instructions": "1. Claim",
                             "published_date": "2026-12-29 11:00:00", "type": "Game", "platforms": "PC, Epic Games Store", "end_date": "2027-01-05 23:59:00",
                             "status": "Active", "gamerpower_url": "https://www.gamerpower.com/g%d" % i}, **kw) for i in range(n)]).encode()


def src(sid, path, parser="gamerpower"):
    return dict(base.SOURCES["gamerpower"], source_id=sid, url=SRV.url + path, parser=parser, name=sid)


def usage():
    return util.read_json(base.TMP / "data/resource_usage/2026-12.json")


def active():
    return util.read_json(base.TMP / "data/opportunities/active.json")["items"]


class Pipeline(unittest.TestCase):
    def setUp(self):
        base.reset()
        SRV.routes.clear(), SRV.hits.clear(), SRV.posts.clear()
        SRV.routes["/ok"] = (200, giveaways(), {"ETag": '"v1"'})
        SRV.routes["/bad"] = (404, b"", {})
        base.set_sources([src("gamerpower", "/ok")])
        os.environ["SLACK_WEBHOOK_URL"] = SRV.url + "/hook"

    def tearDown(self):
        os.environ.pop("SLACK_WEBHOOK_URL", None)

    def test_persist_notify_and_daily_limit(self):
        self.assertEqual(pipeline.run(), 0)
        self.assertEqual((len(active()), len(SRV.posts), usage()["runs"]), (3, 1, 1))
        self.assertEqual(pipeline.run(), 0)  # 同一天第二次：依預算略過
        self.assertEqual((len(SRV.posts), usage()["runs"]), (1, 1))
        self.assertEqual(pipeline.run(force=True), 0)  # 強制重跑也不重複發摘要、不重複收錄
        self.assertEqual((len(active()), len(SRV.posts), usage()["runs"]), (3, 1, 2))

    def test_recommendations_not_repeated_next_day(self):
        p = base.TMP / "config/settings.json"
        util.write_json(p, dict(util.read_json(p), max_games=5))  # 只驗證同來源上限與不重複
        pipeline.run()
        first = json.dumps(SRV.posts[0], ensure_ascii=False)
        self.assertIn("今日推薦 2 個機會", first)  # 同來源最多 2 筆
        os.environ["RADAR_NOW"] = "2026-12-31T09:00:00+08:00"
        pipeline.run()
        self.assertIn("今日推薦 1 個機會", SRV.posts[1]["text"])
        os.environ["RADAR_NOW"] = "2027-01-01T09:00:00+08:00"
        pipeline.run()
        self.assertIn("今天沒有值得推薦的機會", SRV.posts[2]["text"])

    def test_backup_run_after_primary(self):
        def at(when):
            os.environ["RADAR_NOW"] = when + ":00+08:00"
            return pipeline.run()
        self.assertEqual((at("2026-12-30T08:47"), at("2026-12-30T10:17")), (0, 0))  # 主要已成功：備援略過
        self.assertEqual((usage()["runs"], len(SRV.posts)), (1, 1))
        good = SRV.routes["/ok"]
        SRV.routes["/ok"] = (404, b"", {})
        self.assertEqual(at("2026-12-31T09:02"), 3)
        SRV.routes["/ok"] = good
        SRV.hits.clear()
        self.assertEqual(at("2026-12-31T10:17"), 0)  # 主要失敗：備援重試並恢復
        self.assertEqual(len(SRV.hits), 1)  # 真的重新抓取，不是空跑
        self.assertEqual([p["text"].split("｜")[0] for p in SRV.posts[1:]], ["🔴 ERROR", "🔵 INFO", "🟢 SUCCESS"])
        self.assertEqual(usage()["runs"], 3)

    def test_backup_still_failing_is_not_recovery(self):
        base.set_sources([src("gamerpower", "/bad")])
        for when in ("08:47", "10:17"):
            os.environ["RADAR_NOW"] = "2026-12-31T%s:00+08:00" % when
            SRV.hits.clear()
            self.assertEqual(pipeline.run(), 3)
            self.assertEqual(len(SRV.hits), 1)
        self.assertEqual([p["text"].split("｜")[0] for p in SRV.posts], ["🔴 ERROR"])  # 同一錯誤只通知一次，沒有假恢復
        self.assertNotIn("last_success_at", util.read_json(base.TMP / "data/status.json"))

    def test_due_by_calendar_day(self):
        s = [dict(src("a", "/ok"), interval_hours=h, source_id=str(h)) for h in (20, 44, 68)]
        late, state = "2026-12-31T14:07:00+08:00", {}
        for x in s:
            state[x["source_id"]] = {"last_attempt_at": late}
        due = lambda when, st=state: sorted(x["source_id"] for x in pipeline.due_sources(s, st, 9, util.parse_time(when + ":00+08:00")))
        self.assertEqual(due("2026-12-31T23:59"), [])
        self.assertEqual(due("2027-01-01T08:33"), ["20"])  # 前一天下午才執行，隔天早上仍要更新
        self.assertEqual(due("2027-01-02T08:33"), ["20", "44"])
        self.assertEqual(due("2027-01-03T08:33"), ["20", "44", "68"])
        failing = {k: dict(v, consecutive_failures=3) for k, v in state.items()}
        self.assertEqual((due("2027-01-02T08:33", failing), due("2027-01-03T08:33", failing)), ([], ["20", "44", "68"]))

    def test_nothing_due_is_not_success(self):
        base.set_sources([dict(src("gamerpower", "/ok"), interval_hours=44)])
        pipeline.run()
        before = util.read_json(base.TMP / "data/status.json"), usage()
        os.environ["RADAR_NOW"] = "2026-12-31T09:00:00+08:00"  # 新的一天，但來源還沒到期
        self.assertEqual(pipeline.run(), 0)
        self.assertEqual((util.read_json(base.TMP / "data/status.json"), usage(), len(SRV.posts)), before + (1,))

    def test_no_recovery_after_budget_stop(self):
        base.reset(github_actions={"max_runs_per_month": 1})
        base.set_sources([src("gamerpower", "/ok")])
        os.environ["GITHUB_RUN_ID"] = "1"
        self.addCleanup(os.environ.pop, "GITHUB_RUN_ID", None)
        for day in ("2026-12-30", "2026-12-31", "2027-01-01"):
            os.environ["RADAR_NOW"] = day + "T09:00:00+08:00"
            self.assertEqual(pipeline.run(), 0)
        self.assertEqual([p["text"].split("｜")[0] for p in SRV.posts], ["🔵 INFO", "🟡 WARNING", "🔵 INFO"])

    def test_dry_run_with_bad_config_is_silent(self):
        base.reset(external_paid_services={"allowed": True})
        self.assertEqual(pipeline.run(dry_run=True), 3)
        self.assertEqual((SRV.posts, (base.TMP / "data").exists()), ([], False))

    def test_slack_wait_fits_remaining_time(self):
        SRV.routes["/hook"] = lambda h: time.sleep(3)
        base.reset(github_actions={"soft_runtime_seconds": 7})
        base.set_sources([src("gamerpower", "/ok")])
        begin = time.monotonic()
        self.assertEqual(pipeline.run(), 0)
        self.assertLess(time.monotonic() - begin, 3)
        self.assertEqual(len(active()), 3)  # Slack 失敗仍保存資料

    def test_error_alert_fits_remaining_time(self):
        SRV.routes["/hook"] = lambda h: time.sleep(4)
        base.reset(github_actions={"soft_runtime_seconds": 7})
        begin = time.monotonic()
        with mock.patch.object(pipeline, "_run", side_effect=ValueError("x")):
            self.assertEqual(pipeline.run(), 3)
        self.assertLess(time.monotonic() - begin, 3.5)
        self.assertEqual(util.read_json(base.TMP / "data/status.json")["active_error"]["code"], "INTERNAL_ERROR")

    def test_merged_item_keeps_real_frequency(self):
        names = ["Alpha", "Bravo", "Carbon", "Deltaforce", "Echo", "Foxtrot", "Golfing", "Hotel", "Indigo", "Juliet"]
        rows = [dict(json.loads(giveaways(1))[0], title=n, gamerpower_url="https://g.example/" + n) for n in names]
        a, b = dict(src("a", ""), daily_cap=99), src("b", "")
        items = pipeline.PARSERS["gamerpower"](json.dumps(rows).encode(), a)
        d = dict(util.read_json(base.TMP / "config/resource_budget.json")["discovery"], max_candidates_per_day=99)
        out = []
        pipeline.process([{"source": a, "items": items}, {"source": b, "items": [dict(items[0], url="https://b.example/1")]}],
                         out, [], {"a": a, "b": b}, util.read_json(base.TMP / "config/settings.json"), d, util.now())
        self.assertEqual({len(o["sources"]) for o in out}, {1, 2})
        self.assertEqual({o["score_breakdown"]["rarity"][0] for o in out}, {4})

    def test_archive_round_trip(self):
        pipeline.run()
        t = util.now()
        items = active()
        items[0].update(status="Expired", expired_at=util.iso(t - dt.timedelta(days=15)))
        for _ in range(2):  # 重複歸檔不會產生重複資料
            store.save([dict(o) for o in items], 14, t)
        self.assertEqual((len(active()), [o["id"] for o in store.load_history()]), (2, [items[0]["id"]]))
        self.assertEqual(util.read_json(base.TMP / "data/opportunities/index.json")["archives"], ["archive-2026-12.json"])

    def test_new_only_list_source(self):
        def md(names):
            return (200, ("## CI\n" + "".join("  * [%s](https://%s.example) - Hosted build runners. Free plan includes 100 minutes.\n" % (n, n) for n in names)).encode(), {})
        base.set_sources([dict(base.SOURCES["free_for_dev"], url=SRV.url + "/list")])
        for day, names, want in [("2026-12-30", ["a1", "b2"], []), ("2027-01-01", ["a1", "b2", "c3"], ["c3"]), ("2027-01-03", ["a1", "b2", "c3"] + ["z%d" % i for i in range(60)], ["c3"]),
                                 ("2027-01-05", ["a1", "b2", "c3", "d4"] + ["z%d" % i for i in range(60)], ["c3", "d4"])]:
            os.environ["RADAR_NOW"] = day + "T09:00:00+08:00"
            SRV.routes["/list"] = md(names)
            self.assertEqual(pipeline.run(), 0)
            self.assertEqual(sorted(o["title"].split("：")[0] for o in active()), want, day)

    def test_games_do_not_crowd_out_others(self):
        s = util.read_json(base.TMP / "config/settings.json")
        self.assertEqual(s["max_games"], 1)
        rows = [make(url="https://example.com/%d" % i, title="G%d" % i, kind=k) for i, k in enumerate(["game_free", "game_loot", "dev_free"])]
        picks = notify.pick(rows, s, util.now())
        self.assertEqual(sorted(o["kind"].split("_")[0] for o in picks), ["dev", "game"])

    def test_etag_and_hash_skip(self):
        def etag(h):
            h.reply(304) if h.headers.get("If-None-Match") == '"v1"' else h.reply(200, giveaways(), {"ETag": '"v1"'})
        SRV.routes["/ok"] = etag
        s = src("x", "/ok")
        a = fetch_mod.fetch(s["url"], {})
        b = fetch_mod.fetch(s["url"], a)
        self.assertIsNotNone(a["body"])
        self.assertIsNone(b["body"])
        SRV.routes["/nohdr"] = (200, b"same", {})
        c = fetch_mod.fetch(SRV.url + "/nohdr", {})
        self.assertIsNone(fetch_mod.fetch(SRV.url + "/nohdr", c)["body"])

    def test_source_isolation(self):
        SRV.routes["/broken"] = (200, b"<html>changed</html>", {})
        SRV.routes["/schema"] = (200, b'[{"status":"Active"}]', {})
        base.set_sources([src("gamerpower", "/ok"), src("b", "/bad"), src("c", "/broken"), src("d", "/schema"), src("e", "/ok2")])
        SRV.routes["/ok2"] = (200, b"[]", {})
        self.assertEqual(pipeline.run(), 0)
        st = util.read_json(base.TMP / "data/sources/state.json")
        self.assertEqual(len(active()), 3)
        self.assertEqual([st[k]["last_error"]["code"] for k in "bcd"], ["HTTP_404", "INVALID_JSON", "PARSE_KEYERROR"])
        self.assertLess(st["b"]["reliability_score"], st["gamerpower"]["reliability_score"])
        self.assertTrue(SRV.posts[0]["text"].startswith("🟡 WARNING"))  # 過半來源失敗要提醒

    def test_all_failed_error_dedupe_and_recovery(self):
        base.set_sources([src("gamerpower", "/bad")])
        self.assertEqual(pipeline.run(), 3)
        self.assertTrue(SRV.posts[0]["text"].startswith("🔴 ERROR"))
        self.assertIn("建議", json.dumps(SRV.posts[0], ensure_ascii=False))
        self.assertEqual(pipeline.run(), 0)  # 失敗冷卻中
        self.assertEqual(usage()["runs"], 1)
        self.assertEqual(pipeline.run(force=True), 3)
        self.assertEqual(len(SRV.posts), 1)  # 冷卻時間內同一錯誤不重複通知
        SRV.routes["/bad"] = (200, giveaways(), {})
        self.assertEqual(pipeline.run(force=True), 0)
        self.assertEqual([p["text"].split("｜")[0] for p in SRV.posts], ["🔴 ERROR", "🔵 INFO", "🟢 SUCCESS"])

    def test_monthly_budgets_stop(self):
        for limit in ({"max_runs_per_month": 1}, {"monthly_runtime_budget_minutes": 1}):
            base.reset(github_actions=limit)
            base.set_sources([src("gamerpower", "/ok")])
            SRV.posts.clear()
            pipeline.run()
            SRV.hits.clear()
            for day in ("31T09", "31T12", "31T15"):
                os.environ["RADAR_NOW"] = "2026-12-%s:00:00+08:00" % day
                self.assertEqual(pipeline.run(force=True), 0)
            self.assertEqual((SRV.hits, usage()["runs"], len(SRV.posts)), ([], 1, 2))  # 超額後不抓取，只通知一次
            os.environ["RADAR_NOW"] = "2027-01-01T09:00:00+08:00"
            self.assertEqual(pipeline.run(), 0)
            self.assertEqual(len(SRV.hits), 1)  # 新的月份恢復

    def test_paid_or_ai_config_refused(self):
        for change in ({"external_paid_services": {"allowed": True}}, {"external_paid_services": {"max_monthly_cost": 1}},
                       {"gemini": {"enabled": True}}, {"gemini": {"api_calls": 5}}):
            base.reset(**change)
            SRV.hits.clear()
            self.assertEqual(pipeline.run(), 3)
            self.assertEqual(SRV.hits, [])

    def test_source_limit_and_disabled(self):
        base.set_sources([src("s%d" % i, "/ok") for i in range(14)] + [dict(src("off", "/off"), enabled=False)])
        pipeline.run()
        self.assertEqual(len(SRV.hits), 10)
        os.environ["RADAR_NOW"] = "2026-12-31T09:00:00+08:00"
        SRV.hits.clear()
        due = pipeline.due_sources(pipeline.load_sources(), util.read_json(pipeline.state_path()), 10, util.now())
        self.assertEqual({s["source_id"] for s in due[:4]} & {"s0", "s1", "s2", "s3"}, set())  # 沒輪到的優先
        self.assertNotIn("off", [s["source_id"] for s in due])

    def test_caps(self):
        SRV.routes["/ok"] = (200, giveaways(10), {})
        pipeline.run()
        self.assertEqual(len(active()), base.SOURCES["gamerpower"]["daily_cap"])

    def test_no_diff_when_unchanged(self):
        pipeline.run()
        p = base.TMP / "data/opportunities/active.json"
        before = p.stat().st_mtime_ns
        pipeline.run(force=True)
        self.assertEqual(before, p.stat().st_mtime_ns)

    def test_lock(self):
        with bud.RunLock():
            self.assertEqual(pipeline.run(), 0)
        self.assertEqual(SRV.hits, [])

    def test_update_notice(self):
        pipeline.run()
        SRV.routes["/ok"] = (200, giveaways(end_date="2027-01-09 23:59:00"), {})
        os.environ["RADAR_NOW"] = "2026-12-31T09:00:00+08:00"
        pipeline.run()
        self.assertIn("先前推薦的更新", json.dumps(SRV.posts[1], ensure_ascii=False))


class Net(unittest.TestCase):
    def setUp(self):
        SRV.routes.clear(), SRV.hits.clear(), SRV.posts.clear()

    def test_retry_only_transient(self):
        SRV.routes["/e"] = (503, b"", {})
        for path, hits, code in (("/e", 2, "HTTP_503"), ("/missing", 1, "HTTP_404")):
            SRV.hits.clear()
            with self.assertRaises(fetch_mod.FetchError) as e:
                fetch_mod.fetch(SRV.url + path, {}, retry_delay=0)
            self.assertEqual((e.exception.code, len(SRV.hits)), (code, hits))

    def test_timeout_and_size(self):
        SRV.routes["/slow"] = lambda h: (time.sleep(1), h.reply(200))
        SRV.routes["/big"] = (200, b"x" * (fetch_mod.MAX_BYTES + 10), {})
        for path, code in (("/slow", "TIMEOUT"), ("/big", "RESPONSE_TOO_LARGE")):
            with self.assertRaises(fetch_mod.FetchError) as e:
                fetch_mod.fetch(SRV.url + path, {}, timeout=0.3, retries=0)
            self.assertEqual(e.exception.code, code)

    def test_slack_failure_is_contained(self):
        SRV.routes["/hook"] = (404, b"no", {})
        os.environ["SLACK_WEBHOOK_URL"] = SRV.url + "/hook"
        self.assertEqual(notify.send({"text": "x"}), "HTTP_404")
        os.environ["SLACK_WEBHOOK_URL"] = "https://evil.example.com/x"
        self.assertEqual(notify.send({"text": "x"}), "INVALID_WEBHOOK")
        del os.environ["SLACK_WEBHOOK_URL"]
        self.assertEqual(notify.send({"text": "x"}), "SKIPPED_NO_WEBHOOK")

    def test_escape_and_limits(self):
        o = dict(id="a", title="<!channel> & co", category="A", opportunity_score=80, risk_level="medium", risk_reasons=["r"] * 9, eligibility="Global Eligible",
                 deadline=None, required_cost={"text": "免費"}, benefit="b" * 3000, description="d" * 3000, why_notable="w", how_to_participate="h",
                 source_url="https://example.com/a|b", source_name="n", verification_status="verified")
        m = notify.daily_summary([o], [o], [], [], 1, util.now(), "id", 1)
        text = json.dumps(m, ensure_ascii=False)
        self.assertNotIn("<!channel>", text)
        self.assertLessEqual(max(len(b["text"]["text"]) for b in m["blocks"] if b["type"] == "section"), 3000)
        self.assertTrue(m["blocks"][-1]["elements"][0]["text"].startswith("hidden-opportunity-radar｜2026-12-30 09:00"))


if __name__ == "__main__":
    unittest.main()
