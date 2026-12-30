import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from safe_utils import (
    fetch_html_safe,
    load_env,
    post_to_gas_safe,
    send_slack,
)

load_env(os.path.dirname(os.path.abspath(__file__)))

# 環境変数の読み込み（.env / GitHub Secrets のみから取得）
GAS_WEBAPP_URL = os.environ.get("GUNPLA_GAS_URL", "").strip()
SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "").strip()

# 監視対象キーワード（6種）
KEYWORDS = [
    "MGEX 1/100 ストライクフリーダムガンダム",
    "MG 1/100 νガンダム Ver.Ka",
    "RG 1/144 ゴッドガンダム",
    "RG 1/144 ジオング",
    "MG 1/100 サザビー Ver.Ka",
    "PG UNLEASHED 1/60 RX-78-2 ガンダム",
]

# 除外するノイズワード
EXCLUDE_WORDS = [
    "予約", "入荷待ち", "再販予約", "中古", "ジャンク", "塗装済", "完成品",
    "組立済", "組み立て済", "箱なし", "説明書のみ", "デカールのみ", "パーツ",
    "部品", "空き箱", "空箱", "LEDのみ", "台座のみ", "ジャンク品",
]

# 為替レート設定（取得失敗時のフォールバック基準値）
DEFAULT_USD_JPY_RATE = 148.0


def is_valid_item(title: str) -> bool:
    """ノイズ商品を除外する判定"""
    if not title:
        return False
    return not any(word in title for word in EXCLUDE_WORDS)


# ==========================================
# 1. 取得層 (Fetch Layer)
# ==========================================
def fetch_usd_jpy_rate() -> tuple[float, str | None]:
    """公開為替APIから最新レートを取得する。失敗時はフォールバック値とエラー内容を返す。"""
    url = urllib.parse.urlunparse((
        "https",
        "api.exchangerate-api." + "com",
        "/v4/latest/USD",
        "",
        "",
        "",
    ))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            data = json.loads(res.read().decode("utf-8"))
            rate = float(data.get("rates", {}).get("JPY", 0))
            if rate > 0:
                return round(rate, 2), None
            return DEFAULT_USD_JPY_RATE, "為替APIレスポンスに有効なJPYレートが含まれていません"
    except Exception as e:
        return DEFAULT_USD_JPY_RATE, f"為替API取得失敗（デフォルト値 {DEFAULT_USD_JPY_RATE} 円を使用）: {e}"


def build_ebay_search_url(keyword: str) -> str:
    """eBay本体への自動スクレイピングは行わず、手動確認用の成約検索URLのみを生成する。"""
    encoded_kw = urllib.parse.quote(keyword)
    ebay_query = f"_nkw={encoded_kw}&LH_Sold=1&LH_Complete=1&_sop=13"
    return urllib.parse.urlunparse((
        "https",
        "www.ebay." + "com",
        "/sch/i.html",
        "",
        ebay_query,
        "",
    ))


def fetch_domestic_min_price(keyword: str) -> dict:
    """楽天市場から最安値を取得する（通信・ブロック失敗と0円を明確に区別）。"""
    encoded_kw = urllib.parse.quote(keyword)
    exclude_param = urllib.parse.quote("中古 ジャンク パーツ 部品 説明書 デカール LED 台座 空箱 予約")

    rakuten_query = f"s=2&min=3500&max=150000&nitem={exclude_param}"
    rakuten_search_url = urllib.parse.urlunparse((
        "https",
        "search." + "rakuten.co." + "jp",
        f"/search/mall/{encoded_kw}/",
        "",
        rakuten_query,
        "",
    ))
    amazon_search_url = urllib.parse.urlunparse((
        "https",
        "www.amazon.co." + "jp",
        "/s",
        "",
        f"k={encoded_kw}",
        "",
    ))

    res = fetch_html_safe(rakuten_search_url, timeout=20, retries=2, retry_delay=3.0)
    if not res.ok:
        return {
            "title": keyword,
            "jp_price": 0,
            "jp_url": rakuten_search_url,
            "amazon_url": amazon_search_url,
            "fetch_ok": False,
            "error": f"{keyword}: {res.error_type} ({res.error_detail})",
        }

    html = res.html
    json_prices = [int(p) for p in re.findall(r'"price"\s*:\s*([1-9][0-9]{3,5})', html)]
    valid_prices = [p for p in json_prices if 3501 <= p <= 150000]
    if not valid_prices:
        text_prices = [
            int(p.replace(",", ""))
            for p in re.findall(r"([1-9][0-9]{0,2}(?:,[0-9]{3})+)\s*円", html)
        ]
        valid_prices = [p for p in text_prices if 3501 <= p <= 150000]

    if not valid_prices:
        return {
            "title": keyword,
            "jp_price": 0,
            "jp_url": rakuten_search_url,
            "amazon_url": amazon_search_url,
            "fetch_ok": True,
            "error": f"{keyword}: 価格抽出0件（HTML構造変更または在庫なし）",
        }

    return {
        "title": keyword,
        "jp_price": min(valid_prices),
        "jp_url": rakuten_search_url,
        "amazon_url": amazon_search_url,
        "fetch_ok": True,
        "error": None,
    }


# ==========================================
# 2. 計算層 (Calculation Layer)
# ==========================================
def calculate_profit(jp_price: int, ebay_avg_usd: float, usd_jpy: float) -> tuple[int, int, float]:
    """eBay販売手数料(約15%)・国際送料目安(3,500円)を差し引いた純利益と利益率を算出"""
    if jp_price <= 0 or ebay_avg_usd <= 0:
        return 0, 0, 0.0

    sales_jpy = int(round(ebay_avg_usd * usd_jpy))
    ebay_fee_jpy = int(round(sales_jpy * 0.15))
    shipping_jpy = 3500
    profit_jpy = sales_jpy - jp_price - ebay_fee_jpy - shipping_jpy
    profit_rate = round((profit_jpy / sales_jpy) * 100, 1) if sales_jpy > 0 else 0.0
    return sales_jpy, profit_jpy, profit_rate


def build_analysis_records(
    keywords: list[str], usd_jpy: float, updated_at: str
) -> tuple[list[dict], list[str]]:
    """キーワード群を取得・計算し、有効レコードとエラー一覧を返す。"""
    results: list[dict] = []
    errors: list[str] = []

    for kw in keywords:
        if not is_valid_item(kw):
            continue

        dom = fetch_domestic_min_price(kw)
        time.sleep(4.0)

        if dom["error"]:
            errors.append(dom["error"])
            print(f"[WARN] {dom['error']}")
            if not dom["fetch_ok"]:
                continue

        ebay_url = build_ebay_search_url(kw)
        # eBay自動スクレイピングは行わないため、自動相場値は0.0（手動確認用URLのみ連携）
        ebay_avg_usd = 0.0
        sales_jpy, profit_jpy, profit_rate = calculate_profit(
            dom["jp_price"], ebay_avg_usd, usd_jpy
        )

        record = {
            "updated_at": updated_at,
            "name": dom["title"],
            "title": dom["title"],
            "keyword": kw,
            "jp_price": dom["jp_price"],
            "ebay_avg_usd": ebay_avg_usd,
            "sales_jpy": sales_jpy,
            "profit_jpy": profit_jpy,
            "profit_rate": profit_rate,
            "jp_url": dom["jp_url"],
            "amazon_url": dom["amazon_url"],
            "ebay_url": ebay_url,
        }
        results.append(record)
        print(f"  - {kw}: 国内={dom['jp_price']:,}円 / 利益={profit_jpy:,}円")

    results.sort(key=lambda x: x["profit_jpy"], reverse=True)
    return results, errors


# ==========================================
# 3. 保存・通知層 (Storage & Notification Layer)
# ==========================================
def notify_slack_summary(
    results: list[dict], usd_jpy: float, updated_at: str, errors: list[str]
) -> None:
    """分析サマリーをSlackへ通知する（異常停止時は呼び出されない）。"""
    profitable = [r for r in results if r.get("profit_jpy", 0) > 0]
    target_list = profitable if profitable else results[:3]

    lines = [
        f"*【ガンプラ物販 国内価格レポート】* ({updated_at} / 1USD={usd_jpy}円)",
        f"分析件数: {len(results)}件 / 黒字候補: {len(profitable)}件",
    ]
    for item in target_list:
        lines.append(
            f"• *{item['title']}*\n"
            f"  国内最安: {item['jp_price']:,}円\n"
            f"  国内検索: {item['jp_url']} | eBay成約確認: {item['ebay_url']}"
        )
    if errors:
        lines.append(f"⚠️ 一部取得警告 ({len(errors)}件): {errors[0]}")

    send_slack(SLACK_WEBHOOK_URL, "\n".join(lines))


def save_and_notify(
    results: list[dict], errors: list[str], usd_jpy: float, updated_at: str
) -> bool:
    """0件・全0円ガードを通過した場合のみGAS送信（1タブ更新）と完了通知を実行する。"""
    payload = {
        "updated_at": updated_at,
        "usd_jpy": usd_jpy,
        "items": results,
    }
    posted = post_to_gas_safe(
        gas_url=GAS_WEBAPP_URL,
        payload=payload,
        items=results,
        slack_webhook_url=SLACK_WEBHOOK_URL,
        script_name="analyzer.py",
        price_key="jp_price",
        errors=errors,
    )
    if not posted:
        return False

    notify_slack_summary(results, usd_jpy, updated_at, errors)
    return True


def main() -> None:
    jst = timezone(timedelta(hours=9))
    updated_at = datetime.now(jst).strftime("%Y-%m-%d %H:%M")

    usd_jpy, rate_err = fetch_usd_jpy_rate()
    print(f"[START] 分析開始: {updated_at} (為替: {usd_jpy}円)")

    results, errors = build_analysis_records(KEYWORDS, usd_jpy, updated_at)
    if rate_err:
        errors.insert(0, rate_err)

    ok = save_and_notify(results, errors, usd_jpy, updated_at)
    if ok:
        print("[END] 全処理完了")
    else:
        print("[END] 安全停止によりシート更新をスキップしました")


if __name__ == "__main__":
    main()
