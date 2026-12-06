# Open & SNS Sweepstakes Auto-Scout Feed

**懸賞オートフィル (Kensho Autofill)** 向けに、現在開催中の「**Webフォーム完結のオープン懸賞**」および「**X（旧Twitter）・Instagram 懸賞（Web誘導型含む）**」を毎日自動探索して `feed/campaigns.json` を更新する GitHub Actions リポジトリです。

> 個人情報（氏名・住所等）は一切保存しません。公開されているキャンペーンURL・応募チャネル（`web` / `web_x` / `web_insta` / `x` / `instagram`）と基本情報のみを含みます。

## 自動実行スケジュールと手動実行

- **自動実行**: 毎日 **朝 07:00（日本時間 / 22:00 UTC）** に `.github/workflows/scout.yml` が実行されます。
- **手動実行**: GitHub リポジトリ上部の **Actions** タブ → **Scout Open Sweepstakes** → **Run workflow** からいつでも即時更新できます。

## APIキーなしで動く仕組み ＋ Gemini AI 検索の追加（任意）

1. **標準モード（APIキー不要）**
   - `atari-ba.com`・`kensho-everyday.com`・`ken-kaku.com`・`ke-ma.net`・`appare.com`・`lucky.jp` の公開情報（Webオープン懸賞および X/Instagram カテゴリ・Web誘導型を含む）を巡回し、レシート必須のクローズド懸賞・会員登録必須・締切切れを除外した上で `feed/campaigns.json` を更新します。
2. **Gemini AI 抽出・仕分けモード（任意・無料枠 `gemini-3.5-flash-lite` 対応）**
   - GitHub リポジトリの **Settings → Secrets and variables → Actions → New repository secret** で `GEMINI_API_KEY` を設定すると、無料枠でも動作する通常 JSON 抽出モード（既定: `gemini-3.5-flash-lite`）で PR TIMES / Google News RSS / 任意SNS条件を含む要精査案件から Web オープン懸賞を抽出・仕分けします（入力データ内の実在 URL のみ採用）。
   - 有料枠で Google Search Grounding が利用可能な場合は追加 Web 検索プローブも実行します（無料枠で Search Grounding が HTTP 429 になる場合は静かにスキップし、エラー終了しません）。
