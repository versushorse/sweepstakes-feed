# Open Sweepstakes Auto-Scout Feed

**フォーム自動入力ヘルパー (Form Autofill Helper)** 向けに、現在開催中の「**商品購入不要・会員登録不要・Webフォーム完結のオープン懸賞**」を毎日自動探索して `feed/campaigns.json` を更新する GitHub Actions リポジトリです。

> 個人情報（氏名・住所等）は一切保存しません。公開されているキャンペーンURLと基本情報のみを含みます。

## 自動実行スケジュールと手動実行

- **自動実行**: 毎日 **朝 07:00（日本時間 / 22:00 UTC）** に `.github/workflows/scout.yml` が実行されます。
- **手動実行**: GitHub リポジトリ上部の **Actions** タブ → **Scout Open Sweepstakes** → **Run workflow** からいつでも即時更新できます。

## APIキーなしで動く仕組み ＋ Gemini AI 検索の追加（任意）

1. **標準モード（APIキー不要）**
   - `atari-ba.com`・`kensho-everyday.com`・`ken-kaku.com`・`ke-ma.net` の公開情報を巡回し、SNS限定（X/Instagram/LINE）・レシート必須のクローズド懸賞・会員登録必須・締切切れを除外した上で、応募先ページが生きているか確認して `feed/campaigns.json` を更新します。
2. **Gemini AI 検索モード（任意・高精度追加探索）**
   - GitHub リポジトリの **Settings → Secrets and variables → Actions → New repository secret** で `GEMINI_API_KEY` を設定すると、Google Search Grounding 付きで最新のWebオープン懸賞も横断検索して追記します。
