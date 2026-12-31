"""各來源解析器與日期判斷：用最小的假資料固定輸出，格式改變時能及早發現。"""
import json
import os
import time
import unittest
from tests import base
from radar import analyze, dates, parsers, pipeline, util


def js(x):
    return json.dumps(x).encode()


def rss(title, body, link="https://a.example/1"):
    return ("<rss><channel><item><title>%s</title><link>%s</link><pubDate>Tue, 29 Dec 2026 00:00:00 GMT</pubDate>"
            "<description>%s</description></item></channel></rss>" % (title, link, body)).encode()


def day(t):
    return t and t.strftime("%Y-%m-%d")


class Parsers(unittest.TestCase):
    def setUp(self):
        os.environ["RADAR_NOW"] = "2026-12-30T09:00:00+08:00"

    def one(self, sid, body):
        s = base.SOURCES[sid]
        out = parsers.PARSERS[s["parser"]](body, s)
        self.assertEqual(len(out), 1)
        o = analyze.finalize(analyze.build(out[0], s, util.now()), 1, util.now())  # 確認欄位足以走完後續流程
        self.assertTrue(o["title"] and o["source_url"])
        return out[0]

    def test_cheapshark(self):
        row = dict(salePrice="0.99", normalPrice="9.99", gameID="1", storeID="1", title="Foo", dealID="abc", metacriticScore="90", savings="90.1")
        c = self.one("cheapshark", js([row, row, dict(row, gameID="2", normalPrice="0")]))  # 重複與無原價的略過
        self.assertEqual((c["kind"], c["cost"]["amount_usd"], round(c["value"]["usd"], 2)), ("game_deal", 0.99, 9.0))

    def test_devpost(self):
        row = dict(open_state="open", title="Hack", url="https://h.devpost.com/", prize_amount="$<span>5,000</span>", organization_name="Org",
                   displayed_location={"location": "Online"}, themes=[{"name": "AI"}], prizes_counts={"cash": 2}, submission_period_dates="Dec 01, 2026 - Jan 11, 2027")
        c = self.one("devpost", js({"hackathons": [row, dict(row, open_state="closed"), dict(row, invite_only=True)]}))
        self.assertEqual((c["value"]["usd"], c["online"], day(c["deadline"])), (5000, True, "2027-01-11"))

    def test_culture(self):
        row = dict(title="徵件", UID="1", startDate="2026/12/01", endDate="2027/06/30", descriptionFilterHtml="報名至 2/15 截止，首獎獎金 30,000 元，吸引 50 萬人次")
        c = self.one("culture_contests", js([row]))
        self.assertEqual((day(c["deadline"]), c["benefit"]), ("2027-02-15", "最高獎金約 NT$30,000，需競爭取得"))
        c = self.one("culture_contests", js([dict(row, descriptionFilterHtml="首獎 10 萬元")]))
        self.assertEqual((day(c["deadline"]), c["value"]["usd"]), ("2027-06-30", 3125))

    def test_culture_prize_needs_context(self):
        row = dict(title="徵件", UID="1", startDate="2026/12/01", endDate="2027/06/30")
        for text, want in (("全台灣超過 200 萬市民參與", None), ("募集 50 萬字劇本", None), ("突破 10 萬點閱", None), ("獎金豐厚，吸引 200 萬觀眾", None),
                           ("首獎 10 萬元", 100000), ("總獎金 30 萬", 300000), ("新台幣 5 萬", 50000), ("獎金 1.5 萬元", 15000), ("總獎金 1,000 萬元", 10000000)):
            c = self.one("culture_contests", js([dict(row, descriptionFilterHtml=text)]))
            self.assertEqual(c["benefit"], "最高獎金約 NT$%s，需競爭取得" % format(want, ",") if want else "獎項內容請見簡章", text)

    def test_card_rebate_is_not_expired(self):
        os.environ["RADAR_NOW"] = "2027-04-01T09:00:00+08:00"
        s, items = base.SOURCES["ptt_creditcard"], []
        cfg = dict(util.read_json(base.REAL / "config/settings.json"), min_score_to_store=0)
        posts = parsers.ptt(rss("[情報] XX 信用卡最高回饋到 3.5%", "刷卡回饋 200 元").replace(b"29 Dec 2026", b"01 Apr 2027"), s)
        st = pipeline.process([{"source": s, "items": posts}], items, [], base.SOURCES, cfg, util.read_json(base.REAL / "config/resource_budget.json")["discovery"], util.now())[2]
        self.assertEqual((st["expired"], [o["deadline"] for o in items]), (0, [None]))

    def test_devto(self):
        row = dict(title="Join the X Challenge: $3,000 in Prizes", tag_list=["devchallenge"], description="Submissions close on January 10",
                   published_at="2026-12-28T00:00:00Z", url="https://dev.to/a")
        c = self.one("devto_challenges", js([row, dict(row, title="Winners of X"), dict(row, tag_list=[])]))
        self.assertEqual((c["value"]["usd"], day(c["deadline"])), (3000, "2027-01-10"))

    def test_hn(self):
        row = dict(title="Show HN: Foo", created_at="2026-12-28T00:00:00Z", objectID="9", story_text="We offer a generous free tier for everyone")
        c = self.one("hn_free_tier", js({"hits": [row, dict(row, created_at="2026-01-01T00:00:00Z"), dict(row, story_text="nothing here")]}))
        self.assertEqual((c["title"], c["url"], c["kind"]), ("Foo", "https://news.ycombinator.com/item?id=9", "new_service"))

    def test_vendor_feed(self):
        for sid in ("aws_whats_new", "google_developers"):
            c = self.one(sid, rss("New program", "Sign up for the startup program and get $300 in cloud credits"))
            self.assertEqual(c["kind"], "dev_free")
        self.assertEqual(parsers.vendor_feed(rss("Region launch", "Now available in more regions"), base.SOURCES["aws_whats_new"]), [])

    def test_superteam(self):
        row = dict(status="OPEN", title="Write a thread", slug="x", rewardAmount=500, token="USDC", deadline="2027-01-10T00:00:00Z",
                   sponsor={"name": "S", "isVerified": True}, _count={"Submission": 3})
        c = self.one("superteam", js([row, dict(row, isWinnersAnnounced=True), dict(row, status="CLOSED")]))
        self.assertEqual((c["value"]["usd"], c["crypto"], c["sponsor_verified"]), (500, True, True))

    def test_gamerpower_null_fields(self):
        row = dict(status="Active", title="Foo Giveaway", worth="$9.99", type="Game", platforms="Steam", description="d",
                   instructions="1. Claim", end_date="N/A", gamerpower_url="https://g.example/1")
        for f in ("end_date", "instructions", "description", "worth", "platforms"):
            self.one("gamerpower", js([dict(row, **{f: None})]))
        self.one("gamerpower", js([dict(row, title=None), row]))  # 單筆空標題只略過該筆

    def test_ptt_ignores_lottery_total(self):
        self.assertIn("NT$100", self.one("ptt_lifeismoney", rss("[情報] 活動", "現折 100 元，再送 50000 元"))["benefit"])

    def test_ptt_skips_personal_code_giveaways(self):
        for text, keep in (("之前多兌換的用不完 分享10組，已使用請推文 序號 ABCD1234", 0), ("送出 3 組 Spotify 兌換碼 先到先得", 0),
                           ("KKBOX 兌換券用不到 送給有需要的人", 0), ("序號如下，已兌換請留言告知", 0),
                           ("8大餐飲品牌優惠代碼", 1), ("輸入折扣碼 SAVE100 現折 100 元", 1), ("登錄發票序號 抽 10 組大獎", 1),
                           ("官方釋出 500 組免費序號，至官網領取", 1), ("每人限兌換 1 次，兌換碼請至官網領取", 1), ("限送好友，用完一張才會出現另一張", 1)):
            self.assertEqual(len(parsers.ptt(rss("[情報] 活動", text), base.SOURCES["ptt_lifeismoney"])), keep, text)

    def test_xml_entities_rejected_anywhere(self):
        evil = '<!DOCTYPE a [<!ENTITY b "c">]><rss/>'
        for body in (evil.encode(), ("<!--" + " " * 6000 + "-->" + evil).encode(), ('<?xml version="1.0" encoding="utf-16"?>' + evil).encode("utf-16")):
            with self.assertRaises(parsers.ParseError) as e:
                parsers._xml(body)
            self.assertEqual(str(e.exception), "UNSAFE_XML")

    def test_eligibility_negation(self):
        s = base.SOURCES["superteam"]
        for text, want in (("Open worldwide, excluding US residents", analyze.GLOBAL), ("Not open to US residents", analyze.UNKNOWN),
                           ("Available for non-US residents", analyze.UNKNOWN), ("Open to US residents only", analyze.RESTRICTED),
                           ("Excluding EU residents. For US residents only", analyze.RESTRICTED)):
            self.assertEqual(analyze.eligibility({"text": text, "kind": "bounty"}, s)[0], want, text)

    def test_two_posts_do_not_overwrite_each_other(self):
        s = base.SOURCES["ptt_lifeismoney"]
        cfg = dict(util.read_json(base.REAL / "config/settings.json"), min_score_to_store=0)
        d, items = util.read_json(base.REAL / "config/resource_budget.json")["discovery"], []

        def go():
            posts = [c for n, amount in ((1, 64), (2, 160))
                     for c in parsers.ptt(rss("[情報] 全家咖啡限時優惠活動", "現折 %d 元" % amount, "https://p.example/%d" % n), s)]
            return pipeline.process([{"source": s, "items": posts}], items, [], base.SOURCES, cfg, d, util.now())[1]
        go()
        self.assertEqual(len(items), 1)
        items[0]["notified_at"] = "x"
        self.assertEqual((go(), items[0]["updates"]), ([], []))


class Dates(unittest.TestCase):
    def test_long_spaces_are_fast(self):
        begin = time.monotonic()
        for p in ("1.1", "1.1日", "至 1/1", "jan 1"):
            dates.find_deadline(p + " " * 300 + "x", util.now())  # 修正前 300 個空白就明顯變慢，且隨長度急速增加
            dates.find_deadline((p + " " * 50) * 1500, util.now())
        self.assertLess(time.monotonic() - begin, 2)

    def test_deadlines(self):
        for text, ref, want in (("截止日期：2027-01-15", "2026-12-30", "2027-01-15"), ("活動至 2/29 止", "2027-12-30", "2028-02-29"),
                                ("活動至 2/29 止", "2026-12-30", None), ("範圍 - 1.5 倍", "2026-12-30", None), ("價差 ~ 3.2", "2026-12-30", None),
                                ("12.20 - 1.15", "2026-12-30", "2027-01-15"), ("12/20(日)~1/15(五)", "2026-12-30", "2027-01-15"),
                                ("2026.12.20-2027.1.15", "2026-12-30", "2027-01-15"), ("即日起 - 1/15", "2026-12-30", "2027-01-15"),
                                ("至 116/1/15 止", "2026-12-30", "2027-01-15"), ("報名至 2/15 截止", "2026-12-30", "2027-02-15"),
                                # 「.」後面接單位的是數值，不是日期
                                ("最高回饋到 3.5%", "2027-04-01", None), ("最低至 2.5 折", "2026-12-30", None), ("調降至 1.5％", "2026-12-30", None),
                                ("回饋 1.5 ~ 2.5 倍", "2026-12-30", None), ("評分 1.2 - 3.4 分", "2026-12-30", None), ("滿 3.5 前往領取", "2026-12-30", None),
                                ("即日起至 4.30", "2026-12-30", "2027-04-30"), ("活動至 3.5 止", "2026-12-30", "2027-03-05"),
                                ("至 1/15 分批抽出", "2026-12-30", "2027-01-15"), ("至 2027.1.15 分批抽出", "2026-12-30", "2027-01-15"),
                                ("請於 4/30 前提交作品", "2026-12-30", "2027-04-30")):
            self.assertEqual(day(dates.find_deadline(text, util.parse_time(ref + "T09:00:00+08:00"))), want, (text, ref))


if __name__ == "__main__":
    unittest.main()
