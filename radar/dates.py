"""從文字中找出截止日期。找不到就回傳 None，不猜測。"""
import datetime as dt
import re
from .util import TPE

MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
EN_DATE = r"(?P<m>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(?P<y>20\d\d))?"
EN = re.compile(r"(?:before|until|through|by|ends?(?:\s+on)?|deadline(?:\s+is)?:?|closes?(?:\s+on)?)\s+(?:\w+day,?\s+)?" + EN_DATE, re.I)
ZH_DATE = r"(?:(?P<y>20\d\d|1[1-3]\d)\s*[年/.-]\s*)?(?P<m>1[0-2]|0?[1-9])\s*[月/.]\s*(?P<d>3[01]|[12]\d|0?[1-9])(?!\d)"
ZH = re.compile(r"(?:至|到|截止[^\d]{0,8}|期限[^\d]{0,6}|止於|[~～\-–—]\s*)\s*" + ZH_DATE)
ZH_BEFORE = re.compile(ZH_DATE + r"\s*日?\s*(?:\([^)]{1,3}\)|（[^）]{1,3}）)?\s*(?:\d{1,2}[:：]\d\d)?\s*(?:截止|止|前)")


def _build(m, ref):
    g = m.groupdict()
    month = MONTHS[g["m"][:3].lower()] if g["m"][0].isalpha() else int(g["m"])
    year = int(g["y"]) if g["y"] else None
    if year and year < 1000:
        year += 1911  # 民國年
    try:
        if year:
            return dt.datetime(year, month, int(g["d"]), 23, 59, 59, tzinfo=TPE)
        d = dt.datetime(ref.year, month, int(g["d"]), 23, 59, 59, tzinfo=TPE)
        # 沒寫年份：比發布日早超過 60 天，視為隔年。
        return d.replace(year=ref.year + 1) if (ref - d).days > 60 else d
    except ValueError:
        return None


def find_deadline(text, ref):
    found = [_build(m, ref) for rx in (EN, ZH_BEFORE, ZH) for m in rx.finditer(text or "")]
    found = [d for d in found if d and (d - ref).days < 400]
    return max(found) if found else None


def end_of_range(text):
    """解析 Devpost 的「Dec 01 - 31, 2026」「Nov 11, 2026 - Jan 11, 2027」。"""
    m = re.search(r"([A-Z][a-z]{2})\w*\s+\d{1,2}(?:,\s*\d{4})?\s*-\s*(?:([A-Z][a-z]{2})\w*\s+)?(\d{1,2}),\s*(\d{4})", text or "")
    if not m:
        return None
    month = MONTHS.get((m.group(2) or m.group(1)).lower())
    try:
        return dt.datetime(int(m.group(4)), month, int(m.group(3)), 23, 59, 59, tzinfo=TPE)
    except (TypeError, ValueError):
        return None
