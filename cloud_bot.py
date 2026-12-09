import html
import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

NOTIFIED_FILE = "notified_jobs.json"
SLACK_WEBHOOK_URL = os.environ.get("SLACK_URL") or os.environ.get("SLACK_WEBHOOK_URL", "")

INCLUDE_KEYWORDS = [
    "Python",
    "スクレイピング",
    "データ収集",
    "データ抽出",
    "リスト作成",
    "自動化",
    "スプレッドシート",
    "Excel",
    "マクロ",
    "VBA",
    "CSV",
    "API",
    "AI",
    "ChatGPT",
    "Gemini",
    "業務改善",
    "効率化",
    "RPA",
    "転記",
    "GAS",
    "商品登録",
    "在庫",
    "価格",
    "監視",
    "通知",
    "Slack",
    "LINE",
    "eBay",
    "メルカリ",
    "Amazon",
    "楽天",
]

EXCLUDE_KEYWORDS = [
    "タスク",
    "アンケート",
    "モニター",
    "文字起こし",
    "記事作成",
    "ライター",
    "動画編集",
    "ロゴデザイン",
    "バナー作成",
    "boost_tech",
]


def clean_html(raw: str) -> str:
    text = html.unescape(raw or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def load_notified() -> set:
    if not os.path.exists(NOTIFIED_FILE):
        return set()
    try:
        with open(NOTIFIED_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return set(data) if isinstance(data, list) else set()
    except Exception:
        return set()


def save_notified(urls: set):
    trimmed = list(urls)[-1500:]
    with open(NOTIFIED_FILE, "w", encoding="utf-8") as f:
        json.dump(trimmed, f, ensure_ascii=False, indent=2)


def fetch_html(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as res:
        return res.read().decode("utf-8", errors="ignore")


def scrape_crowdworks() -> list[dict]:
    items = []
    search_urls = [
        urllib.parse.urlunparse(("https", "crowdworks.jp", "/public/jobs/search", "", "category_id=282&order=new", "")),
        urllib.parse.urlunparse(("https", "crowdworks.jp", "/public/jobs/search", "", "category_id=226&order=new", "")),
        urllib.parse.urlunparse(("https", "crowdworks.jp", "/public/jobs/search", "", "order=new", "")),
    ]
    seen = set()
    for s_url in search_urls:
        try:
            page = fetch_html(s_url)
            # Vue埋め込みJSONデータから案件を抽出
            m = re.search(r'data="([^"]+)"', page)
            if m:
                raw_json = html.unescape(m.group(1))
                data = json.loads(raw_json)
                offers = (
                    data.get("searchResult", {}).get("job_offers")
                    or data.get("job_offers")
                    or []
                )
                for job in offers:
                    jid = job.get("id")
                    title = (job.get("title") or "").strip()
                    desc = (job.get("description_digest") or job.get("description") or "").strip()
                    if jid and title and jid not in seen:
                        seen.add(jid)
                        j_url = urllib.parse.urlunparse(("https", "crowdworks.jp", f"/public/jobs/{jid}", "", "", ""))
                        items.append({"site": "クラウドワークス", "title": title, "url": j_url, "desc": desc})
            # フォールバック：HTMLリンクから直接抽出
            if not items:
                for jid, raw_title in re.findall(r'href="/public/jobs/(\d+)"[^>]*>([^<]{6,120})<', page):
                    title = clean_html(raw_title)
                    if jid not in seen and "詳細を見る" not in title:
                        seen.add(jid)
                        j_url = urllib.parse.urlunparse(("https", "crowdworks.jp", f"/public/jobs/{jid}", "", "", ""))
                        items.append({"site": "クラウドワークス", "title": title, "url": j_url, "desc": ""})
        except Exception as e:
            print(f"CW取得スキップ ({s_url}): {e}")
    print(f"クラウドワークス取得数: {len(items)}件")
    return items


def scrape_lancers() -> list[dict]:
    items = []
    search_urls = [
        urllib.parse.urlunparse(("https", "www.lancers.jp", "/work/search/system", "", "open=1&sort=started", "")),
        urllib.parse.urlunparse(("https", "www.lancers.jp", "/work/search/task", "", "open=1&sort=started", "")),
    ]
    seen = set()
    for s_url in search_urls:
        try:
            page = fetch_html(s_url)
            for wid, raw_title in re.findall(r'href="/work/detail/(\d+)"[^>]*>([\s\S]{6,300}?)</a>', page):
                title = clean_html(raw_title)
                if wid not in seen and len(title) >= 6:
                    seen.add(wid)
                    w_url = urllib.parse.urlunparse(("https", "www.lancers.jp", f"/work/detail/{wid}", "", "", ""))
                    items.append({"site": "ランサーズ", "title": title, "url": w_url, "desc": ""})
        except Exception as e:
            print(f"Lancers取得スキップ ({s_url}): {e}")
    print(f"ランサーズ取得数: {len(items)}件")
    return items


def scrape_bing_web_rss() -> list[dict]:
    items = []
    cw_q = "site:" + ".".join(["crowdworks", "jp"]) + "/public/jobs/ (Python OR スクレイピング OR GAS OR 自動化 OR スプレッドシート)"
    cc_q = "site:" + ".".join(["coconala", "com"]) + "/requests/ (Python OR スクレイピング OR GAS OR 自動化 OR スプレッドシート)"
    queries = [
        ("CW(Web検索)", cw_q),
        ("ココナラ(公開依頼)", cc_q),
    ]
    for site_label, q in queries:
        try:
            rss_url = urllib.parse.urlunparse((
                "https",
                "https://bing.com",
                "/search",
                "",
                urllib.parse.urlencode({"q": q, "format": "rss"}),
                "",
            ))
            xml_text = fetch_html(rss_url)
            root = ET.fromstring(xml_text.encode("utf-8"))
            for item in root.findall(".//item"):
                title = clean_html(item.findtext("title") or "")
                link = (item.findtext("link") or "").strip()
                desc = clean_html(item.findtext("description") or "")
                if title and link:
                    items.append({"site": site_label, "title": title, "url": link, "desc": desc})
        except Exception as e:
            print(f"Bing検索RSSスキップ ({site_label}): {e}")
    print(f"Web検索RSS取得数: {len(items)}件")
    return items


def send_slack_message(text: str):
    if not SLACK_WEBHOOK_URL:
        raise ValueError("SLACK_URL が未設定です。main.yml の env に SLACK_URL: ${{ secrets.SLACK_URL }} を設定してください。")
    payload = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        SLACK_WEBHOOK_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as res:
        print("Slack送信ステータス:", res.status)


def main():
    notified = load_notified()
    all_items = scrape_crowdworks() + scrape_lancers() + scrape_bing_web_rss()
    print(f"全取得合計: {len(all_items)}件")

    new_matches = []
    seen_urls = set()

    for it in all_items:
        url = it["url"]
        title = it["title"]
        combined_text = (title + " " + it["desc"]).lower()

        if url in notified or url in seen_urls:
            continue
        seen_urls.add(url)

        if any(ex.lower() in combined_text for ex in EXCLUDE_KEYWORDS):
            continue

        matched_words = [k for k in INCLUDE_KEYWORDS if k.lower() in combined_text]
        if matched_words:
            notified.add(url)
            new_matches.append(
                {
                    "site": it["site"],
                    "title": title,
                    "url": url,
                    "matched": ", ".join(matched_words[:4]),
                }
            )

    save_notified(notified)
    print(f"新規一致案件数: {len(new_matches)}件")

    if new_matches:
        for i in range(0, len(new_matches), 10):
            chunk = new_matches[i : i + 10]
            lines = [f"🔥 *新着狙い目案件を {len(chunk)}件（全{len(new_matches)}件中）検知しました！*\n"]
            for idx, m in enumerate(chunk, i + 1):
                lines.append(
                    f"*{idx}. [{m['site']}] {m['title']}*\n"
                    f"・一致ワード: `{m['matched']}`\n"
                    f"・URL: {m['url']}\n"
                )
            send_slack_message("\n".join(lines))
    else:
        print("条件に一致する新着案件は0件でした。")


if __name__ == "__main__":
    main()
