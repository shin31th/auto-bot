from datetime import datetime
import html
import json
import os
import re
import sqlite3
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

DB_FILE = "jobs.db"
SLACK_WEBHOOK_URL = os.environ.get("SLACK_URL") or os.environ.get(
    "SLACK_WEBHOOK_URL", ""
)

INCLUDE_KEYWORDS = [
    "Python",
    "スクレイピング",
    "データ収集",
    "データ抽出",
    "リスト作成",
    "自動化",
    "スプレッドシート",
    "Excel",
    "マクロ",
    "VBA",
    "CSV",
    "API",
    "AI",
    "ChatGPT",
    "Gemini",
    "業務改善",
    "効率化",
    "RPA",
    "転記",
    "GAS",
    "商品登録",
    "在庫",
    "価格",
    "監視",
    "通知",
    "Slack",
    "LINE",
    "eBay",
    "メルカリ",
    "Amazon",
    "楽天",
]

EXCLUDE_KEYWORDS = [
    "タスク",
    "アンケート",
    "モニター",
    "文字起こし",
    "記事作成",
    "ライター",
    "動画編集",
    "ロゴデザイン",
    "バナー作成",
    "boost_tech",
]


def clean_text(raw: str) -> str:
  text = html.unescape(raw or "")
  text = re.sub(r"<[^>]+>", " ", text)
  return re.sub(r"\s+", " ", text).strip()


def init_db():
  conn = sqlite3.connect(DB_FILE)
  cur = conn.cursor()
  cur.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            url TEXT PRIMARY KEY,
            site TEXT,
            title TEXT,
            matched_words TEXT,
            created_at TEXT
        )
    """)
  conn.commit()
  return conn


def is_new_and_save(
    conn: sqlite3.Connection,
    url: str,
    site: str,
    title: str,
    matched_words: str,
) -> bool:
  cur = conn.cursor()
  cur.execute("SELECT 1 FROM jobs WHERE url = ?", (url,))
  if cur.fetchone() is not None:
    return False

  now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
  cur.execute(
      "INSERT INTO jobs (url, site, title, matched_words, created_at) VALUES"
      " (?, ?, ?, ?, ?)",
      (url, site, title, matched_words, now_str),
  )
  conn.commit()
  return True


def scrape_with_playwright() -> list[dict]:
  items = []
  try:
    from playwright.sync_api import sync_playwright
  except ImportError:
    print("Playwright未インストールのためスキップ")
    return items

  targets = [
      (
          "クラウドワークス",
          urllib.parse.urlunparse((
              "https",
              "crowdworks.jp",
              "/public/jobs/search",
              "",
              "category_id=282&order=new",
              "",
          )),
      ),
      (
          "クラウドワークス",
          urllib.parse.urlunparse((
              "https",
              "crowdworks.jp",
              "/public/jobs/search",
              "",
              "category_id=226&order=new",
              "",
          )),
      ),
      (
          "ランサーズ",
          urllib.parse.urlunparse((
              "https",
              "www.lancers.jp",
              "/work/search/system",
              "",
              "open=1&sort=started",
              "",
          )),
      ),
      (
          "ココナラ公開依頼",
          urllib.parse.urlunparse(
              ("https", "coconala.com", "/requests", "", "category_id=11", "")
          ),
      ),
  ]

  seen_urls = set()
  try:
    with sync_playwright() as p:
      browser = p.chromium.launch(headless=True)
      context = browser.new_context(
          user_agent=(
              "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
              " (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
          ),
          locale="ja-JP",
      )
      page = context.new_page()

      for site, url in targets:
        try:
          page.goto(url, wait_until="domcontentloaded", timeout=25000)
          page.wait_for_timeout(3000)
          anchors = page.query_selector_all("a")
          site_count = 0
          for a in anchors:
            href = a.get_attribute("href") or ""
            title = clean_text(a.inner_text() or "")
            if len(title) < 8:
              continue

            full_url = ""
            if site == "クラウドワークス" and re.match(
                r"^/public/jobs/\d+$", href
            ):
              full_url = urllib.parse.urlunparse(
                  ("https", "crowdworks.jp", href, "", "", "")
              )
            elif site == "ランサーズ" and re.match(
                r"^/work/detail/\d+$", href
            ):
              full_url = urllib.parse.urlunparse(
                  ("https", "www.lancers.jp", href, "", "", "")
              )
            elif site == "ココナラ公開依頼" and re.match(
                r"^/requests/\d+$", href
            ):
              full_url = urllib.parse.urlunparse(
                  ("https", "coconala.com", href, "", "", "")
              )

            if full_url and full_url not in seen_urls:
              seen_urls.add(full_url)
              items.append({"site": site, "title": title, "url": full_url})
              site_count += 1
          print(f"Playwright取得 ({site}): {site_count}件")
        except Exception as e:
          print(f"Playwrightページスキップ ({site}): {e}")

      browser.close()
  except Exception as e:
    print(f"Playwright起動エラー: {e}")

  return items


def scrape_google_web_rss() -> list[dict]:
  items = []
  cw_host = ".".join(["crowdworks", "jp"])
  lc_host = ".".join(["lancers", "jp"])
  cc_host = ".".join(["coconala", "com"])

  queries = [
      (
          "CW(Web検索)",
          (
              f"site:{cw_host}/public/jobs/ (Python OR スクレイピング OR GAS OR"
              " 自動化 OR スプレッドシート)"
          ),
      ),
      (
          "Lancers(Web検索)",
          (
              f"site:{lc_host}/work/detail/ (Python OR スクレイピング OR GAS"
              " OR 自動化 OR スプレッドシート)"
          ),
      ),
      (
          "ココナラ(Web検索)",
          (
              f"site:{cc_host}/requests/ (Python OR スクレイピング OR GAS OR"
              " 自動化 OR スプレッドシート)"
          ),
      ),
  ]
  for site_label, q in queries:
    try:
      rss_url = urllib.parse.urlunparse((
          "https",
          "https://google.com",
          "/rss/search",
          "",
          urllib.parse.urlencode(
              {"q": q, "hl": "ja", "gl": "JP", "ceid": "JP:ja"}
          ),
          "",
      ))
      req = urllib.request.Request(
          rss_url, headers={"User-Agent": "Mozilla/5.0"}
      )
      with urllib.request.urlopen(req, timeout=15) as res:
        root = ET.fromstring(res.read())
      cnt = 0
      for item in root.findall(".//item"):
        title = clean_text(item.findtext("title") or "")
        link = (item.findtext("link") or "").strip()
        if title and link:
          items.append({"site": site_label, "title": title, "url": link})
          cnt += 1
      print(f"Web検索RSS ({site_label}): {cnt}件")
    except Exception as e:
      print(f"Web検索RSSスキップ ({site_label}): {e}")
  return items


def send_slack_message(text: str):
  if not SLACK_WEBHOOK_URL:
    raise ValueError("SLACK_URL が未設定です。")
  payload = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
  req = urllib.request.Request(
      SLACK_WEBHOOK_URL,
      data=payload,
      headers={"Content-Type": "application/json"},
      method="POST",
  )
  with urllib.request.urlopen(req, timeout=15) as res:
    print("Slack送信ステータス:", res.status)


def main():
  conn = init_db()
  all_items = scrape_with_playwright() + scrape_google_web_rss()
  print(f"全取得合計: {len(all_items)}件")

  new_matches = []
  seen_urls = set()

  for it in all_items:
    url = it["url"]
    title = it["title"]
    lower_title = title.lower()

    if url in seen_urls:
      continue
    seen_urls.add(url)

    if any(ex.lower() in lower_title for ex in EXCLUDE_KEYWORDS):
      continue

    matched_words = [k for k in INCLUDE_KEYWORDS if k.lower() in lower_title]
    if matched_words:
      matched_str = ", ".join(matched_words[:4])
      if is_new_and_save(conn, url, it["site"], title, matched_str):
        new_matches.append({
            "site": it["site"],
            "title": title,
            "url": url,
            "matched": matched_str,
        })

  conn.close()
  print(f"新規一致案件数: {len(new_matches)}件")

  if new_matches:
    for i in range(0, len(new_matches), 10):
      chunk = new_matches[i : i + 10]
      lines = [
          f"🔥 *新着狙い目案件を {len(chunk)}件（全{len(new_matches)}件中）検知しました！*\n"
      ]
      for idx, m in enumerate(chunk, i + 1):
        lines.append(
            f"*{idx}. [{m['site']}] {m['title']}*\n・一致ワード:"
            f" `{m['matched']}`\n・URL: {m['url']}\n"
        )
      send_slack_message("\n".join(lines))
  else:
    print("条件に一致する新着案件は0件でした。")


if __name__ == "__main__":
  main()
