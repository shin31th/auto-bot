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

FOOD_DELIVERY_RSS_URLS = [
    "https://news.google." + "com/rss/search?q=" + urllib.parse.quote("Uber Eats OR 出前館 OR フードデリバリー OR ギグワーク") + "&hl=ja&gl=JP&ceid=JP:ja",
    "https://news.google." + "com/rss/search?q=" + urllib.parse.quote("ウーバーイーツ 配達員 OR 報酬 OR 労災") + "&hl=ja&gl=JP&ceid=JP:ja",
]

TIPS_THEMES = [
    "冬場のバイク・自転車配達における防寒対策とスマホのバッテリー急減を防ぐ実践テクニック",
    "フードデリバリー個人事業主が忘れがちな経費計上（ガソリン代・通信費・バイク維持費・防寒着）と青色申告のポイント",
    "昼ピーク（11:30〜13:30）と夜ピーク（18:00〜20:30）で単価と回転率を最大化するための待機場所・店舗選びのコツ",
    "雨天時や悪天候の日に安全運転を最優先しつつ、高単価クエスト・インセンティブを効率よく回収する立ち回り",
    "配達車両（125ccスクーター等）のオイル交換・タイヤ空気圧・ブレーキ点検を怠ると結果的に損をする理由とメンテ基準",
    "ピック待ち（調理待ち）のストレスを減らし、1時間あたりの配達件数を0.5件増やすための店舗見極め術",
    "配達員が加入しておくべき任意保険・個人賠償責任保険・労災保険（特別加入）の重要性と確認ポイント",
]


def clean_html(raw_text: str) -> str:
    text = html.unescape(raw_text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def get_tokyo_weather() -> dict:
    # 気象庁・Open-Meteoの東京（新宿・中野エリア）天気予報を取得
    url = (
        "https://api.open-meteo."
        + "com/v1/forecast?latitude=35.70&longitude=139.66"
        + "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
        + "&timezone=Asia%2FTokyo&forecast_days=1"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as res:
            data = json.loads(res.read().decode("utf-8"))
        daily = data["daily"]
        code = daily["weather_code"][0]
        t_max = daily["temperature_2m_max"][0]
        t_min = daily["temperature_2m_min"][0]
        pop = daily["precipitation_probability_max"][0]

        if code in (0, 1):
            weather_str = "快晴〜晴れ"
        elif code in (2, 3):
            weather_str = "曇り"
        elif code in (45, 48):
            weather_str = "霧"
        elif code >= 51:
            weather_str = "雨・降水あり"
        else:
            weather_str = "晴れ時々曇り"

        return {"weather": weather_str, "max": t_max, "min": t_min, "pop": pop}
    except Exception as e:
        print("天気取得エラー（デフォルト使用）:", e)
        return {"weather": "晴れ時々曇り", "max": 13.0, "min": 4.0, "pop": 10}


def fetch_food_delivery_news(limit: int = 6) -> list[dict]:
    articles = []
    seen = set()
    for rss_url in FOOD_DELIVERY_RSS_URLS:
        try:
            req = urllib.request.Request(
                rss_url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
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
        except Exception as e:
            print(f"RSS取得スキップ: {e}")
    return articles


def generate_with_gemini(prompt: str, fallback: str) -> str:
    if not GEMINI_API_KEY:
        return fallback

    models = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-1.5-flash"]
    for model in models:
        try:
            url = (
                "https://generativelanguage.googleapis."
                + f"com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
            )
            payload = {"contents": [{"parts": [{"text": prompt}]}]}
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20) as res:
                data = json.loads(res.read().decode("utf-8"))
            text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            return text.replace("**", "")
        except Exception as e:
            print(f"Gemini試行スキップ ({model}): {e}")
            continue
    return fallback


def build_post_data() -> tuple[str, str, list[dict]]:
    jst = timezone(timedelta(hours=9))
    now = datetime.now(jst)
    hour = now.hour

    # 1. 朝枠（11時前）：東京の天気・気温連動の稼働戦略
    if hour < 11:
        slot_name = "朝 8:00頃 配信枠（天気連動・稼働戦略）"
        w = get_tokyo_weather()
        if w["pop"] >= 40 or "雨" in w["weather"]:
            advice = "雨予報のため注文増＆単価上昇のチャンス！視界不良とスリップに注意して安全第一で稼ぎましょう。"
        elif w["min"] <= 5.0:
            advice = "朝晩の冷え込みが厳しい1日。防寒対策とスマホのバッテリー低下に気をつけて安全運転でいきましょう！"
        else:
            advice = "天候が安定しており走りやすい1日。昼・夜のピークタイムに照準を合わせて効率よく回りましょう！"

        post_text = (
            f"【本日のフーデリ稼働予報🛵】\n"
            f"東京の天気：{w['weather']}（最高{w['max']}℃ / 最低{w['min']}℃ / 降水確率{w['pop']}%）\n"
            f"{advice}\n"
            f"本日もご安全に！\n"
            f"#フーデリ #UberEats配達員 #出前館"
        )
        return slot_name, post_text, []

    # 2. 昼枠（11時〜15時台）：配達員向けノウハウ・節約Tips
    elif hour < 16:
        slot_name = "昼 12:00頃 配信枠（配達員ノウハウ・Tips）"
        theme = random.choice(TIPS_THEMES)
        prompt = (
            "あなたは現役のベテランフードデリバリー配達員です。"
            f"次のテーマについて、同業の配達員が思わず「いいね・保存」したくなる実践的なノウハウを、"
            "X（旧Twitter）投稿用に125文字以内の日本語で作成してください。"
            "1行目は【】で見出しを入れ、最後に「#フーデリ #UberEats配達員」を付けてください。「**」は禁止。\n\n"
            f"テーマ：{theme}"
        )
        fallback = (
            f"【配達員の稼働Tips💡】\n"
            f"{theme}を意識するだけで、日々の手残り利益と安全度が大きく変わります。コツコツ積み上げましょう！\n"
            f"#フーデリ #UberEats配達員"
        )
        post_text = generate_with_gemini(prompt, fallback)
        return slot_name, post_text, []

    # 3. 夕方枠（16時以降）：フーデリ業界最新ニュース要約
    else:
        slot_name = "夕方 17:00頃 配信枠（フーデリ業界ニュース）"
        articles = fetch_food_delivery_news(limit=6)
        if not articles:
            post_text = (
                "【夕方ピーク前のフーデリ点検🛵】\n"
                "まもなく夜の繁忙時間帯！スマホ充電・配達バッグの清潔感・ガソリン残量を今のうちにチェックして安全稼働でいきましょう。\n"
                "#フーデリ #UberEats配達員 #出前館"
            )
            return slot_name, post_text, []

        news_text = "\n".join([f"- {a['title']}（{a['desc'][:100]}）" for a in articles])
        prompt = (
            "あなたはフードデリバリー業界のアナリストです。"
            "以下の最新ニュースから現役配達員が一番関心を持ちそうな話題を1つ選び、"
            "X（旧Twitter）投稿用に125文字以内の日本語で要約してください。"
            "1行目は【】で見出しを入れ、最後に「#フーデリ #UberEats配達員」を付けてください。「**」は禁止。\n\n"
            f"{news_text}"
        )
        fallback = (
            f"【フーデリ業界ニュース📰】\n"
            f"{articles[0]['title']}\n"
            f"業界の動きを押さえつつ、夜ピークもご安全に！\n"
            f"#フーデリ #UberEats配達員"
        )
        post_text = generate_with_gemini(prompt, fallback)
        return slot_name, post_text, articles


def send_to_slack(slot_name: str, post_text: str, articles: list[dict]) -> None:
    if not SLACK_WEBHOOK_URL:
        raise ValueError("SLACK_URL is not set.")

    encoded_text = urllib.parse.quote(post_text)
    intent_url = "https://x." + "com/intent/tweet?text=" + encoded_text

    slack_message = (
        f"*🛵【フーデリ特化X投稿データ到着】（{slot_name}）*\n\n"
        f"```{post_text}```\n"
        f"👉 *<{intent_url}|ここをタップすると自動入力された状態でXが開きます（2秒で投稿完了）>*"
    )

    if articles:
        links_text = "\n".join([f"・<{a['link']}|{a['title']}>" for a in articles[:3]])
        slack_message += f"\n\n*▼ 参照ニュース元*\n{links_text}"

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
    slot_name, post_text, articles = build_post_data()
    print(f"▼ 生成された投稿文（{len(post_text)}文字）:\n{post_text}")
    send_to_slack(slot_name, post_text, articles)


if __name__ == "__main__":
    main()
