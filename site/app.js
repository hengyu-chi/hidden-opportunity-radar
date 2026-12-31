"use strict";
// 公開資料來自 data/；個人資料只存 localStorage，永遠不送出。
const KEY = "hidden-opportunity-radar:private:v1";
const CATS = {A: "Free Rewards", B: "Early Access", C: "Money Saving", D: "Developer Benefits", E: "Income Opportunities", F: "Hidden Gems"};
const STATUSES = ["New", "Verified", "Interested", "Applied", "Claimed", "Rejected", "Expired"];
const ELIG = ["Taiwan Eligible", "Global Eligible", "Eligibility Unknown", "Taiwan Restricted"];
const RISK = {low: "低", medium: "中", high: "高"};
const VERIFY = {verified: "已確認", partially_verified: "部分確認", unverified: "未確認"};
const PART = {value: "實際價值", low_barrier: "參與門檻低", timeliness: "時效性", taiwan: "台灣可參與", rarity: "稀有程度", convenience: "執行便利性"};
const GEM = {credibility: "來源可信度", taiwan_eligibility: "台灣資格", risk_level: "風險", difficulty: "難度", recommendation: "推薦程度", authenticity: "真實性", hidden_costs: "隱藏成本", actual_value: "實際價值", timeliness: "時效性", recommended_action: "建議行動"};
const $ = id => document.getElementById(id);
const data = {items: [], archives: [], loaded: new Set(), queue: [], sources: [], state: {}, usage: null, budget: null, status: {}};
let view = "latest";

function el(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) k in e ? e[k] = v : e.setAttribute(k, v);
  e.append(...kids.filter(k => k !== null && k !== undefined && k !== false));
  return e;
}
const safeUrl = u => /^https?:\/\//i.test(u || "") ? u : null;
function link(url, text) {
  const u = safeUrl(url);
  return u ? el("a", {href: u, target: "_blank", rel: "noopener noreferrer"}, text) : el("span", {}, text);
}
const fmt = s => s ? new Intl.DateTimeFormat("zh-TW", {timeZone: "Asia/Taipei", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false}).format(new Date(s)) : "未標示";
const month = () => new Intl.DateTimeFormat("en-CA", {timeZone: "Asia/Taipei", year: "numeric", month: "2-digit"}).format(new Date()).slice(0, 7);

/* ---------- 個人資料 ---------- */
function emptyPrivate() { return {format: "radar-private-v1", tracking: {}, gemini: {}}; }
function loadPrivate() {
  try { return Object.assign(emptyPrivate(), JSON.parse(localStorage.getItem(KEY)) || {}); } catch { return emptyPrivate(); }
}
let mine = loadPrivate();
function savePrivate() {
  try { localStorage.setItem(KEY, JSON.stringify(mine)); return true; }
  catch { showError("瀏覽器拒絕儲存個人資料，可能是私密瀏覽或空間不足。"); return false; }
}
const isObj = x => x && typeof x === "object" && !Array.isArray(x);
function mergePrivate(d) {
  if (!isObj(d) || d.format !== "radar-private-v1") throw new Error("不是這個系統匯出的檔案");
  let n = 0;
  for (const [id, v] of Object.entries(isObj(d.tracking) ? d.tracking : {})) {
    if (!/^[0-9a-f]{12}$/.test(id) || !isObj(v)) continue;
    const old = mine.tracking[id];
    if (old && (old.at || "") >= (String(v.at || ""))) continue;
    mine.tracking[id] = {status: STATUSES.includes(v.status) ? v.status : "", note: String(v.note || "").slice(0, 2000), title: String(v.title || "").slice(0, 200), at: String(v.at || "")};
    n++;
  }
  for (const [id, v] of Object.entries(isObj(d.gemini) ? d.gemini : {})) {
    if (!/^[0-9a-f]{12}$/.test(id) || !isObj(v) || !Array.isArray(v.evidence)) continue;
    mine.gemini[id] = v; n++;
  }
  return n;
}
const publicStatus = o => o.status;
const statusOf = o => o.status === "Expired" && !["Applied", "Claimed"].includes((mine.tracking[o.id] || {}).status) ? "Expired" : ((mine.tracking[o.id] || {}).status || publicStatus(o));

/* ---------- 讀取公開資料 ---------- */
function base() {
  const m = location.hostname.match(/^([a-z0-9-]+)\.github\.io$/i);
  if (!m) return "../";
  return `https://raw.githubusercontent.com/${m[1]}/${location.pathname.split("/")[1]}/main/`;
}
async function get(path, optional) {
  try {
    const r = await fetch(base() + path, {cache: "no-cache"});
    if (!r.ok) throw new Error(String(r.status));
    return await r.json();
  } catch (e) { if (optional) return null; throw e; }
}
function showError(t) { $("error").textContent = t; $("error").hidden = false; }

/* ---------- 機會列表 ---------- */
function visible() {
  const q = $("q").value.trim().toLowerCase(), cat = $("f-cat").value, risk = $("f-risk").value, elig = $("f-elig").value, st = $("f-status").value;
  const now = Date.now();
  const rows = data.items.filter(o => {
    // 使用者沒打開網頁的期間也可能過期，因此再以現在時間判斷一次。
    if (o.deadline && new Date(o.deadline) < now) o.status = "Expired";
    const s = statusOf(o), t = mine.tracking[o.id];
    if (view === "history" ? o.status !== "Expired" : view === "mine" ? !(t && (t.status || t.note)) : o.status === "Expired") return false;
    if (view === "top" && o.opportunity_score < 60) return false;
    if (view === "deadline" && !o.deadline) return false;
    if (["latest", "top", "deadline"].includes(view) && !st && s === "Rejected") return false;
    return (!cat || o.category === cat) && (!risk || o.risk_level === risk) && (!elig || o.eligibility === elig) && (!st || s === st) &&
      (!q || [o.title, o.description, zh(o, "description"), o.benefit, ...o.sources.map(x => x.name)].join(" ").toLowerCase().includes(q));
  });
  const byScore = (a, b) => b.opportunity_score - a.opportunity_score;
  const sorters = {top: byScore, deadline: (a, b) => a.deadline.localeCompare(b.deadline)};
  return rows.sort(sorters[view] || ((a, b) => b.discovered_at.slice(0, 10).localeCompare(a.discovered_at.slice(0, 10)) || byScore(a, b)));
}
function dueText(o) {
  if (!o.deadline) return "未標示截止日";
  const h = (new Date(o.deadline) - Date.now()) / 36e5;
  return h < 0 ? "已截止" : h < 24 ? `剩 ${Math.max(1, Math.floor(h))} 小時` : `剩 ${Math.floor(h / 24)} 天`;
}
const defs = rows => el("dl", {}, ...rows.filter(r => r[1]).flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]));
function geminiBlock(g) {
  if (!g) return null;
  return el("details", {}, el("summary", {}, "我的 Gemini 分析"), defs(Object.entries(GEM).map(([k, n]) => [n, String(g[k] || "")])),
    el("ul", {}, ...g.evidence.filter(isObj).map(e => el("li", {}, String(e.finding || "") + " ", link(e.url, "來源")))));
}
// 機器翻譯只影響顯示；原文隨時可以展開核對。
const zh = (o, f) => (o.translation || {})[f] || o[f];
function original(o) {
  const t = o.translation || {}, rows = [["機會說明", t.description && o.description], ["參與方式", t.how_to_participate && o.how_to_participate]].filter(r => r[1]);
  return rows.length ? el("details", {}, el("summary", {}, "查看英文原文"), defs(rows)) : null;
}
function tracker(o) {
  const t = mine.tracking[o.id] || {};
  const msg = el("span", {className: "muted", role: "status"});
  const sel = el("select", {}, el("option", {value: ""}, `系統狀態（${publicStatus(o)}）`), ...STATUSES.slice(2, 6).map(s => el("option", {value: s}, s)));
  sel.value = t.status || "";
  const note = el("textarea", {value: t.note || "", maxLength: 2000, placeholder: "只存在這個瀏覽器"});
  const save = () => {
    if (sel.value || note.value.trim()) mine.tracking[o.id] = {status: sel.value, note: note.value.trim(), title: o.title, at: new Date().toISOString()};
    else delete mine.tracking[o.id];
    if (savePrivate()) { msg.textContent = "已儲存在這個瀏覽器"; stats(); }
  };
  sel.onchange = save; note.onchange = save;
  return el("div", {className: "track"}, el("div", {className: "row"}, el("label", {}, "我的狀態 ", sel), msg), el("label", {}, "我的備註", note));
}
function card(o) {
  const elig = o.eligibility, st = statusOf(o);
  return el("li", {className: "item"},
    el("div", {className: "head"}, el("div", {}, el("h3", {}, link(o.source_url, o.title)), el("div", {className: "muted"}, `${CATS[o.category]}，${o.sources.map(s => s.name).join("、")}`)),
      el("div", {className: "score"}, String(o.opportunity_score), el("small", {}, "滿分 100"))),
    el("div", {className: "tags"},
      el("span", {className: "tag" + (elig === "Taiwan Restricted" ? " bad" : elig === "Eligibility Unknown" ? " warn" : "")}, elig),
      el("span", {className: "tag" + (o.risk_level === "high" ? " bad" : o.risk_level === "medium" ? " warn" : "")}, "風險" + RISK[o.risk_level]),
      el("span", {className: "tag" + (o.verification_status === "unverified" ? " warn" : "")}, VERIFY[o.verification_status]),
      el("span", {className: "tag"}, dueText(o)), el("span", {className: "tag"}, st), (o.translation || {}).description ? el("span", {className: "tag"}, "機器翻譯") : null),
    el("p", {}, zh(o, "description")),
    defs([["可以得到", o.benefit], ["成本", o.required_cost.text], ["建議", o.recommended_action]]),
    el("details", {}, el("summary", {}, "查看詳情與追蹤"),
      defs([["為何值得注意", o.why_notable], ["參與方式", zh(o, "how_to_participate")], ["台灣資格", o.eligibility_reason], ["風險說明", o.risk_reasons.join("；")],
        ["查證依據", `${o.verification_reason}（${o.evidence.join("；")}）`], ["是否有效", o.validity_reason], ["截止日期", fmt(o.deadline)], ["發現時間", fmt(o.discovered_at)]]),
      el("div", {className: "scroll"}, el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, "評分項目"), el("th", {}, "得分"), el("th", {}, "依據"))),
        el("tbody", {}, ...Object.entries(PART).map(([k, n]) => el("tr", {}, el("td", {}, n), el("td", {className: "num"}, `${o.score_breakdown[k][0]} / ${o.score_breakdown[k][1]}`), el("td", {}, o.score_breakdown[k][2])))))),
      o.updates.length ? el("div", {}, el("h2", {}, "更新紀錄"), el("ul", {}, ...o.updates.map(u => el("li", {}, `${fmt(u.at)}：${u.field}，${u.old || "無"} → ${u.new}`)))) : null,
      el("div", {className: "row"}, ...o.sources.map(s => link(s.url, `原始來源：${s.name}`))), tracker(o)),
    original(o), geminiBlock(mine.gemini[o.id]));
}
// 過期一段時間的機會會移到歸檔。歷史只看最近 6 個月；「我的追蹤」要全部，才不會漏掉舊紀錄。
async function loadArchives() {
  if (!["history", "mine"].includes(view)) return;
  const want = (view === "mine" ? data.archives : data.archives.slice(-6)).filter(f => !data.loaded.has(f));
  const got = await Promise.all(want.map(f => get("data/opportunities/" + f, true)));
  const ids = new Set(data.items.map(o => o.id)), before = ids.size;
  got.forEach((g, n) => {
    if (!g) return; // 失敗的檔案不記錄，下次切換檢視時重試
    data.loaded.add(want[n]);
    for (const o of g.items) if (!ids.has(o.id)) { ids.add(o.id); data.items.push(o); }
  });
  $("archive-error").hidden = got.every(Boolean);
  if (ids.size > before) render();
}
let loading = Promise.resolve();
function render() {
  const rows = visible();
  $("count").textContent = rows.length ? `${rows.length} 筆` : "";
  const empty = {mine: "還沒有追蹤的機會。打開任一機會的「查看詳情與追蹤」，設定狀態或備註。", history: "還沒有過期的機會。"}[view] || "沒有符合條件的機會，請放寬篩選。";
  $("items").replaceChildren(...(rows.length ? rows.map(card) : [el("li", {className: "muted"}, empty)]));
}

/* ---------- 其他頁面 ---------- */
function renderQueue() {
  $("tab-queue").replaceChildren(el("h2", {}, "Gemini 待分析佇列"),
    el("p", {}, "這些機會分數不錯，但還有事項沒確認。分析要由你在自己的電腦上手動進行：先匯出，再貼到 Gemini，最後匯入結果。每批最多 5 筆，每月最多 20 筆。"),
    data.queue.length ? el("ul", {className: "items"}, ...data.queue.map(q => el("li", {className: "item"}, el("div", {className: "head"}, el("h3", {}, link(q.source_url, q.title)), el("div", {className: "score"}, String(q.opportunity_score))),
      el("p", {}, q.questions.join(" ")), defs([["匯出指令", el("code", {}, `python3 -m radar gemini export ${q.id}`)], ["截止日期", fmt(q.deadline)]]), geminiBlock(mine.gemini[q.id])))) : el("p", {className: "muted"}, "目前沒有需要深入查證的機會。"));
}
function meter(name, used, max, unit) {
  return el("div", {}, el("div", {}, `${name}：${used} / ${max} ${unit}`), el("progress", {max, value: Math.min(used, max), "aria-label": name}));
}
function renderUsage() {
  const u = data.usage || {runs: 0, minutes: 0, requests: 0, slack_messages: 0, log: []}, g = data.budget && data.budget.github_actions;
  $("tab-usage").replaceChildren(el("h2", {}, `${month()} 資源使用量`),
    g ? el("div", {className: "meters"}, meter("執行次數", u.runs, g.max_runs_per_month, "次"), meter("執行時間", u.minutes, g.monthly_runtime_budget_minutes, "分鐘"),
      data.budget.translation && data.budget.translation.enabled ? meter("免費翻譯", (u.translation || {}).requests || 0, data.budget.translation.max_requests_per_month, "次") : null) : null,
    el("p", {className: "muted"}, `對外請求 ${u.requests} 次，Slack 通知 ${u.slack_messages} 則，付費 API 0 次。翻譯最近結果：${(u.translation || {}).last_result || "尚未執行"}。這是專案自己的預算，不是 GitHub 官方額度。`),
    el("h2", {}, "資料來源"), el("div", {className: "scroll"}, el("table", {}, el("thead", {}, el("tr", {}, ...["來源", "啟用", "可靠度", "最後成功", "最近錯誤"].map(h => el("th", {}, h)))),
      el("tbody", {}, ...data.sources.map(s => { const st = data.state[s.source_id] || {}; return el("tr", {}, el("td", {}, link(s.homepage, s.name)), el("td", {}, s.enabled ? "是" : "否"), el("td", {className: "num"}, st.reliability_score === undefined ? "未執行" : String(st.reliability_score)), el("td", {className: "num"}, st.last_success_at ? fmt(st.last_success_at) : "尚未"), el("td", {}, st.last_error ? `${st.last_error.code}（${fmt(st.last_error.at)}）` : "無")); })))),
    el("h2", {}, "最近執行"), el("ul", {}, ...(u.log.slice(-10).reverse().map(r => el("li", {}, `${fmt(r.at)}：${r.result === "ok" ? "成功" : "失敗"}，${r.seconds} 秒${r.errors.length ? "，" + r.errors.join("、") : ""}`)))));
}
function stats() { $("private-stats").textContent = `目前有 ${Object.keys(mine.tracking).length} 筆追蹤、${Object.keys(mine.gemini).length} 筆 Gemini 分析。`; }

/* ---------- 事件 ---------- */
document.querySelectorAll("[data-tab]").forEach(b => b.onclick = () => {
  document.querySelectorAll("[data-tab]").forEach(x => { x.setAttribute("aria-selected", x === b); $("tab-" + x.dataset.tab).hidden = x !== b; });
});
document.querySelectorAll("[data-view]").forEach(b => b.onclick = () => {
  view = b.dataset.view;
  document.querySelectorAll("[data-view]").forEach(x => x.setAttribute("aria-pressed", x === b));
  $("archive-error").hidden = true;
  render();
  loading = loading.then(loadArchives); // 排隊執行，避免同一份檔案重複下載
});
["q", "f-cat", "f-risk", "f-elig", "f-status"].forEach(id => $(id).addEventListener("input", render));
$("export").onclick = () => {
  const a = el("a", {href: URL.createObjectURL(new Blob([JSON.stringify(mine, null, 1)], {type: "application/json"})), download: `radar-private-${new Date().toISOString().slice(0, 10)}.json`});
  a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  $("private-msg").textContent = "已匯出。這個檔案含個人資料，請不要放進公開 Repository。";
};
$("import").onchange = async e => {
  const f = e.target.files[0]; if (!f) return;
  try { const n = mergePrivate(JSON.parse(await f.text())); if (savePrivate()) $("private-msg").textContent = `已匯入 ${n} 筆。`; render(); renderQueue(); stats(); }
  catch (err) { $("private-msg").textContent = "匯入失敗：" + (err instanceof SyntaxError ? "檔案不是有效的 JSON" : err.message); }
  e.target.value = "";
};
$("clear").onclick = () => {
  if (!confirm("確定刪除這個瀏覽器中的追蹤狀態、備註與 Gemini 分析？沒有備份就無法復原。")) return;
  localStorage.removeItem(KEY); mine = emptyPrivate(); $("private-msg").textContent = "已清除。"; render(); renderQueue(); stats();
};
Object.entries(CATS).forEach(([k, v]) => $("f-cat").append(el("option", {value: k}, v)));
ELIG.forEach(v => $("f-elig").append(el("option", {value: v}, v)));
STATUSES.forEach(v => $("f-status").append(el("option", {value: v}, v)));

(async () => {
  stats();
  try {
    const [act, idx, queue, src, state, usage, budget, status] = await Promise.all([
      get("data/opportunities/active.json"), get("data/opportunities/index.json", true), get("data/gemini_queue/queue.json", true), get("data/sources/sources.json", true),
      get("data/sources/state.json", true), get(`data/resource_usage/${month()}.json`, true), get("data/resource_usage/budget.json", true), get("data/status.json", true)]);
    Object.assign(data, {items: act.items, archives: idx ? idx.archives : [], queue: queue ? queue.items : [], sources: src ? src.sources : [], state: state || {}, usage, budget, status: status || {}});
    const last = data.status.last_success_at, stale = !last || Date.now() - new Date(last) > 26 * 36e5;
    $("fresh").textContent = last ? `最後更新 ${fmt(last)}` : "尚未執行過";
    if (stale) showError("超過 26 小時沒有成功更新，請查看 GitHub Actions 的執行紀錄。");
  } catch { $("fresh").textContent = "無法載入資料"; showError("讀取公開資料失敗，請確認網路後重新整理。"); }
  render(); renderQueue(); renderUsage();
})();
