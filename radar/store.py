"""公開資料的讀寫。active.json 放現行機會，過期後依月份移到 archive。"""
import datetime as dt
from . import util


def _dir():
    return util.ROOT / "data/opportunities"


def load_active():
    return (util.read_json(_dir() / "active.json") or {"items": []})["items"]


def load_history(months=6):
    out = []
    for p in sorted(_dir().glob("archive-*.json"))[-months:]:
        out += util.read_json(p)["items"]
    return out


def expire(items, sources, snapshots, t):
    """標記過期。snapshots：{source_id: 本次仍存在的網址集合}，只含提供完整清單的來源。"""
    n = 0
    for o in items:
        if o["status"] == "Expired":
            continue
        why, src = None, sources.get(o["source_id"], {})
        ref = util.parse_time(o["updates"][-1]["at"] if o["updates"] else o["discovered_at"])
        if o["deadline"]:
            if util.parse_time(o["deadline"]) < t:
                why = "已超過截止日"
        elif (t - ref).days >= src.get("stale_days", 30):
            why = "超過 %d 天沒有新資訊，推定已失效" % src.get("stale_days", 30)
        if not why and o["source_id"] in snapshots and util.canonical_url(o["source_url"]) not in snapshots[o["source_id"]]:
            why = "來源已將此活動下架"
        if why:
            o.update(status="Expired", validity="expired", validity_reason=why, expired_at=util.iso(t))
            n += 1
    return n


def save(items, archive_after_days, t):
    keep, old = [], {}
    for o in items:
        if o["status"] == "Expired" and t - util.parse_time(o["expired_at"]) > dt.timedelta(days=archive_after_days):
            old.setdefault(o["discovered_at"][:7], []).append(o)
        else:
            keep.append(o)
    for month, rows in old.items():
        p = _dir() / ("archive-%s.json" % month)
        prev = (util.read_json(p) or {"items": []})["items"]
        ids = {r["id"] for r in rows}
        util.write_json(p, {"items": [r for r in prev if r["id"] not in ids] + rows})
    keep.sort(key=lambda o: (o["discovered_at"][:10], o["opportunity_score"], o["id"]), reverse=True)
    util.write_json(_dir() / "active.json", {"items": keep})
    util.write_json(_dir() / "index.json", {"archives": sorted(p.name for p in _dir().glob("archive-*.json"))})
    return keep
