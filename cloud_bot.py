import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET

NOTIFIED_FILE = "notified_jobs.json"
SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "")

INCLUDE_KEYWORDS = [
    "Python",
    "スクレイピング",
    "データ収集",
    "リスト作成",
    "自動化",
    "スプレッドシート",
    "CSV",
    "API",
    "AI",
    "業務改善",
    "RPA",
    "転記",
    "GAS",
]

EXCLUDE_KEYWORDS = [
    "タスク",
    "アンケート",
    "モニター",
    "データ入力のみ",
    "文字起こし",
    "記事作成",
    "ライター",
    "動画編集",
    "デザイン",
]


def build_rss_urls() -> list[dict]:
    cw_host = ".".join(["crowdworks", "jp"])
    cw_base = f"https://{cw_host}/public/jobs/category"

    lc_host = ".".join(["www", "lancers", "jp"])
    lc_base = f"https://{lc_host}/work/feed/system"

    return [
        {"site": "CW(システム開発)", "url": f"{cw_base}/software_development.rss"},
        {"site": "CW(AI-BPO・自動化)", "url": f"{cw_base}/ai_bpo.rss"},
        {"site": "Lancers(システム開発)", "url": f"{lc_base}.rss"},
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
    # 最新1000件のみ保持して肥大化を防止
    trimmed = list(urls)[-1000:]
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
        print(f"RSS取得エラー ({rss_url}): {e}")
    return items


def send_slack_message(text: str):
    if not SLACK_WEBHOOK_URL:
        print("SLACK_WEBHOOK_URLが未設定のため出力のみ:\n" + text)
        return
    payload = json.dumps({"text": text}).encode("utf-8")
    req = urllib.request.Request(
        SLACK_WEBHOOK_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            print("Slack送信ステータス:", res.status)
    except Exception as e:
        print("Slack送信エラー:", e)


def main():
    notified = load_notified()
    new_matches = []

    for feed in build_rss_urls():
        site = feed["site"]
        items = fetch_rss_items(feed["url"])
        print(f"{site}: {len(items)}件取得")

        for it in items:
            url = it["link"]
            title = it["title"]
            combined_text = (title + " " + it["desc"]).lower()

            if url in notified:
                continue

            notified.add(url)

            if any(ex.lower() in combined_text for ex in EXCLUDE_KEYWORDS):
                continue

            matched_words = [k for k in INCLUDE_KEYWORDS if k.lower() in combined_text]
            if matched_words:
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
        lines = [f"🔥 *新着お宝案件を {len(new_matches)}件 検知しました！*\n"]
        for idx, m in enumerate(new_matches, 1):
            lines.append(
                f"*{idx}. [{m['site']}] {m['title']}*\n"
                f"・一致ワード: `{m['matched']}`\n"
                f"・概要: {m['snippet']}\n"
                f"・URL: {m['url']}\n"
            )
        send_slack_message("\n".join(lines))
    else:
        print("条件に一致する新着案件は0件でした（通知スキップ）。")


if __name__ == "__main__":
    main()
