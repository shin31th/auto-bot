import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET

NOTIFIED_FILE = "notified_jobs.json"
# GitHub Secretsに実際に登録されている「SLACK_URL」と「SLACK_WEBHOOK_URL」の両方に対応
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
    cw_host = ".".join(["crowdworks", "jp"])
    lc_host = ".".join(["www", "lancers", "jp"])

    return [
        # クラウドワークス公式新着RSS（複数カテゴリを網羅）
        {"site": "CW(システム・開発)", "url": f"https://{cw_host}/public/jobs/category/software_development.rss"},
        {"site": "CW(EC・ネットショップ)", "url": f"https://{cw_host}/public/jobs/category/ec.rss"},
        {"site": "CW(事務・データ入力・収集)", "url": f"https://{cw_host}/public/jobs/category/data_entry.rss"},
        {"site": "CW(新着総合)", "url": f"https://{cw_host}/public/jobs.rss"},
        # ランサーズ公式新着RSS
        {"site": "Lancers(システム開発)", "url": f"https://{lc_host}/work/feed/system.rss"},
        {"site": "Lancers(事務・データ収集)", "url": f"https://{lc_host}/work/feed/data_entry.rss"},
        {"site": "Lancers(AI・業務自動化)", "url": f"https://{lc_host}/work/feed/ai.rss"},
    ]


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
            title_el = item.find("title")
            link_el = item.find("link")
            desc_el = item.find("description")
            title = title_el.text.strip() if title_el is not None and title_el.text else ""
            link = link_el.text.strip() if link_el is not None and link_el.text else ""
            desc = desc_el.text.strip() if desc_el is not None and desc_el.text else ""
            clean_desc = re.sub(r"<[^>]+>", " ", desc)
            clean_desc = re.sub(r"\s+", " ", clean_desc).strip()
            if title and link:
                items.append({"title": title, "link": link, "desc": clean_desc})
    except Exception as e:
        print(f"RSSスキップ ({rss_url}): {e}")
    return items


def send_slack_message(text: str):
    if not SLACK_WEBHOOK_URL:
        raise ValueError("SLACK_URL / SLACK_WEBHOOK_URL が未設定です。ワークフローのenv設定を確認してください。")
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
    seen_in_run = set()

    for feed in build_rss_urls():
        site = feed["site"]
        items = fetch_rss_items(feed["url"])
        print(f"{site}: {len(items)}件取得")

        for it in items:
            url = it["link"]
            title = it["title"]
            combined_text = (title + " " + it["desc"]).lower()

            if url in notified or url in seen_in_run:
                continue
            seen_in_run.add(url)

            if any(ex.lower() in combined_text for ex in EXCLUDE_KEYWORDS):
                continue

            matched_words = [k for k in INCLUDE_KEYWORDS if k.lower() in combined_text]
            if matched_words:
                notified.add(url)
                new_matches.append(
                    {
                        "site": site,
                        "title": title,
                        "url": url,
                        "matched": ", ".join(matched_words[:4]),
                        "snippet": it["desc"][:110] + ("..." if len(it["desc"]) > 110 else ""),
                    }
                )

    save_notified(notified)

    if new_matches:
        # 1回の通知が見やすくなるよう最大15件ずつ送信
        for i in range(0, len(new_matches), 15):
            chunk = new_matches[i : i + 15]
            lines = [f"🔥 *新着狙い目案件を {len(chunk)}件（全{len(new_matches)}件中）検知しました！*\n"]
            for idx, m in enumerate(chunk, i + 1):
                lines.append(
                    f"*{idx}. [{m['site']}] {m['title']}*\n"
                    f"・一致ワード: `{m['matched']}`\n"
                    f"・概要: {m['snippet']}\n"
                    f"・URL: {m['url']}\n"
                )
            send_slack_message("\n".join(lines))
    else:
        print("条件に一致する新着案件は0件でした。")


if __name__ == "__main__":
    main()
