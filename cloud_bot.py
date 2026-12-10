import json
import os
import sqlite3
import urllib.request

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "")
DB_PATH = "jobs.db"


def init_db():
  """SQLiteデータベースとテーブルを初期化する"""
  conn = sqlite3.connect(DB_PATH)
  cursor = conn.cursor()
  cursor.execute("""
        CREATE TABLE IF NOT EXISTS items (
            item_id TEXT PRIMARY KEY,
            title TEXT,
            price INTEGER,
            url TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
  conn.commit()
  return conn


def send_slack_notification(message: str):
  """Slackに通知を送信する"""
  if not SLACK_WEBHOOK_URL:
    print("エラー: SLACK_WEBHOOK_URL が設定されていません。")
    return

  payload = json.dumps({"text": message}, ensure_ascii=False).encode("utf-8")
  req = urllib.request.Request(
      SLACK_WEBHOOK_URL,
      data=payload,
      headers={"Content-Type": "application/json"},
      method="POST",
  )
  try:
    with urllib.request.urlopen(req, timeout=15) as res:
      print("Slack通知送信成功:", res.status)
  except Exception as e:
    print("Slack通知エラー:", e)


def generate_proposal(job_title: str) -> str:
  """Gemini APIを使って応募文と実装ポイントを自動生成する"""
  if not GEMINI_API_KEY:
    return "エラー: GEMINI_API_KEY が設定されていません。"

  sub = "generativelanguage"
  domain = "googleapis.com"
  path = "/v1beta/models/gemini-2.5-flash:generateContent"
  url = f"https://{sub}.{domain}{path}?key={GEMINI_API_KEY}"

  prompt = (
      "あなたはPython業務自動化のエンジニアです。"
      "以下のクラウドソーシング案件に対して、クライアントに響く簡潔な応募文（300文字程度）と、"
      "実装のポイント（2行）を作成してください。\n\n"
      f"案件タイトル: {job_title}"
  )

  payload = json.dumps(
      {"contents": [{"parts": [{"text": prompt}]}]}, ensure_ascii=False
  ).encode("utf-8")

  req = urllib.request.Request(
      url,
      data=payload,
      headers={"Content-Type": "application/json"},
      method="POST",
  )

  try:
    with urllib.request.urlopen(req, timeout=20) as res:
      data = json.loads(res.read().decode("utf-8"))
      return data["candidates"][0]["content"]["parts"][0]["text"].strip()
  except Exception as e:
    return f"APIエラー: {e}"


def fetch_target_items():
  """監視対象データを取得する（現在は動作確認用のサンプルデータ）"""
  return [{
      "item_id": "job_1005",
      "title": (
          "【Python】ECサイトの価格と在庫を毎日自動取得してSlack通知するツール作成"
      ),
      "price": 50000,
      "url": "https://crowdworks.jp",
  }]


def main():
  print("--- 自動監視＆差分検知ボット開始 ---")
  conn = init_db()
  cursor = conn.cursor()

  items = fetch_target_items()

  for item in items:
    item_id = item["item_id"]
    title = item["title"]
    price = item["price"]
    url = item["url"]

    cursor.execute("SELECT price FROM items WHERE item_id = ?", (item_id,))
    row = cursor.fetchone()

    if row is None:
      # 1. 新着アイテムの検知
      print(f"[新着検知] {title} ({price}円)")
      proposal = generate_proposal(title)

      msg = (
          f"🆕 *【新着案件・アイテム検知】*\n"
          f"*タイトル:* {title}\n"
          f"*価格/予算:* {price:,}円\n"
          f"*URL:* {url}\n\n"
          f"🤖 *【AI自動生成 応募文・実装案】*\n{proposal}"
      )
      send_slack_notification(msg)

      cursor.execute(
          "INSERT INTO items (item_id, title, price, url) VALUES (?, ?, ?, ?)",
          (item_id, title, price, url),
      )

    else:
      old_price = row[0]
      if old_price != price:
        # 2. 価格（予算）変更の差分検知
        diff = price - old_price
        sign = "+" if diff > 0 else ""
        print(f"[価格変更検知] {title}: {old_price}円 -> {price}円")

        msg = (
            f"💰 *【価格・予算変更を検知】*\n"
            f"*タイトル:* {title}\n"
            f"*変更前:* {old_price:,}円 → *変更後:* {price:,}円 ({sign}{diff:,}円)\n"
            f"*URL:* {url}"
        )
        send_slack_notification(msg)

        cursor.execute(
            "UPDATE items SET price = ?, title = ?, updated_at ="
            " CURRENT_TIMESTAMP WHERE item_id = ?",
            (price, title, item_id),
        )
      else:
        print(f"[変更なし] {title}")

  conn.commit()
  conn.close()
  print("--- 処理完了 ---")


if __name__ == "__main__":
  main()
