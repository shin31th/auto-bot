# 抽出したいキーワード（いずれかを含む案件を取得）
INCLUDE_KEYWORDS = [
    "Python", "スクレイピング", "自動化", "API", "GAS",
    "スプレッドシート", "データ収集", "抽出", "通知", "Slack", "LINE", "AI", "Gemini"
]

# 除外したいキーワード（いずれかを含む案件を除外）
EXCLUDE_KEYWORDS = [
    "タスク", "アンケート", "モニター", "文字起こし", "記事作成", "ライター", "動画編集", "AIX"
]

def is_keyword_matched(text: str, keywords: list[str]) -> bool:
    lower_text = text.lower()
    for kw in keywords:
        kw_lower = kw.lower()
        # 英数字のみのキーワードは単語境界で判定（AIXなどでAIが誤ヒットするのを防ぐ）
        if re.match(r"^[a-z0-9]+$", kw_lower):
            if re.search(rf"(?<![a-z0-9]){re.escape(kw_lower)}(?![a-z0-9])", lower_text):
                return True
        else:
            if kw_lower in lower_text:
                return True
    return False

def fetch_target_items():
    cw_host = ".".join(["crowdworks", "jp"])
    target_url = urllib.parse.urlunparse((
        "https", cw_host, "/public/jobs/search", "", "category_id=226&order=new", ""
    ))

    matched_items = []
    seen_ids = set()

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                ),
                locale="ja-JP",
            )
            page = context.new_page()
            page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(3000)

            anchors = page.query_selector_all("a")
            for a in anchors:
                href = a.get_attribute("href") or ""
                m = re.match(r"^/public/jobs/(\d+)$", href)
                if not m:
                    continue

                job_num = m.group(1)
                item_id = f"cw_{job_num}"
                if item_id in seen_ids:
                    continue

                raw_title = a.inner_text() or ""
                title = re.sub(r"\s+", " ", raw_title).strip()
                if len(title) < 8:
                    continue

                seen_ids.add(item_id)

                if is_keyword_matched(title, EXCLUDE_KEYWORDS):
                    continue

                if not is_keyword_matched(title, INCLUDE_KEYWORDS):
                    continue

                # 案件カード全体の要素までさかのぼって予算を取得
                price = "詳細ページ参照"
                card_text = a.evaluate("""el => {
                    const card = el.closest('li, article, tr, [class*="job"], [class*="item"]');
                    return card ? card.innerText : (el.parentElement ? el.parentElement.innerText : '');
                }""")
                price_match = re.search(
                    r"([0-9,]+円\s*[〜~]\s*[0-9,]+円|[0-9,]+円以上|[0-9,]+円以下|[0-9,]+円)",
                    card_text
                )
                if price_match:
                    price = price_match.group(1)

                job_url = urllib.parse.urlunparse(("https", cw_host, href, "", "", ""))
                matched_items.append({
                    "item_id": item_id,
                    "title": title,
                    "price": price,
                    "url": job_url
                })

                if len(matched_items) >= 3:
                    break

            browser.close()
    except Exception as e:
        print(f"スクレイピングエラー: {e}")

    print(f"フィルタ通過案件数: {len(matched_items)}件")
    return matched_items
