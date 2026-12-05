import base64
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
SUPER_GAS_URL = "https://script.google.com/macros/s/AKfycbyAAjZAFtUWzG6PmUZSW--8QOPyvsTT6zvcYximEOxqdQ-3SVucO9cF6zOwi0Oqp5U/exec"

# ★後から他店舗を増やすときは、ここに辞書を1つ追加するだけで自動対応します
STORES = [
    {
        "store_name": "オオゼキ 千川駅前店",
        "flyer_page_url": "https://digimu.jp",
    },
]

HISTORY_FILE = "notified_flyers.json"


def load_history() -> set:
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return set(data) if isinstance(data, list) else set()
    except Exception:
        return set()


def save_history(urls: set):
    trimmed = list(urls)[-500:]
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(trimmed, f, ensure_ascii=False, indent=2)


def find_pdf_urls(page_url: str) -> list[str]:
    req = urllib.request.Request(page_url, headers={"User-Agent": "Mozilla/5.0"})
    pdf_urls = []
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            html_text = res.read().decode("utf-8", errors="ignore")
        matches = re.findall(r'href=["\']([^"\']+\.pdf[^"\']*)["\']', html_text, re.I)
        for m in matches:
            full_url = urllib.parse.urljoin(page_url, m)
            if full_url not in pdf_urls:
                pdf_urls.append(full_url)
    except Exception as e:
        print(f"チラシページ取得エラー ({page_url}): {e}")
    return pdf_urls


def extract_items_with_gemini(store_name: str, pdf_url: str) -> list[dict]:
    if not GEMINI_API_KEY:
        print("GEMINI_API_KEY が未設定です。")
        return []

    try:
        req_pdf = urllib.request.Request(pdf_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req_pdf, timeout=30) as res:
            pdf_bytes = res.read()
        pdf_b64 = base64.b64encode(pdf_bytes).decode("ascii")
    except Exception as e:
        print(f"PDFダウンロードエラー ({pdf_url}): {e}")
        return []

    prompt = """
このスーパーマーケットのチラシPDFに掲載されている「すべての広告の品（特売商品）」を漏れなく読み取り、以下のJSON配列形式のみで出力してください。マークダウン記法（```json など）は不要です。

[
  {
    "product_name": "商品名（メーカー・産地含む）",
    "price_tax_excluded": "税抜価格（数値のみ、不明なら空文字）",
    "price_tax_included": "税込価格（数値のみ、不明なら空文字）",
    "weight_or_unit": "重量・容量・単位（例: 100gあたり、300g、900ml、1パック、1本）",
    "discount_rate": "何割引きか（チラシに「半額」「3割引」「40%OFF」等の記載があればそのまま記載、通常価格から計算できる場合は「約〇割引」、記載がない特売品は「特価（割引表記なし）」）"
  }
]
"""

    api_url = f"https://googleapis.com{GEMINI_API_KEY}"
    body = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "application/pdf", "data": pdf_b64}},
                ]
            }
        ],
        "generationConfig": {"temperature": 0.1},
    }

    req = urllib.request.Request(
        api_url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    today_str = datetime.now().strftime("%Y-%m-%d")
    extracted_rows = []

    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            resp_data = json.loads(res.read().decode("utf-8"))
        raw_text = resp_data["candidates"][0]["content"]["parts"][0]["text"].strip()
        raw_text = re.sub(r"^```json\s*|\s*```$", "", raw_text, flags=re.S).strip()
        items = json.loads(raw_text)

        for it in items:
            extracted_rows.append({
                "取得日": today_str,
                "店舗名": store_name,
                "商品名": it.get("product_name", ""),
                "税抜価格(円)": it.get("price_tax_excluded", ""),
                "税込価格(円)": it.get("price_tax_included", ""),
                "重量・容量": it.get("weight_or_unit", ""),
                "割引率": it.get("discount_rate", "特価（割引表記なし）"),
                "チラシPDF": pdf_url,
            })
    except Exception as e:
        print(f"Gemini解析エラー ({store_name}): {e}")

    return extracted_rows


def send_to_spreadsheet(rows: list[dict]):
    if not SUPER_GAS_URL.startswith("https://"):
        return
    chunk_size = 10
    for i in range(0, len(rows), chunk_size):
        chunk = rows[i:i + chunk_size]
        encoded = urllib.parse.quote(json.dumps(chunk, ensure_ascii=False))
        get_url = f"{SUPER_GAS_URL}?data={encoded}"
        try:
            with urllib.request.urlopen(get_url, timeout=25) as res:
                print(f"スプレッドシート転記完了 ({i+1}〜{i+len(chunk)}件目):", res.read().decode("utf-8"))
        except Exception as e:
            print(f"スプレッドシート送信エラー ({i+1}件目〜): {e}")
        time.sleep(1.0)


if __name__ == "__main__":
    history = load_history()
    all_rows = []

    for store in STORES:
        s_name = store["store_name"]
        page_url = store["flyer_page_url"]
        pdfs = find_pdf_urls(page_url)
        print(f"[{s_name}] 検出PDF数: {len(pdfs)}件")

        for pdf_url in pdfs:
            if pdf_url in history:
                print(f"解析済みスキップ: {pdf_url}")
                continue
            rows = extract_items_with_gemini(s_name, pdf_url)
            if rows:
                all_rows.extend(rows)
                history.add(pdf_url)
            time.sleep(2.0)

    save_history(history)

    if all_rows:
        print(f"合計 {len(all_rows)}件 の特売商品をスプレッドシートへ転記します。")
        send_to_spreadsheet(all_rows)
    else:
        print("新しいチラシ商品は0件でした。")
