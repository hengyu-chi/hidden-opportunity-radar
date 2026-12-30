"""免費翻譯：正確性檢查、用量上限、失敗保留原文、資料外送範圍（使用假伺服器）。"""
import json
import os
import time
import unittest
from tests import base
from tests.test_rules import make
from radar import budget as bud, notify, pipeline, translate, util

SRV = base.Server()
KEY = "test-key-not-real"
EN = "Claim the game before December 30, 2026 and keep it forever, worth $24.99 on the store."
ZH = "在 2026 年 12 月 30 日前領取這款遊戲即可永久保留，商店價值 $24.99。"


def reply(fn=lambda k, s: ZH, seen=None):
    def h(handler):
        req = SRV.posts[-1]
        if seen is not None:
            seen.append(dict(handler.headers))
        rows = json.loads(req["contents"][0]["parts"][0]["text"].split("\n\n")[-1])
        out = [{"key": r["key"], "text": fn(r["key"], r["text"])} for r in rows]
        handler.reply(200, json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps({"items": out})}]}}]}).encode())
    return h


class Faithful(unittest.TestCase):
    def test_accepts(self):
        for s, z in [(EN, ZH), ("Win up to $5,000 in prizes across three winners today.", "3 位得獎者共享最高 $5000 獎項，今天開始。"),
                     ("Visit https://example.com/a and sign up for free access now.", "前往 https://example.com/a 免費註冊即可使用。")]:
            self.assertTrue(translate.faithful(s, z), z)

    def test_rejects(self):
        for z in ("在 2026 年 12 月 31 日前領取，價值 $24.99。", "2026 年 12 月 30 日前領取這款遊戲，永久保留。", "2026 年 12 月 30 日前領取，價值 NT$24.99，永久保留。",
                  "2026 年 12 月 30 日前領取，價值 $24.99，詳見 https://evil.example.com", EN, "", ZH * 5, "<b>2026 年 12 月 30 日前領取，價值 $24.99</b>"):
            self.assertFalse(translate.faithful(EN, z), z)

    def test_needs(self):
        self.assertTrue(translate.needs(EN))
        self.assertFalse(translate.needs("Epic Games 限時免費遊戲"))
        self.assertFalse(translate.needs(None))


class Run(unittest.TestCase):
    def setUp(self):
        base.reset(translation={"enabled": True})  # 正式設定預設關閉
        SRV.routes.clear(), SRV.posts.clear(), SRV.hits.clear()
        translate.ENDPOINT = SRV.url + "/v1/%s"
        self.path = "/v1/gemini-3.5-flash-lite"
        os.environ["GEMINI_API_KEY"] = KEY
        self.b, self.t = bud.load_budget(), util.now()
        self.o = make(summary=EN, how_to="開啟連結")
        self.u = bud.load_usage(self.t)

    def tearDown(self):
        for k in ("GEMINI_API_KEY", "SLACK_WEBHOOK_URL"):
            os.environ.pop(k, None)

    def go(self, items=None, t=None):
        return translate.run(items or [self.o], [], self.b, self.u, t or self.t, lambda: util.write_json(bud.usage_path(self.t), self.u))

    def test_success_keeps_original_and_scores(self):
        seen, score = [], self.o["opportunity_score"]
        SRV.routes[self.path] = reply(seen=seen)
        self.assertEqual(self.go(), "OK")
        self.assertEqual((self.o["description"], translate.localized(self.o, "description")), (EN, ZH))
        self.assertEqual(self.o["opportunity_score"], score)
        self.assertEqual(translate.localized(self.o, "how_to_participate"), "開啟連結")
        self.assertEqual({k.lower(): v for k, v in seen[0].items()}["x-goog-api-key"], KEY)
        self.assertEqual(self.go(), "DAILY_LIMIT")
        self.assertEqual(self.go(t=util.parse_time("2026-12-31T01:00:00Z")), "NOTHING_TO_DO")  # 已翻過不重翻
        self.assertEqual((len(SRV.posts), self.u["translation"]["items"]), (1, 1))

    def test_only_public_text_is_sent(self):
        util.write_json(base.TMP / "private/x.json", {"note": "我的秘密備註"})
        SRV.routes[self.path] = reply()
        self.go()
        sent = json.dumps(SRV.posts[0], ensure_ascii=False)
        self.assertIn("Claim the game", sent)
        for x in (KEY, "秘密備註", "opportunity_score", "source_url"):
            self.assertNotIn(x, sent)

    def test_bad_translation_not_used_and_attempts_capped(self):
        SRV.routes[self.path] = reply(lambda k, s: "領取這款遊戲，價值 $99.99，永久保留。")
        for day in (30, 31):
            self.assertEqual(self.go(t=util.parse_time("2026-12-%d T00:00:00Z".replace(" T", "T") % day)), "OK")
            self.assertEqual(translate.localized(self.o, "description"), EN)
        self.assertEqual(self.go(t=util.parse_time("2027-01-01T00:00:00Z")), "NOTHING_TO_DO")

    def test_failures_keep_english_without_retry(self):
        self.b["translation"]["timeout_seconds"] = 0.3
        cases = [((429, b"", {}), "HTTP_429"), ((403, b"", {}), "HTTP_403"), ((200, b"oops", {}), "BAD_RESPONSE"), ((200, b"{}", {}), "BAD_RESPONSE"),
                 ((302, b"", {"Location": SRV.url + "/steal"}), "HTTP_302"), (lambda h: (time.sleep(0.8), h.reply(200)), "TIMEOUT")]
        for i, (route, code) in enumerate(cases):
            SRV.routes[self.path] = route
            SRV.posts.clear()
            self.assertEqual(self.go(t=util.parse_time("2026-12-%02dT00:00:00Z" % (i + 1))), code)
            self.assertEqual((len(SRV.posts), translate.localized(self.o, "description")), (1, EN))
        self.assertNotIn("/steal", [h[0] for h in SRV.hits])

    def test_skips(self):
        self.u["translation"] = {"requests": 31, "items": 0, "last_date": None, "last_result": None}
        self.assertEqual(self.go(), "MONTHLY_LIMIT")
        os.environ["GEMINI_API_KEY"] = "bad\nkey"
        self.assertEqual(self.go(), "INVALID_KEY")
        del os.environ["GEMINI_API_KEY"]
        self.assertEqual(self.go(), "SKIPPED_NO_KEY")
        self.b["translation"]["enabled"] = False
        self.assertEqual(self.go(), "DISABLED")
        self.assertEqual(SRV.posts, [])

    def test_batch_limits_and_priority(self):
        items = [make(url="https://example.com/%d" % i, summary=EN, how_to="x") for i in range(40)]
        rows, texts = translate.select(items, [items[-1]], self.b["translation"])
        self.assertEqual((len(rows), rows[0]["id"]), (30, items[-1]["id"]))
        self.assertLessEqual(sum(map(len, texts.values())), 12000)

    def test_unsafe_config_refused(self):
        for bad in ({"model": "gemini-4-carbon"}, {"max_requests_per_day": 5}, {"max_requests_per_month": 100}, {"max_retries": 1}, {"max_monthly_cost": 1}):
            base.reset(translation=dict(bad, enabled=True))
            with self.assertRaises(bud.BudgetExceeded):
                bud.load_budget()

    def test_pipeline_end_to_end(self):
        feed = json.dumps([{"title": "Calico Giveaway", "worth": "$24.99", "description": EN, "instructions": "1. Claim", "published_date": "2026-12-29 11:00:00", "type": "Game",
                            "platforms": "Epic Games Store", "end_date": "2027-01-05 23:59:00", "status": "Active", "gamerpower_url": "https://www.gamerpower.com/c"}]).encode()
        SRV.routes["/feed"] = (200, feed, {})
        base.set_sources([dict(base.SOURCES["gamerpower"], url=SRV.url + "/feed")])
        os.environ["SLACK_WEBHOOK_URL"] = SRV.url + "/hook"
        SRV.routes[self.path] = reply(lambda k, s: "Epic Games的限時免費遊戲。" + ZH)
        self.assertEqual(pipeline.run(), 0)
        self.assertIn("永久保留", json.dumps(SRV.posts[-1], ensure_ascii=False))
        u = util.read_json(base.TMP / "data/resource_usage/2026-12.json")
        self.assertEqual((u["translation"]["requests"], u["translation"]["last_result"], u["runs"]), (1, "OK", 1))
        everything = "".join(p.read_text(encoding="utf-8") for p in (base.TMP / "data").rglob("*.*"))
        self.assertNotIn(KEY, everything)
        # 隔天翻譯失敗：任務仍成功，摘要註明保留英文
        SRV.routes["/feed"] = (200, feed.replace(b"/c\"", b"/d\"").replace(b"Calico", b"Rulebound"), {})
        SRV.routes[self.path] = (429, b"", {})
        os.environ["RADAR_NOW"] = "2026-12-31T09:00:00+08:00"
        self.assertEqual(pipeline.run(), 0)
        self.assertIn("保留英文原文（HTTP_429）", json.dumps(SRV.posts[-1], ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
