"""各來源的解析器：把原始內容轉成統一的候選資料（尚未評分）。

候選欄位：title, url, kind, summary, benefit, how_to, published, deadline, value, cost,
effort, text（只供規則判斷，不會存檔）, platform, evidence。
"""
import json
import re
import xml.etree.ElementTree as ET
from .dates import end_of_range, find_deadline
from .util import MAX_TEXT, TAG, clean, clean_url, now, parse_time

A = "{http://www.w3.org/2005/Atom}"


TWD_PER_USD = 32  # 只用來比較價值高低，不需要精確匯率


class ParseError(Exception):
    pass


def _xml(body):
    if b"<!ENTITY" in body.replace(b"\0", b"").upper():  # 去除 NUL，UTF-16 也能檢查
        raise ParseError("UNSAFE_XML")
    try:
        return ET.fromstring(body)
    except ET.ParseError:
        raise ParseError("INVALID_XML")


def _json(body, kind=list, key=None):
    try:
        d = json.loads(body)
    except ValueError:
        raise ParseError("INVALID_JSON")
    if key:
        d = d.get(key) if isinstance(d, dict) else None
    if not isinstance(d, kind):
        raise ParseError("SCHEMA_CHANGED")
    return d


def feed_entries(body):
    """同時支援 RSS 2.0 與 Atom。"""
    root = _xml(body)
    out = []
    for e in root.iter(A + "entry"):
        links = e.findall(A + "link")
        link = next((l.get("href") for l in links if l.get("rel", "alternate") == "alternate"), "")
        out.append((e.findtext(A + "title"), link, e.findtext(A + "published") or e.findtext(A + "updated"),
                    e.findtext(A + "content") or e.findtext(A + "summary")))
    for e in root.iter("item"):
        out.append((e.findtext("title"), e.findtext("link"), e.findtext("pubDate"), e.findtext("description")))
    if not out and not (root.tag.endswith("feed") or root.tag == "rss"):
        raise ParseError("SCHEMA_CHANGED")
    return [(clean(t), clean_url(u), parse_time(p), c or "") for t, u, p, c in out if t and u]


def money_usd(text):
    """找出文字中最大的美元金額。"""
    found = [float(n.replace(",", "")) * (1000 if k else 1)
             for n, k in re.findall(r"(?:US)?\$\s?(\d[\d,]*(?:\.\d+)?)\s?(k\b)?", text or "", re.I)]
    return max(found) if found else None


def value(usd=None, basis="unknown", text="未知"):
    return {"usd": usd, "basis": basis, "text": text}


FREE = {"amount_usd": 0, "text": "免費"}
UNKNOWN_COST = {"amount_usd": None, "text": "未知，請查看原始來源"}
STORES = [("Epic Games", r"epic games"), ("Steam", r"steam"), ("GOG", r"\bgog\b"), ("itch.io", r"itch\.?io"),
          ("IndieGala", r"indiegala"), ("行動平台", r"android|ios|mobile"), ("主機平台", r"playstation|xbox|nintendo|switch")]


def gamerpower(body, src):
    if b'"status":0' in body[:60].replace(b" ", b""):
        return []
    names = {"Game": "免費遊戲", "DLC": "遊戲內容／獎勵", "Early Access": "遊戲搶先測試資格"}
    out = []
    for i in _json(body):
        if i.get("status") != "Active" or i["title"] is None:  # 只略過空值；欄位消失仍視為格式改變
            continue
        worth = money_usd(i.get("worth"))
        label = names.get(i.get("type"), "遊戲福利")
        hay = "%s %s" % (i["title"], i.get("platforms", ""))
        store = next((n for n, rx in STORES if re.search(rx, hay, re.I)), "其他平台")
        key = bool(re.search(r"\bkey\b", i["title"] + (i.get("instructions") or ""), re.I))
        name = re.sub(r"\s*(\([^)]*\))?\s*(Steam )?(Key )?Giveaway$", "", clean(i["title"], 200))
        # 來源沒有標示時區；以台北時間解讀會比較早到期，寧可提早提醒。
        deadline = parse_time(i["end_date"] + "+08:00") if i.get("end_date") not in (None, "", "N/A") else None
        steps = clean(i.get("instructions"), 260)
        out.append({
            "title": name, "url": i["gamerpower_url"],
            "kind": {"Early Access": "game_beta", "DLC": "game_loot"}.get(i.get("type"), "game_free"),
            "summary": "%s的限時%s。%s" % (store, label, clean(i.get("description"), 160)),
            "benefit": "免費取得%s%s" % (label.replace("免費", ""), "（原價 US$%.2f）" % worth if worth else ""),
            "how_to": steps, "published": parse_time(i.get("published_date")), "deadline": deadline,
            "value": value(worth, "retail", "US$%.2f（原價）" % worth) if worth else value(None, "loot", "遊戲內容，無公開標價"),
            "cost": FREE, "effort": "medium" if key else "low", "platform": store, "key_giveaway": key,
            "text": hay + " " + (i.get("description") or "") + " " + steps,
            "evidence": "GamerPower 編輯整理，標示為進行中"})
    return out


def cheapshark(body, src):
    stores = {"1": "Steam", "7": "GOG", "25": "Epic Games"}
    out, seen = [], set()
    for i in _json(body):
        sale, normal = float(i["salePrice"]), float(i["normalPrice"])
        if i["gameID"] in seen or normal <= 0:
            continue
        seen.add(i["gameID"])
        store = stores.get(i["storeID"], "授權商店")
        free = sale == 0
        out.append({
            "title": clean(i["title"]), "url": "https://www.cheapshark.com/redirect?dealID=" + i["dealID"],
            "kind": "game_free" if free else "game_deal",
            "summary": "%s上的高評價遊戲（Metacritic %s），%s。" % (
                store, i["metacriticScore"], "目前免費" if free else "由 US$%.2f 降至 US$%.2f" % (normal, sale)),
            "benefit": "省下 US$%.2f（折扣 %d%%）" % (normal - sale, float(i["savings"])),
            "how_to": "開啟連結前往商店，確認台灣區價格與啟用地區後再購買",
            "published": parse_time_epoch(i.get("lastChange")), "deadline": None,
            "value": value(normal - sale, "retail" if free else "discount", "約省 US$%.2f" % (normal - sale)),
            "cost": FREE if free else {"amount_usd": sale, "text": "US$%.2f" % sale},
            "effort": "low", "platform": store, "text": i["title"],
            "evidence": "CheapShark 價格資料：現價 US$%.2f" % sale})
    return out


def parse_time_epoch(n):
    import datetime as dt
    return parse_time(dt.datetime.fromtimestamp(int(n), dt.timezone.utc).isoformat()) if n else None


def devpost(body, src):
    out = []
    for i in _json(body, key="hackathons"):
        if i.get("open_state") != "open" or i.get("invite_only"):
            continue
        prize_text = clean(i.get("prize_amount")).replace("$ ", "$")
        prize = money_usd(prize_text) or 0
        online = (i.get("displayed_location") or {}).get("location") == "Online"
        themes = "、".join(t["name"] for t in i.get("themes", [])[:3])
        cash = (i.get("prizes_counts") or {}).get("cash", 0)
        out.append({
            "title": clean(i["title"]), "url": i["url"], "kind": "hackathon",
            "summary": "%s主辦的%s Hackathon，主題：%s。目前 %s 人報名。" % (
                clean(i.get("organization_name")) or "社群", "線上" if online else "實體",
                themes or "未標示", i.get("registrations_count", "?")),
            "benefit": "總獎金 %s（%d 個現金獎項），需競爭取得" % (prize_text, cash) if prize else "作品經驗與非現金獎項",
            "how_to": "在 Devpost 註冊並報名，閱讀規則頁的參賽國家限制，於期限前提交作品",
            "published": None, "deadline": end_of_range(i.get("submission_period_dates")),
            "value": value(prize, "prize_pool", "%s（總獎金池）" % prize_text) if prize else value(0, "none", "無現金獎金"),
            "cost": FREE, "effort": "high", "platform": "Devpost", "online": online,
            "text": i["title"] + " " + (i.get("displayed_location") or {}).get("location", ""),
            "evidence": "主辦單位在 Devpost 的活動頁，狀態為開放中"})
    return out


def culture(body, src):
    out = []
    for i in _json(body):
        desc = (i.get("descriptionFilterHtml") or "")[:MAX_TEXT]
        show = (i.get("showInfo") or [{}])[0]
        price = clean(show.get("price"), 40)
        fee_free = "免報名費" in desc + price or "免費" in price
        # 「萬」要有獎金的語境才算，避免把「200 萬市民」「50 萬字」當成獎金。
        wan = re.findall(r"(\d[\d,]{0,5}(?:\.\d)?)\s*萬\s*(?:元|圓|獎金|現金|新台幣)", desc) + \
            re.findall(r"(?:獎金|首獎|金獎|銀獎|銅獎|特優|優選|佳作|NT\$?|新台幣)[^\d，。；,;、]{0,8}(\d[\d,]{0,5}(?:\.\d)?)\s*萬(?!\s*[人次名件份張位字])", desc)
        prizes = [round(float(n.replace(",", "")) * 10000) for n in wan] + \
                 [int(n.replace(",", "")) for n in re.findall(r"(?:獎金|NT\$?|新台幣)[^\d]{0,8}(\d[\d,]{3,})", desc)]
        prize = max(prizes) if prizes else None
        end = parse_time((i.get("endDate") or "").replace("/", "-") + "T23:59:59+08:00") if i.get("endDate") else None
        due = find_deadline(desc, now())  # 清單只列進行中的活動，因此以今天推算年份
        link = clean_url(i.get("sourceWebPromote") or i.get("webSales") or "")
        if not link:
            m = re.search(r"https?://[A-Za-z0-9./?=&_%#-]+", desc)
            link = clean_url(m.group(0)) if m else ""
        out.append({
            "title": clean(i["title"]), "url": link or "https://cloud.culture.tw/frontsite/inquiry/eventInquiryAction.do?method=showEventDetail&uid=" + i["UID"],
            "kind": "contest", "summary": clean(desc, 180) or "文化部公告的競賽活動。",
            "benefit": "最高獎金約 NT$%s，需競爭取得" % format(prize, ",") if prize else "獎項內容請見簡章",
            "how_to": "開啟競賽官網，下載簡章並於截止前報名或投件",
            "published": parse_time((i.get("startDate") or "").replace("/", "-") + "T00:00:00+08:00") if i.get("startDate") else None,
            "deadline": due if end and due and due <= end else end,
            "value": value(round(prize / TWD_PER_USD), "prize_pool", "NT$%s（最高單一獎項）" % format(prize, ",")) if prize else value(),
            "cost": FREE if fee_free else UNKNOWN_COST, "effort": "high", "platform": "文化部",
            "text": i["title"] + " " + desc, "evidence": "文化部開放資料公告"})
    return out


def devto(body, src):
    out = []
    for i in _json(body):
        if "devchallenge" not in i.get("tag_list", []) or not re.match(r"(join|announcing|introducing)\b", i["title"], re.I):
            continue
        text = i["title"] + " " + (i.get("description") or "")
        pub, usd = parse_time(i["published_at"]), money_usd(text)
        out.append({
            "title": clean(i["title"], 120), "url": i["url"], "kind": "hackathon",
            "summary": "DEV 社群官方舉辦的線上挑戰賽。" + clean(i.get("description"), 140),
            "benefit": "獎項總值約 US$%s，需競爭取得" % format(int(usd), ",") if usd else "獎項內容請見公告",
            "how_to": "閱讀官方公告的規則與參賽資格，完成作品後在 DEV 發文投稿",
            "published": pub, "deadline": find_deadline(text, pub),
            "value": value(usd, "prize_pool", "US$%s（獎項總值）" % format(int(usd), ",")) if usd else value(),
            "cost": FREE, "effort": "high", "platform": "DEV", "online": True, "text": text,
            "evidence": "DEV 官方帳號公告"})
    return out


LISTED = re.compile(r"\s*[*-] \[([^\]]{1,120})\]\((https?://[^)\s]{1,300})\)\s*[-–—:]?\s*(.*)")


def free_for_dev(body, src):
    """解析 free-for.dev 清單全文。哪些是新項目由主流程比對（來源設定的 new_only）。"""
    out, section = [], ""
    for line in body.decode("utf-8", "ignore").splitlines():
        if line.startswith("## "):
            section = clean(line[3:], 60)
        m = LISTED.match(line)
        desc = clean(m.group(3)) if m else ""
        if len(desc) < 25:
            continue  # 目錄，或沒有說明用途的項目
        name = clean(m.group(1), 80)
        offer = next((x for x in re.split(r"(?<=[.!])\s+", desc) if re.search(r"\bfree\b", x, re.I)), "")
        out.append({
            "title": "%s：開發者免費方案" % name, "url": clean_url(m.group(2)), "kind": "dev_free",
            "summary": clean("%s服務。%s" % ("「%s」類" % section if section else "開發者", desc), 260),
            "benefit": "免費方案：%s" % clean(offer, 140) if offer else "可使用該服務的免費方案，額度請見官網",
            "how_to": "前往官網確認免費額度與是否需要綁卡，再註冊使用",
            "published": None, "deadline": None, "value": value(None, "dev_free", "免費方案，額度依官網"),
            "cost": FREE, "effort": "low", "platform": name, "text": name + " " + desc,
            "evidence": "free-for.dev 清單新收錄，附用途說明"})
    if not out:
        raise ParseError("SCHEMA_CHANGED")
    return out


OFFER = re.compile(r"\b(free (?:tier|plan|beta|trial|credits?|forever|during)|(?:is|for|completely|100%|it'?s) free|early access|(?:open|public|private|closed) beta|beta testers?|waitlist|lifetime (?:deal|access)|discount|\d+% off|promo code|credits? for new)\b", re.I)
ACCESS = re.compile(r"early access|beta|waitlist", re.I)


QUOTED = re.compile(r'"[^"]{0,80}"|“[^”]{0,80}”')


def _launch(title, url, pub, text, src):
    m = OFFER.search(QUOTED.sub(" ", text))  # 引號內多半是舉例，不是這個服務的優惠
    if not m:
        return None
    phrase, access = m.group(0).lower(), bool(ACCESS.search(m.group(0)))
    return {
        "title": clean(title, 110), "url": url, "kind": "early_access" if access else "new_service",
        "summary": clean(text, 200), "benefit": "%s（原文提到「%s」）" % ("搶先使用新服務" if access else "新服務的免費或優惠方案", phrase),
        "how_to": "開啟連結前往產品官網，確認方案內容後再註冊；建議使用獨立密碼",
        "published": pub, "deadline": find_deadline(text, pub or now()), "value": value(None, "launch", "未標示金額"),
        "cost": FREE if re.search(r"free", phrase) else UNKNOWN_COST, "effort": "low",
        "platform": "", "text": title + " " + text, "evidence": "產品方自行發布的介紹"}


def launch_feed(body, src):
    items = (_launch(t, u, p, clean(c), src) for t, u, p, c in feed_entries(body))
    return [i for i in items if i]


def hn(body, src):
    out = []
    for h in _json(body, key="hits"):
        pub = parse_time(h.get("created_at"))
        if not pub or (now() - pub).days > 30:
            continue
        item = _launch(re.sub(r"^Show HN:\s*", "", clean(h["title"])), "https://news.ycombinator.com/item?id=" + h["objectID"],
                       pub, clean(h.get("story_text")) or h["title"], src)
        if item:
            item["how_to"] = "在討論串查看產品連結與使用者回饋，確認免費方案後再註冊"
            out.append(item)
    return out


VENDOR = re.compile(r"(?<!the )\b(free tier|free plan|always free|promotional credits|\$[\d,]+ (?:in|of) [\w ]{0,20}credits|(?:apply|sign up|register) for [\w ]{0,30}(?:credits|program|early access|preview)|at no cost|hackathon|challenge with [\w $,]+prizes?)\b", re.I)


def vendor_feed(body, src):
    out = []
    for title, url, pub, content in feed_entries(body):
        text = clean(content)
        m = VENDOR.search(title + ". " + text)
        if not m or (pub and (now() - pub).days > 30):
            continue
        usd = money_usd(text) if "credit" in m.group(0).lower() else None
        out.append({
            "title": clean(title, 120), "url": url, "kind": "dev_free",
            "summary": clean(text, 200) or clean(title), "benefit": "官方提到「%s」" % m.group(0),
            "how_to": "閱讀官方公告，確認免費範圍；啟用雲端服務前先設定費用上限",
            "published": pub, "deadline": find_deadline(text, pub or now()),
            "value": value(usd, "credits", "US$%s 額度" % format(int(usd), ",")) if usd else value(None, "dev_free", "免費範圍依官方公告"),
            "cost": FREE, "effort": "medium", "platform": src["name"], "text": title + " " + text,
            "evidence": "服務商官方公告"})
    return out


def superteam(body, src):
    out = []
    for i in _json(body):
        if i.get("status") != "OPEN" or i.get("isWinnersAnnounced"):
            continue
        amount = i.get("rewardAmount") or i.get("maxRewardAsk") or 0
        stable = i.get("token") in ("USDC", "USDG", "USDT", "PYUSD")
        sponsor = i.get("sponsor") or {}
        out.append({
            "title": clean(i["title"], 120), "url": "https://superteam.fun/earn/listing/%s" % i["slug"], "kind": "bounty",
            "summary": "%s 發布的公開懸賞，獎勵 %s %s，已有 %s 件投稿。" % (
                clean(sponsor.get("name")), format(amount, ","), i.get("token"), (i.get("_count") or {}).get("Submission", "?")),
            "benefit": "懸賞總額 %s %s，需競爭取得" % (format(amount, ","), i.get("token")),
            "how_to": "閱讀懸賞內容與地區限制，完成任務後在平台投稿；收款需要加密貨幣錢包",
            "published": None, "deadline": parse_time(i.get("deadline")),
            "value": value(amount if stable else None, "prize_pool", "%s %s（懸賞總額）" % (format(amount, ","), i.get("token"))),
            "cost": FREE, "effort": "high", "platform": "Superteam", "crypto": True, "online": True,
            "chapter": bool(sponsor.get("chapter")), "sponsor_verified": bool(sponsor.get("isVerified")),
            "text": i["title"], "evidence": "懸賞平台公開列表，狀態為開放中"})
    return out


# 板規要求的制式問答（作者與業者的關係），不是優惠內容。
PTT_FORM = re.compile(r"Q\s*[:：]\s*文章作者與業者[^\n]*(?:\n\s*A\s*[:：][^\n]*)?")
# 網友分享的一次性序號通常很快就被用完，不值得推薦，也不該再公開一次。
ONE_OFF_CODE = re.compile(r"序號|兌換碼|兌換券|代碼|折扣碼")
GIVEAWAY = re.compile(r"用不(?:完|到)[^。！\n]{0,12}(?:分享|送|給)|(?:分享|贈送|送出|釋出)\s*\d{1,2}\s*(?:組|個|張|份)"
                      r"|(?:已|有)(?:使用|兌換|用|領)[^。！\n]{0,8}(?:推文|留言|回報|告知|說一聲)")


# 權益變差的消息不是機會；同時有新優惠時保留。
WORSE = re.compile(r"改惡|縮水")
BETTER = re.compile(r"加碼|首刷|首綁|新戶")
# 已失效的舊活動，金額不能採用。限制長度，避免異常長的句子拖慢比對。
LAPSED = re.compile(r"[^。！？!?，,\n]{0,40}(?:沒有?延續|已(?:經)?(?:結束|取消|截止)|不再提供)")
YEN = re.compile(r"(?:省|折|折抵|送|-)\s*(\d[\d,]{1,5})\s*(?:jpy|日圓|日幣|円)", re.I)
CUT = re.compile(r"(?<![\d~～價-])-\s*(\d{2,5})\s*元|折\s*抵?\s*(\d{2,5})\s*元")
POINTS = re.compile(r"(?<![\d.])(?!(?:720|1080|1440|2160)P)(\d{2,5})\s*(?:P幣|P(?![a-z0-9]))|(?:送|領|得|回饋)\s*(\d{2,5})\s*點|(?<![\d.])(\d{2,5})\s*點(?:數|紅包|購物金|回饋)", re.I)
PAID_MEMBER = re.compile(r"\bfoodpanda\s*pro|pandapro|uber\s*one|付費會員|訂閱會員", re.I)
TWD_PER_JPY = 0.21  # 只用來比較價值高低


def ptt(body, src):
    out = []
    for title, url, pub, content in feed_entries(body):
        m = re.match(r"\[(情報|免費)\]\s*(.+)", title)
        if not m:
            continue  # 略過回覆、討論、問題與新聞轉貼
        name = m.group(2)
        raw = re.split(r"\n--\s*\n|※ 發信站", TAG.sub("", content[:MAX_TEXT]))[0]
        raw = PTT_FORM.sub("", raw)
        text = clean(re.sub(r"https?://\S+", " ", raw))
        hay = name + " " + text
        if ONE_OFF_CODE.search(hay) and GIVEAWAY.search(hay):
            continue
        if WORSE.search(name) and not BETTER.search(hay):
            out.append({"skip": "權益變差", "url": url})
            continue
        hay_now = name + " " + clean(LAPSED.sub(" ", re.sub(r"https?://\S+", " ", raw)))
        yen = max((int(n.replace(",", "")) for n in YEN.findall(hay_now)), default=None)
        cut = max((int(a or b) for a, b in CUT.findall(hay_now)), default=None)
        points = POINTS.search(name)
        amounts = [int(n.replace(",", "")) for n in re.findall(
            r"(?:折|省|送|回饋|折抵|現抵)\s*\$?\s*(\d[\d,]{1,5})(?![\d萬折%％])|(?<![\d,])(\d[\d,]{1,5})\s*元?\s*(?:騎乘金|折價券|折扣碼|優惠券|購物金|抵用券|禮券|現金回饋)", hay_now)
            for n in n if n]
        bogo = re.search(r"買一送一|1\s*[+＋]\s*1|半價|五折|5折|第二件[^，。]{0,4}(?:0元|免費)", hay)
        saving = max((a for a in amounts + [cut or 0] if 0 < a <= 20000), default=None)  # 更大的多半是抽獎總額
        if yen:
            saving = round(yen * TWD_PER_JPY)
        free = bool(re.search(r"免費", name) or re.search(r"免費(?:送|領|索取|兌換|入場|參觀|體驗|贈)|(?<!\d)0元|零元", hay)) and not cut and not re.search(r"滿\s*\$?\d+|消費滿", hay)
        note = "%s 日圓（約 NT$%s）" % (format(yen, ","), format(saving, ",")) if yen else "NT$%s" % format(saving, ",") if saving else ""
        member = "；需要付費會員" if PAID_MEMBER.search(hay) else ""
        got = "" if saving or not points else "%sP 點數" % points.group(1) if points.group(1) else "%s 點" % (points.group(2) or points.group(3))
        out.append({
            "title": clean(name, 80), "url": url, "kind": "tw_free" if free else "tw_deal",
            "summary": clean(text, 120) or "網友分享的優惠情報，內文以圖片為主。",
            "benefit": ("免費取得（依網友分享）" if free else "約可省 " + note if saving else "約半價優惠（%s）" % bogo.group(0) if bogo else "可得 " + got if got else "優惠內容見原文") + member,
            "how_to": "開啟原文確認條件，並到品牌官方管道核對後再參加",
            "published": pub, "deadline": find_deadline(hay, pub or now()),
            "value": value(round(saving / TWD_PER_USD, 2), "saving", "約 " + note) if saving else value(None, "free" if free else "half" if bogo else "unknown", "免費贈送" if free else "約半價" if bogo else got or "未標示金額"), "foreign": bool(yen),
            "cost": FREE if free and not member else {"amount_usd": None, "text": "需要付費會員，請看原文" if member else "可能需要消費，請看原文"},
            "effort": "low" if free else "medium", "platform": "台灣品牌活動", "text": hay,
            "evidence": "PTT 網友分享，非官方公告"})
    return out


PARSERS = {f.__name__: f for f in (gamerpower, cheapshark, devpost, culture, devto, free_for_dev,
                                   launch_feed, hn, vendor_feed, superteam, ptt)}
