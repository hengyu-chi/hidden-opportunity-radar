"""公開發布前的安全強化：提交身分、解壓上限、清理速度、異常外部內容隔離、掃描規則。"""
import gzip
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from tests import base
from tests.test_pipeline import active, giveaways, src
from radar import fetch, pipeline, security, util

SRV = base.Server()
NOREPLY = "1+tester@users.noreply.github.com"


class Identity(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="radar-git-"))
        self.addCleanup(shutil.rmtree, str(self.dir), True)
        # 隔離這台電腦的 Git 設定與環境變數，結果才不會因環境而異。
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(HOME=str(self.dir), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        for p in (mock.patch.dict(os.environ, env, clear=True), mock.patch.object(util, "ROOT", self.dir)):
            p.start()
            self.addCleanup(p.stop)
        self.git("init", "-q")

    def git(self, *a):
        subprocess.run(["git"] + list(a), cwd=str(self.dir), check=True, capture_output=True)

    def test_auto_identity_is_blocked(self):
        self.assertTrue(security.check(staged=True))

    def test_private_email_is_blocked_without_echo(self):
        self.git("config", "user.name", "tester")
        self.git("config", "user.email", "me@" + "corp.com")
        out = security.check(staged=True)
        self.assertEqual(len(out), 2)
        self.assertNotIn("corp.com", " ".join(out))

    def test_name_must_be_explicit(self):
        self.git("config", "user.email", NOREPLY)
        self.assertEqual(len(security.check(staged=True)), 2)

    def test_noreply_passes(self):
        for email in (NOREPLY, "41898282+github-actions[bot]@users.noreply.github.com"):
            self.git("config", "user.name", "tester")
            self.git("config", "user.email", email)
            self.assertEqual(security.check(staged=True), [])

    def test_workflow_sets_identity_before_check(self):
        s = (base.REAL / ".github/workflows/daily.yml").read_text(encoding="utf-8")
        self.assertLess(s.index("git config user.email"), s.index("radar check --staged"))


class Untrusted(unittest.TestCase):
    def setUp(self):
        base.reset()
        SRV.routes.clear()

    def test_gzip_bomb_rejected(self):
        head = {"Content-Encoding": "gzip"}
        SRV.routes["/bomb"] = (200, gzip.compress(b"0" * (fetch.MAX_BYTES * 10)), head)
        SRV.routes["/ok"] = (200, gzip.compress(b"0" * fetch.MAX_BYTES), head)
        with self.assertRaises(fetch.FetchError) as e:
            fetch.fetch(SRV.url + "/bomb", {})
        self.assertEqual(e.exception.code, "RESPONSE_TOO_LARGE")
        self.assertEqual(len(fetch.fetch(SRV.url + "/ok", {})["body"]), fetch.MAX_BYTES)

    def test_clean_is_linear(self):
        start = time.monotonic()
        for s in ("<", "&lt;", "a", "<a", "a.", "0", "a@", "a@a.", "1.", "&"):
            util.clean(s * 1_000_000)
        self.assertLess(time.monotonic() - start, 5)

    def test_clean_still_works(self):
        self.assertEqual(util.clean("<p>免費 <b>領取</b></p>&lt;br&gt;洽 a.b+c@d.com.tw"), "免費 領取 洽 [Email 已移除]")

    def test_one_suspicious_item_does_not_block_the_day(self):
        rows = json.loads(giveaways(3))
        rows[0]["description"] = "Path /Users/" + "someone/x"
        rows[1]["gamerpower_url"] += "?k=AIza" + "b" * 35
        SRV.routes["/f"] = (200, json.dumps(rows).encode(), {"ETag": "ghp_" + "a" * 36})
        base.set_sources([dict(src("s", "/f"), url=SRV.url + "/f")])
        self.assertEqual(pipeline.run(), 0)
        self.assertEqual([o["title"] for o in active()], ["Rulebound"])
        self.assertIsNone(util.read_json(pipeline.state_path())["s"]["etag"])
        for p in (base.TMP / "data").rglob("*.*"):
            self.assertEqual(security.scan_text(p.name, p.read_text(encoding="utf-8")), [], p.name)

    def test_huge_title_is_capped(self):
        rows = json.loads(giveaways(1))
        rows[0]["title"] = "(" * 50_000
        rows = [dict(rows[0], gamerpower_url="https://example.com/%d" % i) for i in range(20)]
        SRV.routes["/f"] = (200, json.dumps(rows).encode(), {})
        base.set_sources([dict(src("s", "/f"), url=SRV.url + "/f")])
        start = time.monotonic()
        self.assertEqual(pipeline.run(), 0)
        self.assertLess(time.monotonic() - start, 2)
        self.assertTrue(all(len(o["title"]) <= pipeline.MAX_TITLE for o in active()))


class Rules(unittest.TestCase):
    def test_new_secret_types(self):
        for s in ("sk-" + "ant-" + "a" * 40, "sk-" + "A1" * 24, "eyJ" + "a" * 20 + "." + "b" * 20 + "." + "c" * 20, "xapp" + "-1-A000-123-abcdef",
                  "aws_secret_access_key" + " = " + "A1b2" * 10, "password" + ' = "hunter2hunter2"', "GEMINI_API_KEY" + "=abcdefgh12345", "postgres" + "://u:p4ssw0rd@db/x"):
            out = security.scan_text("a.py", s)
            self.assertTrue(out, s[:8])
            self.assertNotIn(s, " ".join(out))

    def test_no_false_alarm(self):
        for s in ("https://example.com/sk-hynix-announces-new-memory-chips", "SLACK_WEBHOOK_URL: ${{ secrets.SLACK_WEBHOOK_URL }}", "password: 請使用獨立密碼", "https://example.com:8080/a"):
            self.assertEqual(security.scan_text("a.md", s), [], s)

    def test_files_blocked_twice(self):
        names = ["id_rsa", "token.json", "a.p12", "a.key", "credentials.json", "client_secret_1.json", "service-account.json", "result.json", ".env", "private/x"]
        r = subprocess.run(["git", "check-ignore"] + names, cwd=str(base.REAL), capture_output=True)
        self.assertEqual(r.stdout.decode().split(), names)
        for n in names:
            self.assertTrue(security.FORBIDDEN_PATHS.search(n), n)

    def test_translation_is_off_by_default(self):
        self.assertFalse(util.read_json(base.REAL / "config/resource_budget.json")["translation"]["enabled"])


if __name__ == "__main__":
    unittest.main()
