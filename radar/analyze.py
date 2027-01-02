"""分類、資格、風險、查證與評分。全部是固定規則，每項分數都附依據，不使用 AI。"""
import re
from . import util

CATEGORIES = {"A": "Free Rewards", "B": "Early Access", "C": "Money Saving",
              "D": "Developer Benefits", "E": "Income Opportunities", "F": "Hidden Gems"}
KIND_CATEGORY = {"game_free": "A", "game_loot": "A", "tw_free": "A", "game_beta": "B", "early_access": "B",
                 "game_deal": "C", "tw_deal": "C", "hackathon": "D", "dev_free": "D",
                 "contest": "E", "bounty": "E", "new_service": "F"}

TW, GLOBAL, UNKNOWN, RESTRICTED = "Taiwan Eligible", "Global Eligible", "Eligibility Unknown", "Taiwan Restricted"
RX_RESTRICT = re.compile(
    r"\b(?:u\.?s\.?a?|united states|uk|u\.k\.|eu|canada|india|australia|germany|japan)(?:[- ](?:only|residents?(?: only)?|based only|citizens?))\b"
    r"|\b(?:only|exclusively) (?:available |open )?(?:in|to|for) (?:the )?(?:us|u\.s\.|united states|uk|eu|europe|india|canada|japan)\b"
    r"|superteam (?:uk|india|germany|nigeria|ukraine|vietnam|turkey|brazil|japan)\b.*\b(?:intern|job|residents?)"
    r"|india'?s account aggregator|限(?:日本|美國|香港|中國|大陸)", re.I)
RX_NEGATED = re.compile(r"(?:\bexclud(?:es?|ed|ing)|\bexcept(?: for)?|\bnot (?:open|available) (?:to|for)|\bnon-?|\boutside(?: of)?)\s*(?:the\s+)?$", re.I)
RX_GLOBAL = re.compile(r"\b(?:worldwide|globally|open to (?:everyone|anyone|all countries)|all (?:aws )?(?:commercial )?regions|any country)\b|全球皆可|不限國籍", re.I)
RX_TW = re.compile(r"\btaiwan\b|台灣|臺灣", re.I)
RX_TW_FOREIGN = re.compile(r"淘寶|天貓|京東|日本亞馬遜|美國亞馬遜|海外限定|日本限定|humble|steam", re.I)
SERVED = {"Epic Games", "Steam", "GOG", "itch.io"}

HIGH_RISK = [(r"seed phrase|private key|助記詞|私鑰", "要求錢包私鑰或助記詞"),
             (r"guaranteed (?:profit|return|income)|保證獲利|穩賺|高報酬|日賺|躺賺", "宣稱保證獲利"),
             (r"\b(?:casino|gambling|betting|sportsbook)\b|博弈|娛樂城|百家樂|下注", "涉及博弈"),
             (r"\bmlm\b|老鼠會|拉下線|多層次傳銷", "疑似多層次傳銷"),
             (r"(?:先|需)(?:匯款|付款|儲值).{0,8}(?:才能|即可)領|upfront (?:fee|payment|deposit)", "需先付款才能取得"),
             (r"租借帳戶|提供(?:存摺|提款卡)|刷流水|代收款", "可能涉及洗錢或人頭帳戶"),
             (r"\b(?:nsfw|porn|adult only)\b|成人影片", "成人內容")]
MEDIUM_RISK = [(r"(?<!no )credit card required|需綁定信用卡", "需要綁定信用卡"),
               (r"推薦碼|邀請碼|推薦連結|referral (?:code|link)", "含推薦碼，分享者可能獲利"),
               (r"connects? (?:to )?your bank|bank accounts?|銀行帳(?:戶|號)", "涉及銀行帳戶資料"),
               (r"\b(?:airdrop|token sale|presale|memecoin|nft)\b|空投", "涉及加密資產"),
               (r"auto[- ]?renew|自動續(?:約|訂|扣)", "可能自動續訂扣款"),
               (r"prepaid|預付", "需要預付款")]


def eligibility(c, src):
    text = c["text"]
    for m in RX_RESTRICT.finditer(text):
        # 「排除美國居民」不是「限美國居民」。
        if not RX_NEGATED.search(text[max(0, m.start() - 30):m.start()]):
            return RESTRICTED, "原文限定其他地區：「%s」" % util.clean(m.group(0), 40)
    if src["trust"] == "official" and src["source_id"].startswith("culture"):
        return TW, "文化部公告、在台灣舉辦的活動；身分限制仍以簡章為準"
    if src["parser"] == "ptt":
        if c.get("foreign") or RX_TW_FOREIGN.search(text):
            return UNKNOWN, "台灣網友分享，但涉及境外平台，資格未確認"
        return TW, "台灣社群分享的在地優惠；仍可能是分眾或限定會員"
    if RX_TW.search(text):
        return TW, "原文明確提到台灣"
    if RX_GLOBAL.search(text):
        return GLOBAL, "原文提到「%s」" % util.clean(RX_GLOBAL.search(text).group(0), 40)
    if c.get("platform") in SERVED and not c.get("key_giveaway"):
        return GLOBAL, "%s 在台灣提供服務，原文沒有地區限制" % c["platform"]
    if c["kind"] in ("hackathon", "bounty"):
        extra = "，且由地區分會主辦，可能限當地居民" if c.get("chapter") else ""
        return UNKNOWN, "線上活動，但參賽國家限制寫在規則頁，尚未確認" + extra
    if c.get("key_giveaway"):
        return UNKNOWN, "序號可能有地區限制，來源沒有說明"
    return UNKNOWN, "來源沒有說明可參與的國家"


def risk(c, src):
    text = c["text"]
    high = [why for rx, why in HIGH_RISK if re.search(rx, text, re.I)]
    if high:
        return "high", high
    medium = [why for rx, why in MEDIUM_RISK if re.search(rx, text, re.I)]
    if c.get("crypto"):
        medium.append("獎勵以加密貨幣發放，有錢包與稅務風險")
        if not c.get("sponsor_verified"):
            medium.append("主辦方未經平台驗證")
    if c.get("key_giveaway"):
        medium.append("領取序號可能需要完成社群任務或註冊第三方網站")
    if medium:
        return "medium", medium
    if src["trust"] == "launch":
        return "low", ["新服務，營運與隱私狀況未知；避免提供敏感資料"]
    if src["trust"] == "community":
        return "low", ["網友分享，條件可能有誤"]
    return "low", ["來源沒有提到付款、綁卡或敏感資料"]


def verification(trust_levels):
    """trust_levels：所有獨立來源的可信類型。"""
    if "official" in trust_levels:
        return "verified", "官方來源直接公告"
    if "organizer" in trust_levels:
        return "partially_verified", "主辦方在平台上公開刊登，但規則細節未逐項核對"
    if len(trust_levels) >= 2 and "curated" in trust_levels:
        return "verified", "%d 個獨立來源的資料一致" % len(trust_levels)
    if "curated" in trust_levels:
        return "partially_verified", "由人工或價格資料庫整理，尚未逐項核對官方頁面"
    if "launch" in trust_levels:
        return "unverified", "只有產品方自己的說法"
    return "unverified", "只有網友分享，未核對官方公告"


def score(o, frequency, t):
    """回傳 (總分, 各項明細)。明細格式：{項目: [得分, 滿分, 依據]}。"""
    v, usd = o["estimated_value"], o["estimated_value"]["usd"]
    basis = v["basis"]
    if basis == "prize_pool" and usd:
        p = 20 if usd >= 10000 else 16 if usd >= 2000 else 11 if usd >= 300 else 7
        why = "總獎金約 US$%s，但需競爭，最高只給 20 分" % format(int(usd), ",")
    elif usd:
        p = 28 if usd >= 50 else 24 if usd >= 20 else 18 if usd >= 10 else 12 if usd >= 4 else 7
        if basis == "discount":
            p = round(p * 0.4)
        elif o["kind"].startswith("game_"):
            p = round(p * 0.6)  # 限時免費遊戲很常見，避免排擠其他類型
        why = "%s，價值約 US$%.2f" % ({"discount": "常態性折扣，價值打四折計算", "saving": "原文標示的優惠金額",
                                     "credits": "官方標示的額度"}.get(basis, "遊戲原價，價值打六折計算" if o["kind"].startswith("game_") else "依公開原價"), usd)
    else:
        p, why = {"dev_free": (16, "長期免費方案，沒有明確金額"), "free": (12, "免費贈送，沒有標示金額"),
                  "half": (10, "約半價優惠，沒有標示金額"),
                  "loot": (8, "遊戲內獎勵，沒有公開標價"), "launch": (8, "新服務，價值尚未確認")}.get(basis, (4, "沒有可佐證的價值資訊"))
    d = {"value": [p, 30, why]}

    effort, cost = o["required_effort"], o["required_cost"]["amount_usd"]
    p = {"low": 20, "medium": 13, "high": 6}[effort]
    if cost is None:
        p, note = max(0, p - 4), "，成本未知扣 4 分"
    elif cost > 0:
        p, note = max(0, p - 5), "，需付費扣 5 分"
    else:
        note = "，不需付費"
    d["low_barrier"] = [p, 20, {"low": "步驟簡單", "medium": "需要一些條件或步驟", "high": "需要製作作品或投稿"}[effort] + note]

    deadline, pub = util.parse_time(o["deadline"]), util.parse_time(o["original_published_at"])
    if deadline:
        days = (deadline - t).total_seconds() / 86400
        p, why = (0, "已過期") if days < 0 else (4, "剩不到 5 天，可能來不及完成作品") if effort == "high" and days < 5 else (11, "不到一天就截止，可能來不及") if days < 1 else \
            (15, "%d 天內截止" % (days + 1)) if days <= 21 else (11, "還有 %d 天" % days) if days <= 90 else (7, "期限還很長")
    elif pub:
        age = (t - pub).days
        p, why = (9, "3 天內發布，沒有標示截止日") if age <= 3 else (6, "兩週內發布，沒有標示截止日") if age <= 14 else (2, "發布超過兩週且沒有截止日")
    else:
        p, why = 3, "沒有發布日與截止日"
    d["timeliness"] = [p, 15, why]

    d["taiwan"] = [{TW: 15, GLOBAL: 12, UNKNOWN: 5, RESTRICTED: 0}[o["eligibility"]], 15, o["eligibility_reason"]]
    p = 10 if frequency <= 2 else 7 if frequency <= 8 else 4 if frequency <= 25 else 2
    d["rarity"] = [p, 10, "近 30 天同來源、同類型約 %d 筆" % frequency]
    p = (4 if o["is_online"] else 0) + (3 if o["how_to_participate"] else 0) + (3 if effort == "low" else 0)
    d["convenience"] = [p, 10, "%s；%s；%s" % ("可線上完成" if o["is_online"] else "可能需到場",
                        "有參與步驟" if o["how_to_participate"] else "沒有參與步驟", "可立即完成" if effort == "low" else "需要投入時間")]
    return sum(x[0] for x in d.values()), d


def recommend(o):
    if o["eligibility"] == RESTRICTED:
        return "略過：台灣使用者不符合資格"
    if o["risk_level"] == "high":
        return "不建議參加：" + "、".join(o["risk_reasons"])
    if o["required_effort"] == "high":
        return "先閱讀規則，確認台灣可參加，再評估是否投入時間"
    if o["verification_status"] == "unverified":
        return "先到官方管道核對內容，確認後再參加"
    if o["eligibility"] == UNKNOWN:
        return "先確認地區限制，符合再參加"
    if o["required_cost"]["amount_usd"]:
        return "確認台灣區價格與啟用地區，有需要再購買"
    return "可以直接領取，請留意截止時間" if o["deadline"] else "可以直接試用或領取"


def build(c, src, t):
    """候選資料 → 完整的機會紀錄（尚未評分）。"""
    url = util.clean_url(c["url"])
    level, reasons = risk(c, src)
    elig, elig_why = eligibility(c, src)
    status, why = verification([src["trust"]])
    return {
        "id": util.make_id(url), "title": c["title"], "description": c["summary"],
        "category": KIND_CATEGORY.get(c["kind"], src["category"]), "kind": c["kind"],
        "source_id": src["source_id"], "source_name": src["name"], "source_url": url,
        "sources": [{"source_id": src["source_id"], "name": src["name"], "url": url, "trust": src["trust"]}],
        "original_published_at": util.iso(c["published"]), "discovered_at": util.iso(t),
        "deadline": util.iso(c["deadline"]), "benefit": c["benefit"], "how_to_participate": c["how_to"],
        "eligibility": elig, "eligibility_reason": elig_why, "estimated_value": c["value"],
        "required_cost": c["cost"], "required_effort": c["effort"],
        "is_online": bool(c.get("online", c["kind"] not in ("contest", "tw_deal", "tw_free"))),
        "risk_level": level, "risk_reasons": reasons, "verification_status": status,
        "verification_reason": why, "evidence": [c["evidence"]],
        "validity": "active", "validity_reason": "", "status": "New", "updates": [], "notified_at": None}


def finalize(o, frequency, t):
    o["opportunity_score"], o["score_breakdown"] = score(o, frequency, t)
    if o["deadline"]:
        o["validity"], o["validity_reason"] = "active", "截止日尚未到"
    elif o["source_id"] in ("gamerpower", "devpost", "cheapshark"):
        o["validity"], o["validity_reason"] = "active", "發現當天來源仍標示為進行中，沒有截止日"
    else:
        o["validity"], o["validity_reason"] = "unknown", "來源沒有寫截止日，參加前請先確認"
    top = sorted(((k, v) for k, v in o["score_breakdown"].items() if k != "convenience"), key=lambda kv: -kv[1][0] / kv[1][1])[:3]
    o["why_notable"] = "；".join(v[2] for _, v in top)
    o["recommended_action"] = recommend(o)
    o["status"] = "Verified" if o["verification_status"] == "verified" else "New"
    return o
