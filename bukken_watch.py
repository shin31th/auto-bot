from datetime import datetime
import os
import re
from google.oauth2.service_account import Credentials
import gspread
from playwright.sync_api import sync_playwright
import requests

# ▼ 自分の設定（パソコンでもGitHubクラウドでも自動で動く共通設定！） ▼
KEY_PATH = (
    "key.json"
    if os.path.exists("key.json")
    else r"C:\Users\mtkro\OneDrive\デスクトップ\python work\key.json"
)
SHEET_NAME = "自動書き込みテスト"
SLACK_WEBHOOK_URL = os.environ.get(
    "SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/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"
)

# 確定済みの監視対象URL（ラビーネット不動産：豊島区千早）
RABBY_URL = (
    "https://rabbynet.zennichi.or.jp/rent/home/tokyo/area/13116/1710044"
)
# ▲ ここまで ▲


def send_slack(message):
  if SLACK_WEBHOOK_URL and SLACK_WEBHOOK_URL.startswith("http"):
    requests.post(SLACK_WEBHOOK_URL, json={"text": message})


def main():
  try:
    # 1. Googleスプレッドシートに接続して「すでに登録済みの物件URL一覧」を取得
    s1 = "https://www.googleapis" + ".com/auth/spreadsheets"
    s2 = "https://www.googleapis" + ".com/auth/drive"
    creds = Credentials.from_service_account_file(KEY_PATH, scopes=[s1, s2])
    gc = gspread.authorize(creds)

    sheet = gc.open(SHEET_NAME).worksheet("結果")
    existing_rows = sheet.get_all_values()
    # I列（インデックス8）にある既存URLのセットを作る（重複追加を防ぐため！）
    existing_urls = {row[8] for row in existing_rows[1:] if len(row) > 8}

    # 2. ラビーネット不動産（豊島区千早）をクラウド対応モードで巡回
    with sync_playwright() as p:
      browser = p.chromium.launch(headless=True)
      page = browser.new_page()

      print("🔍 ラビーネット不動産（千早3〜4丁目）の新着をチェック中...")
      page.goto(RABBY_URL, wait_until="networkidle")
      page.wait_for_timeout(3000)

      now = datetime.now().strftime("%Y/%m/%d %H:%M")
      candidates = []

      articles = page.locator("article")
      for i in range(articles.count()):
        card = articles.nth(i)
        card_text = card.inner_text()

        addr_m = re.search(
            r"所在地\s*((?:東京都)?豊島区千早[^\s\n]+)", card_text
        )
        addr = addr_m.group(1) if addr_m else ""

        if any(k in addr for k in ["千早3丁目", "千早３丁目"]):
          area_tag = "★千早3丁目"
        elif any(k in addr for k in ["千早4丁目", "千早４丁目"]):
          area_tag = "★千早4丁目"
        else:
          continue

        href = card.locator("a:has-text('詳細を見る')").get_attribute("href")
        url = (
            href
            if (href and href.startswith("http"))
            else (f"https://rabbynet.zennichi.or.jp{href}" if href else "")
        )

        # すでにスプレッドシートに登録済みのURLならスキップ！
        if not url or url in existing_urls:
          continue

        title = card.locator("> div").first.inner_text().strip()
        rent_m = re.search(r"([0-9.]+万円)", card_text)
        fee_m = re.search(r"管理費等[：:\s]*([^\s\n]+)", card_text)
        price = (
            f"{rent_m.group(1) if rent_m else '-'}（管理費:{fee_m.group(1) if fee_m else '-'}）"
        )
        mad_m = re.search(r"間取\s*([0-9ワンルームLDKSR]+)", card_text)
        mad = mad_m.group(1) if mad_m else "-"
        kozo_m = re.search(
            r"構造\s*(木造|鉄骨鉄筋コンクリート|鉄筋コンクリート|ＲＣ|RC|軽量鉄骨|鉄骨[^\s\n]*)",
            card_text,
        )
        kozo = kozo_m.group(1) if kozo_m else "要確認"

        candidates.append([now, area_tag, title, price, addr, mad, kozo, url])

      # 新着物件だけ詳細ページを開いてペット可否を確認
      new_rows = []
      slack_lines = []
      for item in candidates:
        url = item.pop()
        page.goto(url, wait_until="networkidle")
        page.wait_for_timeout(1500)
        d_txt = page.locator("body").inner_text()
        if "ペット相談" in d_txt or "ペット可" in d_txt:
          pet = "⭕ ペット相談可"
        elif "ペット不可" in d_txt:
          pet = "❌ 不可"
        else:
          pet = "△ 記載なし"

        item.extend([pet, url])
        new_rows.append(item)
        slack_lines.append(
            f"・{item[1]}｜{item[2]}｜{item[3]}｜{item[5]}｜{item[6]}｜{pet}\n  {url}"
        )

      browser.close()

    # 3. 新着物件が見つかった場合のみ「スプレッドシートへ追記」＆「Slack即時通知」！
    if new_rows:
      sheet.append_rows(new_rows)
      msg = (
          f"🏠【千早3〜4丁目 新着物件アラート】新しい物件が {len(new_rows)}件 出ました！\n"
          + "\n".join(slack_lines)
      )
      send_slack(msg)
      print(
          f"🎉 新着 {len(new_rows)}件 をスプレッドシートへ追記し、Slackに通知しました！"
      )
    else:
      print("✅ 本日の新着物件は0件でした（既存リストは最新状態です）。")

  except Exception as e:
    err = f"🚨【物件監視エラー】{str(e)}"
    print(err)
    send_slack(err)


if __name__ == "__main__":
  main()
