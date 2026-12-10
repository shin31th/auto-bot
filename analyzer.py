import os
import re
import html
import json
import time
import urllib.parse
import urllib.request

# 登録済みのSecretsのみ使用
GAS_WEBAPP_URL = os.environ.get("GAS_WEBAPP_URL", "").strip()
SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "").strip() or os.environ.get("SLACK_URL", "").strip()

TARGET_ITEMS = [
    {"name": "MG 1/100 サザビー Ver.Ka", "query": "MG 1/100 サザビー Ver.Ka", "ebay_query": "MG 1/100 Sazabi Ver.Ka", "weight_g": 1800},
    {"name": "RG 1/144 ジオング", "query": "RG 1/144 ジオング", "ebay_query": "RG 1/144 Zeong", "weight_g": 850},
    {"name": "HGUC 1/144 ナイチンゲール", "query": "HGUC 1/144 ナイチンゲール", "ebay_query": "HGUC 1/144 Nightingale", "weight_g": 1600},
    {"name": "RG 1/144 Hi-νガンダム", "query": "RG 1/144 Hi-νガンダム", "ebay_query": "RG 1/144 Hi-Nu Gundam", "weight_g": 800},
    {"name": "PG UNLEASHED 1/60 RX-78-2 ガンダム", "query": "PG UNLEASHED 1/60 RX-78-2 ガンダム", "ebay_query": "PG UNLEASHED 1/60 RX-78-2 Gundam", "weight_g": 3200},
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
}

def strip_html(raw_html):
    no_script = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_html, flags=re.DOTALL | re.IGNORECASE)
    return html.unescape(re.sub(r"<[^>]+>", " ", no_script))

def get_usd_jpy_rate():
    api_url = "https://" + "api.frankfurter." + "app/latest?from=USD&to=JPY"
    try:
        req = urllib.request.Request(api_url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=10) as res:
            data = json.loads(res.read().decode("utf-8"))
            rate = float(data["rates"]["JPY"])
            print(f"[INFO] 現在の為替レート: 1 USD = {rate} JPY")
            return rate
    except Exception as e:
        print(f"[WARN] 為替API取得エラー（160.0円を使用）: {e}")
        return 160.0

def fetch_domestic_lowest_price(keyword):
    """海外IP制限がない駿河屋公開検索から国内通販の最安値（円）を取得"""
    encoded_kw = urllib.parse.quote(keyword)
    surugaya_url = "https://" + "www.suruga-ya." + "jp/search?category=&search_word=" + encoded_kw + "&inStock=On"
    rakuten_link = "https://" + "search.rakuten." + "co.jp/search/mall/" + encoded_kw + "/?s=2&used=0"
    try:
        req = urllib.request.Request(surugaya_url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=15) as res:
            raw_html = res.read().decode("utf-8", errors="ignore")
        plain = strip_html(raw_html)
        prices = []
        # 駿河屋の価格表記（￥12,345 または 12,345円）から本体価格帯を抽出
        for m in re.finditer(r"[￥¥]\s*(\d{1,3}(?:,\d{3})+)|(\d{1,3}(?:,\d{3})+)\s*円", plain):
            num_str = m.group(1) or m.group(2)
            val = int(num_str.replace(",", ""))
            if 3000 <= val <= 150000:
                prices.append(val)
        if prices:
            return min(prices), surugaya_url
        print(f"[WARN] 国内価格ヒット0件 ({keyword})")
        return 0, rakuten_link
    except Exception as e:
        print(f"[ERROR] 国内価格取得失敗 ({keyword}): {e}")
        return 0, rakuten_link


def fetch_ebay_avg_price(ebay_query):
    """APIキー不要・海外IP制限回避でeBayのUSD相場を取得（公開RSS＋公開検索インデックス）"""
    encoded_q = urllib.parse.quote(ebay_query)
    ebay_page_url = "https://" + "www.ebay." + "com/sch/i.html?_nkw=" + encoded_q + "&LH_BIN=1&LH_ItemCondition=1000"
    rss_url = ebay_page_url + "&_rss=1"
    prices = []

    # 1. eBay公式公開RSSフィードからUSD価格を取得
    try:
        req = urllib.request.Request(rss_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as res:
            xml_text = res.read().decode("utf-8", errors="ignore")
        for m in re.finditer(r"\$\s*(\d{2,4}(?:\.\d{2})?)", xml_text):
            val = float(m.group(1))
            if 30.0 <= val <= 1500.0:
                prices.append(val)
    except Exception as e:
        print(f"[WARN] eBay RSSスキップ ({ebay_query}): {e}")

    # 2. RSSが空の場合は公開検索エンジン（DuckDuckGo HTML）経由でeBay出品価格を抽出
    if not prices:
        ddg_url = "https://" + "html.duckduckgo." + "com/html/?q=" + urllib.parse.quote("site:https://ebay.com " + ebay_query)
        try:
            req = urllib.request.Request(ddg_url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=15) as res:
                ddg_html = res.read().decode("utf-8", errors="ignore")
            plain = strip_html(ddg_html)
            for m in re.finditer(r"\$\s*(\d{2,4}(?:\.\d{2})?)", plain):
                val = float(m.group(1))
                if 30.0 <= val <= 1500.0:
                    prices.append(val)
        except Exception as e:
            print(f"[ERROR] eBay検索インデックス取得失敗 ({ebay_query}): {e}")

    if prices:
        # 上位10件の平均相場を算出
        sample = sorted(prices)[:10]
        avg_usd = round(sum(sample) / len(sample), 2)
        return avg_usd, ebay_page_url

    return 0.0, ebay_page_url

def estimate_shipping_jpy(weight_g):
    if weight_g <= 1000:
        return 2400
    elif weight_g <= 2000:
        return 3400
    else:
        return 4800

def send_slack_notification(results, usd_jpy):
    if not SLACK_WEBHOOK_URL:
        print("[WARN] SLACK_WEBHOOK_URL 未設定")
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
            f"　国内最安: `{r['domestic_jpy']:,}円` ｜ eBay平均: `${r['ebay_usd']}` (`{r['ebay_jpy']:,}円`)\n"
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
    if not GAS_WEBAPP_URL:
        print("[WARN] GAS_WEBAPP_URL 未設定")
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
    results = []

    for item in TARGET_ITEMS:
        dom_jpy, dom_url = fetch_domestic_lowest_price(item["query"])
        ebay_usd, ebay_url = fetch_ebay_avg_price(item["ebay_query"])
        ebay_jpy = int(ebay_usd * usd_jpy)
        shipping_jpy = estimate_shipping_jpy(item["weight_g"])
        fee_jpy = int(ebay_jpy * 0.15)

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
        print(f"[RESULT] {item['name']} -> 国内:{dom_jpy}円 / eBay:${ebay_usd} / 利益:{profit_jpy}円 ({profit_rate}%)")
        time.sleep(1.5)

    results.sort(key=lambda x: x["profit_jpy"], reverse=True)
    send_slack_notification(results, usd_jpy)
    post_to_gas_dashboard(results, usd_jpy)
    print("=== 全処理完了 ===")

if __name__ == "__main__":
    main()


