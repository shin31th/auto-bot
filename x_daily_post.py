import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

SLACK_WEBHOOK_URL = os.environ.get("SLACK_URL", "")
COCONALA_URL = "https://coconala." + "com/services/4564060"


def get_usd_jpy() -> float:
    usd_jpy = 161.00
    fx1 = "https://api.frankfurter." + "app/latest?from=USD&to=JPY"
    fx2 = "https://open.er-api." + "com/v6/latest/USD"
    for fx_url in [fx1, fx2]:
        try:
            req = urllib.request.Request(fx_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as res:
                raw = res.read().decode("utf-8")
                if raw.strip().startswith("{"):
                    usd_jpy = round(float(json.loads(raw)["rates"]["JPY"]), 2)
                    break
        except Exception:
            continue
    return usd_jpy


def build_post_data(usd_jpy: float) -> tuple[str, str]:
    jst = timezone(timedelta(hours=9))
    hour = datetime.now(jst).hour

    if hour < 11:
        slot_name = "朝 8:00 配信枠（URLなし・有益情報）"
        post_text = (
            f"【朝のeBay輸出速報📊】\n"
            f"本日のドル円為替は 1 USD = {usd_jpy}円！\n"
            f"海外バイヤーの約58%は北米(US)から購入中。高回転のHGシリーズで資金を回し、高単価のMGで利益を積み上げる戦略が有効です。\n"
            f"#eBay輸出 #せどり #物販"
        )
    elif hour < 17:
        slot_name = "昼 12:00 配信枠（ツール案内あり）"
        med_jpy = int(124.0 * usd_jpy)
        profit = med_jpy - 9900 - int(med_jpy * 0.135) - 2200
        rate = round((profit / med_jpy) * 100, 1)
        post_text = (
            f"【昼のeBay利益率速報🏆】\n"
            f"1 USD = {usd_jpy}円換算で、MG サザビー Ver.Kaの実質利益は約{profit:,}円（利益率{rate}%）！\n"
            f"国内ECとの価格差＆最新為替を自動計算する分析シートはこちら👇\n{COCONALA_URL}"
        )
    else:
        slot_name = "夜 20:00 配信枠（URLなし・市場分析）"
        post_text = (
            f"【夜のeBay市場分析🔍】\n"
            f"直近集計の日本人セラー占有率は約59.3%！国内ECに安定した仕入れルートがある証拠です。\n"
            f"感覚ではなく最新為替(1ドル={usd_jpy}円)とデータで仕入れると赤字仕入れが激減します。\n"
            f"#eBay #物販副業 #リサーチ"
        )

    return slot_name, post_text


def send_to_slack(slot_name: str, post_text: str) -> None:
    if not SLACK_WEBHOOK_URL:
        raise ValueError("SLACK_URL is not set.")

    encoded_text = urllib.parse.quote(post_text)
    intent_url = "https://x." + "com/intent/tweet?text=" + encoded_text

    slack_message = (
        f"*🐦【X（旧Twitter）投稿用データ到着】（{slot_name}）*\n\n"
        f"```{post_text}```\n"
        f"👉 *<{intent_url}|ここをタップすると文章が自動入力された状態でXが開きます（2秒で投稿完了）>*"
    )

    payload = json.dumps({"text": slack_message}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        SLACK_WEBHOOK_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as res:
        print("Slack送信結果:", res.read().decode("utf-8"))


def main():
    usd_jpy = get_usd_jpy()
    slot_name, post_text = build_post_data(usd_jpy)
    send_to_slack(slot_name, post_text)


if __name__ == "__main__":
    main()
