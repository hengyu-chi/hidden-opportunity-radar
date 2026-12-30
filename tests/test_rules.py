"""解析、分類、資格、風險、查證、評分、日期與去重。"""
import json
import unittest
from tests import base
from radar import analyze, dedupe, parsers, store, util
from radar.dates import end_of_range, find_deadline

T = util.now()


def cand(**kw):
    c = dict(title="Sample Game", url="https://example.com/a", kind="game_free", summary="說明", benefit="免費", how_to="步驟",
             published=T, deadline=util.parse_time("2027-01-05T00:00:00Z"), value={"usd": 25, "basis": "retail", "text": "US$25"},
             cost=dict(parsers.FREE), effort="low", platform="Epic Games", text="free game", evidence="依據")
    c.update(kw)
    return c


def make(src="gamerpower", freq=1, **kw):
    return analyze.finalize(analyze.build(cand(**kw), base.SOURCES[src], T), freq, T)


class Dates(unittest.TestCase):
    def test_formats(self):
        for text, want in [("活動至1/15止", "2027-01-15"), ("即日起~12/31", "2026-12-31"), ("截止收件｜116年1月15日中午", "2027-01-15"),
                           ("Running through January 5, the", "2027-01-05"), ("claim before December 31, 2026!", "2026-12-31"), ("2027/03/31前", "2027-03-31")]:
            self.assertEqual(str(find_deadline(text, T).date()), want, text)

    def test_no_guess(self):
        for text in ("效期14天", "version 1.2 to 3.4 released", "限時優惠", "24/7 support"):
            self.assertIsNone(find_deadline(text, T), text)

    def test_ranges(self):
        for text, want in [("Dec 01 - 31, 2026", "2026-12-31"), ("Nov 11, 2026 - Jan 11, 2027", "2027-01-11"), ("Jan 05 - Feb 10, 2027", "2027-02-10")]:
            self.assertEqual(str(end_of_range(text).date()), want)


class Rules(unittest.TestCase):
    def test_all_categories_reachable(self):
        self.assertEqual(set(analyze.KIND_CATEGORY.values()), set("ABCDEF"))
        self.assertEqual(make(kind="hackathon")["category"], "D")
        self.assertEqual(make(kind="game_beta")["category"], "B")

    def test_eligibility(self):
        self.assertEqual(make(platform="")["eligibility"], analyze.UNKNOWN)
        self.assertEqual(make(platform="", text="open to US residents only")["eligibility"], analyze.RESTRICTED)
        self.assertEqual(make(platform="", text="available worldwide")["eligibility"], analyze.GLOBAL)
        self.assertEqual(make(platform="", text="now available in Taiwan")["eligibility"], analyze.TW)
        self.assertEqual(make()["eligibility"], analyze.GLOBAL)
        self.assertEqual(make(key_giveaway=True)["eligibility"], analyze.UNKNOWN)
        self.assertEqual(make("devpost", kind="hackathon", platform="Devpost", text="Online")["eligibility"], analyze.UNKNOWN)

    def test_risk(self):
        for text in ("guaranteed profit daily", "請提供助記詞", "線上娛樂城送點數", "先匯款才能領獎"):
            self.assertEqual(make(text=text)["risk_level"], "high", text)
        self.assertEqual(make(text="credit card required")["risk_level"], "medium")
        self.assertEqual(make(crypto=True)["risk_level"], "medium")
        self.assertEqual(make()["risk_level"], "low")

    def test_verification(self):
        self.assertEqual(make("culture_contests", kind="contest")["verification_status"], "verified")
        self.assertEqual(make()["verification_status"], "partially_verified")
        self.assertEqual(make("ptt_lifeismoney", kind="tw_free")["verification_status"], "unverified")
        self.assertEqual(make("betalist", kind="early_access")["verification_status"], "unverified")

    def test_score_is_explained_and_bounded(self):
        for o in (make(), make(value={"usd": 1e6, "basis": "prize_pool", "text": "x"}, effort="high"), make(deadline=None, published=None, platform="")):
            b = o["score_breakdown"]
            self.assertEqual([v[1] for v in b.values()], [30, 20, 15, 15, 10, 10])
            self.assertEqual(sum(v[0] for v in b.values()), o["opportunity_score"])
            self.assertTrue(all(0 <= v[0] <= v[1] and v[2] for v in b.values()))
        self.assertLessEqual(make(value={"usd": 1e6, "basis": "prize_pool", "text": "x"})["score_breakdown"]["value"][0], 20)
        self.assertGreater(make()["opportunity_score"], make(platform="")["opportunity_score"])

    def test_required_fields(self):
        o = make()
        for k in ("id title description category source_name source_url original_published_at discovered_at deadline eligibility estimated_value "
                  "required_cost required_effort risk_level verification_status opportunity_score status recommended_action why_notable validity").split():
            self.assertIn(k, o)
        self.assertEqual(o["source_url"], "https://example.com/a")


class Parsers(unittest.TestCase):
    def run_parser(self, sid, body):
        s = base.SOURCES[sid]
        return parsers.PARSERS[s["parser"]](body.encode() if isinstance(body, str) else json.dumps(body).encode(), s)

    def test_ptt_filters_and_privacy(self):
        def entry(title, text):
            return ("<entry><title>%s</title><link href='https://www.ptt.cc/bbs/x/1.html'/><published>2026-12-29T10:00:00+08:00</published>"
                    "<author><name>secretuser</name></author><content type='html'>&lt;pre&gt;%s&#10;--&#10;※ 發信站: 批踢踢 來自: 1.2.3.4&lt;/pre&gt;</content></entry>") % (title, text)
        feed = "<feed xmlns='http://www.w3.org/2005/Atom'>" + entry("[情報] 超商咖啡買一送一", "至1/5止 洽 a@b.com 0912-345-678") + entry("Re: [情報] 回覆", "x") + entry("[問題] 請問", "x") + "</feed>"
        out = self.run_parser("ptt_lifeismoney", feed)
        self.assertEqual(len(out), 1)
        self.assertEqual(str(out[0]["deadline"].date()), "2027-01-05")
        self.assertEqual(out[0]["value"]["basis"], "half")
        blob = json.dumps(analyze.build(out[0], base.SOURCES["ptt_lifeismoney"], T), ensure_ascii=False)
        for private in ("secretuser", "1.2.3.4", "a@b.com", "0912-345-678"):
            self.assertNotIn(private, blob)

    def test_ptt_form_is_removed(self):
        entry = ("<feed xmlns='http://www.w3.org/2005/Atom'><entry><title>[情報] 咖啡</title><link href='https://www.ptt.cc/bbs/x/2.html'/><published>2026-12-29T10:00:00+08:00</published>"
                 "<content type='html'>&lt;pre&gt;%s&#10;買大杯飲料送點心&lt;/pre&gt;</content></entry></feed>")
        for form in ("Q:文章作者與業者(提供優惠之廠商)之關係? (ex:發文是否收受報酬)&#10;A:否", "Q：文章作者與業者之關係?&#10;A: 沒有"):
            self.assertEqual(self.run_parser("ptt_lifeismoney", entry % form)[0]["summary"], "買大杯飲料送點心")

    def test_free_for_dev_describes_service(self):
        md = ("## Table\n  * [Email](#email)\n## Email\n  * [ValidMail](https://validmail.example/?utm_source=x) - Email verification API. Free tier: 100 credits monthly, no credit card required.\n"
              "  * [Short](https://short.example) - Mail\n")
        out = self.run_parser("free_for_dev", md)
        self.assertEqual([(o["title"], o["url"]) for o in out], [("ValidMail：開發者免費方案", "https://validmail.example/")])
        self.assertEqual(out[0]["summary"], "「Email」類服務。Email verification API. Free tier: 100 credits monthly, no credit card required.")
        self.assertIn("100 credits monthly", out[0]["benefit"])
        self.assertEqual(analyze.build(out[0], base.SOURCES["free_for_dev"], T)["risk_level"], "low")  # 「不需要信用卡」不是風險
        with self.assertRaises(parsers.ParseError):
            self.run_parser("free_for_dev", "<html>changed</html>")

    def test_free_games_score_lower(self):
        game, other = make(kind="game_free"), make(kind="dev_free")
        self.assertEqual((game["score_breakdown"]["value"][0], other["score_breakdown"]["value"][0]), (14, 24))

    def test_launch_requires_offer(self):
        def it(t, d):
            return "<item><title>%s</title><link>https://betalist.com/%s</link><pubDate>Wed, 30 Dec 2026 00:00:00 GMT</pubDate><description>%s</description></item>" % (t, t, d)
        out = self.run_parser("betalist", "<rss><channel>" + it("a", "Now in open beta") + it("b", "A paid CRM") + "</channel></rss>")
        self.assertEqual([(o["title"], o["kind"]) for o in out], [("a", "early_access")])

    def test_bad_payloads(self):
        for sid, body in [("gamerpower", "<html>"), ("devpost", {"other": 1}), ("betalist", "<html></html>"), ("betalist", "not xml"),
                          ("betalist", "<!DOCTYPE x [<!ENTITY a 'b'>]><rss/>")]:
            with self.assertRaises(parsers.ParseError):
                self.run_parser(sid, body)


class Dedupe(unittest.TestCase):
    def test_url_variants(self):
        a = util.canonical_url("http://www.Example.com/a/?utm_source=x&b=1#top")
        self.assertEqual(a, util.canonical_url("https://example.com/a?b=1"))
        self.assertEqual(util.canonical_url("javascript:alert(1)"), "")

    def test_titles(self):
        self.assertTrue(dedupe.similar("The Survivalists (Epic Games) Giveaway", "The Survivalists"))
        self.assertTrue(dedupe.similar("Shadow Tactics: Blades of the Shogun", "Shadow Tactics Blades of the Shogun"))
        self.assertFalse(dedupe.similar("OpenClaw Challenge Round 2", "OpenClaw Challenge Round 3"))
        self.assertFalse(dedupe.similar("Battlefield 1", "Battlefield 4"))
        self.assertFalse(dedupe.similar("星巴克買一送一", "麥當勞買一送一"))

    def test_cross_source_merge_and_updates(self):
        a, b = make(title="The Survivalists"), make("cheapshark", title="The Survivalists", url="https://example.org/b")
        self.assertIs(dedupe.find(b, [a], T), a)
        added, changes = dedupe.merge(a, b, T)
        self.assertTrue(added)
        self.assertEqual((len(a["sources"]), a["verification_status"]), (2, "verified"))
        c = make(title="The Survivalists", deadline=util.parse_time("2027-01-09T00:00:00Z"))
        _, changes = dedupe.merge(a, c, T)
        self.assertEqual(changes[0][0], "deadline")
        self.assertEqual(len(a["updates"]), 1)
        self.assertEqual(dedupe.merge(a, c, T)[1], [])


class Expiry(unittest.TestCase):
    def test_reasons(self):
        past = make()
        past["deadline"] = "2026-12-29T00:00:00+08:00"
        stale = make(deadline=None)
        stale["discovered_at"] = "2026-10-01T00:00:00+08:00"
        gone, alive = make(url="https://example.com/gone"), make()
        n = store.expire([past, stale, gone, alive], base.SOURCES, {"gamerpower": {util.canonical_url("https://example.com/a")}}, T)
        self.assertEqual(n, 3)
        self.assertEqual([o["status"] == "Expired" for o in (past, stale, gone, alive)], [True, True, True, False])


if __name__ == "__main__":
    unittest.main()
