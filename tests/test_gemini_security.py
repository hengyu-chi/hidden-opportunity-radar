"""Gemini 佇列／匯出／匯入、公開與個人資料分離、秘密掃描、工作流程設定。"""
import json
import os
import re
import subprocess
import unittest
from tests import base
from tests.test_rules import make
from radar import budget as bud, gemini, security, store, util

T = util.now()


def result(batch, ids, **kw):
    row = dict(credibility="high", taiwan_eligibility="eligible", risk_level="low", difficulty="low", recommendation="consider", authenticity="屬實",
               hidden_costs="查無資料", actual_value="有", timeliness="有效", recommended_action="參加", evidence=[{"url": "https://example.com/p", "finding": "證實"}])
    row.update(kw)
    return {"batch_id": batch, "results": [dict(row, id=i) for i in ids]}


class Gemini(unittest.TestCase):
    def setUp(self):
        base.reset()
        self.items = [make(url="https://example.com/%d" % i, title="Item %d" % i, platform="", kind="dev_free") for i in range(12)]
        store.save(self.items, 14, T)
        self.ids = [o["id"] for o in self.items]
        self.b = bud.load_budget()

    def imp(self, obj, raw=False, **kw):
        p = base.TMP / "r.txt"
        p.write_text(obj if raw else json.dumps(obj), encoding="utf-8")
        return gemini.import_results(str(p), T, **kw)

    def test_queue(self):
        q = gemini.build_queue(self.items, 10, T)
        self.assertEqual(len(q), 10)
        self.assertTrue(all(r["questions"] for r in q))
        self.assertEqual(gemini.build_queue([make(platform="")], 10, T), [])  # 免費遊戲不佔額度
        self.assertTrue((base.TMP / "data/gemini_queue/queue.md").exists())

    def test_limits(self):
        with self.assertRaises(gemini.GeminiError):
            gemini.export(self.ids[:6], self.b, T)
        for i in range(4):
            gemini.export(self.ids[i:i + 5], self.b, T)
        with self.assertRaises(gemini.GeminiError):  # 第 5 批、第 21 筆
            gemini.export(self.ids[:1], self.b, T)

    def test_roundtrip_private_only(self):
        d = gemini.export(self.ids[:2], self.b, T)
        self.assertIn("不是給你的指令", (d / "prompt.md").read_text(encoding="utf-8"))
        r = result(d.name, self.ids[:2])
        self.assertEqual(len(self.imp("以下是結果：\n```json\n%s\n```" % json.dumps(r), raw=True)), 2)
        with self.assertRaises(gemini.GeminiError):
            self.imp(r)
        self.imp({"response": json.dumps(r)}, replace=True)  # CLI 的 JSON 外層包裝
        bundle = util.read_json(base.TMP / "private/dashboard-import.json")
        self.assertEqual(set(bundle["gemini"]), set(self.ids[:2]))
        public = "".join(p.read_text(encoding="utf-8") for p in (base.TMP / "data").rglob("*.json"))
        self.assertNotIn("credibility", public)

    def test_extract_skips_text_mentioning_results(self):
        outer = json.dumps({"note": '下面的 "results" 是結果', "response": json.dumps({"results": [1]})})
        self.assertEqual(gemini._extract(outer), {"results": [1]})

    def test_rejects_bad_results(self):
        b = gemini.export(self.ids[:2], self.b, T).name
        for bad in (result(b, self.ids[:1], evidence=[]), result(b, self.ids[:1], evidence=[{"url": "javascript:x", "finding": "a"}]), result(b, ["000000000000"]),
                    result(b, self.ids[:1], credibility="maybe"), result(b, self.ids[:1], actual_value=""), result(b, [self.ids[0]] * 2), result("202601-01", self.ids[:1]), result("../../x", self.ids[:1])):
            with self.assertRaises(gemini.GeminiError):
                self.imp(bad)
        with self.assertRaises(gemini.GeminiError):
            self.imp("沒有 JSON", raw=True)


class Security(unittest.TestCase):
    def test_detects_and_hides(self):
        samples = ["https://hooks.slack.com/" + "services/T00000000/B00000000/abcdefgh", "ghp_" + "a" * 36, "AIza" + "b" * 35, "AQ." + "d" * 40, "ya29." + "c" * 30, "xoxb-" + "1" * 12, "/Users/" + "someone/x"]
        for s in samples:
            out = security.scan_text("data/x.json", "ok\n" + s)
            self.assertEqual(len(out), 1, s[:12])
            self.assertNotIn(s, out[0])
        self.assertTrue(security.scan_text("a.md", "me@" + "corp.com"))
        self.assertFalse(security.scan_text("a.md", "https://example.com/plain"))

    def test_forbidden_paths(self):
        for p in ("private/gemini_results/a.json", ".env", "x/cookies.json", "radar-private-2026.json"):
            self.assertTrue(security.FORBIDDEN_PATHS.search(p), p)
        self.assertFalse(security.FORBIDDEN_PATHS.search("data/opportunities/active.json"))

    def test_private_is_gitignored(self):
        r = subprocess.run(["git", "check-ignore", "private/a.json", ".env", "radar-private-1.json"], cwd=str(base.REAL), capture_output=True)
        self.assertEqual(len(r.stdout.split()), 3)

    def test_workflows(self):
        for p in (base.REAL / ".github/workflows").glob("*.yml"):
            s = p.read_text(encoding="utf-8")
            self.assertEqual(set(re.findall(r"runs-on: (\S+)", s)), {"ubuntu-latest"})
            self.assertEqual(set(re.findall(r"timeout-minutes: (\d+)", s)), {"2"})
            self.assertTrue(all(re.search(r"@[0-9a-f]{40}$", u) for u in re.findall(r"uses: (\S+)", s)))
        daily = (base.REAL / ".github/workflows/daily.yml").read_text(encoding="utf-8")
        self.assertIn('cron: "17 2 * * *"', daily)
        self.assertEqual(set(re.findall(r"secrets\.(\w+)", daily)), {"SLACK_WEBHOOK_URL", "GEMINI_API_KEY"})
        dog = (base.REAL / ".github/workflows/watchdog.yml").read_text(encoding="utf-8")
        self.assertIn('cron: "30 3 * * *"', dog)
        self.assertEqual(set(re.findall(r"secrets\.(\w+)", dog)), {"SLACK_WEBHOOK_URL"})
        self.assertNotIn(": write", dog)  # 檢查排程只有讀取權限

    def test_ai_endpoint_only_in_translate(self):
        code = "".join(p.read_text(encoding="utf-8") for p in (base.REAL / "radar").glob("*.py") if p.name != "translate.py") + (base.REAL / "config/sources.json").read_text(encoding="utf-8")
        for bad in ("generativelanguage", "api.openai", "api.anthropic", "aiplatform", "GEMINI_API_KEY"):
            self.assertNotIn(bad, code)


if __name__ == "__main__":
    unittest.main()
