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


if __name__ == "__main__":
    unittest.main()
