"""HTTP 抓取：單一請求、ETag / Last-Modified、逾時、重試與大小上限。"""
import gzip
import hashlib
import http.client
import io
import threading
import time
import urllib.error
import urllib.request
import zlib

USER_AGENT = "HiddenOpportunityRadar/1.0 (personal feed reader; 1 request per source per day)"
MAX_BYTES = 3_000_000
MAX_SECONDS = 20  # 單次請求的總時限，包含連線、轉址與下載


class FetchError(Exception):
    """code 是固定的錯誤代碼，可以安全寫入公開紀錄。"""

    def __init__(self, code, transient=False):
        super().__init__(code)
        self.code, self.transient = code, transient


class _Redirect(urllib.request.HTTPRedirectHandler):
    """補上舊版 Python 不支援的 308 轉址，並禁止降級到非 HTTPS。"""

    def http_error_308(self, req, fp, code, msg, headers):
        return self.http_error_302(req, fp, 301, msg, headers)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if req.full_url.startswith("https://") and not newurl.startswith("https://"):
            raise FetchError("INSECURE_REDIRECT")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_Redirect)


def _once(url, headers, timeout):
    req = urllib.request.Request(url, headers=headers)
    try:
        with _opener.open(req, timeout=timeout) as r:
            body = r.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise FetchError("RESPONSE_TOO_LARGE")
            if (r.headers.get("Content-Encoding") or "").strip().lower() in ("gzip", "x-gzip"):
                # 逐步解壓並套用同一個上限，避免很小的壓縮檔展開後耗盡記憶體。
                body = gzip.GzipFile(fileobj=io.BytesIO(body)).read(MAX_BYTES + 1)
                if len(body) > MAX_BYTES:
                    raise FetchError("RESPONSE_TOO_LARGE")
            return body, r.headers
    except urllib.error.HTTPError as e:
        e.close()
        if e.code == 304:
            return None, e.headers
        raise FetchError("HTTP_%d" % e.code, e.code == 429 or e.code >= 500)
    except FetchError:
        raise
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        timed_out = isinstance(reason, TimeoutError) or "timed out" in str(reason)
        raise FetchError("TIMEOUT" if timed_out else "NETWORK_ERROR", True)
    except (http.client.HTTPException, EOFError, zlib.error):  # 傳輸中斷或壓縮內容不完整
        raise FetchError("NETWORK_ERROR", True)


def _limited(url, headers, timeout, seconds):
    """套用總時限。timeout 只限制每次等待，擋不住一直慢慢傳的網站。"""
    box = {}

    def work():
        try:
            box["ok"] = _once(url, headers, timeout)
        except BaseException as e:  # 交給呼叫端處理
            box["error"] = e
    th = threading.Thread(target=work, daemon=True)  # daemon：逾時後不會拖住程式結束
    th.start()
    th.join(seconds)
    if "error" in box:
        raise box["error"]
    if "ok" not in box:
        raise FetchError("TIMEOUT")  # 已等很久，不重試
    return box["ok"]


def fetch(url, state, timeout=10, retries=1, retry_delay=2, deadline=None):
    """回傳 dict：body（沒變更時為 None）、etag、last_modified、content_hash、requests。"""
    headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
    if state.get("etag"):
        headers["If-None-Match"] = state["etag"]
    if state.get("last_modified"):
        headers["If-Modified-Since"] = state["last_modified"]
    attempt = 0
    while True:
        attempt += 1
        try:
            left = deadline - time.monotonic() if deadline else MAX_SECONDS
            body, h = _limited(url, headers, timeout, max(1, min(MAX_SECONDS, left)))
            break
        except FetchError as e:
            e.requests = attempt
            out_of_time = deadline and time.monotonic() + retry_delay + timeout > deadline
            if not e.transient or attempt > retries or out_of_time:
                raise
            time.sleep(retry_delay)
    digest = hashlib.sha256(body).hexdigest()[:16] if body is not None else state.get("content_hash")
    unchanged = body is None or digest == state.get("content_hash")
    return {
        "body": None if unchanged else body,
        "etag": h.get("ETag") or (state.get("etag") if body is None else None),
        "last_modified": h.get("Last-Modified") or (state.get("last_modified") if body is None else None),
        "content_hash": digest,
        "requests": attempt,
    }
