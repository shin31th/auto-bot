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

INCLUDE_KEYWORDS = [
    "Python", "スクレイピング", "自動化", "API", "GAS",
    "スプレッドシート", "データ収集", "抽出", "通知", "Slack", "LINE", "AI", "Gemini"
]

EXCLUDE_KEYWORDS = [
    "タスク", "アンケート", "モニター", "文字起こし", "記事作成", "ライター", "動画編集", "AIX",
    "テレアポ", "営業代行"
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

def is_keyword_matched(text: str, keywords: list[str]) -> bool:
    lower_text = text.lower()
    for kw in keywords:
        kw_lower = kw.lower()
        if re.match(r"^[a-z0-9]+$", kw_lower):
            if re.search(rf"(?<![a-z0-9]){re.escape(kw_lower)}(?![a-z0-9])", lower_text):
                return True
        else:
            if kw_lower in lower_text:
                return True
    return False

def extract_price_from_card(anchor_element) -> str:
    card_text = anchor_element.evaluate("""el => {
        const card = el.closest('li, article, tr, [class*="job"], [class*="item"], [class*="cassette"], [class*="request"]');
        return card ? card.innerText : (el.parentElement ? el.parentElement.innerText : '');
    }""")
    price_match = re.search(
        r"([0-9,]+円\s*[〜~]\s*[0-9,]+円|[0-9,]+円以上|[0-9,]+円以下|[0-9,]+円)",
        card_text
    )
    return price_match.group(1) if price_match else "詳細ページ参照"

def scrape_crowdworks(page) -> list[dict]:
    host = ".".join(["crowdworks", "jp"])
    target_url = urllib.parse.urlunparse((
        "https", host, "/public/jobs/search", "", "category_id=226&order=new", ""
    ))
    results = []
    seen_ids = set()

    try:
        page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(3000)

        for a in page.query_selector_all("a"):
            href = a.get_attribute("href") or ""
            m = re.match(r"^/public/jobs/(\d+)$", href)
            if not m:
                continue

            item_id = f"cw_{m.group(1)}"
            if item_id in seen_ids:
                continue

            title = re.sub(r"\s+", " ", a.inner_text() or "").strip()
            if len(title) < 8:
                continue

            seen_ids.add(item_id)
            if is_keyword_matched(title, EXCLUDE_KEYWORDS) or not is_keyword_matched(title, INCLUDE_KEYWORDS):
                continue

            price = extract_price_from_card(a)
            job_url = urllib.parse.urlunparse(("https", host, href, "", "", ""))
            results.append({
                "site": "クラウドワークス",
                "item_id": item_id,
                "title": title,
                "price": price,
                "url": job_url
            })
            if len(results) >= 3:
                break
    except Exception as e:
        print(f"[クラウドワークス] スクレイピングエラー: {e}")

    print(f"[クラウドワークス] フィルタ通過: {len(results)}件")
    return results

def scrape_lancers(page) -> list[dict]:
    host = ".".join(["www", "lancers", "jp"])
    target_url = urllib.parse.urlunparse((
        "https", host, "/work/search/system", "", "open=1&sort=started", ""
    ))
    results = []
    seen_ids = set()

    try:
        page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(3000)
        print("[ランサーズ] ページタイトル:", page.title())

        anchors = page.query_selector_all("a")
        detail_links = [a.get_attribute("href") or "" for a in anchors if "/work/detail/" in (a.get_attribute("href") or "")]
        print(f"[ランサーズ] /work/detail/ リンク数: {len(detail_links)}件")

        for a in anchors:
            href = a.get_attribute("href") or ""
            m = re.search(r"/work/detail/(\d+)", href)
            if not m:
                continue

            job_num = m.group(1)
            item_id = f"lc_{job_num}"
            if item_id in seen_ids:
                continue

            title = re.sub(r"\s+", " ", a.inner_text() or "").strip()
            if len(title) < 8:
                continue

            seen_ids.add(item_id)
            if is_keyword_matched(title, EXCLUDE_KEYWORDS) or not is_keyword_matched(title, INCLUDE_KEYWORDS):
                continue

            price = extract_price_from_card(a)
            job_url = urllib.parse.urlunparse(("https", host, f"/work/detail/{job_num}", "", "", ""))
            results.append({
                "site": "ランサーズ",
                "item_id": item_id,
                "title": title,
                "price": price,
                "url": job_url
            })
            if len(results) >= 3:
                break
    except Exception as e:
        print(f"[ランサーズ] スクレイピングエラー: {e}")

    print(f"[ランサーズ] フィルタ通過: {len(results)}件")
    return results

def scrape_coconala(page) -> list[dict]:
    host = ".".join(["coconala", "com"])
    target_url = urllib.parse.urlunparse((
        "https", host, "/requests", "", "category_id=11&recruiting=true", ""
    ))
    results = []
    seen_ids = set()

    try:
        page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(3000)

        for a in page.query_selector_all("a"):
            href = a.get_attribute("href") or ""
            m = re.search(r"/requests/(\d+)", href)
            if not m:
                continue

            job_num = m.group(1)
            item_id = f"cc_{job_num}"
            if item_id in seen_ids:
                continue

            title = re.sub(r"\s+", " ", a.inner_text() or "").strip()
            if len(title) < 8:
                continue

            seen_ids.add(item_id)
            if is_keyword_matched(title, EXCLUDE_KEYWORDS) or not is_keyword_matched(title, INCLUDE_KEYWORDS):
                continue

            price = extract_price_from_card(a)
            job_url = urllib.parse.urlunparse(("https", host, f"/requests/{job_num}", "", "", ""))
            results.append({
                "site": "ココナラ",
                "item_id": item_id,
                "title": title,
                "price": price,
                "url": job_url
            })
            if len(results) >= 3:
                break
    except Exception as e:
        print(f"[ココナラ] スクレイピングエラー: {e}")

    print(f"[ココナラ] フィルタ通過: {len(results)}件")
    return results

def fetch_target_items() -> list[dict]:
    all_matched = []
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

            all_matched.extend(scrape_crowdworks(page))
            all_matched.extend(scrape_lancers(page))
            all_matched.extend(scrape_coconala(page))

            browser.close()
    except Exception as e:
        print(f"ブラウザ起動エラー: {e}")

    print(f"合計フィルタ通過案件数: {len(all_matched)}件")
    return all_matched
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

def generate_proposal(site, title, price):
    if not GEMINI_API_KEY:
        return "※GEMINI_API_KEYが設定されていません。"

    host = "generativelanguage." + "googleapis.com"
    models = get_available_flash_models()

    prompt = f"""
あなたは優秀なPythonエンジニアです。以下のクラウドソーシング案件（{site}）に対して、クライアントに響く簡潔な応募文（300文字程度）と、技術的な実装アプローチ案（箇条書き3点）を作成してください。

【サイト】{site}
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
        site = item["site"]
        item_id = item["item_id"]
        title = item["title"]
        price = item["price"]
        url = item["url"]

        cursor.execute("SELECT price FROM items WHERE item_id = ?", (item_id,))
        row = cursor.fetchone()

        if row is None:
            print(f"新規検知 [{site}]: {title}")
            proposal = generate_proposal(site, title, price)
            msg = (
                f"🆕 *新着案件を検知しました！（{site}）*\n"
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
            print(f"価格変更検知 [{site}]: {title} ({row[0]} -> {price})")
            msg = (
                f"💰 *案件の予算変更を検知しました！（{site}）*\n"
                f"*案件名:* {title}\n"
                f"*旧予算:* {row[0]} → *新予算:* {price}\n"
                f"*URL:* {url}"
            )
            send_slack_notification(msg)

            cursor.execute(
                "UPDATE items SET price = ?, updated_at = CURRENT_TIMESTAMP WHERE item_id = ?",
                (price, item_id)
            )
            conn.commit()

    conn.close()

if __name__ == "__main__":
    main()
