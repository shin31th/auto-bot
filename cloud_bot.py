import json
import os
import re
import sqlite3
import urllib.parse
import urllib.request
from playwright.sync_api import sync_playwright

SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
DB_PATH = "jobs.db"

# 抽出したいキーワード（いずれかを含む案件を取得）
INCLUDE_KEYWORDS = [
    "Python", "スクレイピング", "自動化", "API", "GAS",
    "スプレッドシート", "データ収集", "抽出", "通知", "Slack", "LINE", "AI", "Gemini"
]

# 除外したいキーワード（いずれかを含む案件を除外）
EXCLUDE_KEYWORDS = [
    "タスク", "アンケート", "モニター", "文字起こし", "記事作成", "ライター", "動画編集"
]


def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS items (
            item_id TEXT PRIMARY KEY,
            title TEXT,
            price TEXT,
            url TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    return conn


def fetch_target_items():
    cw_host = ".".join(["crowdworks", "jp"])
    # システム開発・運用カテゴリの新着順一覧URLを安全に組み立て
    target_url = urllib.parse.urlunparse((
        "https", cw_host, "/public/jobs/search", "", "category_id=226&order=new", ""
    ))

    matched_items = []
    seen_ids = set()

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                ),
                locale="ja-JP",
            )
            page = context.new_page()
            page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(3000)  # JS描画待機

            anchors = page.query_selector_all("a")
            for a in anchors:
                href = a.get_attribute("href") or ""
                # /public/jobs/1234567 の形式のみ抽出
                m = re.match(r"^/public/jobs/(\d+)$", href)
                if not m:
                    continue

                job_num = m.group(1)
                item_id = f"cw_{job_num}"
                if item_id in seen_ids:
                    continue

                raw_title = a.inner_text() or ""
                title = re.sub(r"\s+", " ", raw_title).strip()
                if len(title) < 8:
                    continue

                seen_ids.add(item_id)
                lower_title = title.lower()

                # 除外キーワード判定
                if any(ex.lower() in lower_title for ex in EXCLUDE_KEYWORDS):
                    continue

                # 希望キーワード判定
                if not any(inc.lower() in lower_title for inc in INCLUDE_KEYWORDS):
                    continue

                # 親要素のテキストから予算（円）を簡易抽出
                price = "詳細ページ参照"
                parent_text = a.evaluate("el => el.parentElement ? el.parentElement.innerText : ''")
                price_match = re.search(r"([0-9,]+円\s*[〜~]\s*[0-9,]+円|[0-9,]+円)", parent_text)
                if price_match:
                    price = price_match.group(1)

                job_url = urllib.parse.urlunparse(("https", cw_host, href, "", "", ""))
                matched_items.append({
                    "item_id": item_id,
                    "title": title,
                    "price": price,
                    "url": job_url
                })

                # テスト時の通知過多・API制限防止のため最大3件まで
                if len(matched_items) >= 3:
                    break

            browser.close()
    except Exception as e:
        print(f"スクレイピングエラー: {e}")

    print(f"フィルタ通過案件数: {len(matched_items)}件")
    return matched_items


def get_available_flash_models():
    host = "generativelanguage." + "googleapis.com"
    list_url = f"https://{host}/v1beta/models?key={GEMINI_API_KEY}"
    candidates = [
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.6-flash",
        "gemini-4-hydrogen"
    ]
    try:
        with urllib.request.urlopen(list_url) as res:
            data = json.loads(res.read().decode("utf-8"))
            available = [
                m["name"].replace("models/", "")
                for m in data.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])
                and ("flash" in m["name"] or "hydrogen" in m["name"])
            ]
            if available:
                ordered = [c for c in candidates if c in available]
                for a in available:
                    if a not in ordered:
                        ordered.append(a)
                return ordered
    except Exception:
        pass
    return candidates


def generate_proposal(title, price):
    if not GEMINI_API_KEY:
        return "※GEMINI_API_KEYが設定されていません。"

    host = "generativelanguage." + "googleapis.com"
    models = get_available_flash_models()

    prompt = f"""
あなたは優秀なPythonエンジニアです。以下のクラウドソーシング案件に対して、クライアントに響く簡潔な応募文（300文字程度）と、技術的な実装アプローチ案（箇条書き3点）を作成してください。

【案件タイトル】{title}
【予算】{price}
"""

    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt}
                ]
            }
        ]
    }

    last_error = ""
    for model in models:
        path = f"/v1beta/models/{model}:generateContent"
        url = f"https://{host}{path}?key={GEMINI_API_KEY}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        try:
            with urllib.request.urlopen(req) as res:
                result = json.loads(res.read().decode("utf-8"))
                return f"（使用モデル: {model}）\n" + result["candidates"][0]["content"]["parts"][0]["text"]
        except Exception as e:
            last_error = f"{model}: {e}"
            continue

    return f"Gemini API エラー: {last_error}"


def send_slack_notification(message):
    if not SLACK_WEBHOOK_URL:
        print("SLACK_WEBHOOK_URLが設定されていません。")
        return

    payload = {"text": message}
    req = urllib.request.Request(
        SLACK_WEBHOOK_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    try:
        with urllib.request.urlopen(req) as res:
            print("Slack通知成功:", res.status)
    except Exception as e:
        print("Slack通知エラー:", e)


def main():
    conn = init_db()
    cursor = conn.cursor()
    items = fetch_target_items()

    for item in items:
        item_id = item["item_id"]
        title = item["title"]
        price = item["price"]
        url = item["url"]

        cursor.execute("SELECT price FROM items WHERE item_id = ?", (item_id,))
        row = cursor.fetchone()

        if row is None:
            print(f"新規検知: {title}")
            proposal = generate_proposal(title, price)
            msg = (
                f"🆕 *新着案件を検知しました！*\n"
                f"*案件名:* {title}\n"
                f"*予算:* {price}\n"
                f"*URL:* {url}\n\n"
                f"🤖 *Gemini 応募文・実装案:*\n{proposal}"
            )
            send_slack_notification(msg)

            cursor.execute(
                "INSERT INTO items (item_id, title, price, url) VALUES (?, ?, ?, ?)",
                (item_id, title, price, url)
            )
            conn.commit()

        elif row[0] != price:
            print(f"価格変更検知: {title} ({row[0]} -> {price})")
            msg = (
                f"🔄 *条件（価格）が変更されました！*\n"
                f"*案件名:* {title}\n"
                f"*変更前:* {row[0]} → *変更後:* {price}\n"
                f"*URL:* {url}"
            )
            send_slack_notification(msg)

            cursor.execute(
                "UPDATE items SET price = ?, updated_at = CURRENT_TIMESTAMP WHERE item_id = ?",
                (price, item_id)
            )
            conn.commit()
        else:
            print(f"変更なし: {title}")

    conn.close()


if __name__ == "__main__":
    main()
