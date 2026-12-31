"""公開發布前的安全強化：提交身分、解壓上限、清理速度、異常外部內容隔離、掃描規則。"""
import gzip
import http.client
import json
import os
import random
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from tests import base
from tests.test_pipeline import active, giveaways, src
from radar import dedupe, fetch, notify, pipeline, security, translate, util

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


class Overload(unittest.TestCase):
    """單一來源異常暴增或過慢時，其他來源仍要正常完成。"""

    def setUp(self):
        base.reset()
        SRV.routes.clear(), SRV.hits.clear(), SRV.posts.clear()
        SRV.routes["/ok"] = (200, giveaways(), {})

    def flood(self, n, length=40):
        rnd = random.Random(1)
        letters = [rnd.choice("bcdfhjklmnpqrsuvwxyz") for _ in range(length)]  # 同字母重排，最難快速排除
        item = json.loads(giveaways(1))[0]
        return json.dumps([dict(item, title="".join(rnd.sample(letters, length)), gamerpower_url="https://flood.example/%d" % i) for i in range(n)]).encode()

    def test_flood_does_not_stop_other_sources(self):
        SRV.routes["/flood"] = (200, self.flood(3000, 190), {})
        base.set_sources([dict(src("flood", ""), url=SRV.url + "/flood"), dict(src("good", ""), url=SRV.url + "/ok")])
        begin = time.monotonic()
        with mock.patch.object(pipeline, "MAX_DEDUPE_SECONDS", 0.5):
            self.assertEqual(pipeline.run(), 0)
        self.assertLess(time.monotonic() - begin, 20)
        self.assertEqual(sum(o["source_id"] == "good" for o in active()), 3)

    def test_item_cap_keeps_full_list_for_removal(self):
        rows = json.loads(self.flood(pipeline.MAX_ITEMS + 5))
        SRV.routes["/flood"] = (200, json.dumps(rows).encode(), {})
        s = dict(src("flood", ""), url=SRV.url + "/flood")
        r = pipeline.collect(s, {}, util.read_json(base.TMP / "config/resource_budget.json")["discovery"], time.monotonic() + 30)
        self.assertEqual((r["error"], len(r["items"]), r["dropped"], len(r["urls"])), (None, pipeline.MAX_ITEMS, 5, len(rows)))
        self.assertIn(util.canonical_url(rows[-1]["gamerpower_url"]), r["urls"])  # 超過上限的項目不會被誤判為下架

    def test_similar_shortcuts_do_not_change_results(self):
        from difflib import SequenceMatcher
        rnd, seen = random.Random(2), set()
        for _ in range(3000):
            a = "".join(rnd.choice("abcde ") for _ in range(rnd.randint(6, 30)))
            b = list(a)
            for _ in range(rnd.randint(0, 5)):
                b[rnd.randrange(len(b))] = rnd.choice("abcde ")
            na, nb = dedupe.norm(a), dedupe.norm("".join(b))
            if min(len(na), len(nb)) < 6:
                continue
            want = na == nb or SequenceMatcher(None, na, nb).ratio() >= 0.88
            seen.add(want)
            self.assertEqual(dedupe.similar(a, "".join(b)), want, (a, b))
        self.assertEqual(seen, {True, False})

    def test_total_time_limit(self):
        def drip(h):
            h.send_response(200)
            h.end_headers()
            try:
                for _ in range(30):
                    h.wfile.write(b"x")
                    h.wfile.flush()
                    time.sleep(0.1)
            except OSError:
                pass

        def drip_header(h):
            try:
                for _ in range(30):
                    h.wfile.write(b"H")
                    h.wfile.flush()
                    time.sleep(0.1)
            except OSError:
                pass
        SRV.routes["/drip"], SRV.routes["/drip-header"] = drip, drip_header
        for path in ("/drip", "/drip-header"):
            begin = time.monotonic()
            with mock.patch.object(fetch, "MAX_SECONDS", 1), self.assertRaises(fetch.FetchError) as e:
                fetch.fetch(SRV.url + path, {}, timeout=5, retries=1)
            self.assertEqual((e.exception.code, e.exception.requests), ("TIMEOUT", 1))
            self.assertLess(time.monotonic() - begin, 2)

    def test_every_workflow_checks_public_first(self):
        for p in (base.REAL / ".github/workflows").glob("*.yml"):
            s = p.read_text(encoding="utf-8")
            self.assertIn('--jq .visibility)" = "public"', s, p.name)
            for later in ("configure-pages@", "python3 -m radar"):
                if later in s:
                    self.assertLess(s.index("--jq .visibility"), s.index(later), p.name)

    def test_clasp_files_blocked(self):
        for name in (".clasp.json", ".clasprc.json"):
            self.assertTrue(security.FORBIDDEN_PATHS.search(name))
            self.assertEqual(subprocess.run(["git", "check-ignore", "-q", name], cwd=str(base.REAL)).returncode, 0)


class BrokenNetwork(unittest.TestCase):
    def setUp(self):
        SRV.routes.clear(), SRV.hits.clear(), SRV.posts.clear()
        os.environ["SLACK_WEBHOOK_URL"] = SRV.url + "/hook"
        self.addCleanup(os.environ.pop, "SLACK_WEBHOOK_URL", None)

    def test_http_exceptions_never_escape(self):
        for exc in (http.client.IncompleteRead(b"x"), http.client.BadStatusLine("x"), http.client.LineTooLong("x")):
            with mock.patch.object(translate._opener, "open", side_effect=exc):  # Slack 與翻譯共用
                self.assertEqual(notify.send({"text": "x"}, retries=0), "NETWORK_ERROR")
                self.assertEqual(translate._call({"k": "v"}, {"model": "m", "timeout_seconds": 1}, "k")[0], "NETWORK_ERROR")
            with mock.patch.object(fetch._opener, "open", side_effect=exc), self.assertRaises(fetch.FetchError) as e:
                fetch.fetch(SRV.url, {}, retries=0)
            self.assertEqual((e.exception.code, e.exception.transient), ("NETWORK_ERROR", True))

    def test_broken_gzip_is_retried(self):
        good = gzip.compress(b"hello" * 999)
        bodies = [good[:-12], good]
        SRV.routes["/gz"] = lambda h: h.reply(200, bodies.pop(0), {"Content-Encoding": "gzip"})
        r = fetch.fetch(SRV.url + "/gz", {}, retries=1, retry_delay=0)
        self.assertEqual((r["requests"], r["body"][:5]), (2, b"hello"))
        SRV.routes["/gz"] = (200, good, {"Content-Encoding": "GZIP "})  # 標頭不分大小寫
        self.assertEqual(fetch.fetch(SRV.url + "/gz", {})["body"][:5], b"hello")

    def test_slack_redirect_is_not_success(self):
        SRV.routes["/hook"], SRV.routes["/other"] = (302, b"", {"Location": SRV.url + "/other"}), (200, b"ok", {})
        self.assertEqual(notify.send({"text": "x"}, retries=0), "HTTP_302")
        self.assertEqual(SRV.hits, [])

    def test_source_redirects(self):
        SRV.routes["/new"], SRV.routes["/old"] = (200, b"moved", {}), (308, b"", {"Location": SRV.url + "/new"})
        self.assertEqual(fetch.fetch(SRV.url + "/old", {})["body"], b"moved")
        req = fetch.urllib.request.Request("https://a.example/")
        with self.assertRaises(fetch.FetchError) as e:
            fetch._Redirect().redirect_request(req, None, 302, "", {}, "http://a.example/")
        self.assertEqual(e.exception.code, "INSECURE_REDIRECT")


class ReviewSecurity(unittest.TestCase):
    def test_quoted_secret_is_skipped_before_queue(self):
        title = 'Hackathon "secret": "%s" challenge' % ("x" * 12)
        self.assertTrue(security.scan_text("data/gemini_queue/queue.md", "1. **%s**" % title))
        self.assertTrue(security.unsafe({"a": [{"title": title}]}))
        self.assertFalse(security.unsafe({"a": [{"title": 'The "secret" garden: "a tale"'}]}))

    def test_paths(self):
        for p in ("/Users/" + "Henry/a.txt", "/Users/" + "henry/a.txt", "/home/" + "henry/a.txt"):
            self.assertTrue(security.scan_text("x", p), p)
        for p in ("https://shop.example/home/" + "deals/1", "https://a.example/Users/" + "list/"):
            self.assertEqual(security.scan_text("x", p), [], p)
        for p in (".gemini/oauth.json", ".antigravity/x", ".claude/settings.json"):
            self.assertTrue(security.FORBIDDEN_PATHS.search(p), p)

    def test_report_examples_do_not_hide_real_home(self):
        example, real = "/Users/" + "Someone/x", "/Users/" + "owner"
        with mock.patch.object(security.Path, "home", return_value=real):
            self.assertEqual(security.scan_text("REVIEW_REPORT.md", example), [])
            self.assertTrue(security.scan_text("REVIEW_REPORT.md", "HOME=" + real + "/x"))
            self.assertTrue(security.scan_text("README.md", example))

    def test_unreadable_staged_file_stops_check(self):
        with self.assertRaises(RuntimeError):
            security.content("not-in-index.txt", True)

    def test_failed_save_always_alerts(self):
        s = (base.REAL / ".github/workflows/daily.yml").read_text(encoding="utf-8")
        self.assertIn("id: save", s)
        self.assertIn("steps.save.outcome == 'failure'", s)


if __name__ == "__main__":
    unittest.main()
