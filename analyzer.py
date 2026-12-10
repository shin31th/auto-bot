import os
import re
import json
import time
import urllib.parse
import urllib.request
from bs4 import BeautifulSoup

# 環境変数（GitHub Secretsから自動読み込み）
GAS_WEBAPP_URL = os.environ.get("GAS_WEBAPP_URL", "").strip()
SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "").strip()
EBAY_CLIENT_ID = os.environ.get("EBAY_CLIENT_ID", "").strip()
EBAY_CLIENT_SECRET = os.environ.get("EBAY_CLIENT_SECRET", "").strip()

# 監視対象リスト（ガンプラ人気・プレ値モデル例）
TARGET_ITEMS = [
    {"name": "MG 1/100 サザビー Ver.Ka", "query": "MG 1/100 サザビー Ver.Ka", "ebay_query": "MG 1/100 Sazabi Ver.Ka", "weight_g": 1800},
    {"name": "RG 1/144 ジオング", "query": "RG 1/144 ジオング", "ebay_query": "RG 1/144 Zeong", "weight_g": 850},
    {"name": "HGUC 1/144 ナイチンゲール", "query": "HGUC 1/144 ナイチンゲール", "ebay_query": "HGUC 1/144 Nightingale", "weight_g": 1600},
    {"name": "RG 1/144 Hi-νガンダム", "query": "RG 1/144 Hi-νガンダム", "ebay_query": "RG 1/144 Hi-Nu Gundam", "weight_g": 800},
    {"name": "PG UNLEASHED 1/60 RX-78-2 ガンダム", "query": "PG UNLEASHED 1/60 ガンダム", "ebay_query": "PG UNLEASHED 1/60 RX-78-2 Gundam", "weight_g": 3200},
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
}

def get_usd_jpy_rate():
    """海外IP制限なしの公開為替APIからUSD/JPYを取得（失敗時は150.0円をフォールバック）"""
    api_url = "https://" + "api.frankfurter." + "app/latest?from=USD&to=JPY"
    try:
        req = urllib.request.Request(api_url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=10) as res:
            data = json.loads(res.read().decode("utf-8"))
            rate = float(data["rates"]["JPY"])
            print(f"[INFO] 現在の為替レート: 1 USD = {rate} JPY")
            return rate
    except Exception as e:
        print(f"[WARN] 為替API取得エラー（デフォルト150.0円を使用）: {e}")
        return 150.0

def fetch_rakuten_lowest_price(keyword):
    """海外IPでも403ブロックされない楽天市場の公開検索ページから新品最安値を取得"""
    encoded_kw = urllib.parse.quote(keyword)
    base_url = "https://" + "search.rakuten." + "co.jp/search/mall/" + encoded_kw + "/?s=2&used=0"
    try:
        req = urllib.request.Request(base_url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=15) as res:
            html = res.read().decode("utf-8", errors="ignore")
        soup = BeautifulSoup(html, "html.parser")
        prices = []
        # 楽天検索結果の価格要素・テキストから抽出（極端なパーツ売り等の1,500円未満は除外）
        for tag in soup.select("[class*='price']"):
            text = tag.get_text(strip=True).replace(",", "")
            m = re.search(r"(\d{4,6})円", text)
            if m:
                val = int(m.group(1))
                if 1500 <= val <= 150000:
                    prices.append(val)
        if not prices:
            # フォールバック：ページ全体の「〇〇円」表記から妥当価格帯を抽出
            for m in re.finditer(r"(\d{1,3}(?:,\d{3})+)\s*円", soup.get_text()):
                val = int(m.group(1).replace(",", ""))
                if 2000 <= val <= 150000:
                    prices.append(val)
        if prices:
            lowest = min(prices)
            return lowest, base_url
        return 0, base_url
    except Exception as e:
        print(f"[ERROR] 楽天価格取得失敗 ({keyword}): {e}")
        return 0, base_url
def get_ebay_oauth_token():
    """eBay Browse API用のOAuthトークンを取得"""
    if not EBAY_CLIENT_ID or not EBAY_CLIENT_SECRET:
        return None
    import base64
    token_url = "https://" + "api.ebay." + "com/identity/v1/oauth2/token"
    creds = base64.b64encode(f"{EBAY_CLIENT_ID}:{EBAY_CLIENT_SECRET}".encode()).decode()
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Authorization": f"Basic {creds}",
    }
    body = "grant_type=client_credentials&scope=" + urllib.parse.quote("https://" + "api.ebay." + "com/oauth/api_scope")
    try:
        req = urllib.request.Request(token_url, data=body.encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=15) as res:
            data = json.loads(res.read().decode("utf-8"))
            return data.get("access_token")
    except Exception as e:
        print(f"[WARN] eBayトークン取得失敗（公開検索フォールバックへ切替）: {e}")
        return None

def fetch_ebay_avg_price(ebay_query, token=None):
    """eBayの相場価格（USD）を取得（API優先・未設定時は公開検索ページから抽出）"""
    search_page_url = "https://" + "www.ebay." + "com/sch/i.html?_nkw=" + urllib.parse.quote(ebay_query) + "&LH_BIN=1&LH_ItemCondition=1000"
    if token:
        api_url = "https://" + "api.ebay." + "com/buy/browse/v1/item_summary/search?q=" + urllib.parse.quote(ebay_query) + "&limit=10&filter=conditions:{NEW}"
        headers = {"Authorization": f"Bearer {token}", "X-EBAY-C-MARKETPLACE-ID": "EBAY_US"}
        try:
            req = urllib.request.Request(api_url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as res:
                data = json.loads(res.read().decode("utf-8"))
                items = data.get("itemSummaries", [])
                usd_prices = [float(it["price"]["value"]) for it in items if it.get("price", {}).get("currency") == "USD"]
                if usd_prices:
                    avg_usd = round(sum(usd_prices) / len(usd_prices), 2)
                    return avg_usd, search_page_url
        except Exception as e:
            print(f"[WARN] eBay API検索失敗 ({ebay_query}): {e}")

    # フォールバック：eBay公開検索HTMLからUSD価格を抽出
    try:
        req = urllib.request.Request(search_page_url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=15) as res:
            html = res.read().decode("utf-8", errors="ignore")
        prices = []
        for m in re.finditer(r"\$\s*(\d{2,4}(?:\.\d{2})?)", html):
            val = float(m.group(1))
            if 25.0 <= val <= 1500.0:
                prices.append(val)
        if prices:
            sample = sorted(prices)[:10]
            return round(sum(sample) / len(sample), 2), search_page_url
    except Exception as e:
        print(f"[ERROR] eBay HTML取得失敗 ({ebay_query}): {e}")
    return 0.0, search_page_url

def estimate_shipping_jpy(weight_g):
    """重量に応じた国際宅配便（FedEx/DHL/クーリエ）目安送料"""
    if weight_g <= 1000:
        return 2400
    elif weight_g <= 2000:
        return 3400
    else:
        return 4800

def send_slack_notification(results, usd_jpy):
    """利益上位・全分析結果をSlackへ自動通知"""
    if not SLACK_WEBHOOK_URL:
        print("[WARN] SLACK_WEBHOOK_URL が未設定のためSlack通知をスキップ")
        return
    profitable = [r for r in results if r["profit_jpy"] > 0]
    lines = [f"*【国内EC × eBay 自動相場・利益分析レポート】*（為替: 1ドル = {usd_jpy}円）"]
    if profitable:
        lines.append(f"🔥 *利益見込みあり: {len(profitable)}件* / 全{len(results)}件中\n")
    else:
        lines.append(f"📊 全{len(results)}件の相場スキャン完了（現在プラス利益案件なし）\n")

    for r in results:
        mark = "💰" if r["profit_jpy"] > 0 else "▫️"
        lines.append(
            f"{mark} *{r['name']}*\n"
            f"　国内最安(楽天): `{r['domestic_jpy']:,}円` ｜ eBay平均: `${r['ebay_usd']}` (`{r['ebay_jpy']:,}円`)\n"
            f"　見込利益: *{r['profit_jpy']:+,}円*（利益率: *{r['profit_rate']}%*）"
        )

    payload = json.dumps({"text": "\n".join(lines)}).encode("utf-8")
    req = urllib.request.Request(SLACK_WEBHOOK_URL, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            print(f"[INFO] Slack通知送信完了: HTTP {res.status}")
    except Exception as e:
        print(f"[ERROR] Slack通知エラー: {e}")

def post_to_gas_dashboard(results, usd_jpy):
    """GAS（doPost）へ分析結果JSONを送信しスプレッドシート＆グラフを更新"""
    if not GAS_WEBAPP_URL:
        print("[WARN] GAS_WEBAPP_URL が未設定のためGAS送信をスキップ")
        return
    payload = json.dumps({
        "usd_jpy": usd_jpy,
        "items": results
    }).encode("utf-8")
    req = urllib.request.Request(GAS_WEBAPP_URL, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            resp_text = res.read().decode("utf-8", errors="ignore")
            print(f"[INFO] GASダッシュボード更新成功: HTTP {res.status} / {resp_text[:120]}")
    except Exception as e:
        print(f"[ERROR] GAS送信エラー: {e}")

def main():
    print("=== 国内EC × eBay 自動利益分析バッチ開始 ===")
    usd_jpy = get_usd_jpy_rate()
    ebay_token = get_ebay_oauth_token()
    results = []

    for item in TARGET_ITEMS:
        dom_jpy, dom_url = fetch_rakuten_lowest_price(item["query"])
        ebay_usd, ebay_url = fetch_ebay_avg_price(item["ebay_query"], ebay_token)
        ebay_jpy = int(ebay_usd * usd_jpy)
        shipping_jpy = estimate_shipping_jpy(item["weight_g"])
        fee_jpy = int(ebay_jpy * 0.15)  # eBay販売手数料＋決済手数料（約15%）

        if dom_jpy > 0 and ebay_jpy > 0:
            profit_jpy = ebay_jpy - dom_jpy - shipping_jpy - fee_jpy
            profit_rate = round((profit_jpy / ebay_jpy) * 100, 1)
        else:
            profit_jpy = 0
            profit_rate = 0.0

        amazon_url = "https://" + "www.amazon." + "co.jp/s?k=" + urllib.parse.quote(item["query"])
        results.append({
            "name": item["name"],
            "domestic_jpy": dom_jpy,
            "ebay_usd": ebay_usd,
            "ebay_jpy": ebay_jpy,
            "shipping_jpy": shipping_jpy,
            "fee_jpy": fee_jpy,
            "profit_jpy": profit_jpy,
            "profit_rate": profit_rate,
            "rakuten_url": dom_url,
            "amazon_url": amazon_url,
            "ebay_url": ebay_url,
        })
        print(f"[RESULT] {item['name']} -> 楽天:{dom_jpy}円 / eBay:${ebay_usd} / 利益:{profit_jpy}円 ({profit_rate}%)")
        time.sleep(1.5)

    # 利益額の大きい順にソート
    results.sort(key=lambda x: x["profit_jpy"], reverse=True)
    send_slack_notification(results, usd_jpy)
    post_to_gas_dashboard(results, usd_jpy)
    print("=== 全処理完了 ===")

if __name__ == "__main__":
    main()
