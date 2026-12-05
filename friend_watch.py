import json
import random
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime
from playwright.sync_api import sync_playwright

# ================= ★設定エリア =================
YAHOO_CLIENT_ID = "dmVyPTIwMjUwNyZpZD1jWER6QjA4V1U2Jmhhc2g9TWpZMlltRTRNelV4TTJJek1HRm1OQQ"

# 1. スプレッドシートのGASウェブアプリURL（"" の内側に貼る）
FRIEND_GAS_URL = "https://google.com"

# 2. Slack Webhook URL（使わない場合は "" のまま）
FRIEND_SLACK_URL = "ここにSlackWebhookURLを貼る"

# 3. 監視するガンプラ主要グレード（上限価格なし）
WATCH_KEYWORDS = [
    "HG ガンプラ",
    "RG ガンプラ",
    "MG ガンプラ",
    "PG ガンプラ",
]

# 4. 本体キット以外の小物・工具を弾く除外ワード
NG_WORDS = [
    "デカール", "塗料", "ニッパー", "ヤスリ", "スタンドのみ",
    "アクションベース", "空箱", "箱のみ", "説明書のみ", "ジャンク",
]
# ================================================

NOTIFIED_FILE = "notified_friend.json"


def load_notified() -> set:
    try:
        with open(NOTIFIED_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return set(data) if isinstance(data, list) else set()
    except Exception:
        return set()


def save_notified(urls: set):
    trimmed = list(urls)[-4000:]
    with open(NOTIFIED_FILE, "w", encoding="utf-8") as f:
        json.dump(trimmed, f, ensure_ascii=False, indent=2)


def search_yahoo(keyword: str, count: int = 15) -> list[dict]:
    """Yahoo!ショッピング公式APIから新着・在庫ありを取得"""
    scheme = "https"
    host = ".".join(["shopping", "yahooapis", "jp"])
    path = "/".join(["", "ShoppingWebService", "V3", "itemSearch"])
    endpoint = f"{scheme}://{host}{path}"

    params = {
        "appid": YAHOO_CLIENT_ID,
        "query": keyword,
        "in_stock": "true",
        "sort": "-release_date",
        "results": count,
    }
    url = f"{endpoint}?{urllib.parse.urlencode(params)}"
    items = []
    try:
        with urllib.request.urlopen(urllib.request.Request(url), timeout=15) as res:
            data = json.loads(res.read().decode("utf-8"))
        for hit in data.get("hits", []):
            name = hit.get("name", "")
            if any(ng in name for ng in NG_WORDS):
                continue
            items.append({
                "取得日時": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "サイト": "Yahoo!",
                "検索グレード": keyword,
                "商品名": name,
                "価格(円)": hit.get("price", 0),
                "ショップ名": hit.get("seller", {}).get("name", ""),
                "商品URL": hit.get("url", ""),
            })
    except Exception as e:
        print(f"Yahoo! APIエラー ({keyword}): {e}")
    return items


def search_amazon_all(keywords: list[str], max_per_kw: int = 10) -> list[dict]:
    """Amazonの公開検索結果（新着順）から在庫あり・価格表示あり商品を抽出"""
    scheme = "https"
    host = ".".join(["www", "amazon", "co", "jp"])
    results = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                locale="ja-JP",
            )
            page = context.new_page()

            for kw in keywords:
                encoded = urllib.parse.quote(kw)
                url = f"{scheme}://{host}/s?k={encoded}&s=date-desc-rank"
                print(f"Amazon検索中: {kw}")
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    time.sleep(random.uniform(3.0, 4.5))

                    cards = page.locator('div[data-component-type="s-search-result"]')
                    count = 0
                    for i in range(cards.count()):
                        if count >= max_per_kw:
                            break
                        card = cards.nth(i)
                        asin = card.get_attribute("data-asin") or ""
                        if not asin:
                            continue

                        title_el = card.locator("h2 span").first
                        price_el = card.locator("span.a-price-whole").first

                        if title_el.count() == 0 or price_el.count() == 0:
                            continue

                        name = title_el.inner_text().strip()
                        if len(name) < 5 or any(ng in name for ng in NG_WORDS):
                            continue

                        price_str = re.sub(r"[^0-9]", "", price_el.inner_text())
                        if not price_str:
                            continue

                        clean_url = f"{scheme}://{host}/dp/{asin}"
                        results.append({
                            "取得日時": datetime.now().strftime("%Y-%m-%d %H:%M"),
                            "サイト": "Amazon",
                            "検索グレード": kw,
                            "商品名": name,
                            "価格(円)": int(price_str),
                            "ショップ名": "Amazonマーケット/公式",
                            "商品URL": clean_url,
                        })
                        count += 1
                except Exception as e:
                    print(f"Amazon取得スキップ ({kw}): {e}")

            browser.close()
    except Exception as e:
        print(f"Playwright起動エラー: {e}")

    return results


def send_to_spreadsheet(items: list[dict]):
    if not FRIEND_GAS_URL.startswith("https://"):
        print("GAS URL未設定のためスプレッドシート転記をスキップ")
        return
    payload = json.dumps(items, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        FRIEND_GAS_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            print("スプレッドシート比較表へ転記完了:", res.read().decode("utf-8"))
    except Exception as e:
        print(f"スプレッドシート送信エラー: {e}")


def send_to_slack(items: list[dict]):
    if not FRIEND_SLACK_URL.startswith("https://"):
        print("Slack URL未設定のためSlack通知をスキップ")
        return
    lines = [f"🤖 *【Yahoo! × Amazon】新規ガンプラを {len(items)}件 検知しました！*\n"]
    for idx, it in enumerate(items[:10], 1):
        lines.append(
            f"*{idx}. 【{it['サイト']}】{it['商品名']}*\n"
            f"・価格: *{it['価格(円)']:,}円*（{it['ショップ名']}）\n"
            f"・購入リンク: {it['商品URL']}\n"
        )
    payload = json.dumps({"text": "\n".join(lines)}).encode("utf-8")
    req = urllib.request.Request(
        FRIEND_SLACK_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            print("Slack通知完了:", res.status)
    except Exception as e:
        print(f"Slack送信エラー: {e}")


if __name__ == "__main__":
    if not FRIEND_GAS_URL.startswith("https://") and not FRIEND_SLACK_URL.startswith("https://"):
        print("URL設定待ちのため処理を待機します。")
    else:
        notified = load_notified()
        raw_items = []

        for kw in WATCH_KEYWORDS:
            raw_items.extend(search_yahoo(kw, count=15))
            time.sleep(1.0)

        raw_items.extend(search_amazon_all(WATCH_KEYWORDS, max_per_kw=10))

        new_items = []
        for it in raw_items:
            url = it["商品URL"]
            if url and url not in notified:
                notified.add(url)
                new_items.append(it)

        save_notified(notified)

        if new_items:
            new_items.sort(key=lambda x: x["価格(円)"])
            print(f"新着 {len(new_items)}件 を検知！（Yahoo! ＋ Amazon 比較リスト）")
            send_to_spreadsheet(new_items)
            send_to_slack(new_items)
        else:
            print("新規ガンプラは0件でした。")
