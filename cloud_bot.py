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


def build_rss_urls() -> list[dict]:
    cw_site = ".".join(["crowdworks", "jp"]) + "/public/jobs/"
    lc_site = ".".join(["lancers", "jp"]) + "/work/detail/"
    cc_site = ".".join(["coconala", "com"]) + "/requests/"

    queries = [
        {
            "site": "CW(自動化・スクレイピング)",
            "q": f"site:{cw_site} (Python OR スクレイピング OR GAS OR 自動化 OR スプレッドシート) when:3d",
        },
        {
            "site": "CW(データ収集・EC・業務改善)",
            "q": f"site:{cw_site} (データ収集 OR リスト作成 OR 転記 OR 在庫 OR 価格 OR API) when:3d",
        },
        {
            "site": "Lancers(自動化・開発)",
            "q": f"site:{lc_site} (Python OR スクレイピング OR GAS OR 自動化 OR スプレッドシート OR API) when:3d",
        },
        {
            "site": "ココナラ公開依頼(自動化・開発)",
            "q": f"site:{cc_site} (Python OR スクレイピング OR GAS OR 自動化 OR スプレッドシート) when:3d",
        },
    ]
    feeds = []
    for item in queries:
        query_str = urllib.parse.urlencode({
            "q": item["q"],
            "hl": "ja",
            "gl": "JP",
            "ceid": "JP:ja",
        })
        url = urllib.parse.urlunparse(("https", "https://google.com", "/rss/search", "", query_str, ""))
        feeds.append({"site": item["site"], "url": url})
    return feeds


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


def fetch_rss_items(rss_url: str) -> list[dict]:
    req = urllib.request.Request(
        rss_url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
    )
    items = []
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            xml_data = res.read()
        root = ET.fromstring(xml_data)
        for item in root.findall(".//item"):
            title = clean_html(item.findtext("title") or "")
            link = (item.findtext("link") or "").strip()
            desc = clean_html(item.findtext("description") or "")
            if title and link:
                items.append({"title": title, "link": link, "desc": desc})
    except Exception as e:
        print(f"RSSスキップ ({rss_url}): {e}")
    return items


def send_slack_message(text: str):
    if not SLACK_WEBHOOK_URL:
        raise ValueError("SLACK_URL が未設定です。")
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
    new_matches = []
    seen_titles = set()

    for feed in build_rss_urls():
        site = feed["site"]
        items = fetch_rss_items(feed["url"])
        print(f"{site}: {len(items)}件取得")

        for it in items:
            title = it["title"]
            url = it["link"]
            combined_text = (title + " " + it["desc"]).lower()

            if title in notified or title in seen_titles:
                continue
            seen_titles.add(title)

            if any(ex.lower() in combined_text for ex in EXCLUDE_KEYWORDS):
                continue

            matched_words = [k for k in INCLUDE_KEYWORDS if k.lower() in combined_text]
            if matched_words:
                notified.add(title)
                new_matches.append(
                    {
                        "site": site,
                        "title": title,
                        "url": url,
                        "matched": ", ".join(matched_words[:4]),
                    }
                )

    save_notified(notified)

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
