"""每日主流程：抓取 → 解析 → 分析 → 去重 → 評分 → 儲存 → 通知。"""
import os
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from . import analyze, budget as bud, dedupe, gemini, notify, security, store, translate, util, watchdog
from .fetch import FetchError, fetch
from .parsers import PARSERS, ParseError


MAX_TITLE = 200
MAX_ITEMS = 200  # 單一來源每次最多處理的筆數；去重是兩兩比對，筆數暴增會拖垮整個任務
MAX_DEDUPE_SECONDS = 3  # 單一來源的去重時間上限；超過後略過該來源剩下的項目，不影響其他來源
MAX_NEW_LISTED = 50  # 清單型來源一次多出這麼多項目，視為格式改變而不是真的新增


def log(msg):
    print(msg, flush=True)


def load_sources():
    return util.read_json(util.ROOT / "config/sources.json")["sources"]


def state_path():
    return util.ROOT / "data/sources/state.json"


def status_path():
    return util.ROOT / "data/status.json"


def due_sources(sources, state, limit, t, force=False):
    """挑出該更新的來源：沒抓過的優先，其次是逾期比例最高的；連續失敗 3 次以上暫停 3 天。

    以日期判斷，不計算經過的小時：某天較晚才執行，隔天早上仍要照常更新。
    """
    out = []
    for s in sources:
        st = state.get(s["source_id"], {})
        last = util.parse_time(st.get("last_attempt_at"))
        hours = (t - last).total_seconds() / 3600 if last else 1e9
        need = 68 if st.get("consecutive_failures", 0) >= 3 else 20 if st.get("consecutive_failures") else s["interval_hours"]
        if s["enabled"] and (force or not last or (t.date() - last.astimezone(util.TPE).date()).days >= (need + 23) // 24):
            out.append((-hours / s["interval_hours"] if last else -1e6 + s["priority"], s["priority"], s["source_id"], s))
    return [x[3] for x in sorted(out, key=lambda x: x[:3])[:limit]]


def collect(src, st, d, deadline):
    """單一來源的抓取與解析；任何錯誤都只影響自己。"""
    r = {"source": src, "items": [], "error": None, "requests": 1, "changed": False, "meta": None}
    try:
        res = fetch(src["url"], st, d["request_timeout_seconds"], d["max_retries"], deadline=deadline)
        r["requests"], r["changed"] = res["requests"], res["body"] is not None
        if res["body"] is not None:
            r["items"] = PARSERS[src["parser"]](res["body"], src)
            r["skipped"] = sum(1 for i in r["items"] if i.get("skip"))
            r["items"] = [i for i in r["items"] if not i.get("skip")]
            if src.get("new_only"):
                r["items"], r["seen"] = only_new(r["items"], st)
            if src["full_snapshot"]:  # 判斷下架要用完整清單，必須在限制筆數之前保存
                r["urls"] = {util.canonical_url(i["url"]) for i in r["items"]}
            r["dropped"] = max(0, len(r["items"]) - MAX_ITEMS)
            r["items"] = r["items"][:MAX_ITEMS]
        meta = {k: res[k] for k in ("etag", "last_modified", "content_hash")}
        # 這兩個標頭由外部網站提供；異常時不保存，下次改為完整抓取。
        r["meta"] = {k: None if v and (len(v) > 300 or security.unsafe(v)) else v for k, v in meta.items()}
    except FetchError as e:
        r["error"], r["requests"] = e.code, getattr(e, "requests", 1)
    except ParseError as e:
        r["error"] = str(e)
    except Exception as e:  # 來源格式改變不應該中斷整個流程
        r["error"] = "PARSE_" + type(e).__name__.upper()
    return r


def only_new(items, st):
    """清單型來源：只留下上次沒出現過的項目。第一次執行只建立基準，不把整份清單當成新機會。"""
    ids = {util.make_id(i["url"])[:8]: i for i in items}
    seen = st.get("seen")
    new = [] if seen is None else [i for k, i in ids.items() if k not in set(seen)]
    if len(new) > MAX_NEW_LISTED:
        new = []
    for i in new:
        i["published"] = util.parse_time(st.get("last_success_at"))  # 上次檢查之後才加入，以較早的時間估計
    return new, sorted(ids)


def update_state(state, r, t):
    st = state.setdefault(r["source"]["source_id"], {"reliability_score": 80, "last_success_at": None,
                                                     "last_error": None, "consecutive_failures": 0})
    st["last_attempt_at"] = util.iso(t)
    if r["error"]:
        st["last_error"] = {"code": r["error"], "at": util.iso(t)}
        st["consecutive_failures"] += 1
        st["reliability_score"] = round(st["reliability_score"] * 0.8)
    else:
        st.update(r["meta"], last_success_at=util.iso(t), consecutive_failures=0)
        st["reliability_score"] = min(100, round(st["reliability_score"] + (100 - st["reliability_score"]) * 0.15 + 0.5))
        if r.get("seen"):
            st["seen"] = r["seen"]
        if r["changed"]:
            st["last_item_count"] = len(r["items"])


def process(results, items, history, sources, settings, d, t):
    """把候選資料併入 items。回傳 (新機會, 更新清單, 統計)。"""
    stats = Counter()
    recent = Counter((o["source_id"], o["kind"]) for o in items + history
                     if (t - util.parse_time(o["discovered_at"])).days <= 30)
    candidates, updated, spent = [], [], Counter()

    def find(o, existing):
        begin = time.perf_counter()
        try:
            return dedupe.find(o, existing, t)
        finally:
            spent[o["source_id"]] += time.perf_counter() - begin

    def too_slow(sid):
        if spent[sid] > MAX_DEDUPE_SECONDS:
            stats["over_time"] += 1
            return True
        return False
    pool, batch = items + history, Counter()
    known = {util.canonical_url(s["url"]) for o in pool for s in o["sources"]}
    for r in results:
        batch.update((r["source"]["source_id"], c["kind"]) for c in r["items"] if util.canonical_url(c["url"]) not in known)

    def frequency(o):
        key = (o["source_id"], o["kind"])
        return recent[key] + batch[key]

    for r in results:
        src = r["source"]
        for c in r["items"]:
            stats["candidates"] += 1
            if not util.canonical_url(c["url"]) or not c["title"]:
                stats["invalid"] += 1
                continue
            if c["deadline"] and c["deadline"] < t:
                stats["expired"] += 1
                continue
            if too_slow(src["source_id"]):
                continue
            c["title"], c["text"] = c["title"][:MAX_TITLE], c["text"][:util.MAX_TEXT]
            o = analyze.build(c, src, t)
            if security.unsafe(o):
                stats["unsafe"] += 1
                continue
            old = find(o, pool)
            if old:
                stats["duplicate"] += 1
                if old["status"] != "Expired":
                    added, changes = dedupe.merge(old, o, t)
                    if added or changes:
                        analyze.finalize(old, frequency(old), t)
                    if changes and old["notified_at"]:
                        updated.append((old, changes))
                continue
            candidates.append(analyze.finalize(o, frequency(o), t))
    # 同一批內跨來源合併，再依分數與各來源上限挑選。
    merged = []
    for o in candidates:
        if too_slow(o["source_id"]):
            continue
        twin = find(o, merged)
        if twin:
            dedupe.merge(twin, o, t)
            analyze.finalize(twin, frequency(twin), t)
            stats["duplicate"] += 1
        else:
            merged.append(o)
    merged.sort(key=lambda o: (-o["opportunity_score"], o["id"]))
    new, per_source = [], Counter()
    for o in merged:
        sid = o["source_id"]
        if o["eligibility"] == analyze.RESTRICTED or o["risk_level"] == "high":
            stats["excluded"] += 1
        elif o["opportunity_score"] < settings["min_score_to_store"]:
            stats["low_score"] += 1
        elif len(new) >= d["max_candidates_per_day"] or per_source[sid] >= sources[sid]["daily_cap"]:
            stats["over_cap"] += 1
        else:
            new.append(o)
            per_source[sid] += 1
    items += new
    stats["new"] = len(new)
    return new, updated, stats


def run(force=False, dry_run=False):
    """回傳結束代碼：0 正常或依預算略過，3 失敗且已處理通知。dry_run 不寫檔也不發送。"""
    t, start = util.now(), time.monotonic()
    run_id = os.environ.get("GITHUB_RUN_ID") or t.strftime("%Y%m%d-%H%M%S")
    settings = util.read_json(util.ROOT / "config/settings.json")
    status = util.read_json(status_path()) or {}
    soft_end = start + 75  # 讀到預算設定前先用的預設值

    def report(code):
        """錯誤通知：先記錄狀態再發送，套用去重。"""
        if notify.track_error(status, code, t, settings["error_cooldown_hours"]):
            result = notify.send(notify.alert(code, t, run_id, status["active_error"]["count"]), max_seconds=soft_end - 5 - time.monotonic())
            log("Slack：" + result)
            if result == "SENT":  # 沒送出就不算通知過，下次執行與 11:30 的檢查才會再提醒
                status["active_error"]["last_notified_at"] = util.iso(t)
        util.write_json(status_path(), status)

    try:
        budget = bud.load_budget()
    except bud.BudgetExceeded as e:
        log("停止：%s" % e)
        if not dry_run:
            report("CONFIG_INVALID")
        return 3
    soft_end = start + budget["github_actions"]["soft_runtime_seconds"]
    usage = bud.load_usage(t)
    try:
        with bud.RunLock():
            bud.check(budget, usage, t, force)
            return _run(t, start, run_id, settings, status, budget, usage, report, dry_run, force)
    except bud.BudgetExceeded as e:
        log("依預算略過：%s（%s）" % (e, e.code))
        if e.code.startswith("MONTHLY_") and not dry_run:
            report(e.code)
        return 0
    except Exception as e:
        log("錯誤：INTERNAL_ERROR %s" % type(e).__name__)
        import traceback
        for f in traceback.extract_tb(e.__traceback__)[-4:]:
            log("  %s:%d %s" % (os.path.basename(f.filename), f.lineno, f.name))
        if not dry_run:
            bud.record(bud.load_usage(t), t, time.monotonic() - start, "error", 0, 0, ["INTERNAL_ERROR"])
            report("INTERNAL_ERROR")
        return 3


def _run(t, start, run_id, settings, status, budget, usage, report, dry_run, force):
    d = budget["discovery"]
    all_sources = load_sources()
    sources = {s["source_id"]: s for s in all_sources}
    state = util.read_json(state_path()) or {}
    due = due_sources(all_sources, state, d["max_sources_per_run"], t, force)
    if not due:  # 什麼都沒抓不能算成功，否則會誤發恢復通知，也會讓未執行偵測失效
        raise bud.BudgetExceeded("NOTHING_DUE", "目前沒有到期的來源")
    soft_end = start + budget["github_actions"]["soft_runtime_seconds"]
    deadline = soft_end - 30  # 保留處理與通知的時間
    with ThreadPoolExecutor(max_workers=5) as ex:
        results = list(ex.map(lambda s: collect(s, state.get(s["source_id"], {}), d, deadline), due))
    for r in results:
        log("%-18s %s" % (r["source"]["source_id"], r["error"] or ("%d 筆" % len(r["items"]) if r["changed"] else "內容沒有變更")
                                  + ("（另有 %d 筆超過上限，未處理）" % r["dropped"] if r.get("dropped") else "")
            + ("（另略過 %d 筆權益變差的消息）" % r["skipped"] if r.get("skipped") else "")))
        update_state(state, r, t)
    failed = [r["source"]["source_id"] for r in results if r["error"]]
    requests = sum(r["requests"] for r in results)
    errors = ["%s:%s" % (r["source"]["source_id"], r["error"]) for r in results if r["error"]]

    if len(failed) == len(due):
        # 全部失敗通常是執行環境的問題。不保存各來源的失敗紀錄，備援排程才會真的重新抓取。
        if not dry_run:
            bud.record(usage, t, time.monotonic() - start, "error", requests, 0, errors)
            report("ALL_SOURCES_FAILED")
        return 3

    items, history = store.load_active(), store.load_history()
    snapshots = {r["source"]["source_id"]: r["urls"] for r in results if r.get("urls") and not r["error"]}
    expired = store.expire(items, sources, snapshots, t)
    new, updated, stats = process(results, items, history, sources, settings, d, t)
    picks = notify.pick(items, settings, t)
    log("候選 %(candidates)d｜新增 %(new)d｜重複 %(duplicate)d｜已過期 %(expired)d｜低分 %(low_score)d｜排除 %(excluded)d｜超過上限 %(over_cap)d｜疑似敏感內容 %(unsafe)d｜去重逾時略過 %(over_time)d" % stats + "｜轉為過期 %d" % expired)

    # 翻譯在評分與挑選之後，只影響顯示文字；時間不夠時略過，保留通知與存檔的時間。
    if dry_run:
        translated = "DRY_RUN"
    elif time.monotonic() - start > 30:
        translated = "SKIPPED_NO_TIME"
    else:
        translated = translate.run(items, picks, budget, usage, t, lambda: util.write_json(bud.usage_path(t), usage))
    log("翻譯：" + translated)

    summary = notify.daily_summary(new, picks, updated, failed, len(due), t, run_id, time.monotonic() - start, translated)
    if dry_run:
        return {"summary": summary, "new": new, "results": results, "stats": stats}

    sent = 0
    today = t.strftime("%Y-%m-%d")
    if status.get("last_summary_date") == today:
        log("Slack：今天已發送過摘要，不重複發送")
    else:
        code = notify.send(summary, max_seconds=soft_end - 5 - time.monotonic())
        log("Slack：" + code)
        if code == "SENT":
            sent += 1
            status["last_summary_date"] = today
            for o in picks:
                o["notified_at"] = util.iso(t)
    missed = watchdog.was_alerted(status, settings, t)
    err = status.pop("active_error", None) or {}
    # 只在先前真的發過 ERROR 時通知恢復；預算用完是 WARNING，不發。
    code = err["code"] if err.get("last_notified_at") and not err["code"].startswith("MONTHLY_") else "NOT_EXECUTED" if missed else None
    if code:
        sent += notify.send(notify.recovered(code, t, run_id), max_seconds=soft_end - 5 - time.monotonic()) == "SENT"

    keep = store.save(items, settings["archive_after_expired_days"], t)
    gemini.build_queue(keep, settings["gemini_queue_size"], t)
    util.write_json(state_path(), state)
    # 供 Dashboard 讀取的設定副本；內容沒變就不會產生差異。
    util.write_json(util.ROOT / "data/sources/sources.json", {"sources": all_sources})
    util.write_json(util.ROOT / "data/resource_usage/budget.json", budget)
    status.update(last_success_at=util.iso(t), last_run_id=run_id, last_new=len(new), last_failed_sources=failed)
    util.write_json(status_path(), status)
    bud.record(usage, t, time.monotonic() - start, "ok", requests, sent, errors)
    return 0
