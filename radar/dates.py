"""從文字中找出截止日期。找不到就回傳 None，不猜測。"""
import datetime as dt
import re
from .util import TPE

MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
EN_DATE = r"(?P<m>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(?P<y>20\d\d))?"
EN = re.compile(r"(?:before|until|through|by|ends?(?:\s+on)?|deadline(?:\s+is)?:?|closes?(?:\s+on)?)\s+(?:\w+day,?\s+)?" + EN_DATE, re.I)
# 沒寫年份又用「.」時，後面接單位的是數值，不是日期（3.5%、2.5 折）。
NOT_VALUE = r"(?(y)|(?!\d{1,2}\s*\.\s*\d{1,2}\s*(?:[%％折倍分元萬億點版級星成個]|公里|小時|[GMT]B)))"
# 有寫年份時，月和日之間可以用「-」（2027-01-15）。
ZH_DATE = r"(?:(?P<y>20\d\d|1[1-3]\d)\s*[年/.-]\s*)?" + NOT_VALUE + r"(?P<m>1[0-2]|0?[1-9])\s*(?(y)[月/.-]|[月/.])\s*(?P<d>3[01]|[12]\d|0?[1-9])(?!\d)"
ZH = re.compile(r"(?:至|到|截止[^\d]{0,8}|期限[^\d]{0,6}|止於)\s*" + ZH_DATE)
# 連接號後面的「1.5」多半是小數；前面也是日期時（12.20 - 1.15）才當成日期。
ZH_RANGE = re.compile(r"\d\s*[月/.]\s*\d{1,2}\s*日?\s*(?:[(（][^)）]{1,3}[)）])?\s*[~～\-–—]\s*" + ZH_DATE)
ZH_DASH = re.compile(r"[~～\-–—]\s*" + ZH_DATE.replace("|[月/.])", "|[月/])"))
ZH_BEFORE = re.compile(ZH_DATE + r"\s*日?\s*(?:\([^)]{1,3}\)|（[^）]{1,3}）)?\s*(?:\d{1,2}[:：]\d\d)?\s*(?:截止|止|前(?!往))")


def _build(m, ref):
    g = m.groupdict()
    month = MONTHS[g["m"][:3].lower()] if g["m"][0].isalpha() else int(g["m"])
    year = int(g["y"]) if g["y"] else None
    if year and year < 1000:
        year += 1911  # 民國年
    for y in [year] if year else [ref.year, ref.year + 1]:
        try:
            d = dt.datetime(y, month, int(g["d"]), 23, 59, 59, tzinfo=TPE)
        except ValueError:  # 例如非閏年的 2/29
            continue
        # 沒寫年份：比發布日早超過 60 天，視為隔年。
        if year or (ref - d).days <= 60:
            return d
    return None


def find_deadline(text, ref):
    text = " ".join((text or "").split())  # 連續空白會讓下面的規則反覆嘗試，非常慢
    found = [_build(m, ref) for rx in (EN, ZH_BEFORE, ZH, ZH_RANGE, ZH_DASH) for m in rx.finditer(text)]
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
