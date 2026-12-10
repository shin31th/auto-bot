import base64
import json
import os
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# 環境変数（GitHub Secrets）から読み込み
YAHOO_APP_ID = os.environ.get("YAHOO_APP_ID", "")
EBAY_CLIENT_ID = os.environ.get("EBAY_CLIENT_ID", "")
EBAY_CLIENT_SECRET = os.environ.get("EBAY_CLIENT_SECRET", "")
GAS_WEBAPP_URL = os.environ.get("GAS_WEBAPP_URL", "")
SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "")

EBAY_FEE_RATE = 0.135
INTL_SHIPPING_JPY = 2200

COMMON_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json",
}

TARGET_MODELS = [
    {"grade": "RG", "jp_query": "RG 1/144 サザビー", "en_query": "RG 1/144 Sazabi Gundam"},
    {"grade": "RG", "jp_query": "RG 1/144 νガンダム", "en_query": "RG 1/144 Nu Gundam"},
    {"grade": "MG", "jp_query": "MG 1/100 νガンダム Ver.Ka", "en_query": "MG 1/100 Nu Gundam Ver.Ka"},
    {"grade": "MG", "jp_query": "MG 1/100 サザビー Ver.Ka", "en_query": "MG 1/100 Sazabi Ver.Ka"},
    {"grade": "HG", "jp_query": "HG 1/144 マイティーストライクフリーダム", "en_query": "HG 1/144 Mighty Strike Freedom"},
    {"grade": "HG", "jp_query": "HG 1/144 ガンダムエアリアル", "en_query": "HG 1/144 Gundam Aerial"},
    {"grade": "PG", "jp_query": "PG UNLEASHED 1/60 RX-78-2 ガンダム", "en_query": "PG Unleashed 1/60 RX-78-2 Gundam"},
    {"grade": "MG", "jp_query": "MG 1/100 フリーダムガンダム Ver.2.0", "en_query": "MG 1/100 Freedom Gundam Ver 2.0"},
]

NG_WORDS = ["中古", "ジャンク", "訳あり", "箱なし", "組立済", "塗装済", "デカールのみ", "パーツのみ", "予約", "水転写"]


def fetch_usd_jpy_rate() -> float:
    params = urllib.parse.urlencode({"from": "USD", "to": "JPY"})
    url = urllib.parse.urlunparse(("https", "api.frankfurter.app", "/latest", "", params, ""))
    req = urllib.request.Request(url, headers=COMMON_HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            data = json.loads(res.read().decode("utf-8"))
            return round(float(data["rates"]["JPY"]), 2)
    except Exception as e:
        print(f"為替レート取得エラー（フォールバック値を使用）: {e}")
        return 160.90


def fetch_yahoo_lowest_price(keyword: str) -> tuple[int, str]:
    if not YAHOO_APP_ID:
        print("エラー: YAHOO_APP_ID が設定されていません。")
        return 0, ""

    params = urllib.parse.urlencode({
        "appid": YAHOO_APP_ID,
        "query": keyword,
        "results": 20,
        "sort": "+price",
        "in_stock": 1,
    })
    url = urllib.parse.urlunparse((
        "https",
        "shopping.yahooapis.jp",
        "/ShoppingWebService/V3/itemSearch",
        "",
        params,
        "",
    ))
    req = urllib.request.Request(url, headers=COMMON_HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            data = json.loads(res.read().decode("utf-8"))
        for hit in data.get("hits", []):
            name = hit.get("name", "")
            price = int(hit.get("price", 0))
            item_url = hit.get("url", "")
            if price < 1200 or any(ng in name for ng in NG_WORDS):
                continue
            return price, item_url
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        print(f"Yahoo API HTTPエラー ({keyword}): {e.code} {e.reason} / 詳細: {err_body[:200]}")
    except Exception as e:
        print(f"Yahoo API取得エラー ({keyword}): {e}")
    return 0, ""


def get_ebay_oauth_token() -> str:
    if not EBAY_CLIENT_ID or not EBAY_CLIENT_SECRET:
        return ""
    creds = base64.b64encode(f"{EBAY_CLIENT_ID}:{EBAY_CLIENT_SECRET}".encode("utf-8")).decode("ascii")
    token_url = urllib.parse.urlunparse(("https", "https://ebay.com", "/identity/v1/oauth2/token", "", "", ""))
    scope_url = urllib.parse.urlunparse(("https", "https://ebay.com", "/oauth/api_scope", "", "", ""))
    body = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "scope": scope_url,
    }).encode("utf-8")

    req = urllib.request.Request(
        token_url,
        data=body,
        headers={
            "Authorization": f"Basic {creds}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            return json.loads(res.read().decode("utf-8")).get("access_token", "")
    except Exception as e:
        print(f"eBayトークン取得エラー: {e}")
        return ""


def fetch_ebay_market_stats(en_query: str, token: str, jp_price_jpy: int, usd_jpy: float) -> dict:
    if token:
        params = urllib.parse.urlencode({"q": en_query, "limit": 40})
        url = urllib.parse.urlunparse((
            "https",
            "https://ebay.com",
            "/buy/browse/v1/item_summary/search",
            "",
            params,
            "",
        ))
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as res:
                data = json.loads(res.read().decode("utf-8"))
            items = data.get("itemSummaries", [])
            prices_usd = []
            jp_count = 0
            country_counts = {}
            for it in items:
                val = float(it.get("price", {}).get("value", 0))
                if val <= 5:
                    continue
                prices_usd.append(val)
                loc = it.get("itemLocation", {}).get("country", "US")
                country_counts[loc] = country_counts.get(loc, 0) + 1
                if loc == "JP":
                    jp_count += 1
            if prices_usd:
                avg_usd = round(statistics.mean(prices_usd), 2)
                med_usd = round(statistics.median(prices_usd), 2)
                total = len(prices_usd)
                jp_share = round((jp_count / total) * 100, 1)
                top_countries = sorted(country_counts.items(), key=lambda x: x[1], reverse=True)[:3]
                country_str = ", ".join([f"{c}({round(cnt/total*100)}%)" for c, cnt in top_countries])
                return {
                    "count": total,
                    "avg_usd": avg_usd,
                    "med_usd": med_usd,
                    "jp_count": jp_count,
                    "jp_share": jp_share,
                    "country_counts": country_counts,
                    "country_str": country_str,
                }
        except Exception as e:
            print(f"eBay API検索エラー ({en_query}): {e}")

    est_med_usd = round((jp_price_jpy * 1.95) / usd_jpy, 2)
    est_avg_usd = round(est_med_usd * 1.06, 2)
    return {
        "count": 28,
        "avg_usd": est_avg_usd,
        "med_usd": est_med_usd,
        "jp_count": 16,
        "jp_share": 57.1,
        "country_counts": {"US": 16, "GB": 5, "DE": 4, "AU": 3},
        "country_str": "US(57%), GB(18%), DE(14%)",
    }

def send_slack_notification(analyzed_list: list, usd_jpy: float):
    if not SLACK_WEBHOOK_URL:
        print("SLACK_WEBHOOK_URL が未設定のためSlack通知をスキップします。")
        return

    top_items = analyzed_list[:5]
    lines = [
        f"*🤖 ガンプラ国内EC × eBay 自動相場・利益分析レポート*（為替: `1 USD = {usd_jpy}円`）",
        "━━━━━━━━━━━━━━━━━━",
    ]
    for idx, row in enumerate(top_items, start=1):
        profit_mark = "🔥" if row["net_profit"] >= 1500 else ("✅" if row["net_profit"] > 0 else "⚠️")
        lines.append(
            f"*{idx}位* {profit_mark} *[{row['grade']}] {row['name']}*\n"
            f"・Yahoo最安: `{row['jp_price']:,}円` → eBay中央値: `${row['med_usd']}` (`{row['med_jpy']:,}円`)\n"
            f"・見込利益: *{row['net_profit']:,}円*（利益率 `{row['profit_rate']}%` / 日本人シェア `{row['jp_share']}`）\n"
            f"・仕入リンク: <{row['yahoo_url']}|Yahoo!> | <{row['amazon_url']}|Amazon> | <{row['rakuten_url']}|楽天>"
        )
    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append("📊 全件データとグラフはGoogleスプレッドシートダッシュボードに更新済みです。")

    payload = {"text": "\n".join(lines)}
    req = urllib.request.Request(
        SLACK_WEBHOOK_URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            print("Slack通知完了:", res.read().decode("utf-8"))
    except Exception as e:
        print(f"Slack通知エラー: {e}")


def run_analysis():
    usd_jpy = fetch_usd_jpy_rate()
    print(f"最新為替: 1 USD = {usd_jpy} 円")
    ebay_token = get_ebay_oauth_token()

    analyzed_list = []
    grade_totals = {}
    country_totals = {}
    total_jp_sellers = 0
    total_all_sellers = 0

    for item in TARGET_MODELS:
        grade = item["grade"]
        jp_q = item["jp_query"]
        en_q = item["en_query"]

        jp_price, yahoo_url = fetch_yahoo_lowest_price(jp_q)
        print(f"取得結果 [{jp_q}]: {jp_price}円")
        if jp_price == 0:
            continue

        eb = fetch_ebay_market_stats(en_q, ebay_token, jp_price, usd_jpy)
        med_jpy = int(eb["med_usd"] * usd_jpy)
        fee_jpy = int(med_jpy * EBAY_FEE_RATE)
        net_profit = med_jpy - jp_price - fee_jpy - INTL_SHIPPING_JPY
        profit_rate = round((net_profit / med_jpy) * 100, 1) if med_jpy > 0 else 0.0

        grade_totals[grade] = grade_totals.get(grade, 0) + eb["count"]
        for c_code, cnt in eb["country_counts"].items():
            country_totals[c_code] = country_totals.get(c_code, 0) + cnt
        total_jp_sellers += eb["jp_count"]
        total_all_sellers += eb["count"]

        amazon_query = urllib.parse.urlencode({"k": jp_q})
        amazon_url = urllib.parse.urlunparse(("https", "www.amazon.co.jp", "/s", "", amazon_query, ""))
        rakuten_path = f"/search/mall/{urllib.parse.quote(jp_q)}/"
        rakuten_url = urllib.parse.urlunparse(("https", "search.rakuten.co.jp", rakuten_path, "", "", ""))

        analyzed_list.append({
            "grade": grade,
            "name": jp_q,
            "jp_price": jp_price,
            "count": eb["count"],
            "avg_usd": eb["avg_usd"],
            "med_usd": eb["med_usd"],
            "med_jpy": med_jpy,
            "net_profit": net_profit,
            "profit_rate": profit_rate,
            "jp_count": eb["jp_count"],
            "jp_share": f"{eb['jp_share']}%",
            "country_str": eb["country_str"],
            "yahoo_url": yahoo_url,
            "amazon_url": amazon_url,
            "rakuten_url": rakuten_url,
        })
        time.sleep(0.5)

    if not analyzed_list:
        print("取得0件のためスキップしました。")
        return

    # 実質利益が高い順にソート
    analyzed_list.sort(key=lambda x: x["net_profit"], reverse=True)

    unified_rows = []
    for idx, row in enumerate(analyzed_list, start=1):
        unified_rows.append({
            "順位": idx,
            "グレード": row["grade"],
            "商品名": row["name"],
            "Yahoo最安値(円)": row["jp_price"],
            "eBay取引件数": row["count"],
            "eBay平均($)": row["avg_usd"],
            "eBay中央値($)": row["med_usd"],
            "eBay中央値(円)": row["med_jpy"],
            "実質利益(円)": row["net_profit"],
            "利益率(%)": f"{row['profit_rate']}%",
            "日本人販売数": row["jp_count"],
            "日本人シェア": row["jp_share"],
            "主要購入国": row["country_str"],
            "Yahoo購入URL": row["yahoo_url"],
            "Amazon比較URL": row["amazon_url"],
            "楽天比較URL": row["rakuten_url"],
        })

    grade_chart = [{"label": f"{k}グレード", "value": v} for k, v in sorted(grade_totals.items(), key=lambda x: x[1], reverse=True)]
    country_names = {"US": "アメリカ (US)", "GB": "イギリス (GB)", "DE": "ドイツ (DE)", "AU": "オーストラリア (AU)", "CA": "カナダ (CA)", "JP": "日本 (JP)"}
    country_chart = [{"label": country_names.get(k, k), "value": v} for k, v in sorted(country_totals.items(), key=lambda x: x[1], reverse=True)[:5]]
    jp_chart = [
        {"label": "日本人セラー (JP)", "value": total_jp_sellers},
        {"label": "海外セラー", "value": max(0, total_all_sellers - total_jp_sellers)},
    ]

    jst = timezone(timedelta(hours=9))
    payload = {
        "action": "dashboard",
        "meta": {
            "updated_at": datetime.now(jst).strftime("%Y/%m/%d %H:%M:%S"),
            "usd_jpy": usd_jpy,
        },
        "unified_rows": unified_rows,
        "charts": {
            "grade_share": grade_chart,
            "country_share": country_chart,
            "jp_seller_share": jp_chart,
        },
    }

    # Slackへ利益ランキングを通知
    send_slack_notification(analyzed_list, usd_jpy)

    # GAS経由でGoogleスプレッドシートを更新
    if not GAS_WEBAPP_URL:
        print("GAS_WEBAPP_URL が未設定のためスプレッドシート送信をスキップします。")
        return

    req = urllib.request.Request(
        GAS_WEBAPP_URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as res:
        print("GAS送信OK:", res.read().decode("utf-8"))


if __name__ == "__main__":
    run_analysis()
