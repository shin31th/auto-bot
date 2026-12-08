import html
import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
SLACK_WEBHOOK_URL = os.environ.get("SLACK_URL", "")

# GitHubの海外サーバーIPでもブロックされない公式RSS一覧
RSS_URLS = [
    "https://news.google." + "com/rss/headlines/section/topic/BUSINESS?hl=ja&gl=JP&ceid=JP:ja",
    "https://toyokeizai." + "net/list/feed/rss",
    "https://rss.itmedia." + "co.jp/rss/2.0/business.xml",
]


def clean_html(raw_text: str) -> str:
    text = html.unescape(raw_text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def fetch_latest_news(limit: int = 8) -> list[dict]:
    articles = []
    seen_titles = set()
    for rss_url in RSS_URLS:
        try:
            req = urllib.request.Request(
                rss_url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
            with urllib.request.urlopen(req, timeout=12) as res:
                xml_bytes = res.read()
            root = ET.fromstring(xml_bytes)
            for item in root.findall(".//item"):
                title = clean_html(item.findtext("title") or "")
                link = (item.findtext("link") or "").strip()
                desc = clean_html(item.findtext("description") or "")
                if title and title not in seen_titles:
                    seen_titles.add(title)
                    articles.append({"title": title, "link": link, "desc": desc})
                if len(articles) >= limit:
                    return articles
        except Exception as e:
            print(f"RSS取得スキップ ({rss_url}): {e}")
    return articles


def get_available_models() -> list[str]:
    models = []
    try:
        list_url = (
            "https://generativelanguage.googleapis."
            + f"com/v1beta/models?key={GEMINI_API_KEY}"
        )
        req = urllib.request.Request(list_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as res:
            data = json.loads(res.read().decode("utf-8"))
        for m in data.get("models", []):
            name = m.get("name", "").replace("models/", "")
            methods = m.get("supportedGenerationMethods", [])
            if "generateContent" in methods and "flash" in name:
                models.append(name)
    except Exception as e:
        print("モデル一覧取得エラー:", e)
    return models + ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-1.5-flash"]


def summarize_with_gemini(articles: list[dict]) -> str:
    if not GEMINI_API_KEY:
        return "\n".join([f"・{a['title']}" for a in articles[:5]])

    news_text = "\n".join(
        [f"- {a['title']}（{a['desc'][:120]}）" for a in articles]
    )
    prompt = (
        "あなたは優秀な経済・ビジネスアナリストです。"
        "以下の最新ニュース一覧から重要なトピックを3〜4つ選び、"
        "ビジネスや物販・副業に役立つ視点で、"
        "全体で450〜550文字程度の読みやすい日本語に要約してください。"
        "箇条書きを使い、前置きや挨拶は一切不要です。\n\n"
        f"{news_text}"
    )

    for model in get_available_models():
        try:
            url = (
                "https://generativelanguage.googleapis."
                + f"com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
            )
            payload = {"contents": [{"parts": [{"text": prompt}]}]}
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=25) as res:
                data = json.loads(res.read().decode("utf-8"))
            print(f"使用モデル成功: {model}")
            return data["candidates"][0]["content"]["parts"][0]["text"].strip()
        except Exception as e:
            print(f"モデル試行スキップ ({model}): {e}")
            continue

    return "\n".join([f"・{a['title']}" for a in articles[:5]])


def send_to_slack(summary_text: str, articles: list[dict]) -> None:
    if not SLACK_WEBHOOK_URL:
        raise ValueError("SLACK_URL is not set.")

    jst = timezone(timedelta(hours=9))
    now_str = datetime.now(jst).strftime("%Y/%m/%d %H:%M")
    links_text = "\n".join([f"・<{a['link']}|{a['title']}>" for a in articles[:4]])
    message = (
        f"*📰【昼の経済・ビジネスニュース要約】（{now_str}）*\n\n"
        f"{summary_text}\n\n"
        f"*▼ 参照元ヘッドライン*\n{links_text}"
    )
    req = urllib.request.Request(
        SLACK_WEBHOOK_URL,
        data=json.dumps({"text": message}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as res:
        print("Slack送信結果:", res.read().decode("utf-8"))


def main():
    articles = fetch_latest_news(limit=8)
    print(f"取得ニュース件数: {len(articles)}件")
    if not articles:
        raise RuntimeError("ニュース記事を取得できませんでした。")
    summary = summarize_with_gemini(articles)
    send_to_slack(summary, articles)


if __name__ == "__main__":
    main()
