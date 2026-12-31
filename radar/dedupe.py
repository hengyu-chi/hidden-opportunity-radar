"""去重與合併：網址、標題相似度、跨來源合併與更新紀錄。"""
import re
from difflib import SequenceMatcher
from functools import lru_cache
from .analyze import verification
from .util import canonical_url, iso, parse_time

NOISE = re.compile(r"\([^)]*\)|\b(giveaway|free|key|steam|epic games|the|a|an|edition|hackathon|challenge|on|for)\b|開發者免費方案|限時|優惠|活動|免費", re.I)


@lru_cache(maxsize=4096)
def norm(title):
    return " ".join(re.sub(r"[^\w\u4e00-\u9fff]+", " ", NOISE.sub(" ", title.lower())).split())


def similar(a, b):
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return a.strip().lower() == b.strip().lower()
    # 數字不同代表不同場次或不同優惠，例如 Round 2 與 Round 3。
    if re.findall(r"\d+", na) != re.findall(r"\d+", nb):
        return False
    if na == nb:
        return True
    if min(len(na), len(nb)) < 6:
        return False
    m = SequenceMatcher(None, na, nb)
    # 前兩個是 ratio() 的快速上限，先排除明顯不同的標題；不影響判斷結果。
    return m.real_quick_ratio() >= 0.88 and m.quick_ratio() >= 0.88 and m.ratio() >= 0.88


def find(o, existing, t):
    """在既有資料中尋找同一個機會。網址比對全部歷史，標題只比對 30 天內。"""
    urls = {canonical_url(s["url"]) for s in o["sources"]}
    for e in existing:
        if urls & {canonical_url(s["url"]) for s in e["sources"]}:
            return e
    for e in existing:
        if e["status"] == "Expired" or (t - parse_time(e["discovered_at"])).days > 30:
            continue
        if e["category"] == o["category"] and similar(e["title"], o["title"]):
            return e
    return None


def merge(e, o, t):
    """把 o 併入既有的 e。回傳 (是否有新來源, 重大更新清單)。"""
    known = {s["source_id"] for s in e["sources"]}
    new_source = False
    for s in o["sources"]:
        if s["source_id"] not in known:
            e["sources"].append(s)
            e["evidence"] += [x for x in o["evidence"] if x not in e["evidence"]]
            new_source = True
    if new_source:
        e["verification_status"], e["verification_reason"] = verification([s["trust"] for s in e["sources"]])
    changes = []
    # 只有同一個網址才算同一篇的更新；同來源的另一篇貼文不能覆蓋數值，否則會每天來回變動。
    same_item = canonical_url(o["source_url"]) == canonical_url(e["source_url"])
    if o["deadline"] and o["deadline"] != e["deadline"] and (same_item or not e["deadline"]):
        changes.append(("deadline", e["deadline"], o["deadline"]))
    if same_item:
        for field in ("estimated_value", "required_cost"):
            if o[field] != e[field]:
                changes.append((field, e[field]["text"], o[field]["text"]))
                e[field] = o[field]
    for field, old, new in changes:
        if field == "deadline":
            e["deadline"] = new
        e["updates"].append({"at": iso(t), "field": field, "old": old, "new": new})
    e["updates"] = e["updates"][-10:]
    return new_source, changes
