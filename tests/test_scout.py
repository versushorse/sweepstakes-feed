"""Offline unit tests for sweepstakes-feed scout."""

from __future__ import annotations

import datetime
import unittest

import scout


class ScoutUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.today = datetime.date(2026, 12, 5)

    def test_clean_url_and_canonical_key(self) -> None:
        raw = "https://form.ja-group.or.jp/ja0237/rurekuche2026/?_gl=1*abc&_ga=2&utm_source=x"
        self.assertEqual(
            scout.clean_url(raw),
            "https://form.ja-group.or.jp/ja0237/rurekuche2026/",
        )
        self.assertEqual(
            scout.canonical_url_key(raw),
            "https://form.ja-group.or.jp/ja0237/rurekuche2026",
        )
        # Preserve meaningful ID query param
        cgi = "https://example.com/present.cgi?id=1234&utm_medium=social"
        self.assertEqual(scout.clean_url(cgi), "https://example.com/present.cgi?id=1234")
        self.assertEqual(scout.make_stable_id(raw), scout.make_stable_id("https://form.ja-group.or.jp/ja0237/rurekuche2026"))

    def test_parse_japanese_deadline_and_year_rollover(self) -> None:
        self.assertEqual(scout.parse_japanese_deadline("応募締切: ２０２６年１２月９日", self.today), "2026-12-09")
        self.assertEqual(scout.parse_japanese_deadline("12月1日〜12月18日", self.today), "2026-12-18")
        # January date seen in December rolls forward to next year
        self.assertEqual(scout.parse_japanese_deadline("1月15日 (金)", self.today), "2027-01-15")
        self.assertTrue(scout.is_expired("2026-12-04", self.today))
        self.assertFalse(scout.is_expired("2026-12-05", self.today))

    def test_eligibility_filtering(self) -> None:
        ok, _ = scout.is_eligible_open_web_campaign(
            "JA全農キャンペーン",
            "https://form.example.jp/entry",
            "購入不要・アンケートに答えてWebフォームから応募",
            deadline="2026-12-20",
            today=self.today,
        )
        self.assertTrue(ok)

        reject_cases = [
            ("SNSキャンペーン", "https://x.com/foo/status/1", "応募", [], "2026-12-20"),
            ("公式Xをフォロー＆リポスト", "https://example.jp/cp", "フォロー＆リポスト", [], "2026-12-20"),
            ("レシート懸賞", "https://example.jp/cp", "対象商品2個購入のレシート", [], "2026-12-20"),
            ("会員限定", "https://example.jp/cp", "会員登録あり", [], "2026-12-20"),
            ("ハガキ懸賞", "https://example.jp/cp", "ハガキのみ応募", [], "2026-12-20"),
            ("フォトコンテスト", "https://example.jp/cp", "写真投稿で応募", [], "2026-12-20"),
            ("期限切れ", "https://example.jp/cp", "Web応募", [], "2026-12-01"),
            ("SNSカテゴリ", "https://example.jp/cp", "Web", ["SNS懸賞"], "2026-12-20"),
        ]
        for title, url, desc, cats, dl in reject_cases:
            eligible, reason = scout.is_eligible_open_web_campaign(
                title, url, desc, categories=cats, deadline=dl, today=self.today
            )
            self.assertFalse(eligible, f"Expected reject for {title}, got reason={reason}")

    def test_portal_fixture_parsers(self) -> None:
        atari_html = """
        <main>
          <h1>冬のプレゼント</h1>
          <div>サンプル食品</div>
          <div>締切</div><div>12月20日 (日)</div>
          <div>Web</div>
          <div>賞品</div><div>グルメセット</div>
          <div>当選人数</div><div>10名様</div>
          <div>応募条件</div><div>アンケート回答</div>
          <div>見落としやすいポイント</div><div>購入不要</div>
          <a href="https://example.org/cp/?_gl=1*abc">詳細を確認する<svg></svg></a>
          応募ページは主催企業の外部サイトへ移動します
          <div>レシート</div>
        </main>
        """
        a_item = scout.parse_atari_ba_detail(atari_html, today=self.today)
        self.assertIsNotNone(a_item)
        assert a_item is not None
        self.assertEqual(a_item["url"], "https://example.org/cp/")
        self.assertEqual(a_item["deadline"], "2026-12-20")
        self.assertEqual(a_item["organizer"], "サンプル食品")

        ke_html = """
        <article>
          <h2>自治体プレゼント</h2>
          <p>キャンペーン名：</p><p>しずおかギフト</p>
          <p>当選賞品＆当選人数：</p><p>特産品 5名様</p>
          <p>応募条件：</p><p>アンケートに回答</p>
          <p>企業名：</p><p>静岡県</p>
          <div class="related">Xキャンペーン</div>
          <a href="https://pref.example.jp/entry">この懸賞に応募する</a>
          <p class="time-limit">2026年12月22日（残り17日）</p>
        </article>
        """
        k_item = scout.parse_kensho_everyday_detail(ke_html, rss_title="RSSタイトル", today=self.today)
        self.assertIsNotNone(k_item)
        assert k_item is not None
        self.assertEqual(k_item["url"], "https://pref.example.jp/entry")
        self.assertEqual(k_item["deadline"], "2026-12-22")

        kenkaku_html = """
        <div id="main">
          <h1>ギフト券プレゼント</h1>
          <dl>
            <dt>賞品</dt><dd>ギフトカード</dd>
            <dt>当選者数</dt><dd>5名</dd>
            <dt>懸賞の主催者</dt><dd>サンプル社</dd>
            <dt>締切</dt><dd>2026年12月28日</dd>
            <dt>応募方法</dt><dd>抽選で当たる</dd>
            <dt>応募の難易度</dt><dd>かんたん</dd>
            <dt>会員登録の有無</dt><dd>会員登録なし</dd>
            <dt>懸賞の応募先</dt><dd><a href="https://sample.co.jp/cp">応募する</a></dd>
          </dl>
          <ul><li>footer</li></ul>
        </div>
        <div>公式Xをフォロー＆リポスト</div>
        """
        kk_item = scout.parse_ken_kaku_detail(kenkaku_html, today=self.today)
        self.assertIsNotNone(kk_item)
        assert kk_item is not None
        self.assertEqual(kk_item["url"], "https://sample.co.jp/cp")
        self.assertEqual(kk_item["deadline"], "2026-12-28")

        kema_reg_html = """
        <article>
          <dl>
            <dt class="pre-present">当選賞品</dt><dd class="pre-dd-present">お茶</dd>
            <dt class="pre-apply">応募方法</dt><dd class="pre-dd-apply">サイト会員IDでログイン後応募</dd>
            <dt class="pre-time">応募締切</dt><dd class="pre-dd-time">2026年12月15日</dd>
            <dt class="pre-company">主催企業</dt><dd class="pre-dd-company">株式会社テスト</dd>
          </dl>
          <div class="btn-01 btn-pre"><a href="https://member.example.jp/event">応募</a></div>
        </article>
        """
        self.assertIsNone(
            scout.parse_ke_ma_detail(kema_reg_html, rss_title="テスト", categories=["オープン懸賞", "ネット懸賞"], today=self.today)
        )

    def test_gemini_json_extraction_and_build_feed_merge(self) -> None:
        resp = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": '```json\n[{"title":"新規クイズ","url":"https://new.example.jp/cp/?utm_source=ai","organizer":"テスト社","prize":"QUOカード","deadline":"2026-12-30","notes":"Webフォーム"}]\n```'
                            }
                        ]
                    }
                }
            ]
        }
        parsed = scout.parse_gemini_candidates(resp)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["url"], "https://new.example.jp/cp/")

        seed = [
            {
                "id": "expired-1",
                "title": "古い懸賞",
                "url": "https://old.example.jp/",
                "deadline": "2026-12-01",
            },
            {
                "id": "seed-keep",
                "title": "維持する懸賞",
                "url": "https://keep.example.jp/entry",
                "deadline": "2026-12-10",
            },
        ]
        dups_and_new = [
            {"title": "重複", "url": "https://keep.example.jp/entry/", "deadline": "2026-12-10", "prize": "新賞品"},
            *parsed,
        ]
        feed = scout.build_feed(
            seed_items=seed,
            candidates=dups_and_new,
            sources_used=["atari-ba"],
            today=self.today,
            skip_verify=True,
        )
        ids = [c["id"] for c in feed["campaigns"]]
        self.assertEqual(len(ids), 2)
        self.assertIn("seed-keep", ids)
        self.assertNotIn("expired-1", ids)
        self.assertEqual(feed["campaigns"][0]["prize"], "新賞品")


import datetime as _datetime
import json as _json
import os as _os
import urllib.error as _urllib_error
from unittest import mock as _mock


class ExpandedScoutTests(unittest.TestCase):
    def test_parse_appare_list_filters_expired_and_non_web(self):
        html_doc = """
        <small><font color="#000080">ID:341299 </font></small>
        <br><small>賞品: <b><a href="search-category.cgi?links=341299">図書カード5000円分</a></b></small>
        <img src="./gif/icon-web.gif">
        <br><small>当選数:<B>5</B>名様 締切:<B>2026/12/31</B></small>
        <br><small>サイト名:ミニクラフト</small>
        <table><tr><td><small><font>紹介文:WEBから簡単応募できます</font></small></td></tr></table>
        <small>［簡単│抽選│WEB応募］</small>

        <small>ID:340000 </small>
        <br><small>賞品: <b><a href="search-category.cgi?links=340000">終了賞品</a></b></small>
        <img src="./gif/icon-web.gif">
        <br><small>締切:<B>2026/01/01</B></small>
        <small>［WEB応募］</small>

        <small>ID:340001 </small>
        <br><small>賞品: <b><a href="search-category.cgi?links=340001">はがき賞品</a></b></small>
        <br><small>締切:<B>2026/12/31</B></small>
        <small>［ハガキ応募］</small>
        """
        ref = _datetime.date(2026, 12, 5)
        items = scout.parse_appare_list(html_doc, today=ref)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["link_id"], "341299")
        self.assertEqual(items[0]["deadline"], "2026-12-31")
        self.assertEqual(items[0]["organizer"], "ミニクラフト")
        self.assertIn("5名様", items[0]["prize"])

    def test_parse_lucky_list_dedupes_and_parses_dot_deadline(self):
        html_doc = """
        <B><a href=rdou.php?oid=35086 target=_blank> 冷凍食品詰め合わせ(30名様)</A></B>
        <a href=rdou.php?oid=35086 target=_blank><img src=page_oubo.gif border=0 alt="応募ページ"></a>
        <td background="c_0.gif"> 提供：<FONT color="red">ニチレイフーズ</font><BR><BR>
        毎月当たる！<br>○Xアカウントをフォローされている方は当選確率UP </td>
        <FONT size=-1>当選人数：30 | <FONT color="red">2027.01.04〆切</font> | クイズ | 抽選</FONT>

        <B><a href=rdou.php?oid=10001 target=_blank> 期限切れ賞品(5名様)</A></B>
        <td background="c_0.gif"> 提供：<FONT color="red">テスト企業</font><BR>終了済</td>
        <FONT size=-1>当選人数：5 | <FONT color="red">2025.12.31〆切</font> | クイズ</FONT>
        """
        ref = _datetime.date(2026, 12, 5)
        items = scout.parse_lucky_list(html_doc, today=ref)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["oid"], "35086")
        self.assertEqual(items[0]["organizer"], "ニチレイフーズ")
        self.assertEqual(items[0]["deadline"], "2027-01-04")
        self.assertIn("当選確率UP", items[0]["description"])

    def test_gemini_free_tier_grounding_and_sns_filtering(self):
        ref = _datetime.date(2026, 12, 5)
        dossiers = [
            {
                "title": "ニチレイフーズ 毎月当たる！キャンペーン",
                "url": "https://www.nichireifoods.co.jp/campaign/form/monthly/",
                "organizer": "ニチレイフーズ",
                "prize": "冷凍食品詰め合わせ（30名様）",
                "deadline": "2027-01-04",
                "excerpt": "公式Xアカウントをフォローすると当選確率UP。Webフォームのみで応募可能。",
                "outgoing_links": ["https://www.nichireifoods.co.jp/campaign/form/monthly/"],
            },
            {
                "title": "新サービス記念クイズキャンペーン",
                "url": "https://prtimes.jp/main/html/rd/p/000000001.000000001.html",
                "excerpt": "クイズに答えて応募フォームから抽選でギフト券をプレゼント",
                "outgoing_links": [
                    "https://tayori.com/form/valid123",
                    "https://tayori.com/form/valid456",
                ],
            },
        ]

        fake_candidates = [
            {
                "title": "ニチレイフーズ 12月度キャンペーン",
                "url": "https://www.nichireifoods.co.jp/campaign/form/monthly/",
                "organizer": "ニチレイフーズ",
                "prize": "冷凍食品詰め合わせ",
                "deadline": "2027-01-04",
                "notes": "Webフォーム完結（任意特典あり）",
            },
            {
                "title": "新サービス記念クイズキャンペーン",
                "url": "https://tayori.com/form/valid123",
                "organizer": "テスト社",
                "prize": "ギフト券",
                "deadline": "2026-12-31",
                "notes": "クイズに答えてWeb応募",
            },
            {
                "title": "創作URLキャンペーン",
                "url": "https://hallucinated.example.com/fake",
                "organizer": "偽社",
                "prize": "景品",
                "deadline": "2026-12-31",
                "notes": "Web応募",
            },
            {
                "title": "必須SNSキャンペーン",
                "url": "https://tayori.com/form/valid456",
                "organizer": "SNS社",
                "prize": "景品",
                "deadline": "2026-12-31",
                "notes": "公式Xをフォロー＆リポストで応募",
            },
        ]

        fake_resp_body = _json.dumps(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": _json.dumps(fake_candidates, ensure_ascii=False)}]
                        }
                    }
                ]
            }
        ).encode("utf-8")

        captured_payloads = []

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return fake_resp_body

        def _fake_urlopen(req, timeout=30.0):
            captured_payloads.append(_json.loads(req.data.decode("utf-8")))
            return _FakeResp()

        with _mock.patch.dict(_os.environ, {"GEMINI_API_KEY": "test-free-key"}, clear=False):
            with _mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                out = scout.collect_via_gemini_free_tier(ref, dossiers)

        self.assertEqual(len(captured_payloads), 1)
        self.assertNotIn("tools", captured_payloads[0])
        self.assertEqual(
            captured_payloads[0]["generationConfig"]["responseMimeType"],
            "application/json",
        )
        urls = [c["url"] for c in out]
        self.assertEqual(
            urls,
            [
                "https://www.nichireifoods.co.jp/campaign/form/monthly/",
                "https://tayori.com/form/valid123",
            ],
        )
        self.assertTrue(all(c["source"] == "gemini-free" for c in out))

    def test_collect_via_gemini_grounding_429_single_shot(self):
        ref = _datetime.date(2026, 12, 5)
        calls = []

        def _raise_429(req, timeout=30.0):
            calls.append(req.full_url)
            raise _urllib_error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)

        with _mock.patch.dict(_os.environ, {"GEMINI_API_KEY": "test-free-key"}, clear=False):
            with _mock.patch("urllib.request.urlopen", side_effect=_raise_429):
                out = scout.collect_via_gemini(ref)

        self.assertEqual(out, [])
        self.assertEqual(len(calls), 1)

    def test_collect_appare_routes_optional_sns_bonus_to_ai_dossiers(self):
        ref = _datetime.date(2026, 12, 5)
        html_doc = """
        ID:50001
        <a href="search-category.cgi?links=50001">抽選でギフト券</a>
        <img src="./gif/icon-web.gif">
        締切:<B>2026/12/31</B>
        サイト名:テスト社
        紹介文:公式Xアカウントをフォローで当選確率UP！Webフォームから誰でも応募可</font>
        ［WEB応募］
        """
        ai_dossiers = []

        def _fake_fetch(url, max_bytes=250_000, timeout=10.0, retries=1):
            if "mode=1kantan" in url:
                return 200, url, html_doc
            if "links=50001" in url:
                return 200, "https://campaign.example.jp/present", "<html></html>"
            return 200, url, ""

        with _mock.patch.object(scout, "_fetch_http", side_effect=_fake_fetch):
            with _mock.patch("time.sleep"):
                out = scout.collect_appare(ref, limit=5, ai_dossiers=ai_dossiers)

        self.assertEqual(out, [])
        self.assertEqual(len(ai_dossiers), 1)
        self.assertEqual(ai_dossiers[0]["url"], "https://campaign.example.jp/present")
        self.assertEqual(ai_dossiers[0]["source"], "appare-review")

    def test_collect_press_dossiers_extracts_outgoing_links(self):
        ref = _datetime.date(2026, 12, 5)
        rdf_doc = """<?xml version="1.0" encoding="UTF-8" ?>
        <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/">
          <item>
            <title>クイズに答えてギフト券プレゼントキャンペーン</title>
            <link>https://prtimes.jp/main/html/rd/p/000000001.000000001.html</link>
            <description>クイズ応募で景品が当たる</description>
          </item>
        </rdf:RDF>
        """
        article_html = """
        <main>
          <p>クイズに答えてWeb応募フォームから応募できます。</p>
          <a href="https://x.com/example">X</a>
          <a href="https://www.lucky.jp/rdou.php?oid=1">Portal</a>
          <a href="https://tayori.com/form/press123">応募フォーム</a>
        </main>
        """

        def _fake_fetch(url, max_bytes=250_000, timeout=10.0, retries=1):
            if "prtimes.jp/index.rdf" in url:
                return 200, url, rdf_doc
            if "prtimes.jp/main/html" in url:
                return 200, url, article_html
            return 200, url, "<rss><channel></channel></rss>"

        with _mock.patch.object(scout, "_fetch_http", side_effect=_fake_fetch):
            with _mock.patch("time.sleep"):
                dossiers = scout.collect_press_dossiers(ref, limit=5)

        self.assertEqual(len(dossiers), 1)
        self.assertEqual(dossiers[0]["outgoing_links"], ["https://tayori.com/form/press123"])

    def test_sns_and_hybrid_channel_filtering_and_parsers(self):
        ref = _datetime.date(2026, 12, 5)
        ok_x, ch_x, _ = scout.is_eligible_sns_or_hybrid_campaign(
            "公式Xキャンペーン", "https://x.com/brand/status/12345", "フォロー＆リポスト", deadline="2026-12-30", today=ref
        )
        self.assertTrue(ok_x)
        self.assertEqual(ch_x, "x")

        ok_ig, ch_ig, _ = scout.is_eligible_sns_or_hybrid_campaign(
            "インスタキャンペーン", "https://www.instagram.com/p/C123abc/", "Webフォーム誘導あり", deadline="2026-12-30", today=ref
        )
        self.assertTrue(ok_ig)
        self.assertEqual(ch_ig, "instagram")

        ok_web_ig, ch_web_ig, _ = scout.is_eligible_sns_or_hybrid_campaign(
            "インスタフォローで抽選", "https://brand.example.jp/insta-cp", "公式InstagramをフォローしてWeb応募", source_hint="instagram", today=ref
        )
        self.assertTrue(ok_web_ig)
        self.assertEqual(ch_web_ig, "web_insta")

        for bad_title, bad_url, bad_desc in [
            ("トップURLのみ", "https://x.com/", "フォロー"),
            ("LINE限定", "https://brand.example.jp/line", "LINE友だち追加で応募"),
            ("レシート応募", "https://x.com/brand/status/99", "レシート撮影"),
            ("アフィリエイト", "https://px.a8.net/svt/ejp", "フォロー"),
        ]:
            ok_bad, _, _ = scout.is_eligible_sns_or_hybrid_campaign(bad_title, bad_url, bad_desc, today=ref)
            self.assertFalse(ok_bad, f"Should reject {bad_title}")

        # Portal parsers with allow_sns=True
        atari_sns_html = """
        <main>
          <h1>公式Xリポスト祭り</h1>
          <div>サンプル飲料</div>
          <div>締切</div><div>12月29日 (火)</div>
          <div>X</div>
          <div>賞品</div><div>QUOカード 1000円</div>
          <div>応募条件</div><div>公式Xをフォロー＆リポスト</div>
          <a href="https://x.com/sample/status/987654">詳細を確認する</a>
          応募ページは主催企業の外部サイトへ移動します
        </main>
        """
        parsed_a = scout.parse_atari_ba_detail(atari_sns_html, today=ref, allow_sns=True)
        self.assertIsNotNone(parsed_a)
        assert parsed_a is not None
        self.assertEqual(parsed_a["channel"], "x")
        self.assertEqual(parsed_a["url"], "https://x.com/sample/status/987654")

        ke_ig_web_html = """
        <article>
          <h2>インスタ限定Web応募</h2>
          <p>企業名：</p><p>美容コスメ社</p>
          <a href="https://cosme.example.jp/form/">この懸賞に応募する</a>
          <p class="time-limit">2026年12月25日</p>
        </article>
        """
        parsed_e = scout.parse_kensho_everyday_detail(
            ke_ig_web_html, rss_title="コスメ社キャンペーン", today=ref, allow_sns=True, source_hint="instagram"
        )
        self.assertIsNotNone(parsed_e)
        assert parsed_e is not None
        self.assertEqual(parsed_e["channel"], "web_insta")

        # verify_campaign_url validates direct X/Instagram links cleanly and rejects bare domain root
        v_ok = scout.verify_campaign_url({"title": "X", "url": "https://x.com/brand/status/1", "channel": "x"})
        self.assertIsNotNone(v_ok)
        self.assertEqual(v_ok["channel"], "x")
        self.assertIsNone(scout.verify_campaign_url({"title": "X root", "url": "https://x.com/", "channel": "x"}))

        # build_feed preserves channel and balances Web + SNS slots under max_items
        web_cands = [
            {"title": f"Web {i}", "url": f"https://web{i}.example.jp/cp", "deadline": "2026-12-20", "channel": "web"}
            for i in range(8)
        ]
        sns_cands = [
            {"title": f"SNS {i}", "url": f"https://x.com/user/status/{100 + i}", "deadline": "2026-12-10", "channel": "x"}
            for i in range(8)
        ]
        feed = scout.build_feed([], sns_cands + web_cands, ["test"], today=ref, max_items=9, skip_verify=True)
        chs = [c["channel"] for c in feed["campaigns"]]
        self.assertEqual(len(chs), 9)
        self.assertEqual(chs.count("web"), 6)
        self.assertEqual(chs.count("x"), 3)


if __name__ == "__main__":
    unittest.main()
