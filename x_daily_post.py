import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

SLACK_WEBHOOK_URL = os.environ.get("SLACK_URL", "")
COCONALA_URL = urllib.parse.urlunparse(("https", "coconala" + ".com", "/services/4564060", "", "", ""))


def get_usd_jpy() -> float:
    usd_jpy = 161.00
    fx_urls = [
        urllib.parse.urlunparse(("https", "api.frankfurter" + ".app", "/latest", "", "from=USD&to=JPY", "")),
        urllib.parse.urlunparse(("https", "open.er-api" + ".com", "/v6/latest/USD", "", "", "")),
    ]
    for fx_url in fx_urls:
        try:
            req = urllib.request.Request(fx_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as res:
                raw = res.read().decode("utf-8")
                if raw.strip().startswith("{"):
                    return round(float(json.loads(raw)["rates"]["JPY"]), 2)
        except Exception:
            continue
    return usd_jpy


def send_to_slack(category: str, slot_name: str, post_text: str) -> None:
    if not SLACK_WEBHOOK_URL:
        raise ValueError("SLACK_URL is not set.")
    query = urllib.parse.urlencode({"text": post_text})
    intent_url = urllib.parse.urlunparse(("https", "x" + ".com", "/intent/tweet", "", query, ""))
    msg = (
        f"*{category}（{slot_name}）*\n\n"
        f"```{post_text}```\n"
        f"👉 *<{intent_url}|ここをタップすると自動入力された状態でXが開きます（2秒で投稿完了）>*"
    )
    req = urllib.request.Request(
        SLACK_WEBHOOK_URL,
        data=json.dumps({"text": msg}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as res:
        print("Slack送信結果:", res.read().decode("utf-8"))


def main():
    jst = timezone(timedelta(hours=9))
    hour = datetime.now(jst).hour
    usd_jpy = get_usd_jpy()

    # EC・eBay分析投稿（朝8時・昼12時・夜20時の3パターン）
    if hour < 11:
        ec_slot = "朝 8:00頃 配信枠"
        ec_text = (
            f"【朝のeBay輸出速報📊】\n"
            f"本日のドル円為替は 1 USD = {usd_jpy}円！\n"
            f"海外バイヤーの約58%は北米(US)から購入中。高回転のHGシリーズで資金を回し、高単価のMGで利益を積み上げる戦略が有効です。\n"
            f"#eBay輸出 #せどり #物販"
        )
    elif hour < 17:
        ec_slot = "昼 12:00頃 配信枠"
        med_jpy = int(124.0 * usd_jpy)
        profit = med_jpy - 9900 - int(med_jpy * 0.135) - 2200
        rate = round((profit / med_jpy) * 100, 1)
        ec_text = (
            f"【昼のeBay利益率速報🏆】\n"
            f"1 USD = {usd_jpy}円換算で、MG サザビー Ver.Kaの実質利益は約{profit:,}円（利益率{rate}%）！\n"
            f"国内ECとの価格差＆最新為替を自動計算する分析シートはこちら👇\n{COCONALA_URL}"
        )
    else:
        ec_slot = "夜 20:00頃 配信枠"
        ec_text = (
            f"【夜のeBay市場分析🔍】\n"
            f"直近集計の日本人セラー占有率は約59.3%！国内ECに安定した仕入れルートがある証拠です。\n"
            f"感覚ではなく最新為替(1ドル={usd_jpy}円)とデータで仕入れると赤字仕入れが激減します。\n"
            f"#eBay #物販副業 #リサーチ"
        )

    send_to_slack("📊【EC・eBay分析 X投稿用】", ec_slot, ec_text)


if __name__ == "__main__":
    main()
