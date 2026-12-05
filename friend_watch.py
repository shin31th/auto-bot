import json
import time
import urllib.parse
import urllib.request
from datetime import datetime

YAHOO_CLIENT_ID = "dmVyPTIwMjUwNyZpZD1jWER6QjA4V1U2Jmhhc2g9TWpZMlltRTRNelV4TTJJek1HRm1OQQ"
# ★ステップ1で新しく発行したウェブアプリのURLを "" の内側に貼ってください
FRIEND_GAS_URL = "https://script.google.com/macros/s/AKfycbwCWx32JvPNgnfnUkOafaZxkakDYfp9kTcRzZHwypNQnyYPHg3OyM7WFwSUiKZLNhA0/exec"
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

NOTIFIED_FILE = "notified_gunpla_v6.json"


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


def search_yahoo(keyword: str, count: int = 15) -> list[dict]:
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
                "検索グレード": keyword,
                "商品名": name,
                "Yahoo価格(円)": hit.get("price", 0),
                "ショップ名": hit.get("seller", {}).get("name", ""),
                "Yahoo購入URL": hit.get("url", ""),
                "Amazon価格比較リンク": build_amazon_search_url(name),
            })
    except Exception as e:
        print(f"Yahoo! APIエラー ({keyword}): {e}")
    return items


def send_to_spreadsheet(items: list[dict]):
    """10件ずつ分割して確実にGASへ書き込む（405エラー完全回避）"""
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
    lines = [f"🤖 *【新規ガンプラ】新発売・予約開始を {len(items)}件 検知しました！*\n"]
    for idx, it in enumerate(items[:10], 1):
        lines.append(
            f"*{idx}. [{it['検索グレード']}] {it['商品名']}*\n"
            f"・Yahoo!価格: *{it['Yahoo価格(円)']:,}円*（{it['ショップ名']}）\n"
            f"・Yahoo!購入: {it['Yahoo購入URL']}\n"
            f"・Amazon比較: {it['Amazon価格比較リンク']}\n"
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
    new_items = []

    for kw in WATCH_KEYWORDS:
        found = search_yahoo(kw, count=15)
        for it in found:
            url = it["Yahoo購入URL"]
            if url and url not in notified:
                notified.add(url)
                new_items.append(it)
        time.sleep(1.0)

    save_notified(notified)

    if new_items:
        new_items.sort(key=lambda x: x["Yahoo価格(円)"])
        print(f"新着 {len(new_items)}件 を検知！スプレッドシートへ転記します。")
        send_to_spreadsheet(new_items)
        send_to_slack(new_items)
    else:
        print("新規ガンプラは0件でした。")
