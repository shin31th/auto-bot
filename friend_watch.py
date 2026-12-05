import json
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime
from playwright.sync_api import sync_playwright

# ================= ★設定エリア =================
YAHOO_CLIENT_ID = "dmVyPTIwMjUwNyZpZD1jWER6QjA4V1U2Jmhhc2g9TWpZMlltRTRNelV4TTJJek1HRm1OQQ"
FRIEND_GAS_URL = "https://google.com"
FRIEND_SLACK_URL = "ここにSlackWebhookURLを貼る"

WATCH_KEYWORDS = [
    "HG ガンプラ",
    "RG ガンプラ",
    "MG ガンプラ",
    "PG ガンプラ",
]

NG_WORDS = [
    "デカール", "塗料", "ニッパー", "ヤスリ", "スタンドのみ",
    "アクションベース", "空箱", "箱のみ", "説明書のみ", "ジャンク",
]
# ================================================

NOTIFIED_FILE = "notified_gunpla_v9.json"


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


def build_amazon_search_url(item_name: str) -> str:
    scheme = "https"
    host = ".".join(["www", "amazon", "co", "jp"])
    clean_kw = urllib.parse.quote(item_name[:35])
    return f"{scheme}://{host}/s?k={clean_kw}"


def search_yahoo(keyword: str, count: int = 12) -> list[dict]:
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
                "Amazon比較リンク": build_amazon_search_url(name),
            })
    except Exception as e:
        print(f"Yahoo! APIエラー ({keyword}): {e}")
    return items


def search_rakuten_playwright(keywords: list[str], max_per_kw: int = 10) -> list[dict]:
    """Playwrightで楽天市場のJS描画後の商品カードから正確に商品名・価格・URLを抜く"""
    scheme = "https"
    host = ".".join(["search", "rakuten", "co", "jp"])
    results = []
    seen_urls = set()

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
                url = f"{scheme}://{host}/search/mall/{encoded}/?f=1&s=4"
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    time.sleep(3.5)

                    cards = page.locator("div.searchresultitem")
                    count = 0
                    for i in range(cards.count()):
                        if count >= max_per_kw:
                            break
                        card = cards.nth(i)
                        link = card.locator('a[href*="item.rakuten.co.jp"]').first
                        if link.count() == 0:
                            continue

                        item_url = (link.get_attribute("href") or "").split("?")[0]
                        if not item_url or item_url in seen_urls:
                            continue

                        name = (link.get_attribute("title") or link.inner_text()).strip()
                        if len(name) < 6 or any(ng in name for ng in NG_WORDS):
                            continue

                        card_text = card.inner_text()
                        price_m = re.search(r"([0-9]{1,3}(?:,[0-9]{3})+)\s*円", card_text)
                        if not price_m:
                            continue
                        price_val = int(price_m.group(1).replace(",", ""))
                        if price_val <= 0:
                            continue

                        seen_urls.add(item_url)
                        results.append({
                            "取得日時": datetime.now().strftime("%Y-%m-%d %H:%M"),
                            "サイト": "楽天市場",
                            "検索グレード": kw,
                            "商品名": name,
                            "価格(円)": price_val,
                            "ショップ名": "楽天市場ショップ",
                            "商品URL": item_url,
                            "Amazon比較リンク": build_amazon_search_url(name),
                        })
                        count += 1
                    print(f"楽天市場 [{kw}]: {count}件取得")
                except Exception as e:
                    print(f"楽天市場スキップ ({kw}): {e}")

            browser.close()
    except Exception as e:
        print(f"Playwright起動エラー: {e}")

    return results


def send_to_spreadsheet(items: list[dict]):
    if not FRIEND_GAS_URL.startswith("https://"):
        return
    chunk_size = 10
    for i in range(0, len(items), chunk_size):
        chunk = items[i:i + chunk_size]
        encoded = urllib.parse.quote(json.dumps(chunk, ensure_ascii=False))
        get_url = f"{FRIEND_GAS_URL}?data={encoded}"
        try:
            with urllib.request.urlopen(get_url, timeout=25) as res:
                print(f"スプレッドシート転記完了 ({i+1}〜{i+len(chunk)}件目):", res.read().decode("utf-8"))
        except Exception as e:
            print(f"スプレッドシート送信エラー ({i+1}件目〜): {e}")
        time.sleep(1.0)


def send_to_slack(items: list[dict]):
    if not FRIEND_SLACK_URL.startswith("https://"):
        return
    lines = [f"🤖 *【Yahoo! × 楽天】新規ガンプラを {len(items)}件 検知しました！*\n"]
    for idx, it in enumerate(items[:10], 1):
        lines.append(
            f"*{idx}. 【{it['サイト']}】{it['商品名']}*\n"
            f"・価格: *{it['価格(円)']:,}円*（{it['ショップ名']}）\n"
            f"・購入リンク: {it['商品URL']}\n"
            f"・Amazon比較: {it['Amazon比較リンク']}\n"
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
    notified = load_notified()
    raw_items = []

    for kw in WATCH_KEYWORDS:
        raw_items.extend(search_yahoo(kw, count=12))
        time.sleep(1.0)

    raw_items.extend(search_rakuten_playwright(WATCH_KEYWORDS, max_per_kw=10))

    new_items = []
    for it in raw_items:
        url = it["商品URL"]
        if url and url not in notified:
            notified.add(url)
            new_items.append(it)

    save_notified(notified)

    if new_items:
        new_items.sort(key=lambda x: x["価格(円)"])
        print(f"新着合計 {len(new_items)}件 を検知！スプレッドシートへ転記します。")
        send_to_spreadsheet(new_items)
        send_to_slack(new_items)
    else:
        print("新規ガンプラは0件でした。")
