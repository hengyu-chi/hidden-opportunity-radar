"""Dashboard 的歸檔載入、個人資料合併與安全網址（用 Node.js 模擬瀏覽器；沒有 node 時略過）。"""
import json
import shutil
import subprocess
import unittest
from tests import base

HARNESS = r"""
class El {
  constructor(tag) { Object.assign(this, {tag, kids: [], attrs: {}, dataset: {}, on: {}, value: "", textContent: "", hidden: false, href: "", className: ""}); }
  append(...k) { this.kids.push(...k); }
  replaceChildren(...k) { this.kids = k; }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(k, f) { this.on[k] = f; }
}
const ids = {}, views = ["latest", "top", "deadline", "history", "mine"].map(v => Object.assign(new El("button"), {dataset: {view: v}}));
const store = JSON.parse(process.argv[2]), calls = [], fail = new Set();
Object.defineProperty(ids, "error", {value: Object.assign(new El("p"), {hidden: true})});
Object.defineProperty(ids, "archive-error", {value: Object.assign(new El("p"), {hidden: true})});
globalThis.document = {getElementById: i => ids[i] = ids[i] || new El(i), createElement: t => new El(t), querySelectorAll: s => s === "[data-view]" ? views : []};
globalThis.localStorage = {getItem: k => store[k] || null, setItem: (k, v) => { store[k] = v; }, removeItem: k => { delete store[k]; }};
globalThis.location = {hostname: "127.0.0.1", pathname: "/site/"};
const item = (id, x) => Object.assign({id, title: "T" + id, source_url: "https://a.example/" + id, category: "A", sources: [{name: "S", url: "https://a.example/"}], opportunity_score: 70, eligibility: "Global Eligible",
  risk_level: "low", risk_reasons: [], verification_status: "verified", status: "Expired", description: "d", required_cost: {text: "免費"}, evidence: [], updates: [], discovered_at: "2026-01-01T00:00:00+08:00", deadline: null,
  score_breakdown: Object.fromEntries(["value", "low_barrier", "timeliness", "taiwan", "rarity", "convenience"].map(k => [k, [1, 2, "x"]]))}, x);
const archives = [1, 2, 3, 4, 5, 6, 7, 8].map(n => `archive-2026-0${n}.json`);
globalThis.fetch = async u => {
  await new Promise(r => setTimeout(r, 5));
  const f = u.split("/").pop(), ok = x => ({ok: true, json: async () => x});
  if (f === "active.json") return ok({items: [item("a00000000000", {status: "New"})]});
  if (f === "index.json") return ok({archives});
  if (f.startsWith("archive")) { calls.push(f); return fail.has(f) ? {ok: false, status: 404} : ok({items: [item(f.slice(13, 15).padEnd(12, "0")), item("dddddddddddd")]}); }
  return {ok: false, status: 404};
};
const wait = ms => new Promise(r => setTimeout(r, ms));
const click = v => views.find(b => b.dataset.view === v).onclick();
const shown = () => ids.items.kids.filter(k => k.className === "item").length;
const src = require("fs").readFileSync(process.argv[1], "utf8");
(async () => {
  const run = new Function("process", "require", src + "\n;return {data, safeUrl, base, mergePrivate, statusOf, mine: () => mine};");
  const app = run(undefined, undefined);
  await wait(40);
  const out = await eval("(async () => {" + process.argv[3] + "})()");
  process.stdout.write(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


@unittest.skipUnless(shutil.which("node"), "需要 Node.js 才能測試 Dashboard")
class Site(unittest.TestCase):
    def go(self, script, tracking=None):
        store = {"hidden-opportunity-radar:private:v1": json.dumps({"tracking": tracking or {}})}
        r = subprocess.run(["node", "-e", HARNESS, str(base.REAL / "site/app.js"), json.dumps(store), script], capture_output=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        return json.loads(r.stdout)

    def test_typing_never_downloads_again(self):
        out = self.go("""
          const f = "archive-2026-05.json"; fail.add(f); click("history"); click("history"); await wait(60);
          const first = {files: calls.length, failed: ids["archive-error"].hidden === false}; calls.length = 0;
          for (let i = 0; i < 10; i++) { ids.q.value = "T"; ids.q.on.input(); await wait(1); }
          const typed = calls.length; fail.clear(); click("latest"); const hidden = ids["archive-error"].hidden; click("history"); await wait(40);
          const all = app.data.items.map(o => o.id);
          return {first, typed, hidden, retried: calls, done: ids["archive-error"].hidden, unique: new Set(all).size === all.length, shown: shown(), stale: ids.error.hidden === false && ids.error.textContent};""")
        self.assertEqual(out["first"], {"files": 7, "failed": True})  # 6 份，加上連按兩次時重試失敗的 1 份
        self.assertEqual((out["typed"], out["hidden"], out["retried"], out["done"]), (0, True, ["archive-2026-05.json"], True))
        self.assertEqual((out["unique"], out["shown"]), (True, 7))
        self.assertIn("超過 26 小時", out["stale"])  # 資料過舊的警告不會被蓋掉

    def test_mine_shows_old_archives(self):
        out = self.go('click("mine"); await wait(40); return {files: calls.length, shown: shown()};',
                      {"010000000000": {"status": "Applied", "note": "", "title": "舊紀錄", "at": "2026-01-02"}})
        self.assertEqual(out, {"files": 8, "shown": 1})

    def test_private_merge_and_urls(self):
        out = self.go("""
          const id = "0123456789ab", d = JSON.parse(`{"format": "radar-private-v1", "tracking": {"__proto__": {"status": "Applied"}, "bad": {"status": "Applied"},
            "${id}": {"status": "Hacked", "note": "n", "at": "2026-02-01"}, "a00000000000": {"status": "Claimed", "at": "2025-01-01"}}}`);
          const n = app.mergePrivate(d); let rejected = false; try { app.mergePrivate({format: "x"}); } catch { rejected = true; }
          return {n, row: app.mine().tracking[id], kept: app.mine().tracking.a00000000000.status, polluted: ({}).status || null, rejected,
            urls: ["javascript:alert(1)", "data:text/html,x", "https://a.example/", null].map(app.safeUrl),
            expired: [app.statusOf({id: "a00000000000", status: "Expired"}), app.statusOf({id, status: "Expired"})], base: app.base()};""",
                      {"a00000000000": {"status": "Applied", "note": "", "at": "2026-01-01"}})
        self.assertEqual((out["n"], out["row"]["status"], out["kept"], out["polluted"], out["rejected"]), (1, "", "Applied", None, True))
        self.assertEqual((out["urls"], out["expired"], out["base"]), ([None, None, "https://a.example/", None], ["Applied", "Expired"], "../"))


if __name__ == "__main__":
    unittest.main()
