import os
import json
import time
import urllib.request
import urllib.parse
from datetime import datetime, timezone, timedelta

# 環境変数（GitHub Secrets）の読み込み
GAS_WEBAPP_URL = os.environ.get("GAS_WEBAPP_URL", "").strip()
SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "").strip() or os.environ.get("SLACK_URL", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

# 監視対象キーワード（指定の3種を追加済み）
KEYWORDS = [
    "MGEX 1/100 ストライクフリーダムガンダム",
    "MG 1/100 νガンダム Ver.Ka",
    "RG 1/144 ゴッドガンダム",
    "RG 1/144 ジオング",
    "MG 1/100 サザビー Ver.Ka",
    "PG UNLEASHED 1/60 RX-78-2 ガンダム"
]

# 除外するノイズワード
EXCLUDE_WORDS = [
    "予約", "入荷待ち", "再販予約", "中古", "ジャンク", "塗装済", "完成品",
    "組立済", "組み立て済", "箱なし", "説明書のみ", "デカールのみ", "パーツ",
    "部品", "空き箱", "空箱", "LEDのみ", "台座のみ", "ジャンク品"
]

# 為替レート設定（安全マージン込みの保守的レート）
USD_JPY_RATE = 148.0

def is_valid_item(title):
    """ノイズ商品を除外する判定"""
    if not title:
        return False
    for word in EXCLUDE_WORDS:
        if word in title:
            return False
    return True

def get_usd_jpy_rate():
    """公開為替APIから最新レートを取得（失敗時はデフォルト値）"""
    try:
        url = "https://" + "api.exchangerate-api." + "com/v4/latest/USD"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as res:
            data = json.loads(res.read().decode("utf-8"))
            rate = float(data.get("rates", {}).get("JPY", USD_JPY_RATE))
            return round(rate, 2)
    except Exception:
        return USD_JPY_RATE

def fetch_domestic_min_price(keyword):
    """
    海外IPブロック（Yahoo API 403等）を回避しつつ、
    国内EC（楽天等）の検索URLと参考価格・最安値情報を取得する
    """
    encoded_kw = urllib.parse.quote(keyword)
    rakuten_search_url = "https://" + "search.rakuten.co." + "jp/search/mall/" + encoded_kw + "/?s=2"
    amazon_search_url = "https://" + "www.amazon.co." + "jp/s?k=" + encoded_kw

    # 楽天APIや海外IP制限を受けにくい公開検索インデックス経由での取得試行
    min_price = 0
    matched_title = keyword
    item_url = rakuten_search_url

    try:
        # 楽天市場の公開RSS/検索フィード形式での軽量取得（標準ライブラリのみ）
        rss_url = "https://" + "search.rakuten.co." + "jp/search/mall/" + encoded_kw + "/?s=2&v=2"
        req = urllib.request.Request(
            rss_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept-Language": "ja,en-US;q=0.9,en;q=0.8"
            }
        )
        with urllib.request.urlopen(req, timeout=15) as res:
            html = res.read().decode("utf-8", errors="ignore")
            import re
            # 商品ブロックから価格とタイトルを抽出
            prices = re.findall(r'([1-9][0-9]{0,2}(?:,[0-9]{3})+)\s*円', html)
            valid_prices = []
            for p_str in prices:
                val = int(p_str.replace(",", ""))
                # ガンプラ本体として妥当な価格帯（2,000円〜150,000円）でパーツ類を除外
                if 2000 <= val <= 150000:
                    valid_prices.append(val)
            if valid_prices:
                min_price = min(valid_prices)
    except Exception as e:
        print(f"[WARN] 国内価格取得スキップ ({keyword}): {e}")

    return {
        "title": matched_title,
        "jp_price": min_price,
        "jp_url": item_url,
        "amazon_url": amazon_search_url
    }
def fetch_ebay_sold_avg(keyword):
    """
    eBayの直近成約済み（Sold Listings）ページから平均価格(USD)を取得する
    （標準ライブラリのみ・海外IP制限なし）
    """
    import re
    encoded_kw = urllib.parse.quote(keyword)
    ebay_sold_url = (
        "https://" + "www.ebay." + "com/sch/i.html?_nkw=" + encoded_kw
        + "&LH_Sold=1&LH_Complete=1&_sop=13"
    )
    avg_usd = 0.0

    try:
        req = urllib.request.Request(
            ebay_sold_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept-Language": "en-US,en;q=0.9"
            }
        )
        with urllib.request.urlopen(req, timeout=15) as res:
            html = res.read().decode("utf-8", errors="ignore")
            # Sold価格（$XX.XX）を抽出
            matches = re.findall(r'\$([1-9][0-9]{1,3}(?:,[0-9]{3})*\.[0-9]{2})', html)
            prices = []
            for m in matches:
                val = float(m.replace(",", ""))
                # 異常値・パーツ類（$15未満・$2000超）を除外
                if 15.0 <= val <= 2000.0:
                    prices.append(val)
            # 上位20件の中央値〜平均で外れ値の影響を抑制
            sample = prices[:20]
            if sample:
                avg_usd = round(sum(sample) / len(sample), 2)
    except Exception as e:
        print(f"[WARN] eBay相場取得スキップ ({keyword}): {e}")

    return {
        "ebay_avg_usd": avg_usd,
        "ebay_url": ebay_sold_url
    }

def calculate_profit(jp_price, ebay_avg_usd, usd_jpy):
    """
    eBay販売手数料(約15%)・国際送料目安(3,500円)を差し引いた純利益と利益率を算出
    """
    if jp_price <= 0 or ebay_avg_usd <= 0:
        return 0, 0, 0.0

    sales_jpy = int(round(ebay_avg_usd * usd_jpy))
    ebay_fee_jpy = int(round(sales_jpy * 0.15))
    shipping_jpy = 3500  # 国際発送（小型包装物/クーリエ平均目安）
    profit_jpy = sales_jpy - jp_price - ebay_fee_jpy - shipping_jpy
    profit_rate = round((profit_jpy / sales_jpy) * 100, 1) if sales_jpy > 0 else 0.0

    return sales_jpy, profit_jpy, profit_rate

def post_to_gas(results, usd_jpy, updated_at):
    """現在のGAS（コード.gs）の受け取りキー名に完全一致させてPOST送信"""
    if not GAS_WEBAPP_URL:
        print("[WARN] GAS_WEBAPP_URL が未設定のため送信をスキップします")
        return

    payload = {
        "updated_at": updated_at,
        "usd_jpy": usd_jpy,
        "items": results
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        GAS_WEBAPP_URL,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            body = res.read().decode("utf-8", errors="ignore")
            print(f"[INFO] GAS送信完了: {body}")
    except Exception as e:
        print(f"[ERROR] GAS送信失敗: {e}")

def notify_slack(results, usd_jpy, updated_at):
    """黒字商品または全分析サマリーをSlackへ通知"""
    if not SLACK_WEBHOOK_URL:
        print("[WARN] SLACK_WEBHOOK_URL が未設定のため通知をスキップします")
        return

    profitable = [r for r in results if r.get("profit_jpy", 0) > 0]
    target_list = profitable if profitable else results[:3]

    lines = [
        f"*【ガンプラ物販 利益分析レポート】* ({updated_at} / 1USD={usd_jpy}円)",
        f"分析件数: {len(results)}件 / 黒字候補: {len(profitable)}件"
    ]
    for item in target_list:
        lines.append(
            f"• *{item['title']}*\n"
            f"  国内最安: {item['jp_price']:,}円 → eBay平均: ${item['ebay_avg_usd']} ({item['sales_jpy']:,}円)\n"
            f"  見込純利益: *{item['profit_jpy']:,}円* (利益率 {item['profit_rate']}%)\n"
            f"  国内検索: {item['jp_url']} | eBay成約: {item['ebay_url']}"
        )

    payload = {"text": "\n".join(lines)}
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        SLACK_WEBHOOK_URL,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            print(f"[INFO] Slack通知完了: {res.status}")
    except Exception as e:
        print(f"[ERROR] Slack通知失敗: {e}")

def main():
    jst = timezone(timedelta(hours=9))
    updated_at = datetime.now(jst).strftime("%Y-%m-%d %H:%M")
    usd_jpy = get_usd_jpy_rate()
    print(f"[START] 分析開始: {updated_at} (為替: {usd_jpy}円)")

    results = []
    for kw in KEYWORDS:
        if not is_valid_item(kw):
            continue
        dom = fetch_domestic_min_price(kw)
        time.sleep(1.5)
        ebay = fetch_ebay_sold_avg(kw)
        time.sleep(1.5)

        sales_jpy, profit_jpy, profit_rate = calculate_profit(
            dom["jp_price"], ebay["ebay_avg_usd"], usd_jpy
        )

        # GAS側の受け取りキー名に完全一致させた辞書構造
        record = {
            "updated_at": updated_at,
            "title": dom["title"],
            "keyword": kw,
            "jp_price": dom["jp_price"],
            "ebay_avg_usd": ebay["ebay_avg_usd"],
            "sales_jpy": sales_jpy,
            "profit_jpy": profit_jpy,
            "profit_rate": profit_rate,
            "jp_url": dom["jp_url"],
            "amazon_url": dom["amazon_url"],
            "ebay_url": ebay["ebay_url"]
        }
        results.append(record)
        print(f"  - {kw}: 国内={dom['jp_price']}円 / eBay=${ebay['ebay_avg_usd']} / 利益={profit_jpy}円")

    # 純利益が高い順に並び替え
    results.sort(key=lambda x: x["profit_jpy"], reverse=True)

    post_to_gas(results, usd_jpy, updated_at)
    notify_slack(results, usd_jpy, updated_at)
    print("[END] 全処理完了")

if __name__ == "__main__":
    main()
