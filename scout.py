"""Automated scout for active Japanese open Web-form sweepstakes.

Works out-of-the-box with zero API keys by politely reading public RSS feeds
and open-sweepstakes summary pages, and optionally enables Gemini Google Search
Grounding when ``GEMINI_API_KEY`` is configured in the environment.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import html
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


JST = datetime.timezone(datetime.timedelta(hours=9))
USER_AGENT = "FormAutofillHelperScout/1.0 (+https://github.com/versushorse/sweepstakes-feed)"
REQUEST_TIMEOUT = 10.0
FETCH_SLEEP_SECONDS = 0.3
MAX_FETCH_BYTES = 250_000
MAX_FEED_ITEMS = 120

_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")

_TRACKING_PARAM_EXACT = {
    "_gl",
    "_ga",
    "_gcl_au",
    "_gid",
    "fbclid",
    "gclid",
    "yclid",
    "mc_cid",
    "mc_eid",
}

_BLOCKED_HOSTS = {
    "x.com",
    "twitter.com",
    "instagram.com",
    "line.me",
    "lin.ee",
    "liff.line.me",
    "tiktok.com",
    "facebook.com",
    "fb.com",
    "youtube.com",
    "youtu.be",
    "apps.apple.com",
    "play.google.com",
    "amazon.co.jp",
    "amzn.to",
    "rakuten.co.jp",
    "a8.net",
    "px.a8.net",
    "afi-b.com",
    "t.afi-b.com",
    "felmat.net",
    "t.felmat.net",
    "valuecommerce.com",
    "moshimo.com",
    "accesstrade.net",
    "linkshare.com",
    "rentra-list.com",
    "rentracks.jp",
    "link-a.net",
    "j-a-net.jp",
    "h.accesstrade.net",
    "atari-ba.com",
    "appare.com",
    "ke-ma.net",
    "kensho-everyday.com",
    "ken-kaku.com",
    "lucky.jp",
}

_SNS_DIRECT_HOSTS = {"x.com", "twitter.com", "instagram.com"}
_NON_X_INSTA_SNS_HOSTS = {
    "line.me",
    "lin.ee",
    "liff.line.me",
    "tiktok.com",
    "facebook.com",
    "fb.com",
    "youtube.com",
    "youtu.be",
}
_AFFILIATE_PORTAL_HOSTS = _BLOCKED_HOSTS - _SNS_DIRECT_HOSTS

_CLOSED_PURCHASE_KEYWORDS = (
    "クローズド",
    "レシート",
    "お買い上げ",
    "対象商品",
    "バーコード",
    "応募マーク",
    "応募券",
    "応募シール",
    "シリアルナンバー",
    "シリアルコード",
    "購入証明",
    "購入必要",
    "店舗限定",
)

_SNS_ONLY_KEYWORDS = (
    "SNS懸賞",
    "X懸賞",
    "X応募",
    "Instagram懸賞",
    "LINE懸賞",
    "フォロー＆リポスト",
    "フォロー&リポスト",
    "フォロー＆RT",
    "フォロー&RT",
    "リポストして",
    "引用リポスト",
    "公式Xをフォロー",
    "公式Xアカウントをフォロー",
    "Instagramで応募",
    "LINEで応募",
    "LINE友だち",
    "TikTok",
)

_REGISTRATION_APP_KEYWORDS = (
    "会員登録あり",
    "会員登録必須",
    "会員登録（無料）",
    "会員登録して応募",
    "会員登録が必要",
    "会員登録をし",
    "無料会員登録",
    "会員ID",
    "メンバーズ限定",
    "ログイン後",
    "ログインして",
    "会員限定",
    "アプリ限定",
    "アプリから応募",
    "アプリ懸賞",
)

_POSTCARD_ONLY_KEYWORDS = (
    "ハガキのみ",
    "はがきのみ",
    "ハガキ専用",
    "はがき専用",
    "ハガキ応募限定",
    "ハガキに",
    "はがきに",
    "郵便ハガキ",
    "郵便はがき",
    "ハガキで応募",
    "はがきで応募",
)

_CONTEST_KEYWORDS = (
    "写真投稿",
    "動画投稿",
    "フォトコンテスト",
    "作品を投稿",
    "作品募集",
    "イラスト募集",
    "川柳",
    "俳句",
)

_PAGE_CLOSED_SIGNATURES = (
    "このキャンペーンは終了しました",
    "本キャンペーンは終了しました",
    "キャンペーンは終了いたしました",
    "応募受付は終了",
    "受付を終了いたしました",
    "応募期間は終了",
    "応募を締め切りました",
    "404 not found",
    "ページが見つかりません",
)

_STANDALONE_FORM_HOSTS = (
    "form.run/@",
    "form.ja-group.or.jp/",
    "form.kintoneapp.com/public/",
    "docs.google.com/forms/d/e/",
)


def today_jst() -> datetime.date:
    """Return current calendar date in JST (UTC+9)."""
    return datetime.datetime.now(JST).date()


def clean_url(url: str) -> str:
    """Trim URL and remove tracking query parameters while keeping core query args."""
    raw = html.unescape((url or "").strip())
    if not raw:
        return ""
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return raw
    if not parsed.query:
        return urllib.parse.urlunparse(parsed)

    kept_params: list[tuple[str, str]] = []
    for key, val in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
        kl = key.lower()
        if kl in _TRACKING_PARAM_EXACT or kl.startswith("utm_") or kl.startswith("_gl"):
            continue
        kept_params.append((key, val))

    new_query = urllib.parse.urlencode(kept_params, doseq=True)
    return urllib.parse.urlunparse(
        (parsed.scheme, parsed.netloc, parsed.path, parsed.params, new_query, parsed.fragment)
    )


def canonical_url_key(url: str) -> str:
    """Normalize URL key for cross-source deduplication."""
    return clean_url(url).strip().rstrip("/")


def make_stable_id(url: str) -> str:
    """Derive a deterministic short campaign ID from a canonical URL."""
    key = canonical_url_key(url) or url.strip()
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]
    return f"auto-{digest}"


def _host_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def _strip_html(fragment: str, keep_newlines: bool = False) -> str:
    no_scripts = re.sub(r"<script.*?</script>|<style.*?</style>", " ", fragment, flags=re.S | re.I)
    if keep_newlines:
        no_scripts = re.sub(r"</?(?:br|p|div|li|tr|dt|dd|h[1-6])[^>]*>", "\n", no_scripts, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", no_scripts))
    if keep_newlines:
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
        return "\n".join(ln for ln in lines if ln)
    return re.sub(r"\s+", " ", text).strip()


def _normalize_digits(text: str) -> str:
    return (text or "").translate(_FULLWIDTH_DIGITS)


def parse_japanese_deadline(text: str, today: datetime.date | None = None) -> str:
    """Extract closing deadline (YYYY-MM-DD) from Japanese date text."""
    ref = today or today_jst()
    norm = _normalize_digits(text)

    # Full YYYY-M-D dates (if a range exists like '2026年12月1日〜2026年12月18日', take the last date)
    full_matches = re.findall(r"(20\d{2})\s*[年/\-\.]\s*(\d{1,2})\s*[月/\-\.]\s*(\d{1,2})\s*日?", norm)
    for y_s, m_s, d_s in reversed(full_matches):
        try:
            dt = datetime.date(int(y_s), int(m_s), int(d_s))
            return dt.isoformat()
        except ValueError:
            continue

    # M月D日 without year (again prefer closing/last date if range like 12月1日〜12月20日)
    md_matches = re.findall(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日", norm)
    for m_s, d_s in reversed(md_matches):
        m_int, d_int = int(m_s), int(d_s)
        year = ref.year
        try:
            cand = datetime.date(year, m_int, d_int)
        except ValueError:
            try:
                cand = datetime.date(year + 1, m_int, d_int)
                return cand.isoformat()
            except ValueError:
                continue
        if (ref - cand).days > 45:
            try:
                cand = datetime.date(year + 1, m_int, d_int)
            except ValueError:
                continue
        return cand.isoformat()

    return ""


def is_expired(deadline: str, today: datetime.date | None = None) -> bool:
    """Return True if YYYY-MM-DD deadline is strictly before today."""
    cleaned = (deadline or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned):
        return False
    ref = today or today_jst()
    try:
        dl = datetime.date.fromisoformat(cleaned)
    except ValueError:
        return False
    return dl < ref


def is_eligible_open_web_campaign(
    title: str,
    url: str,
    description: str,
    categories: list[str] | None = None,
    deadline: str = "",
    today: datetime.date | None = None,
) -> tuple[bool, str]:
    """Check whether a candidate meets open, purchase-free Web-form sweepstakes rules."""
    ref = today or today_jst()
    cleaned_url = clean_url(url)
    parsed = urllib.parse.urlparse(cleaned_url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return False, "無効なURL形式"

    host = parsed.netloc.lower().split(":")[0]
    for blocked in _BLOCKED_HOSTS:
        if _host_matches(host, blocked):
            return False, f"対象外ホスト ({host})"

    if deadline and is_expired(deadline, ref):
        return False, f"締切切れ ({deadline})"

    cat_list = [c.strip() for c in (categories or []) if c and c.strip()]
    cat_str = " ".join(cat_list)
    combined = _normalize_digits(f"{title} {description} {cat_str}")

    for kw in _CLOSED_PURCHASE_KEYWORDS:
        if kw in combined:
            return False, f"クローズド・購入条件 ({kw})"

    for kw in _SNS_ONLY_KEYWORDS:
        if kw in combined:
            return False, f"SNS応募除外 ({kw})"

    # Extra guard for RSS categories explicitly marking SNS
    if any(
        c in {"SNS懸賞", "SNS応募の懸賞", "X懸賞", "X（Twitter）で応募", "Instagram懸賞", "LINE懸賞"}
        for c in cat_list
    ):
        return False, "SNSカテゴリ除外"

    for kw in _REGISTRATION_APP_KEYWORDS:
        if kw in combined:
            return False, f"会員登録/アプリ限定除外 ({kw})"

    for kw in _POSTCARD_ONLY_KEYWORDS:
        if kw in combined:
            return False, f"ハガキ限定除外 ({kw})"

    for kw in _CONTEST_KEYWORDS:
        if kw in combined:
            return False, f"投稿コンテスト除外 ({kw})"

    if not (title or "").strip():
        return False, "タイトル空"

    return True, ""


_VALID_CHANNELS = {"web", "web_x", "web_insta", "x", "instagram"}


def infer_channel(
    url: str,
    title: str = "",
    notes: str = "",
    source_hint: str = "",
    explicit_channel: str = "",
) -> str:
    """Classify campaign channel as one of: web, web_x, web_insta, x, instagram."""
    exp = (explicit_channel or "").strip().lower()
    if exp in _VALID_CHANNELS:
        return exp

    parsed = urllib.parse.urlparse(clean_url(url))
    host = parsed.netloc.lower().split(":")[0]
    if _host_matches(host, "x.com") or _host_matches(host, "twitter.com"):
        return "x"
    if _host_matches(host, "instagram.com"):
        return "instagram"

    hint = (source_hint or "").strip().lower()
    if hint == "instagram":
        return "web_insta"
    if hint == "x":
        return "web_x"

    text = _normalize_digits(f"{title} {notes}").lower()
    if "instagram" in text or "インスタ" in text:
        return "web_insta" if ("sns" in text or "フォロー" in text or "応募方法:" in text) else "web"
    if any(kw in text for kw in ("x懸賞", "xキャンペーン", "twitter", "リポスト", "公式x")):
        return "web_x" if ("sns" in text or "フォロー" in text or "応募方法:" in text) else "web"
    return "web"


def is_eligible_sns_or_hybrid_campaign(
    title: str,
    url: str,
    description: str,
    categories: list[str] | None = None,
    deadline: str = "",
    today: datetime.date | None = None,
    source_hint: str = "",
) -> tuple[bool, str, str]:
    """Validate X, Instagram, or SNS-linked Web campaigns without allowing purchase/affiliate/LINE-only items."""
    ref = today or today_jst()
    cleaned_url = clean_url(url)
    parsed = urllib.parse.urlparse(cleaned_url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return False, "", "無効なURL形式"
    if not (title or "").strip():
        return False, "", "タイトル空"

    host = parsed.netloc.lower().split(":")[0]
    for blocked in _AFFILIATE_PORTAL_HOSTS:
        if _host_matches(host, blocked):
            return False, "", f"対象外ホスト ({host})"

    if any(_host_matches(host, s) for s in _SNS_DIRECT_HOSTS) and not parsed.path.strip("/"):
        return False, "", "SNSトップURL除外"

    if deadline and is_expired(deadline, ref):
        return False, "", f"締切切れ ({deadline})"

    cat_list = [c.strip() for c in (categories or []) if c and c.strip()]
    combined = _normalize_digits(f"{title} {description} {' '.join(cat_list)}")
    combined_low = combined.lower()

    for kw in _CLOSED_PURCHASE_KEYWORDS:
        if kw in combined:
            return False, "", f"クローズド・購入条件 ({kw})"
    for kw in _REGISTRATION_APP_KEYWORDS:
        if kw in combined:
            return False, "", f"会員登録/アプリ限定除外 ({kw})"
    for kw in _POSTCARD_ONLY_KEYWORDS:
        if kw in combined:
            return False, "", f"ハガキ限定除外 ({kw})"
    for kw in _CONTEST_KEYWORDS:
        if kw in combined:
            return False, "", f"投稿コンテスト除外 ({kw})"

    line_only = any(kw in combined for kw in ("LINE懸賞", "LINEで応募", "LINE友だち", "TikTok"))
    mentions_xi = any(
        k in combined_low for k in ("instagram", "インスタ", "twitter", "リポスト", "x懸賞", "x応募", "公式x")
    )
    if line_only and not any(_host_matches(host, s) for s in _SNS_DIRECT_HOSTS) and not mentions_xi:
        return False, "", "LINE/TikTok限定除外"

    if _host_matches(host, "x.com") or _host_matches(host, "twitter.com"):
        return True, "x", ""
    if _host_matches(host, "instagram.com"):
        return True, "instagram", ""

    hint = (source_hint or "").strip().lower()
    if hint == "instagram" or "instagram" in combined_low or "インスタ" in combined_low:
        return True, "web_insta", ""
    if hint == "x" or any(
        k in combined_low for k in ("twitter", "x懸賞", "xキャンペーン", "リポスト", "公式x")
    ):
        return True, "web_x", ""
    return True, "web", ""


def _decode_bytes(raw: bytes, header_charset: str = "") -> str:
    candidates: list[str] = []
    if header_charset:
        candidates.append(header_charset)
    head_ascii = raw[:2048].decode("ascii", errors="ignore")
    m_meta = re.search(r"charset\s*=\s*[\"']?([a-zA-Z0-9_-]+)", head_ascii, re.I)
    if m_meta:
        candidates.append(m_meta.group(1))
    m_xml = re.search(r"encoding\s*=\s*[\"']([a-zA-Z0-9_-]+)[\"']", head_ascii, re.I)
    if m_xml:
        candidates.append(m_xml.group(1))

    for enc in candidates + ["utf-8", "cp932", "euc-jp"]:
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def _fetch_http(
    url: str,
    max_bytes: int = MAX_FETCH_BYTES,
    timeout: float = REQUEST_TIMEOUT,
    retries: int = 1,
) -> tuple[int, str, str]:
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read(max_bytes)
                ct = resp.headers.get("Content-Type", "")
                m_cs = re.search(r"charset=([^\s;]+)", ct, re.I)
                cs = m_cs.group(1).strip('"\'') if m_cs else ""
                text = _decode_bytes(raw, cs)
                return resp.status, resp.geturl(), text
        except Exception as exc:
            last_exc = exc
            code = getattr(exc, "code", None)
            if code is not None and code not in {429, 500, 502, 503, 504}:
                raise
            if attempt < retries:
                time.sleep(1.2)
                continue
            raise
    raise last_exc  # pragma: no cover


# ---------------------------------------------------------------------------
# Portal Parsers & Collectors (No API Key Required)
# ---------------------------------------------------------------------------

def parse_atari_ba_list(html_text: str) -> list[str]:
    links = re.findall(r'href=["\'](/campaign/[a-f0-9-]+)["\']', html_text, re.I)
    return list(dict.fromkeys(links))


def parse_atari_ba_detail(
    html_text: str,
    today: datetime.date | None = None,
    allow_sns: bool = False,
) -> dict[str, Any] | None:
    ref = today or today_jst()
    main_m = re.search(r"<main[^>]*>(.*?)</main>", html_text, re.S | re.I)
    block = main_m.group(1) if main_m else html_text

    # Trim related recommendations below main CTA block
    end_idx = block.find("応募ページは主催企業の外部サイトへ移動します")
    if end_idx != -1:
        block = block[:end_idx + 200]

    # Official URL from CTA anchor before trimming
    url = ""
    m_btn = re.search(r'<a[^>]+href=["\'](https?://(?!atari-ba\.com)[^"\']+)["\'][^>]*>[^<]*詳細を確認する', block, re.S)
    if m_btn:
        url = clean_url(m_btn.group(1))
    excluded = _AFFILIATE_PORTAL_HOSTS if allow_sns else _BLOCKED_HOSTS
    if not url:
        for cand_url in re.findall(r'href=["\'](https?://(?!atari-ba\.com)[^"\']+)["\']', block):
            cu = clean_url(cand_url)
            host = urllib.parse.urlparse(cu).netloc.lower().split(":")[0]
            if not any(_host_matches(host, b) for b in excluded):
                url = cu
                break

    if not url:
        return None

    lines = [ln for ln in _strip_html(block, keep_newlines=True).splitlines() if ln]
    # Remove JSON-LD line if captured
    lines = [ln for ln in lines if not ln.startswith("{")]

    h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", block, re.S | re.I)
    title = _strip_html(h1_m.group(1)) if h1_m else ""
    if not title:
        t_m = re.search(r"<title>(.*?)</title>", html_text, re.S | re.I)
        if t_m:
            title = _strip_html(t_m.group(1)).split("|")[0].strip()

    organizer = ""
    deadline = ""
    prize = ""
    winners = ""
    condition = ""
    points = ""
    methods: list[str] = []

    for idx, ln in enumerate(lines):
        if title and ln == title and idx + 1 < len(lines) and not organizer:
            nxt = lines[idx + 1]
            if nxt not in {"締切", "賞品", "Web"} and len(nxt) <= 50:
                organizer = nxt
        elif ln == "締切" and idx + 1 < len(lines) and not deadline:
            dl_parts = " ".join(lines[idx + 1 : idx + 3])
            deadline = parse_japanese_deadline(dl_parts, ref)
        elif ln == "賞品" and idx + 1 < len(lines) and not prize:
            prize = lines[idx + 1]
        elif ln == "当選人数" and idx + 1 < len(lines) and not winners:
            parts = []
            for p in lines[idx + 1 : idx + 3]:
                if p in {"応募条件", "見落としやすいポイント", "詳細を確認する"}:
                    break
                parts.append(p)
            winners = "".join(parts)
        elif ln == "応募条件" and idx + 1 < len(lines) and not condition:
            condition = lines[idx + 1]
        elif ln == "見落としやすいポイント" and idx + 1 < len(lines) and not points:
            points = lines[idx + 1]
        elif not condition and not prize:
            for tok in ln.split():
                if tok in {"Web", "X", "Instagram", "LINE", "ハガキ", "アプリ"} and tok not in methods:
                    methods.append(tok)

    if allow_sns:
        if not any(m in {"Web", "X", "Instagram"} for m in methods):
            return None
        if any(m in {"LINE", "ハガキ", "アプリ"} for m in methods) and not any(
            m in {"Web", "X", "Instagram"} for m in methods
        ):
            return None
    else:
        if "Web" not in methods:
            return None
        if any(m in {"X", "Instagram", "LINE", "ハガキ", "アプリ"} for m in methods) and len(methods) == 1:
            return None

    prize_full = f"{prize}（{winners}）" if (prize and winners and winners not in prize) else (prize or winners)
    desc_parts = [p for p in [f"応募方法: {'/'.join(methods)}", condition, points] if p]
    description = " / ".join(desc_parts)

    if allow_sns:
        hint = "instagram" if "Instagram" in methods else ("x" if "X" in methods else "")
        ok, channel, _ = is_eligible_sns_or_hybrid_campaign(
            title, url, description, deadline=deadline, today=ref, source_hint=hint
        )
        if not ok:
            return None
    else:
        ok, _ = is_eligible_open_web_campaign(title, url, description, deadline=deadline, today=ref)
        if not ok:
            return None
        channel = "web"

    return {
        "title": title,
        "url": url,
        "organizer": organizer,
        "prize": prize_full,
        "deadline": deadline,
        "notes": description,
        "channel": channel,
        "source": "atari-ba-sns" if allow_sns else "atari-ba",
    }


def collect_atari_ba(today: datetime.date, limit: int = 12) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    seen_paths: list[str] = []
    for list_url in ("https://atari-ba.com/list/open", "https://atari-ba.com/list/web"):
        try:
            _, _, body = _fetch_http(list_url)
            for rel in parse_atari_ba_list(body):
                if rel not in seen_paths:
                    seen_paths.append(rel)
        except Exception:
            continue

    fetched = 0
    for rel in seen_paths:
        if fetched >= limit:
            break
        fetched += 1
        time.sleep(FETCH_SLEEP_SECONDS)
        try:
            _, _, det = _fetch_http(f"https://atari-ba.com{rel}")
            item = parse_atari_ba_detail(det, today=today)
            if item is not None:
                results.append(item)
        except Exception:
            continue
    return results


def collect_atari_ba_sns(today: datetime.date, limit: int = 10) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    try:
        _, _, body = _fetch_http("https://atari-ba.com/list/sns")
        seen_paths = parse_atari_ba_list(body)
    except Exception:
        return results

    fetched = 0
    for rel in seen_paths:
        if fetched >= limit:
            break
        fetched += 1
        time.sleep(FETCH_SLEEP_SECONDS)
        try:
            _, _, det = _fetch_http(f"https://atari-ba.com{rel}")
            item = parse_atari_ba_detail(det, today=today, allow_sns=True)
            if item is not None:
                results.append(item)
        except Exception:
            continue
    return results


def parse_kensho_everyday_rss(xml_text: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return items

    for node in root.findall(".//item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        cats = [(c.text or "").strip() for c in node.findall("category") if (c.text or "").strip()]
        if title and link:
            items.append({"title": title, "link": link, "categories": cats})
    return items


def parse_kensho_everyday_detail(
    html_text: str,
    rss_title: str = "",
    today: datetime.date | None = None,
    allow_sns: bool = False,
    source_hint: str = "",
) -> dict[str, Any] | None:
    ref = today or today_jst()

    m_btn = re.search(r'<a[^>]+href=["\'](https?://[^"\']+)["\'][^>]*>この懸賞に応募する</a>', html_text, re.I)
    if not m_btn:
        return None
    url = clean_url(m_btn.group(1))

    m_art = re.search(r"<article[^>]*>(.*?)</article>", html_text, re.S | re.I)
    art = m_art.group(1) if m_art else html_text
    lines = _strip_html(art, keep_newlines=True).splitlines()

    def _read_field(label_prefix: str) -> str:
        for idx, ln in enumerate(lines):
            if ln.startswith(label_prefix):
                inline = ln[len(label_prefix) :].strip()
                if inline:
                    return inline
                if idx + 1 < len(lines):
                    return lines[idx + 1]
        return ""

    campaign_name = _read_field("キャンペーン名：") or rss_title
    prize = _read_field("当選賞品＆当選人数：")
    condition = _read_field("応募条件：")
    organizer = _read_field("企業名：")

    deadline = ""
    m_limit = re.search(r'class=["\']time-limit["\'][^>]*>(.*?)</p>', html_text, re.S | re.I)
    if m_limit:
        deadline = parse_japanese_deadline(_strip_html(m_limit.group(1)), ref)

    title = campaign_name if campaign_name and campaign_name != rss_title else rss_title
    if organizer and organizer not in title and campaign_name and campaign_name != rss_title:
        title = f"{organizer} {campaign_name}"

    notes = condition or "Web応募フォーム"
    if allow_sns:
        ok, channel, _ = is_eligible_sns_or_hybrid_campaign(
            title, url, f"{rss_title} {notes}", deadline=deadline, today=ref, source_hint=source_hint
        )
        if not ok:
            return None
    else:
        ok, _ = is_eligible_open_web_campaign(title, url, f"{rss_title} {notes}", deadline=deadline, today=ref)
        if not ok:
            return None
        channel = "web"

    return {
        "title": title,
        "url": url,
        "organizer": organizer,
        "prize": prize,
        "deadline": deadline,
        "notes": notes,
        "channel": channel,
        "source": "kensho-everyday-sns" if allow_sns else "kensho-everyday",
    }


def collect_kensho_everyday(today: datetime.date, limit: int = 12) -> list[dict[str, Any]]:
    feed_urls = [
        "https://kensho-everyday.com/archives/category/%E6%87%B8%E8%B3%9E%E6%83%85%E5%A0%B1/%E5%BF%9C%E5%8B%9F%E6%96%B9%E6%B3%95/%E3%82%AA%E3%83%BC%E3%83%97%E3%83%B3%E6%87%B8%E8%B3%9E/feed/",
        "https://kensho-everyday.com/archives/category/%E6%87%B8%E8%B3%9E%E6%83%85%E5%A0%B1/%E5%BF%9C%E5%8B%9F%E6%96%B9%E6%B3%95/%E3%83%8D%E3%83%83%E3%83%88%E6%87%B8%E8%B3%9E/feed/",
    ]
    results: list[dict[str, Any]] = []
    feed_lists: list[list[dict[str, Any]]] = []
    for feed_url in feed_urls:
        try:
            _, _, xml_text = _fetch_http(feed_url)
            feed_lists.append(parse_kensho_everyday_rss(xml_text))
        except Exception:
            continue

    if not feed_lists:
        return results

    seen_links: set[str] = set()
    ordered_entries: list[dict[str, Any]] = []
    max_len = max(len(lst) for lst in feed_lists)
    for idx in range(max_len):
        for lst in feed_lists:
            if idx >= len(lst):
                continue
            entry = lst[idx]
            lkey = canonical_url_key(entry.get("link", ""))
            if not lkey or lkey in seen_links:
                continue
            seen_links.add(lkey)
            ordered_entries.append(entry)

    fetched = 0
    for entry in ordered_entries:
        title = entry["title"]
        if any(bad in title for bad in ("Xキャンペーン", "Instagram", "LINE", "レシート", "写真投稿", "ハガキ")):
            continue
        if fetched >= limit:
            break
        fetched += 1
        time.sleep(FETCH_SLEEP_SECONDS)
        try:
            _, _, det = _fetch_http(entry["link"])
            item = parse_kensho_everyday_detail(det, rss_title=title, today=today)
            if item is not None:
                results.append(item)
        except Exception:
            continue
    return results


def collect_kensho_everyday_sns(today: datetime.date, limit: int = 10) -> list[dict[str, Any]]:
    feed_specs = [
        (
            "x",
            "https://kensho-everyday.com/archives/category/%E6%87%B8%E8%B3%9E%E6%83%85%E5%A0%B1/%E5%BF%9C%E5%8B%9F%E6%96%B9%E6%B3%95/sns%E6%87%B8%E8%B3%9E/twitter%E6%87%B8%E8%B3%9E/feed/",
        ),
        (
            "instagram",
            "https://kensho-everyday.com/archives/category/%E6%87%B8%E8%B3%9E%E6%83%85%E5%A0%B1/%E5%BF%9C%E5%8B%9F%E6%96%B9%E6%B3%95/sns%E6%87%B8%E8%B3%9E/instagram%E6%87%B8%E8%B3%9E/feed/",
        ),
    ]
    results: list[dict[str, Any]] = []
    feed_lists: list[tuple[str, list[dict[str, Any]]]] = []
    for hint, feed_url in feed_specs:
        try:
            _, _, xml_text = _fetch_http(feed_url)
            feed_lists.append((hint, parse_kensho_everyday_rss(xml_text)))
        except Exception:
            continue

    if not feed_lists:
        return results

    seen_links: set[str] = set()
    ordered_entries: list[tuple[str, dict[str, Any]]] = []
    max_len = max(len(lst) for _, lst in feed_lists)
    for idx in range(max_len):
        for hint, lst in feed_lists:
            if idx >= len(lst):
                continue
            entry = lst[idx]
            lkey = canonical_url_key(entry.get("link", ""))
            if not lkey or lkey in seen_links:
                continue
            seen_links.add(lkey)
            ordered_entries.append((hint, entry))

    fetched = 0
    for hint, entry in ordered_entries:
        title = entry["title"]
        if any(bad in title for bad in ("レシート", "写真投稿", "ハガキ", "LINE")):
            continue
        if fetched >= limit:
            break
        fetched += 1
        time.sleep(FETCH_SLEEP_SECONDS)
        try:
            _, _, det = _fetch_http(entry["link"])
            item = parse_kensho_everyday_detail(
                det, rss_title=title, today=today, allow_sns=True, source_hint=hint
            )
            if item is not None:
                results.append(item)
        except Exception:
            continue
    return results


def parse_ken_kaku_rss(xml_text: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return items

    ns = {"rss": "http://purl.org/rss/1.0/"}
    nodes = root.findall(".//rss:item", ns) or root.findall(".//item")
    for node in nodes:
        title = (node.findtext("rss:title", namespaces=ns) or node.findtext("title") or "").strip()
        link = (node.findtext("rss:link", namespaces=ns) or node.findtext("link") or "").strip()
        desc = (node.findtext("rss:description", namespaces=ns) or node.findtext("description") or "").strip()
        if title and link:
            items.append({"title": title, "link": link, "description": desc})
    return items


def parse_ken_kaku_detail(
    html_text: str,
    rss_title: str = "",
    rss_desc: str = "",
    today: datetime.date | None = None,
) -> dict[str, Any] | None:
    ref = today or today_jst()
    main_m = re.search(r'<div id=["\']main["\'][^>]*>(.*?)</ul>', html_text, re.S | re.I)
    block = main_m.group(1) if main_m else html_text

    pairs = re.findall(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", block, re.S | re.I)
    fields: dict[str, str] = {}
    apply_url = ""
    for k_html, v_html in pairs:
        k = _strip_html(k_html)
        v = _strip_html(v_html)
        fields[k] = v
        if "応募先" in k:
            m_a = re.search(r'<a[^>]+href=["\'](https?://[^"\']+)["\']', v_html, re.I)
            if m_a:
                apply_url = clean_url(m_a.group(1))

    if not apply_url:
        return None

    membership = fields.get("会員登録の有無", "")
    if membership and "会員登録なし" not in membership:
        return None

    h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", block, re.S | re.I)
    title = _strip_html(h1_m.group(1)) if h1_m else rss_title
    prize = fields.get("賞品", "")
    winners = fields.get("当選者数", "")
    organizer = fields.get("懸賞の主催者", "")
    difficulty = fields.get("応募の難易度", "")
    method = fields.get("応募方法", "")
    deadline = parse_japanese_deadline(fields.get("締切", "") or rss_title, ref)

    prize_full = f"{prize}（{winners}）" if (prize and winners and winners not in prize) else (prize or winners)
    if organizer and organizer not in title:
        title = f"{organizer} {title}"
    description = " / ".join(p for p in [method, difficulty, membership, rss_desc[:120]] if p)

    ok, _ = is_eligible_open_web_campaign(title, apply_url, description, deadline=deadline, today=ref)
    if not ok:
        return None

    return {
        "title": title,
        "url": apply_url,
        "organizer": organizer,
        "prize": prize_full,
        "deadline": deadline,
        "notes": " / ".join(p for p in [method, difficulty] if p) or "Web応募フォーム",
        "source": "ken-kaku",
    }


def collect_ken_kaku(today: datetime.date, limit: int = 12) -> list[dict[str, Any]]:
    rss_urls = [
        "https://www.ken-kaku.com/RSS/index_new.xml",
        "https://www.ken-kaku.com/RSS/index_adv.xml",
    ]
    results: list[dict[str, Any]] = []
    feed_lists: list[list[dict[str, Any]]] = []
    for rss_url in rss_urls:
        try:
            _, _, xml_text = _fetch_http(rss_url)
            feed_lists.append(parse_ken_kaku_rss(xml_text))
        except Exception:
            continue

    if not feed_lists:
        return results

    seen_links: set[str] = set()
    ordered_entries: list[dict[str, Any]] = []
    max_len = max(len(lst) for lst in feed_lists)
    for idx in range(max_len):
        for lst in feed_lists:
            if idx >= len(lst):
                continue
            entry = lst[idx]
            lkey = canonical_url_key(entry.get("link", ""))
            if not lkey or lkey in seen_links:
                continue
            seen_links.add(lkey)
            ordered_entries.append(entry)

    fetched = 0
    for entry in ordered_entries:
        pre = f"{entry['title']} {entry['description']}"
        if any(
            bad in pre
            for bad in (
                "フォロー",
                "リポスト",
                "Instagram",
                "LINE",
                "レシート",
                "お買い上げ",
                "ご購入",
                "ハガキ",
                "はがき",
            )
        ):
            continue
        if fetched >= limit:
            break
        fetched += 1
        time.sleep(FETCH_SLEEP_SECONDS)
        try:
            _, _, det = _fetch_http(entry["link"])
            item = parse_ken_kaku_detail(det, rss_title=entry["title"], rss_desc=entry["description"], today=today)
            if item is not None:
                results.append(item)
        except Exception:
            continue
    return results


def parse_ke_ma_rss(xml_text: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return items

    for node in root.findall(".//item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        cats = [(c.text or "").strip() for c in node.findall("category") if (c.text or "").strip()]
        if title and link:
            items.append({"title": title, "link": link, "categories": cats})
    return items


def parse_ke_ma_detail(
    html_text: str,
    rss_title: str = "",
    categories: list[str] | None = None,
    today: datetime.date | None = None,
    allow_sns: bool = False,
    source_hint: str = "",
) -> dict[str, Any] | None:
    ref = today or today_jst()
    m_art = re.search(r"<article[^>]*>(.*?)</article>", html_text, re.S | re.I)
    art = m_art.group(1) if m_art else html_text

    url = ""
    m_btn = re.search(r'<div[^>]*class=["\'][^"\']*btn-pre[^"\']*["\'][^>]*>\s*<a[^>]+href=["\'](https?://[^"\']+)["\']', art, re.S | re.I)
    if m_btn:
        url = clean_url(m_btn.group(1))
    excluded = _AFFILIATE_PORTAL_HOSTS if allow_sns else _BLOCKED_HOSTS
    if not url:
        for cand_url in re.findall(r'href=["\'](https?://[^"\']+)["\']', art):
            cu = clean_url(cand_url)
            host = urllib.parse.urlparse(cu).netloc.lower().split(":")[0]
            if not any(_host_matches(host, b) for b in excluded) and "fontawesome" not in cu:
                url = cu
                break

    if not url:
        return None

    pairs = re.findall(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", art, re.S | re.I)
    fields = {_strip_html(k): _strip_html(v) for k, v in pairs}

    title = rss_title
    if not title:
        h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", art, re.S | re.I)
        title = _strip_html(h1_m.group(1)) if h1_m else ""

    prize = fields.get("当選賞品", "")
    winners = fields.get("当選人数", "")
    method = fields.get("応募方法", "")
    deadline = parse_japanese_deadline(fields.get("応募締切", ""), ref)
    organizer = fields.get("主催企業", "")

    prize_full = f"{prize}（{winners}）" if (prize and winners and winners not in prize) else (prize or winners)
    description = " / ".join(p for p in [method] if p)

    if allow_sns:
        hint = source_hint
        if not hint:
            low_ctx = f"{title} {description}".lower()
            if "instagram" in low_ctx or "インスタ" in low_ctx:
                hint = "instagram"
            elif "twitter" in low_ctx or "x(" in low_ctx or "x（" in low_ctx or "x懸賞" in low_ctx or "リポスト" in low_ctx:
                hint = "x"
        ok, channel, _ = is_eligible_sns_or_hybrid_campaign(
            title,
            url,
            description,
            categories=categories,
            deadline=deadline,
            today=ref,
            source_hint=hint,
        )
        if not ok:
            return None
    else:
        ok, _ = is_eligible_open_web_campaign(
            title,
            url,
            description,
            categories=categories,
            deadline=deadline,
            today=ref,
        )
        if not ok:
            return None
        channel = "web"

    return {
        "title": title,
        "url": url,
        "organizer": organizer,
        "prize": prize_full,
        "deadline": deadline,
        "notes": description or "Web応募フォーム",
        "channel": channel,
        "source": "ke-ma-sns" if allow_sns else "ke-ma",
    }


def collect_ke_ma(today: datetime.date, limit: int = 12) -> list[dict[str, Any]]:
    rss_url = "https://ke-ma.net/feed/"
    results: list[dict[str, Any]] = []
    excluded_cats = {"SNS懸賞", "X懸賞", "Instagram懸賞", "LINE懸賞", "クローズド懸賞", "はがき懸賞", "ハガキ懸賞"}
    seen_links: set[str] = set()
    fetched = 0

    try:
        _, _, xml_text = _fetch_http(rss_url)
        rss_entries = parse_ke_ma_rss(xml_text)
    except Exception:
        rss_entries = []

    for entry in rss_entries:
        cats = set(entry["categories"])
        if "オープン懸賞" not in cats or "ネット懸賞" not in cats:
            continue
        if cats & excluded_cats:
            continue
        lkey = canonical_url_key(entry["link"])
        if lkey in seen_links:
            continue
        seen_links.add(lkey)
        if fetched >= limit:
            break
        fetched += 1
        time.sleep(FETCH_SLEEP_SECONDS)
        try:
            _, _, det = _fetch_http(entry["link"])
            item = parse_ke_ma_detail(det, rss_title=entry["title"], categories=entry["categories"], today=today)
            if item is not None:
                results.append(item)
        except Exception:
            continue

    if fetched < limit:
        try:
            _, _, open_html = _fetch_http("https://ke-ma.net/open/")
            fallback_links = re.findall(r"https?://ke-ma\.net/\d+/?", open_html)
            for link in dict.fromkeys(fallback_links):
                lkey = canonical_url_key(link)
                if not lkey or lkey in seen_links:
                    continue
                seen_links.add(lkey)
                if fetched >= limit:
                    break
                fetched += 1
                time.sleep(FETCH_SLEEP_SECONDS)
                try:
                    _, _, det = _fetch_http(link)
                    item = parse_ke_ma_detail(
                        det,
                        rss_title="",
                        categories=["オープン懸賞", "ネット懸賞"],
                        today=today,
                    )
                    if item is not None:
                        results.append(item)
                except Exception:
                    continue
        except Exception:
            pass

    return results


def collect_ke_ma_sns(today: datetime.date, limit: int = 10) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    seen_links: set[str] = set()
    try:
        _, _, sns_html = _fetch_http("https://ke-ma.net/sns/")
    except Exception:
        return results

    post_links = re.findall(r"https?://ke-ma\.net/\d+/?", sns_html)
    fetched = 0
    for link in dict.fromkeys(post_links):
        lkey = canonical_url_key(link)
        if not lkey or lkey in seen_links:
            continue
        seen_links.add(lkey)
        if fetched >= limit:
            break
        fetched += 1
        time.sleep(FETCH_SLEEP_SECONDS)
        try:
            _, _, det = _fetch_http(link)
            item = parse_ke_ma_detail(det, rss_title="", categories=None, today=today, allow_sns=True)
            if item is not None:
                results.append(item)
        except Exception:
            continue
    return results


# ---------------------------------------------------------------------------
# Optional Gemini AI Search Grounding Collector
# ---------------------------------------------------------------------------

def parse_gemini_candidates(response_json: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract JSON campaign array from a Gemini generateContent response payload."""
    text_parts: list[str] = []
    for cand in response_json.get("candidates", []):
        content = cand.get("content") or {}
        for part in content.get("parts") or []:
            if not isinstance(part, dict) or part.get("thought") is True:
                continue
            t = part.get("text")
            if isinstance(t, str) and t.strip():
                text_parts.append(t)

    combined = "\n".join(text_parts).strip()
    if not combined:
        return []

    # Strip optional markdown code fences
    fence_m = re.search(r"```(?:json)?\s*(\[.*\])\s*```", combined, re.S | re.I)
    raw_json = fence_m.group(1) if fence_m else combined
    if not raw_json.lstrip().startswith("["):
        arr_m = re.search(r"\[.*\]", raw_json, re.S)
        if not arr_m:
            return []
        raw_json = arr_m.group(0)

    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError:
        return []

    if not isinstance(parsed, list):
        return []

    out: list[dict[str, Any]] = []
    for entry in parsed:
        if not isinstance(entry, dict):
            continue
        url = clean_url(str(entry.get("url") or ""))
        title = str(entry.get("title") or "").strip()
        if not url or not title:
            continue
        out.append(
            {
                "title": title,
                "url": url,
                "organizer": str(entry.get("organizer") or "").strip(),
                "prize": str(entry.get("prize") or "").strip(),
                "deadline": str(entry.get("deadline") or "").strip(),
                "notes": str(entry.get("notes") or "").strip(),
                "source": "gemini",
            }
        )
    return out


def _resolve_redirect_url(redirect_url: str, timeout: float = REQUEST_TIMEOUT) -> str:
    """Follow portal redirect links (HTTP or meta/JS redirect) to final campaign URL."""
    try:
        _, final_url, body = _fetch_http(redirect_url, max_bytes=32_000, timeout=timeout)
    except Exception:
        return ""

    final_clean = clean_url(final_url)
    host = urllib.parse.urlparse(final_clean).netloc.lower().split(":")[0]
    if host and host != "news.google.com" and not any(_host_matches(host, b) for b in _BLOCKED_HOSTS):
        return final_clean

    m_meta = re.search(
        r'<meta[^>]+http-equiv=["\']?refresh["\']?[^>]+content=["\'][^"\']*url=([^"\'>;\s]+)',
        body,
        re.I,
    )
    if not m_meta:
        m_meta = re.search(
            r'(?:window\.location(?:\.href)?|location\.href)\s*=\s*["\']([^"\']+)["\']',
            body,
            re.I,
        )
    if m_meta:
        cand = clean_url(urllib.parse.urljoin(final_url, html.unescape(m_meta.group(1).strip())))
        c_host = urllib.parse.urlparse(cand).netloc.lower().split(":")[0]
        if c_host and c_host != "news.google.com" and not any(_host_matches(c_host, b) for b in _BLOCKED_HOSTS):
            return cand
    return ""


_OPTIONAL_BONUS_HINTS = (
    "当選確率UP",
    "当選確率アップ",
    "確率UP",
    "確率アップ",
    "確率2倍",
    "応募口数",
    "口数アップ",
    "任意",
)

_SOFT_SNS_WORDS = (
    "Xアカウント",
    "Twitter",
    "ツイッター",
    "Instagram",
    "インスタグラム",
    "LINE",
    "TikTok",
    "フォロー",
    "リポスト",
)

_NON_FORM_EXT_DOMAINS = (
    "prtimes.jp",
    "news.google.com",
    "twitter.com",
    "x.com",
    "facebook.com",
    "instagram.com",
    "youtube.com",
    "youtu.be",
    "tiktok.com",
    "line.me",
    "lin.ee",
    "googletagmanager.com",
    "doubleclick.net",
    "apple.com",
    "play.google.com",
)


def parse_appare_list(html_text: str, today: datetime.date | None = None) -> list[dict[str, Any]]:
    """Parse sweepstakes cards from an appare.com category HTML listing."""
    ref = today or today_jst()
    entries: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for block in re.split(r"(?=ID:\d+)", html_text):
        if not block.startswith("ID:"):
            continue
        m_link = re.search(
            r'<a[^>]+href=["\'][^"\']*search-category\.cgi\?links=(\d+)["\'][^>]*>(.*?)</a>',
            block,
            re.S | re.I,
        )
        if not m_link:
            continue
        link_id = m_link.group(1)
        if link_id in seen_ids:
            continue
        seen_ids.add(link_id)

        prize = _strip_html(m_link.group(2))
        if not prize:
            continue

        tags_m = re.search(r"［(.*?)］", block, re.S)
        tags = _strip_html(tags_m.group(1)) if tags_m else ""
        if "WEB応募" not in tags and "icon-web.gif" not in block:
            continue

        w_m = re.search(r"当選数\s*[:：]\s*(?:<[^>]+>)*\s*(\d+)", block, re.I)
        winners = f"{w_m.group(1)}名様" if w_m else ""

        dl_m = re.search(r"締切\s*[:：]\s*(?:<[^>]+>)*\s*([^<\n]+)", block, re.I)
        deadline = parse_japanese_deadline(_strip_html(dl_m.group(1)), ref) if dl_m else ""
        if deadline and is_expired(deadline, ref):
            continue

        org_m = re.search(r"サイト名\s*[:：]\s*([^<\n]+)", block, re.I)
        organizer = _strip_html(org_m.group(1)) if org_m else ""

        desc_m = re.search(r"紹介文\s*[:：]\s*(.*?)(?:</font>|</td>)", block, re.S | re.I)
        description = _strip_html(desc_m.group(1)) if desc_m else ""

        title = f"{organizer} {prize}" if organizer and organizer not in prize else prize
        prize_full = f"{prize}（{winners}）" if winners and winners not in prize else prize

        entries.append(
            {
                "link_id": link_id,
                "redirect_url": f"https://www.appare.com/search-category.cgi?links={link_id}",
                "title": title,
                "organizer": organizer,
                "prize": prize_full,
                "deadline": deadline,
                "description": description,
                "tags": tags,
            }
        )
    return entries


def collect_appare(
    today: datetime.date,
    limit: int = 12,
    ai_dossiers: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    list_urls = [
        "https://www.appare.com/search-category.cgi?mode=1kantan",
        "https://www.appare.com/search-category.cgi?mode=1quiz",
        "https://www.appare.com/search-category.cgi?mode=1anketo",
        "https://www.appare.com/search-category.cgi?mode=2kantan",
    ]
    parsed_entries: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for list_url in list_urls:
        try:
            _, _, list_html = _fetch_http(list_url)
            for ent in parse_appare_list(list_html, today=today):
                if ent["link_id"] in seen_ids:
                    continue
                seen_ids.add(ent["link_id"])
                parsed_entries.append(ent)
        except Exception:
            continue
        time.sleep(FETCH_SLEEP_SECONDS)

    results: list[dict[str, Any]] = []
    resolved_count = 0
    max_resolves = max(limit * 2, 16)

    for ent in parsed_entries:
        if resolved_count >= max_resolves:
            break
        desc_combined = f"{ent['description']} {ent['tags']}".strip()
        ok, reason = is_eligible_open_web_campaign(
            ent["title"],
            "https://example.invalid/check",
            desc_combined,
            deadline=ent["deadline"],
            today=today,
        )
        has_opt = any(h in desc_combined for h in _OPTIONAL_BONUS_HINTS)

        if not ok:
            if (
                ai_dossiers is not None
                and "SNS" in reason
                and has_opt
                and not any(kw in desc_combined for kw in _CLOSED_PURCHASE_KEYWORDS + _POSTCARD_ONLY_KEYWORDS + _REGISTRATION_APP_KEYWORDS + _CONTEST_KEYWORDS)
            ):
                resolved_count += 1
                time.sleep(FETCH_SLEEP_SECONDS)
                target_url = _resolve_redirect_url(ent["redirect_url"])
                if target_url:
                    ai_dossiers.append(
                        {
                            "title": ent["title"],
                            "url": target_url,
                            "source": "appare-review",
                            "deadline": ent["deadline"],
                            "organizer": ent["organizer"],
                            "prize": ent["prize"],
                            "excerpt": desc_combined,
                            "outgoing_links": [target_url],
                        }
                    )
            continue

        resolved_count += 1
        time.sleep(FETCH_SLEEP_SECONDS)
        target_url = _resolve_redirect_url(ent["redirect_url"])
        if not target_url:
            continue

        results.append(
            {
                "title": ent["title"],
                "url": target_url,
                "organizer": ent["organizer"],
                "prize": ent["prize"],
                "deadline": ent["deadline"],
                "notes": ent["description"] or ent["tags"] or "Web応募フォーム",
                "source": "appare",
            }
        )
    return results


def parse_lucky_list(html_text: str, today: datetime.date | None = None) -> list[dict[str, Any]]:
    """Parse sweepstakes cards from a lucky.jp WEB-entry listing page."""
    ref = today or today_jst()
    entries: list[dict[str, Any]] = []
    header_matches = list(
        re.finditer(
            r"<a[^>]+href=[\"']?[^\"'>]*rdou\.php\?oid=(\d+)[\"']?[^>]*>([^<]{2,})</a>",
            html_text,
            re.I | re.S,
        )
    )
    seen_oids: set[str] = set()
    distinct_headers: list[tuple[str, str, int]] = []
    for m in header_matches:
        oid = m.group(1)
        title_txt = _strip_html(m.group(2))
        if not title_txt or title_txt in {"応募ページ", "ホームページ"} or oid in seen_oids:
            continue
        seen_oids.add(oid)
        distinct_headers.append((oid, title_txt, m.start()))

    for idx, (oid, raw_title, start_pos) in enumerate(distinct_headers):
        end_pos = distinct_headers[idx + 1][2] if idx + 1 < len(distinct_headers) else len(html_text)
        block = html_text[start_pos:end_pos]

        org_m = re.search(r"提供\s*[:：]\s*(?:<[^>]+>)*\s*([^<\n]+)", block, re.I)
        organizer = _strip_html(org_m.group(1)) if org_m else ""

        description = ""
        for cell_html in re.findall(r'<td[^>]+background=["\']?c_0\.gif["\']?[^>]*>(.*?)</td>', block, re.S | re.I):
            if "提供" in cell_html:
                cell_txt = _strip_html(cell_html, keep_newlines=True)
                lines = [ln for ln in cell_txt.splitlines() if ln and not ln.startswith("提供")]
                description = " / ".join(lines)
                break

        dl_m = re.search(r"(\d{4}[./\-]\d{1,2}[./\-]\d{1,2})\s*〆切", _normalize_digits(block))
        deadline = parse_japanese_deadline(dl_m.group(1), ref) if dl_m else parse_japanese_deadline(block, ref)
        if deadline and is_expired(deadline, ref):
            continue

        tags_m = re.search(r"〆切.*?</font>(.*?)</FONT>", block, re.S | re.I)
        tags = _strip_html(tags_m.group(1)) if tags_m else ""

        title = f"{organizer} {raw_title}" if organizer and organizer not in raw_title else raw_title
        entries.append(
            {
                "oid": oid,
                "redirect_url": f"https://lucky.jp/rdou.php?oid={oid}",
                "title": title,
                "organizer": organizer,
                "prize": raw_title,
                "deadline": deadline,
                "description": description,
                "tags": tags,
            }
        )
    return entries


def collect_lucky(
    today: datetime.date,
    limit: int = 12,
    ai_dossiers: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    list_urls = [
        "https://lucky.jp/search.cgi?key=web",
        "https://lucky.jp/search.cgi?on=&sd=&cg=&os=&sh=&oh=&sc=&nz=&st=&key=web&startpage=10&endpage=20",
    ]
    parsed_entries: list[dict[str, Any]] = []
    seen_oids: set[str] = set()
    for list_url in list_urls:
        try:
            _, _, list_html = _fetch_http(list_url)
            for ent in parse_lucky_list(list_html, today=today):
                if ent["oid"] in seen_oids:
                    continue
                seen_oids.add(ent["oid"])
                parsed_entries.append(ent)
        except Exception:
            continue
        time.sleep(FETCH_SLEEP_SECONDS)

    results: list[dict[str, Any]] = []
    resolved_count = 0
    max_resolves = max(limit * 2, 16)

    for ent in parsed_entries:
        if resolved_count >= max_resolves:
            break
        desc_combined = f"{ent['description']} {ent['tags']}".strip()
        ok, reason = is_eligible_open_web_campaign(
            ent["title"],
            "https://example.invalid/check",
            desc_combined,
            deadline=ent["deadline"],
            today=today,
        )
        has_opt = any(h in desc_combined for h in _OPTIONAL_BONUS_HINTS)

        if not ok:
            if (
                ai_dossiers is not None
                and "SNS" in reason
                and has_opt
                and not any(kw in desc_combined for kw in _CLOSED_PURCHASE_KEYWORDS + _POSTCARD_ONLY_KEYWORDS + _REGISTRATION_APP_KEYWORDS + _CONTEST_KEYWORDS)
            ):
                resolved_count += 1
                time.sleep(FETCH_SLEEP_SECONDS)
                target_url = _resolve_redirect_url(ent["redirect_url"])
                if target_url:
                    ai_dossiers.append(
                        {
                            "title": ent["title"],
                            "url": target_url,
                            "source": "lucky-review",
                            "deadline": ent["deadline"],
                            "organizer": ent["organizer"],
                            "prize": ent["prize"],
                            "excerpt": desc_combined,
                            "outgoing_links": [target_url],
                        }
                    )
            continue

        resolved_count += 1
        time.sleep(FETCH_SLEEP_SECONDS)
        target_url = _resolve_redirect_url(ent["redirect_url"])
        if not target_url:
            continue

        results.append(
            {
                "title": ent["title"],
                "url": target_url,
                "organizer": ent["organizer"],
                "prize": ent["prize"],
                "deadline": ent["deadline"],
                "notes": ent["description"] or ent["tags"] or "Web応募フォーム",
                "source": "lucky",
            }
        )
    return results


def _extract_feed_entries(xml_text: str) -> list[dict[str, str]]:
    """Parse both RSS 2.0 and RDF/RSS 1.0 feed items safely."""
    out: list[dict[str, str]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return out

    ns = {"rss": "http://purl.org/rss/1.0/"}
    nodes = root.findall(".//rss:item", ns) or root.findall(".//item")
    for node in nodes:
        title = (node.findtext("rss:title", namespaces=ns) or node.findtext("title") or "").strip()
        link = (node.findtext("rss:link", namespaces=ns) or node.findtext("link") or "").strip()
        desc = _strip_html(node.findtext("rss:description", namespaces=ns) or node.findtext("description") or "")
        if title and link:
            out.append({"title": title, "link": link, "description": desc})
    return out


def collect_press_dossiers(today: datetime.date, limit: int = 10) -> list[dict[str, Any]]:
    """Collect raw open-campaign press dossiers with real outgoing links for Free-Tier Gemini triage."""
    feeds = [
        ("prtimes", "https://prtimes.jp/index.rdf"),
        (
            "google-news",
            "https://news.google.com/rss/search?"
            + urllib.parse.urlencode(
                {
                    "q": '"クイズに答えて" OR "アンケートに答えて" プレゼント キャンペーン when:14d',
                    "hl": "ja",
                    "gl": "JP",
                    "ceid": "JP:ja",
                }
            ),
        ),
        (
            "google-news-pr",
            "https://news.google.com/rss/search?"
            + urllib.parse.urlencode(
                {
                    "q": "プレゼント キャンペーン クイズ 応募フォーム site:prtimes.jp when:14d",
                    "hl": "ja",
                    "gl": "JP",
                    "ceid": "JP:ja",
                }
            ),
        ),
    ]

    pos_kws = ("プレゼント", "懸賞", "クイズ", "アンケート", "キャンペーン", "抽選で")
    neg_kws = ("レシート", "対象商品", "ご購入", "お買い上げ", "フォロー＆リポスト", "フォロー&RT", "Instagram限定")

    candidates: list[tuple[str, dict[str, str]]] = []
    seen_links: set[str] = set()
    for src_tag, feed_url in feeds:
        try:
            _, _, xml_text = _fetch_http(feed_url, max_bytes=500_000)
        except Exception:
            continue
        for entry in _extract_feed_entries(xml_text):
            blob = f"{entry['title']} {entry['description']}"
            if not any(k in blob for k in pos_kws):
                continue
            if any(k in blob for k in neg_kws):
                continue
            lkey = canonical_url_key(entry["link"])
            if not lkey or lkey in seen_links:
                continue
            seen_links.add(lkey)
            candidates.append((src_tag, entry))
        time.sleep(FETCH_SLEEP_SECONDS)

    dossiers: list[dict[str, Any]] = []
    for src_tag, entry in candidates:
        if len(dossiers) >= limit:
            break
        art_url = clean_url(entry["link"])
        parsed = urllib.parse.urlparse(art_url)
        if parsed.netloc.lower().split(":")[0] == "news.google.com":
            resolved = _resolve_redirect_url(art_url)
            if not resolved:
                continue
            art_url = resolved

        time.sleep(FETCH_SLEEP_SECONDS)
        try:
            status, final_url, body = _fetch_http(art_url, max_bytes=180_000)
        except Exception:
            continue
        if status != 200:
            continue
        final_clean = clean_url(final_url) or art_url
        if urllib.parse.urlparse(final_clean).netloc.lower().split(":")[0] == "news.google.com":
            continue

        body_scope = body
        m_main = re.search(r"<(?:main|article)[^>]*>(.*?)</(?:main|article)>", body, re.S | re.I)
        if m_main:
            body_scope = m_main.group(1)

        outgoing: list[str] = []
        seen_out: set[str] = set()
        for raw_href in re.findall(r'href=["\'](https?://[^"\']+)["\']', body_scope, re.I):
            cu = clean_url(raw_href)
            if not cu:
                continue
            p_out = urllib.parse.urlparse(cu)
            host = p_out.netloc.lower().split(":")[0]
            path_l = p_out.path.lower()
            excluded_domains = set(_NON_FORM_EXT_DOMAINS) | _BLOCKED_HOSTS
            if not host or any(_host_matches(host, d) for d in excluded_domains):
                continue
            if path_l.endswith((".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".css", ".js", ".ico")):
                continue
            ok_key = canonical_url_key(cu)
            if ok_key and ok_key not in seen_out:
                seen_out.add(ok_key)
                outgoing.append(cu)
                if len(outgoing) >= 8:
                    break

        if "prtimes.jp" in urllib.parse.urlparse(final_clean).netloc.lower() and not outgoing:
            continue

        excerpt = _strip_html(body_scope)[:1200]
        if any(kw in excerpt for kw in _CLOSED_PURCHASE_KEYWORDS + _POSTCARD_ONLY_KEYWORDS):
            continue

        dossiers.append(
            {
                "title": entry["title"],
                "url": final_clean,
                "source": src_tag,
                "excerpt": excerpt,
                "outgoing_links": outgoing or [final_clean],
            }
        )
    return dossiers


def _call_gemini_plain_json(
    prompt: str,
    api_key: str,
    models: list[str] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Call Gemini generateContent with plain JSON output (no search tool; Free-Tier friendly)."""
    env_model = os.environ.get("GEMINI_MODEL", "").strip()
    model_list = models or ([env_model] if env_model else ["gemini-3.5-flash-lite", "gemini-4-hydrogen"])
    payload = json.dumps(
        {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.1,
            },
        }
    ).encode("utf-8")

    for model in model_list:
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
                "User-Agent": USER_AGENT,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30.0) as resp:
                resp_json = json.loads(resp.read().decode("utf-8"))
            return model, parse_gemini_candidates(resp_json)
        except Exception as exc:
            code = getattr(exc, "code", None)
            if code == 429:
                print(f"[info] [gemini-free] quota/rate-limit on {model} (HTTP 429); skipping remaining", file=sys.stderr)
                return model, []
            print(f"[warn] [gemini-free] model {model} failed: {exc}", file=sys.stderr)
            continue
    return "", []


def collect_via_gemini_free_tier(
    today: datetime.date,
    dossiers: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Use Free-Tier plain JSON Gemini generation to extract & vet open Web sweepstakes from pre-fetched dossiers."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not dossiers:
        return []

    capped = dossiers[:20]
    allowed_key_to_url: dict[str, str] = {}
    compact_dossiers: list[dict[str, Any]] = []
    for d in capped:
        d_urls: list[str] = []
        raw_urls = list(d.get("outgoing_links") or [])
        main_url = clean_url(str(d.get("url") or ""))
        if main_url and "prtimes.jp" not in urllib.parse.urlparse(main_url).netloc.lower():
            raw_urls.append(main_url)
        for u in raw_urls:
            cu = clean_url(str(u or ""))
            if not cu:
                continue
            host = urllib.parse.urlparse(cu).netloc.lower().split(":")[0]
            if not host or any(_host_matches(host, b) for b in _BLOCKED_HOSTS) or "prtimes.jp" in host:
                continue
            ckey = canonical_url_key(cu)
            if ckey:
                allowed_key_to_url.setdefault(ckey, cu)
                if cu not in d_urls:
                    d_urls.append(cu)
        if not d_urls:
            continue
        compact_dossiers.append(
            {
                "title": str(d.get("title") or "")[:160],
                "organizer": str(d.get("organizer") or "")[:80],
                "prize": str(d.get("prize") or "")[:120],
                "deadline": str(d.get("deadline") or ""),
                "candidate_urls": d_urls[:8],
                "excerpt": str(d.get("excerpt") or "")[:700],
            }
        )

    if not compact_dossiers:
        return []

    prompt = (
        f"今日の日付は {today.isoformat()} (日本時間) です。\n"
        "以下は日本国内のプレスリリース・懸賞情報から収集した候補リスト（最大20件）です。\n"
        "この中から「現在応募可能・商品購入不要・会員登録不要・SNSフォロー等も『必須』ではなく、Webフォームから応募完結できるオープン懸賞」だけを厳選してください。\n"
        "※注意：\n"
        "- 「フォローすると当選確率UP」のような任意特典があり、Web応募だけでも有効なキャンペーンは採用して構いません。\n"
        "- レシート・購入・会員登録・SNSフォロー/RT必須・ハガキ専用・写真投稿コンテスト・締切切れは必ず除外してください。\n"
        "- 出力の `url` には、必ず各候補の `candidate_urls` に含まれる URL のいずれか1つをそのまま一字一句変えずに使ってください（URLの推測・創作は厳禁）。\n"
        "- `notes` には応募方式や任意特典の有無を簡潔に書き、「フォロー」「リポスト」等のSNS必須語句は書かないでください。\n"
        "JSON配列のみを出力してください:\n"
        '[{"title":"...","url":"https://...","organizer":"...","prize":"...","deadline":"YYYY-MM-DD または 空文字","notes":"..."}]\n\n'
        f"候補データ:\n{json.dumps(compact_dossiers, ensure_ascii=False)}"
    )

    used_model, raw_candidates = _call_gemini_plain_json(prompt, api_key)
    if used_model:
        print(f"[gemini-free] model={used_model} raw_candidates={len(raw_candidates)}")

    eligible: list[dict[str, Any]] = []
    seen_out_keys: set[str] = set()
    for cand in raw_candidates:
        ckey = canonical_url_key(cand.get("url", ""))
        if not ckey or ckey not in allowed_key_to_url or ckey in seen_out_keys:
            continue
        grounded_url = allowed_key_to_url[ckey]
        dl = parse_japanese_deadline(cand.get("deadline", ""), today) or cand.get("deadline", "")
        ok, _ = is_eligible_open_web_campaign(
            cand["title"],
            grounded_url,
            cand.get("notes", ""),
            deadline=dl,
            today=today,
        )
        if not ok:
            continue
        seen_out_keys.add(ckey)
        cand_copy = dict(cand)
        cand_copy["url"] = grounded_url
        cand_copy["deadline"] = dl
        cand_copy["source"] = "gemini-free"
        eligible.append(cand_copy)
    return eligible


def collect_via_gemini(today: datetime.date) -> list[dict[str, Any]]:
    """Optional paid Google Search Grounding probe; quietly skips on HTTP 429 / free-tier keys."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return []
    if os.environ.get("GEMINI_ENABLE_SEARCH_GROUNDING", "1").strip() == "0":
        return []

    model = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-3.5-flash-lite"

    prompt = (
        f"今日の日付は {today.isoformat()} (日本時間) です。\n"
        "現在応募受付中で、日本の企業・自治体・団体が公式に実施している"
        "「商品購入不要・会員登録不要・SNSフォロー不要・Webフォームのみで応募完結するオープン懸賞」を"
        "Google検索で10〜15件探してください。\n"
        "X/Instagram/LINE応募限定やレシート必須のクローズド懸賞、懸賞まとめサイトのURLは絶対に含めず、"
        "主催者公式キャンペーンページまたは公式応募フォームの正確なURLだけを返してください。\n"
        "出力は次のキーのみを含むJSON配列のみとしてください:\n"
        '[{"title":"...","url":"https://...","organizer":"...","prize":"...","deadline":"YYYY-MM-DD","notes":"..."}]'
    )

    body = json.dumps(
        {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "tools": [{"google_search": {}}],
        }
    ).encode("utf-8")

    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30.0) as resp:
            resp_json = json.loads(resp.read().decode("utf-8"))
        candidates = parse_gemini_candidates(resp_json)
        eligible: list[dict[str, Any]] = []
        for cand in candidates:
            dl = parse_japanese_deadline(cand.get("deadline", ""), today) or cand.get("deadline", "")
            cand["deadline"] = dl
            ok, _ = is_eligible_open_web_campaign(
                cand["title"],
                cand["url"],
                cand.get("notes", ""),
                deadline=dl,
                today=today,
            )
            if ok:
                eligible.append(cand)
        return eligible
    except Exception as exc:
        code = getattr(exc, "code", None)
        if code in {403, 429}:
            print(f"[info] [gemini-grounding] skipped (HTTP {code}; Search Grounding requires paid billing)", file=sys.stderr)
            return []
        print(f"[warn] [gemini-grounding] model {model} failed: {exc}", file=sys.stderr)
        return []


# ---------------------------------------------------------------------------
# Live Verification, Direct-Form Promotion & Merge
# ---------------------------------------------------------------------------

def _find_direct_form_link(html_text: str, base_url: str) -> str:
    for href, link_html in re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html_text, re.S | re.I):
        abs_url = urllib.parse.urljoin(base_url, html.unescape(href.strip()))
        cu = clean_url(abs_url)
        if not any(pat in cu for pat in _STANDALONE_FORM_HOSTS):
            continue
        link_txt = _strip_html(link_html)
        if any(kw in link_txt for kw in ("応募", "フォーム", "クイズ", "アンケート")) or "forms/d/e/" in cu:
            return cu
    return ""


def verify_campaign_url(candidate: dict[str, Any]) -> dict[str, Any] | None:
    """Verify URL returns HTTP 200 and is not closed; validate direct X/Instagram links cleanly."""
    url = clean_url(candidate.get("url", ""))
    if not url:
        return None

    parsed_in = urllib.parse.urlparse(url)
    in_host = parsed_in.netloc.lower().split(":")[0]
    raw_ch = str(candidate.get("channel") or "").strip()

    if raw_ch in {"x", "instagram"} or any(_host_matches(in_host, s) for s in _SNS_DIRECT_HOSTS):
        if any(_host_matches(in_host, s) for s in _SNS_DIRECT_HOSTS):
            if not parsed_in.path.strip("/"):
                return None
            sns_ch = "instagram" if _host_matches(in_host, "instagram.com") else "x"
            updated_sns = dict(candidate)
            updated_sns["url"] = url
            updated_sns["channel"] = sns_ch
            return updated_sns

    try:
        status, final_url, body = _fetch_http(url, max_bytes=150_000, timeout=REQUEST_TIMEOUT)
    except Exception:
        return None

    if status != 200:
        return None

    final_clean = clean_url(final_url) or url
    final_parsed = urllib.parse.urlparse(final_clean)
    host = final_parsed.netloc.lower().split(":")[0]
    if any(_host_matches(host, b) for b in _AFFILIATE_PORTAL_HOSTS):
        return None

    if any(_host_matches(host, s) for s in _SNS_DIRECT_HOSTS):
        if raw_ch in {"", "web"}:
            return None
        if not final_parsed.path.strip("/"):
            return None
        updated_redirect = dict(candidate)
        updated_redirect["url"] = final_clean
        updated_redirect["channel"] = "instagram" if _host_matches(host, "instagram.com") else "x"
        return updated_redirect

    title_m = re.search(r"<title>(.*?)</title>", body, re.S | re.I)
    title_text = _strip_html(title_m.group(1)).lower() if title_m else ""
    body_text = _strip_html(body)[:15_000].lower()
    check_text = f"{title_text} {body_text}"

    for sig in _PAGE_CLOSED_SIGNATURES:
        if sig in check_text:
            return None

    updated = dict(candidate)
    updated["url"] = final_clean

    direct_form = _find_direct_form_link(body, final_clean)
    if direct_form and canonical_url_key(direct_form) != canonical_url_key(final_clean):
        try:
            f_status, f_final, _ = _fetch_http(direct_form, max_bytes=60_000, timeout=REQUEST_TIMEOUT)
            if f_status == 200:
                updated["url"] = clean_url(f_final) or direct_form
                old_notes = str(updated.get("notes") or "").strip()
                if final_clean not in old_notes:
                    updated["notes"] = (
                        f"{old_notes} / 詳細: {final_clean}" if old_notes else f"詳細: {final_clean}"
                    )
        except Exception:
            pass

    return updated


def _normalize_item(raw: dict[str, Any], default_status: str = "pending") -> dict[str, Any]:
    url = clean_url(str(raw.get("url") or ""))
    cid = str(raw.get("id") or "").strip() or make_stable_id(url)
    title = str(raw.get("title") or "").strip()
    notes = str(raw.get("notes") or "").strip()
    ch = infer_channel(
        url,
        title=title,
        notes=notes,
        explicit_channel=str(raw.get("channel") or "").strip(),
    )
    return {
        "id": cid,
        "title": title,
        "url": url,
        "organizer": str(raw.get("organizer") or "").strip(),
        "prize": str(raw.get("prize") or "").strip(),
        "deadline": str(raw.get("deadline") or "").strip(),
        "notes": notes,
        "channel": ch,
        "status": str(raw.get("status") or default_status).strip() or "pending",
        "applied_at": str(raw.get("applied_at") or "").strip(),
    }


def build_feed(
    seed_items: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    sources_used: list[str],
    today: datetime.date | None = None,
    max_items: int = MAX_FEED_ITEMS,
    skip_verify: bool = False,
) -> dict[str, Any]:
    """Prune expired seed entries, merge eligible candidates, deduplicate, and format feed JSON."""
    ref = today or today_jst()
    merged_by_key: dict[str, dict[str, Any]] = {}
    alias_to_key: dict[str, str] = {}

    def _register_aliases(target_key: str, item_dict: dict[str, Any]) -> None:
        item_notes = str(item_dict.get("notes") or "")
        for detail_url in re.findall(r"詳細:\s*(https?://[^\s）)]+)", item_notes):
            alias_key = canonical_url_key(detail_url)
            if alias_key and alias_key not in merged_by_key and alias_key not in alias_to_key:
                alias_to_key[alias_key] = target_key

    for raw in seed_items:
        norm = _normalize_item(raw)
        if not norm["url"] or not norm["title"]:
            continue
        if is_expired(norm["deadline"], ref):
            continue
        key = canonical_url_key(norm["url"])
        if key not in merged_by_key and key not in alias_to_key:
            merged_by_key[key] = norm
            _register_aliases(key, norm)

    for raw in candidates:
        title = str(raw.get("title") or "").strip()
        url = clean_url(str(raw.get("url") or ""))
        dl = str(raw.get("deadline") or "").strip()
        notes = str(raw.get("notes") or "").strip()
        raw_ch = infer_channel(url, title=title, notes=notes, explicit_channel=str(raw.get("channel") or "").strip())
        if raw_ch in {"web_x", "web_insta", "x", "instagram"}:
            source_hint = "instagram" if "insta" in raw_ch else ("x" if "x" in raw_ch else "")
            ok, inferred_ch, _ = is_eligible_sns_or_hybrid_campaign(
                title, url, notes, deadline=dl, today=ref, source_hint=source_hint
            )
            if ok:
                raw = {**raw, "channel": inferred_ch}
        else:
            ok, _ = is_eligible_open_web_campaign(title, url, notes, deadline=dl, today=ref)
        if not ok:
            continue

        key = canonical_url_key(url)
        match_key = key if key in merged_by_key else alias_to_key.get(key)
        if match_key and match_key in merged_by_key:
            existing = merged_by_key[match_key]
            for meta_key in ("organizer", "prize", "deadline", "notes"):
                if not existing.get(meta_key) and raw.get(meta_key):
                    existing[meta_key] = str(raw[meta_key]).strip()
            if existing.get("channel", "web") == "web" and raw.get("channel") in {"web_x", "web_insta", "x", "instagram"}:
                existing["channel"] = str(raw["channel"]).strip()
            _register_aliases(match_key, existing)
            continue

        verified = raw if skip_verify else verify_campaign_url(raw)
        if verified is None:
            continue

        norm = _normalize_item(verified)
        vkey = canonical_url_key(norm["url"])
        vmatch_key = vkey if vkey in merged_by_key else alias_to_key.get(vkey)
        if vmatch_key and vmatch_key in merged_by_key:
            existing = merged_by_key[vmatch_key]
            for meta_key in ("organizer", "prize", "deadline", "notes"):
                if not existing.get(meta_key) and norm.get(meta_key):
                    existing[meta_key] = norm[meta_key]
            if existing.get("channel", "web") == "web" and norm.get("channel") in {"web_x", "web_insta", "x", "instagram"}:
                existing["channel"] = norm["channel"]
            if key and key != vmatch_key and key not in merged_by_key and key not in alias_to_key:
                alias_to_key[key] = vmatch_key
            _register_aliases(vmatch_key, existing)
            continue

        # Also avoid duplicating if verified URL promoted a landing page already in notes
        merged_by_key[vkey] = norm
        if key and key != vkey and key not in merged_by_key and key not in alias_to_key:
            alias_to_key[key] = vkey
        _register_aliases(vkey, norm)

    items = list(merged_by_key.values())
    items.sort(key=lambda it: (it["deadline"] or "9999-99-99", it["title"]))
    if max_items > 0 and len(items) > max_items:
        web_cap = max(1, (max_items * 2) // 3)
        sns_cap = max_items - web_cap
        web_items = [it for it in items if it.get("channel", "web") == "web"]
        sns_items = [it for it in items if it.get("channel", "web") != "web"]
        selected = web_items[:web_cap] + sns_items[:sns_cap]
        if len(selected) < max_items:
            leftover = web_items[web_cap:] + sns_items[sns_cap:]
            selected.extend(leftover[: max_items - len(selected)])
        selected.sort(key=lambda it: (it["deadline"] or "9999-99-99", it["title"]))
        items = selected

    now_iso = datetime.datetime.now(JST).isoformat(timespec="seconds")
    return {
        "schema_version": 1,
        "updated_at": now_iso,
        "sources_used": sources_used,
        "campaigns": items,
    }


def save_feed_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".feed-", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _load_seed(seed_path: Path | None) -> list[dict[str, Any]]:
    if seed_path is None or not seed_path.exists():
        return []
    with seed_path.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)
    if isinstance(raw, dict):
        items = raw.get("campaigns", [])
    elif isinstance(raw, list):
        items = raw
    else:
        return []
    return [it for it in items if isinstance(it, dict)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Discover active Japanese open Web-form sweepstakes.")
    parser.add_argument("--output", default="feed/campaigns.json", help="Output feed JSON path")
    parser.add_argument("--seed", default="feed/campaigns.json", help="Optional existing JSON seed path")
    parser.add_argument("--limit-per-source", type=int, default=12, help="Max detail pages per portal")
    parser.add_argument("--no-gemini", action="store_true", help="Disable optional Gemini search step")
    parser.add_argument("--skip-verify", action="store_true", help="Skip live HTTP verification")
    args = parser.parse_args(argv)

    ref_today = today_jst()
    seed_items = _load_seed(Path(args.seed)) if args.seed else []

    candidates: list[dict[str, Any]] = []
    sources_used: list[str] = []
    ai_dossiers: list[dict[str, Any]] = []
    gemini_enabled = not args.no_gemini and bool(os.environ.get("GEMINI_API_KEY", "").strip())
    sns_limit = min(10, args.limit_per_source)

    collectors = [
        ("atari-ba", lambda: collect_atari_ba(ref_today, limit=args.limit_per_source)),
        ("kensho-everyday", lambda: collect_kensho_everyday(ref_today, limit=args.limit_per_source)),
        ("ken-kaku", lambda: collect_ken_kaku(ref_today, limit=args.limit_per_source)),
        ("ke-ma", lambda: collect_ke_ma(ref_today, limit=args.limit_per_source)),
        ("atari-ba-sns", lambda: collect_atari_ba_sns(ref_today, limit=sns_limit)),
        ("kensho-everyday-sns", lambda: collect_kensho_everyday_sns(ref_today, limit=sns_limit)),
        ("ke-ma-sns", lambda: collect_ke_ma_sns(ref_today, limit=sns_limit)),
        (
            "appare",
            lambda: collect_appare(
                ref_today,
                limit=args.limit_per_source,
                ai_dossiers=ai_dossiers if gemini_enabled else None,
            ),
        ),
        (
            "lucky",
            lambda: collect_lucky(
                ref_today,
                limit=args.limit_per_source,
                ai_dossiers=ai_dossiers if gemini_enabled else None,
            ),
        ),
    ]
    for src_name, fn in collectors:
        sources_used.append(src_name)
        try:
            found = fn()
            candidates.extend(found)
            print(f"[{src_name}] candidates extracted: {len(found)}")
        except Exception as exc:
            print(f"[warn] [{src_name}] failed: {exc}", file=sys.stderr)

    if gemini_enabled:
        sources_used.append("press-rss")
        try:
            press_limit = min(12, max(8, args.limit_per_source))
            press_dossiers = collect_press_dossiers(ref_today, limit=press_limit)
            ai_dossiers.extend(press_dossiers)
            print(f"[press-rss] dossiers collected: {len(press_dossiers)}")
        except Exception as exc:
            print(f"[warn] [press-rss] failed: {exc}", file=sys.stderr)

        if ai_dossiers:
            sources_used.append("gemini-free")
            try:
                gf_found = collect_via_gemini_free_tier(ref_today, ai_dossiers)
                candidates.extend(gf_found)
                print(f"[gemini-free] candidates extracted: {len(gf_found)}")
            except Exception as exc:
                print(f"[warn] [gemini-free] failed: {exc}", file=sys.stderr)

        sources_used.append("gemini")
        try:
            g_found = collect_via_gemini(ref_today)
            candidates.extend(g_found)
            print(f"[gemini] candidates extracted: {len(g_found)}")
        except Exception as exc:
            print(f"[warn] [gemini] failed: {exc}", file=sys.stderr)

    payload = build_feed(
        seed_items=seed_items,
        candidates=candidates,
        sources_used=sources_used,
        today=ref_today,
        max_items=MAX_FEED_ITEMS,
        skip_verify=bool(args.skip_verify),
    )
    save_feed_json(Path(args.output), payload)
    print(f"Saved {len(payload['campaigns'])} active sweepstakes to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
