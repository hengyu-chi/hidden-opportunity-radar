"""測試共用：每個測試檔使用獨立的暫存專案目錄，不會動到正式資料。"""
import http.server
import json
import os
import shutil
import tempfile
import threading
from pathlib import Path

REAL = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="radar-test-"))
shutil.copytree(str(REAL / "config"), str(TMP / "config"))
os.environ.update(RADAR_ROOT=str(TMP), RADAR_NOW="2026-12-30T09:00:00+08:00", RADAR_TEST_WEBHOOK="1")
os.environ.pop("SLACK_WEBHOOK_URL", None)
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("GITHUB_RUN_ID", None)

from radar import util  # noqa: E402
import atexit  # noqa: E402
atexit.register(shutil.rmtree, str(TMP), True)
SOURCES = {s["source_id"]: s for s in util.read_json(TMP / "config/sources.json")["sources"]}


def reset(**budget):
    """清空資料並還原設定；budget 例：github_actions={"max_runs_per_month": 1}。"""
    for d in ("data", "private", "config"):
        shutil.rmtree(str(TMP / d), True)
    shutil.copytree(str(REAL / "config"), str(TMP / "config"))
    os.environ["RADAR_NOW"] = "2026-12-30T09:00:00+08:00"
    b = util.read_json(TMP / "config/resource_budget.json")
    for k, v in budget.items():
        b[k].update(v)
    util.write_json(TMP / "config/resource_budget.json", b)


def set_sources(rows):
    util.write_json(TMP / "config/sources.json", {"sources": rows})


class Server:
    """本機假伺服器；routes 的值是 callable(handler) 或 (狀態碼, 內容, 標頭)。"""

    def __init__(self):
        self.routes, self.hits, self.posts = {}, [], []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def reply(self, code, body=b"", headers=None):
                self.send_response(code)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                outer.hits.append((self.path, dict(self.headers)))
                r = outer.routes.get(self.path, (404, b"", {}))
                r(self) if callable(r) else self.reply(*r)

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.posts.append(json.loads(body))
                r = outer.routes.get(self.path, (200, b"ok", {}))
                r(self) if callable(r) else self.reply(*r)

            def log_message(self, *_):
                pass
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.httpd.server_port
        atexit.register(self.httpd.server_close)
        atexit.register(self.httpd.shutdown)
