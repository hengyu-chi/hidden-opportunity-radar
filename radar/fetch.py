"""HTTP 抓取：單一請求、ETag / Last-Modified、逾時、重試與大小上限。"""
import gzip
import hashlib
import io
import time
import urllib.error
import urllib.request

USER_AGENT = "HiddenOpportunityRadar/1.0 (personal feed reader; 1 request per source per day)"
MAX_BYTES = 3_000_000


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
            if r.headers.get("Content-Encoding") == "gzip":
                # 逐步解壓並套用同一個上限，避免很小的壓縮檔展開後耗盡記憶體。
                body = gzip.GzipFile(fileobj=io.BytesIO(body)).read(MAX_BYTES + 1)
                if len(body) > MAX_BYTES:
                    raise FetchError("RESPONSE_TOO_LARGE")
            return body, r.headers
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return None, e.headers
        raise FetchError("HTTP_%d" % e.code, e.code == 429 or e.code >= 500)
    except FetchError:
        raise
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        timed_out = isinstance(reason, TimeoutError) or "timed out" in str(reason)
        raise FetchError("TIMEOUT" if timed_out else "NETWORK_ERROR", True)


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
            body, h = _once(url, headers, timeout)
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
