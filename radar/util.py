"""共用工具：時間、文字清理、網址正規化、安全寫檔。"""
import datetime as dt
import hashlib
import html
import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(os.environ.get("RADAR_ROOT") or Path(__file__).resolve().parent.parent)
TPE = dt.timezone(dt.timedelta(hours=8), "Asia/Taipei")


def now():
    """目前台北時間；RADAR_NOW 只供測試固定時間。"""
    fixed = os.environ.get("RADAR_NOW")
    if fixed:
        return dt.datetime.fromisoformat(fixed).astimezone(TPE)
    return dt.datetime.now(TPE)


def iso(t):
    return t.astimezone(TPE).isoformat(timespec="seconds") if t else None


def parse_time(value):
    """解析 ISO / RFC 2822 時間；沒有時區者視為 UTC。無法解析時回傳 None。"""
    if not value:
        return None
    s = str(value).strip()
    try:
        t = dt.datetime.fromisoformat(re.sub(r"\.\d+", "", s).replace("Z", "+00:00"))
    except ValueError:
        from email.utils import parsedate_to_datetime
        try:
            t = parsedate_to_datetime(s)
        except (TypeError, ValueError, IndexError):
            return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.astimezone(TPE)


def read_json(path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_text(path, text):
    """原子寫入；內容相同時不動檔案，避免無意義的 commit。"""
    path = Path(path)
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, str(path))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return True


def write_json(path, obj):
    return write_text(path, json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


# 開頭的 lookbehind 讓比對時間與長度成正比，避免惡意長字串拖慢執行。
EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<![\d/.-])(?:\+?886[-\s]?|0)\d{1,3}[-\s]?\d{3,4}[-\s]?\d{3,4}(?!\d)")
IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


TAG = re.compile(r"<[^<>]+>")  # 排除 "<"，遇到大量 "<" 時不會重複掃描
MAX_TEXT = 100_000


def clean(text, limit=None):
    """去除 HTML 與個人聯絡資料（Email、電話、IP），壓成單行。"""
    s = html.unescape(TAG.sub(" ", html.unescape(str(text or "")[:MAX_TEXT])))
    s = IPV4.sub("[已移除]", PHONE.sub("[電話已移除]", EMAIL.sub("[Email 已移除]", s)))
    s = " ".join(s.split())
    if limit and len(s) > limit:
        s = s[: limit - 1].rstrip() + "…"
    return s


TRACKING = re.compile(r"^(utm_|fbclid|gclid|ref$|ref_|source$|mc_)", re.I)


def canonical_url(url):
    p = urlsplit((url or "").strip())
    if p.scheme not in ("http", "https") or not p.netloc:
        return ""
    query = urlencode(sorted((k, v) for k, v in parse_qsl(p.query) if not TRACKING.match(k)))
    host = p.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    return urlunsplit(("https", host, p.path.rstrip("/"), query, ""))


def clean_url(url):
    """保留可點擊的原始網址，只移除追蹤參數。"""
    p = urlsplit((url or "").strip())
    if p.scheme not in ("http", "https") or not p.netloc:
        return ""
    query = "&".join(x for x in p.query.split("&") if x and not TRACKING.match(x.split("=")[0]))
    return urlunsplit((p.scheme, p.netloc, p.path, query, ""))


def make_id(url):
    return hashlib.sha256(canonical_url(url).encode()).hexdigest()[:12]
