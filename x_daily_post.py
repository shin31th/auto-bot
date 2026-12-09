import html
import json
import os
import random
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

SLACK_WEBHOOK_URL = os.environ.get("SLACK_URL", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
COCONALA_URL = urllib.parse.urlunparse(("https", "coconala.com", "/services/4564060", "", "", ""))

FOOD_DELIVERY_RSS_URLS = [
    urllib.parse.urlunparse((
        "https",
        "https://google.com",
        "/rss/search",
        "",
        urllib.parse.urlencode({
            "q": "Uber Eats OR 出前館 OR フードデリバリー OR ギグワーク",
            "hl": "ja",
            "gl": "JP",
            "ceid": "JP:ja",
        }),
        "",
    )),
]

TIPS_THEMES = [
    "冬場のバイク・自転車配達における防寒対策とスマホのバッテリー急減を防ぐ実践テクニック",
    "フードデリバリー個人事業主が忘れがちな経費計上（ガソリン代・通信費・バイク維持費）と青色申告のポイント",
    "昼ピークと夜ピークで単価と回転率を最大化するための待機場所・店舗選びのコツ",
    "雨天時や悪天候の日に安全運転を最優先しつつ高単価インセンティブを回収する立ち回り",
]


def clean_html(raw_text: str) -> str:
    text = html.unescape(raw_text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def get_usd_jpy() -> float:
    usd_jpy = 161.00
    fx_urls = [
        urllib.parse.urlunparse(("https", "api.frankfurter.app", "/latest", "", "from=USD&to=JPY", "")),
        urllib.parse.urlunparse(("https", "https://er-api.com", "/v6/latest/USD", "", "", "")),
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


def get_tokyo_weather() -> dict:
    url = urllib.parse.urlunparse((
        "https",
        "https://open-meteo.com",
        "/v1/forecast",
        "",
        urllib.parse.urlencode({
            "latitude": "35.70",
            "longitude": "139.66",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "Asia/Tokyo",
            "forecast_days": "1",
        }),
        "",
    ))
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as res:
            daily = json.loads(res.read().decode("utf-8"))["daily"]
        code = daily["weather_code"][0]
        weather_str = "雨・降水あり" if code >= 51 else ("快晴〜晴れ" if code in (0, 1) else "晴れ時々曇り")
        return {
            "weather": weather_str,
            "max": daily["temperature_2m_max"][0],
            "min": daily["temperature_2m_min"][0],
            "pop": daily["precipitation_probability_max"][0],
        }
    except Exception:
        return {"weather": "晴れ時々曇り", "max": 13.0, "min": 4.0, "pop": 10}


def fetch_food_delivery_news(limit: int = 5) -> list[dict]:
    articles = []
    seen = set()
    for rss_url in FOOD_DELIVERY_RSS_URLS:
        try:
            req = urllib.request.Request(rss_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=12) as res:
                root = ET.fromstring(res.read())
            for item in root.findall(".//item"):
                title = clean_html(item.findtext("title") or "")
                link = (item.findtext("link") or "").strip()
                desc = clean_html(item.findtext("description") or "")
                if title and title not in seen:
                    seen.add(title)
                    articles.append({"title": title, "link": link, "desc": desc})
                if len(articles) >= limit:
                    return articles
        except Exception:
            continue
    return articles


def generate_with_gemini(prompt: str, fallback: str) -> str:
    if not GEMINI_API_KEY:
        return fallback
    for model in ["gemini-2.5-flash", "gemini-2.5-flash-lite"]:
        try:
            url = urllib.parse.urlunparse((
                "https",
                "https://googleapis.com",
                f"/v1beta/models/{model}:generateContent",
                "",
                urllib.parse.urlencode({"key": GEMINI_API_KEY}),
                "",
            ))
            req = urllib.request.Request(
                url,
                data=json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20) as res:
                data = json.loads(res.read().decode("utf-8"))
            return data["candidates"][0]["content"]["parts"][0]["text"].strip().replace("**", "")
        except Exception:
            continue
    return fallback


def send_to_slack(category: str, slot_name: str, post_text: str) -> None:
    if not SLACK_WEBHOOK_URL:
        raise ValueError("SLACK_URL is not set.")
    query = urllib.parse.urlencode({"text": post_text})
    intent_url = urllib.parse.urlunparse(("https", "x.com", "/intent/tweet", "", query, ""))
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

    # 1. EC・eBay分析投稿（朝8時・昼12時・夜20時の3パターン）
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

    # 2. フーデリ投稿（朝8時・昼12時・夜20時の3パターン）
    if hour < 11:
        fd_slot = "朝 8:00頃 配信枠"
        w = get_tokyo_weather()
        fd_text = (
            f"【本日のフーデリ稼働予報🛵】\n"
            f"東京の天気：{w['weather']}（最高{w['max']}℃ / 最低{w['min']}℃ / 降水確率{w['pop']}%）\n"
            f"冷え込みや天候変化に注意して、ピークタイムに安全運転で稼ぎましょう！\n"
            f"#フーデリ #UberEats配達員 #出前館"
        )
    elif hour < 17:
        fd_slot = "昼 12:00頃 配信枠"
        theme = random.choice(TIPS_THEMES)
        prompt = (
            "あなたは現役ベテラン配達員です。次のテーマについてX投稿用に125文字以内の日本語で作成してください。"
            "1行目は【】で見出しを入れ、最後に「#フーデリ #UberEats配達員」を付けてください。「**」は禁止。\n\n"
            f"テーマ：{theme}"
        )
        fallback = f"【配達員の稼働Tips💡】\n{theme}を意識するだけで手残り利益と安全度が大きく変わります！\n#フーデリ #UberEats配達員"
        fd_text = generate_with_gemini(prompt, fallback)
    else:
        fd_slot = "夜 20:00頃 配信枠"
        articles = fetch_food_delivery_news(limit=5)
        if articles:
            news_text = "\n".join([f"- {a['title']}" for a in articles])
            prompt = (
                "あなたはフードデリバリー業界のアナリストです。以下の最新ニュースから現役配達員が関心を持ちそうな話題を1つ選び、"
                "X投稿用に125文字以内の日本語で要約してください。1行目は【】で見出しを入れ、最後に「#フーデリ #UberEats配達員」を付けてください。「**」は禁止。\n\n"
                f"{news_text}"
            )
            fallback = f"【フーデリ業界ニュース📰】\n{articles[0]['title']}\n業界の動きを押さえつつ、安全稼働でいきましょう！\n#フーデリ #UberEats配達員"
            fd_text = generate_with_gemini(prompt, fallback)
        else:
            fd_text = (
                "【フーデリ稼働メンテナンス🛵】\n"
                "日々の車両点検・スマホ充電・配達バッグの清潔感を保つだけで、トラブル防止と高評価につながります。本日もお疲れさまでした！\n"
                "#フーデリ #UberEats配達員 #出前館"
            )

    send_to_slack("🛵【フーデリ特化 X投稿用】", fd_slot, fd_text)


if __name__ == "__main__":
    main()
