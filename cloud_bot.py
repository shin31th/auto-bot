import os
import sqlite3
import json
import urllib.request

SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
DB_PATH = "jobs.db"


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
    return [
        {
            "item_id": "job_1009",
            "title": "【Python】ECサイトの価格監視とSlack自動通知ツールの開発",
            "price": "50,000円 〜 100,000円",
            "url": "https://crowdworks.jp"
        }
    ]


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
                # 優先順位順に並べ替え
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
