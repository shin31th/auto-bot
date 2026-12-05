import html
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime

# ================= ★設定エリア =================
YAHOO_CLIENT_ID = "dmVyPTIwMjUwNyZpZD1jWER6QjA4V1U2Jmhhc2g9TWpZMlltRTRNelV4TTJJek1HRm1OQQ"

# 1. スプレッドシートのGASウェブアプリURL（現在あなたのテスト用URLを設定済み）
FRIEND_GAS_URL = "https://google.com"

# 2. Slack Webhook URL（ご友人から届いたらここに貼る）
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

NOTIFIED_FILE = "notified_gunpla_v8.json"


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
                "Amazon比較リンク": build_amazon_search_url(name),
            })
    except Exception as e:
        print(f"Yahoo! APIエラー ({keyword}): {e}")
    return items


def search_rakuten_no_api(keyword: str, max_items: int = 12) -> list[dict]:
    """APIキーなしで楽天市場の公開検索（新着順・在庫あり）から商品・価格を取得"""
    scheme = "https"
    host = ".".join(["search", "rakuten", "co", "jp"])
    encoded_kw = urllib.parse.quote(keyword)
    # f=1（在庫ありのみ）、s=4（新着順）
    url = f"{scheme}://{host}/search/mall/{encoded_kw}/?f=1&s=4"

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
    }
    items = []
    seen_urls = set()

    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as res:
            raw_html = res.read().decode("utf-8", errors="ignore")

        # 楽天市場検索結果の商品ブロック（searchresultitem）を分割して抽出
        blocks = re.split(r'data-track-itemid="[^"]+"', raw_html)[1:]
        for block in blocks:
            if len(items) >= max_items:
                break

            # 商品URL抽出
            url_m = re.search(r'href="(https://item\.rakuten\.co\.jp/[^"?]+/?)"', block)
            if not url_m:
                continue
            item_url = url_m.group(1)
            if item_url in seen_urls:
                continue

            # 商品名抽出（title属性またはリンク内テキスト）
            title_m = re.search(r'class="[^"]*title[^"]*"[^>]*>.*?<a[^>]*>(.*?)</a>', block, re.S)
            if not title_m:
                title_m = re.search(r'title="([^"]{8,})"', block)
            if not title_m:
                continue
            raw_title = re.sub(r"<[^>]+>", "", title_m.group(1))
            name = html.unescape(raw_title).strip()
            if len(name) < 6 or any(ng in name for ng in NG_WORDS):
                continue

            # 価格抽出（カンマ付き数字＋円）
            price_m = re.search(r'([0-9]{1,3}(?:,[0-9]{3})+)\s*円', block)
            if not price_m:
                continue
            price_val = int(price_m.group(1).replace(",", ""))
            if price_val <= 0:
                continue

            # ショップ名抽出（取れない場合は楽天市場）
            shop_m = re.search(r'class="[^"]*merchant[^"]*"[^>]*>.*?<a[^>]*>(.*?)</a>', block, re.S)
            shop_name = html.unescape(re.sub(r"<[^>]+>", "", shop_m.group(1))).strip() if shop_m else "楽天市場ショップ"

            seen_urls.add(item_url)
            items.append({
                "取得日時": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "サイト": "楽天市場",
                "検索グレード": keyword,
                "商品名": name,
                "価格(円)": price_val,
                "ショップ名": shop_name,
                "商品URL": item_url,
                "Amazon比較リンク": build_amazon_search_url(name),
            })
    except Exception as e:
        print(f"楽天市場取得スキップ ({keyword}): {e}")

    return items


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
        y_items = search_yahoo(kw, count=12)
        time.sleep(1.0)
        r_items = search_rakuten_no_api(kw, max_items=12)
        print(f"[{kw}] Yahoo!: {len(y_items)}件 / 楽天市場: {len(r_items)}件")
        raw_items.extend(y_items)
        raw_items.extend(r_items)
        time.sleep(2.0)

    new_items = []
    for it in raw_items:
        url = it["商品URL"]
        if url and url not in notified:
            notified.add(url)
            new_items.append(it)

    save_notified(notified)

    if new_items:
        # 価格の安い順に並べ替えてYahoo!と楽天を比較しやすく出力
        new_items.sort(key=lambda x: x["価格(円)"])
        print(f"新着合計 {len(new_items)}件 を検知！スプレッドシートへ転記します。")
        send_to_spreadsheet(new_items)
        send_to_slack(new_items)
    else:
        print("新規ガンプラは0件でした。")
