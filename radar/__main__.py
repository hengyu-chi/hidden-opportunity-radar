"""命令列入口：python3 -m radar <指令>"""
import argparse
import json
import sys
from . import budget as bud, gemini, notify, pipeline, security, util, watchdog


def make_server(port):
    """只在本機開啟 Dashboard；只提供 site/ 與 data/，不提供 private/。"""
    import functools
    import http.server

    class Handler(http.server.SimpleHTTPRequestHandler):
        def send_head(self):
            if self.path == "/":
                self.send_response(302)
                self.send_header("Location", "/site/")
                self.end_headers()
                return None
            real = __import__("pathlib").Path(self.translate_path(self.path)).resolve()
            allowed = [(util.ROOT / d).resolve() for d in ("site", "data")]
            if not any(a == real or a in real.parents for a in allowed):
                self.send_error(404)
                return None
            return super().send_head()

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

        def log_message(self, *_):
            pass
    return http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Handler, directory=str(util.ROOT)))


def serve(port):
    with make_server(port) as server:
        print("Dashboard：http://127.0.0.1:%d/site/（按 Ctrl+C 結束）" % port, flush=True)
        server.serve_forever()


def main(argv=None):
    p = argparse.ArgumentParser(prog="radar", description="Hidden Opportunity Radar")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="執行每日探索")
    r.add_argument("--force", action="store_true", help="略過每日次數、失敗冷卻與來源間隔（不能略過每月上限）")
    r.add_argument("--dry-run", action="store_true", help="實際抓取，但不寫檔、不發送；印出 Slack 內容")
    sub.add_parser("sources", help="列出來源狀態")
    sub.add_parser("usage", help="顯示本月資源使用量")
    sub.add_parser("watchdog", help="檢查每日任務是否成功執行，逾時就發 Slack")
    c = sub.add_parser("check", help="檢查是否有秘密或個人資料會被提交")
    c.add_argument("--staged", action="store_true")
    a = sub.add_parser("alert", help="發送流程失敗通知（供 GitHub Actions 使用）")
    a.add_argument("code", choices=sorted(notify.ERRORS))
    s = sub.add_parser("serve", help="在本機開啟 Dashboard")
    s.add_argument("--port", type=int, default=8765)
    g = sub.add_parser("gemini", help="Gemini 人工分析").add_subparsers(dest="action", required=True)
    g.add_parser("list", help="列出待分析佇列")
    e = g.add_parser("export", help="匯出一批（最多 5 筆）")
    e.add_argument("ids", nargs="+")
    i = g.add_parser("import", help="匯入分析結果")
    i.add_argument("file")
    i.add_argument("--replace", action="store_true")
    o = p.parse_args(argv)

    if o.cmd == "run":
        res = pipeline.run(o.force, o.dry_run)
        if isinstance(res, dict):
            print(json.dumps(res["summary"], ensure_ascii=False, indent=1))
            return 0
        return res
    if o.cmd == "watchdog":
        return watchdog.run()
    if o.cmd == "sources":
        state = util.read_json(pipeline.state_path()) or {}
        for x in pipeline.load_sources():
            st = state.get(x["source_id"], {})
            err = st.get("last_error")
            print("%s %-18s 可靠度 %-3s 最後成功 %s%s" % ("✓" if x["enabled"] else "✗", x["source_id"], st.get("reliability_score", "-"),
                  (st.get("last_success_at") or "尚未")[:16], "  最近錯誤 " + err["code"] if err else ""))
    elif o.cmd == "usage":
        b, u = bud.load_budget()["github_actions"], bud.load_usage(util.now())
        print("%s：執行 %d/%d 次，%d/%d 分鐘，請求 %d 次，Slack %d 則" % (
            u["month"], u["runs"], b["max_runs_per_month"], u["minutes"], b["monthly_runtime_budget_minutes"], u["requests"], u["slack_messages"]))
        tr = u.get("translation") or {}
        print("翻譯：%d/%d 次請求，%d 筆，最近結果 %s" % (tr.get("requests", 0), (bud.load_budget().get("translation") or {}).get("max_requests_per_month", 0), tr.get("items", 0), tr.get("last_result") or "尚未執行"))
    elif o.cmd == "check":
        problems = security.check(o.staged)
        print("\n".join(problems) or "安全檢查通過")
        return 1 if problems else 0
    elif o.cmd == "alert":
        print("Slack：" + notify.send(notify.alert(o.code, util.now(), __import__("os").environ.get("GITHUB_RUN_ID"))))
    elif o.cmd == "serve":
        try:
            serve(o.port)
        except KeyboardInterrupt:
            pass
    elif o.cmd == "gemini":
        try:
            if o.action == "list":
                for q in (util.read_json(util.ROOT / "data/gemini_queue/queue.json") or {"items": []})["items"]:
                    print("%s  %3d 分  %s\n              %s" % (q["id"], q["opportunity_score"], q["title"], " ".join(q["questions"])))
            elif o.action == "export":
                d = gemini.export(o.ids, bud.load_budget(), util.now())
                print("已匯出：%s\n請自行開啟 Gemini 並貼上 prompt.md 的內容。" % d.relative_to(util.ROOT))
            else:
                rows = gemini.import_results(o.file, util.now(), o.replace)
                print("已匯入 %d 筆，僅存放在本機 private/" % len(rows))
        except gemini.GeminiError as err:
            print("錯誤：%s" % err)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
