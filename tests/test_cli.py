"""指令列與本機 Dashboard 伺服器。"""
import contextlib
import http.client
import io
import os
import threading
import unittest
from tests import base
from radar import __main__ as cli

SRV = base.Server()


def call(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(list(args))
    return code, out.getvalue()


class Serve(unittest.TestCase):
    def setUp(self):
        base.reset()
        for p in ("site/index.html", "data/status.json", "private/note.json", ".env", ".git/config"):
            (base.TMP / p).parent.mkdir(parents=True, exist_ok=True)
            (base.TMP / p).write_text("content of " + p, encoding="utf-8")
        os.symlink(str(base.TMP / "private"), str(base.TMP / "site/leak"))
        self.addCleanup(os.remove, str(base.TMP / "site/leak"))
        self.server = cli.make_server(0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)  # 不會先整理網址，才能測路徑穿越
        try:
            c.request("GET", path)
            r = c.getresponse()
            return r.status, r.read().decode()
        finally:
            c.close()

    def test_only_public_files(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertEqual(self.get("/")[0], 302)
        for p in ("/site/index.html", "/data/status.json"):
            self.assertEqual(self.get(p), (200, "content of " + p[1:]))
        for p in ("/private/note.json", "/site/../private/note.json", "/site/%2e%2e/private/note.json", "/site/leak/note.json",
                  "/.env", "/.git/config", "/config/sources.json", "/..", "//private/note.json", "/site/..%2f.env"):
            code, body = self.get(p)
            self.assertEqual(code, 404, p)
            self.assertNotIn("content of", body)


class Commands(unittest.TestCase):
    def setUp(self):
        base.reset()
        SRV.posts.clear()
        os.environ["SLACK_WEBHOOK_URL"] = SRV.url + "/hook"
        self.addCleanup(os.environ.pop, "SLACK_WEBHOOK_URL", None)

    def test_read_only_commands(self):
        self.assertIn("gamerpower", call("sources")[1])
        self.assertIn("0/31 次", call("usage")[1])
        self.assertEqual(call("gemini", "list"), (0, ""))
        self.assertEqual((SRV.posts, (base.TMP / "data").exists()), ([], False))

    def test_alert(self):
        self.assertEqual(call("alert", "WORKFLOW_FAILED"), (0, "Slack：SENT\n"))
        self.assertIn("ERROR", SRV.posts[0]["text"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(["alert", "UNKNOWN"])

    def test_gemini_error_is_readable(self):
        p = base.TMP / "bad.txt"
        p.write_text("沒有 JSON", encoding="utf-8")
        self.assertEqual(call("gemini", "import", str(p)), (1, "錯誤：找不到有效的 JSON 結果\n"))


if __name__ == "__main__":
    unittest.main()
