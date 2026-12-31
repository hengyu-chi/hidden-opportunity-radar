"""提交前的安全檢查：防止秘密或個人資料進入公開 Repository。"""
import json
import os
import re
import subprocess
from pathlib import Path
from . import util

SECRETS = [("Slack Webhook", r"hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9]{6,}/"),
           ("Slack Token", r"\bxox[a-z]-[A-Za-z0-9-]{10,}|\bxapp-\d-[A-Za-z0-9-]{10,}"),
           ("GitHub Token", r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
           ("Google API Key", r"\bAIza[0-9A-Za-z_-]{35}|\bAQ\.[0-9A-Za-z_-]{20,}"),
           ("Google OAuth", r"\bya29\.[0-9A-Za-z_-]{20,}|\b1//0[0-9A-Za-z_-]{30,}|\bGOCSPX-[0-9A-Za-z_-]{20,}"),
           ("AWS Key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|(?i:aws_secret_access_key)\W{1,5}[A-Za-z0-9/+]{40}"),
           ("AI 服務金鑰", r"\bsk-(?:ant|proj|svcacct|or)-[\w-]{20,}|\bsk-[A-Za-z0-9]{32,}|\bhf_[A-Za-z0-9]{30,}"),
           ("其他服務金鑰", r"\b[sr]k_live_[A-Za-z0-9]{16,}|\bnpm_[A-Za-z0-9]{30,}|\bglpat-[\w-]{20,}"),
           ("JWT", r"\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}"),
           ("含密碼的連線網址", r"\b[a-z][a-z0-9+]{1,15}://[^\s:/@\"']{1,100}:[^\s/@\"']{3,100}@"),
           ("寫死的密碼或金鑰", r"(?i:password|passwd|secret|api_?key|access_?token|auth_?token)\w{0,20}[\"']?\s{0,5}[:=]\s{0,5}[\"'][^\"'\s]{8,}[\"']"
                              r"|(?:PASSWORD|SECRET|API_KEY|TOKEN|WEBHOOK_URL)=[^\s$\"'<{]{8,}"),
           ("Private Key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----")]
PERSONAL = [("Email", util.EMAIL.pattern), ("本機使用者路徑", r"(?<![\w.])/(?:Users|home)/[A-Za-z][\w.-]*/|C:\\Users\\\w+")]
EXAMPLE_PATHS = {"REVIEW_REPORT.md"}  # 外部審查報告的原文，內含虛構的路徑範例；這台電腦真正的家目錄仍會擋下
FORBIDDEN_PATHS = re.compile(
    r"(^|/)(private/|\.gemini/|\.antigravity/|\.claude/|\.env|\.netrc$|id_(rsa|dsa|ecdsa|ed25519)|oauth_creds|\.clasp(rc)?\.json$|dashboard-import|radar-private|result\.json$"
    r"|[^/]*\.(pem|key|p12|pfx|keystore)$|[^/]*cookies?[^/]*\.(txt|json)$|[^/]*(credentials?|client_secret|service[-_]account|tokens?)[^/]*\.json$)", re.I)
ALLOWED_EMAIL = re.compile(r"@(?:users\.noreply\.github\.com|example\.(?:com|org))$")


def files(staged):
    """要檢查的檔案；git 可用時只看會進版控的檔案。"""
    cmd = ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"] if staged else \
          ["git", "ls-files", "-co", "--exclude-standard", "-z"]
    r = subprocess.run(cmd, cwd=str(util.ROOT), capture_output=True)
    if r.returncode:
        raise RuntimeError("GIT_UNAVAILABLE")
    return [p for p in r.stdout.decode().split("\0") if p]


def content(path, staged):
    if staged:
        r = subprocess.run(["git", "show", ":" + path], cwd=str(util.ROOT), capture_output=True)
        if r.returncode:
            raise RuntimeError("GIT_UNAVAILABLE")  # 讀不到就停止，不能當成檢查通過
        return r.stdout
    p = util.ROOT / path
    return p.read_bytes() if p.is_file() else b""


def scan_text(path, text):
    """只回報類型與行號，不輸出內容本身。"""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        for name, rx in SECRETS + PERSONAL:
            for m in re.finditer(rx, line):
                if name == "Email" and (ALLOWED_EMAIL.search(m.group(0)) or path.startswith("tests/")):
                    continue
                if name == "本機使用者路徑" and path in EXAMPLE_PATHS and str(Path.home()) not in line:
                    continue
                out.append("%s:%d 疑似 %s" % (path, n, name))
                break
    return out


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, (dict, list, tuple)):
        for v in obj.values() if isinstance(obj, dict) else obj:
            yield from _strings(v)


def unsafe(obj):
    """外部內容存檔前的檢查：與提交前檢查用同一套規則，避免一筆異常內容擋下整天的資料。"""
    # JSON 會把引號轉義，和 queue.md 的原文不同，因此原始文字也要逐段檢查。
    return any(scan_text("data/", s) for s in [json.dumps(obj, ensure_ascii=False), *_strings(obj)])


def identity_problems():
    """提交身分會永久公開。只接受明確設定的名稱與 GitHub noreply 信箱，不接受 Git 自動產生的身分。"""
    def git(*a):
        return subprocess.run(["git"] + list(a), cwd=str(util.ROOT), capture_output=True).stdout.decode("utf-8", "ignore").strip()
    out = []
    for role, label in (("AUTHOR", "作者"), ("COMMITTER", "提交者")):
        m = re.search(r"<([^>]*)>", git("var", "GIT_%s_IDENT" % role))
        if not m or not m.group(1).lower().endswith("@users.noreply.github.com"):
            out.append("%s信箱不是 GitHub noreply，提交後會永久公開（設定方式見 README）" % label)
        if not (os.environ.get("GIT_%s_NAME" % role) or git("config", "user.name")):
            out.append("沒有設定%s名稱，Git 會使用這台電腦的帳號姓名（設定方式見 README）" % label)
    return out


def check(staged=False):
    problems = identity_problems() if staged else []
    for p in files(staged):
        if FORBIDDEN_PATHS.search(p):
            problems.append("%s 屬於個人或秘密資料，不可提交" % p)
            continue
        problems += scan_text(p, content(p, staged).decode("utf-8", "ignore"))
    return problems
