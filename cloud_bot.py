import datetime
import json
import os
import re
import xml.etree.ElementTree as ET
import requests

SLACK_WEBHOOK_URL = os.environ.get("SLACK_URL")
HISTORY_FILE = "notified_jobs.json"

TARGET_KEYWORDS = [
    "python",
    "スクレイピング",
    "自動収集",
    "スプレッドシート",
    "スプシ",
    "csv",
    "転記",
    "slack",
    "自動化",
    "playwright",
    "selenium",
    "api連携",
    "chatgpt",
    "openai",
    "データ収集",
    "業務改善",
    "効率化",
    "ツール",
]

NG_KEYWORDS = [
    "react",
    "next.js",
    "typescript",
    "laravel",
    "ruby",
    "php",
    "wordpress",
    "shopify",
    "line公式",
    "lステップ",
    "utage",
    "kintone",
    "データ入力",
    "文字起こし",
    "アンケート",
    "モニター",
    "テレアポ",
    "営業代行",
    "動画編集",
    "デザイン",
    "イラスト",
    "ライティング",
]

RSS_FEEDS = [
    ("クラウドワークス", "https://crowdworks.jp"),
    ("クラウドワークス", "https://crowdworks.jp"),
    ("ランサーズ", "https://lancers.jp"),
]


def load_history():
  if os.path.exists(HISTORY_FILE):
    try:
      with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        return set(json.load(f))
    except Exception:
      return set()
  return set()


def save_history(history_set):
  latest_list = list(history_set)[-500:]
  with open(HISTORY_FILE, "w", encoding="utf-8") as f:
    json.dump(latest_list, f, ensure_ascii=False, indent=2)


def is_target_job(title, desc):
  text = (title + " " + desc).lower()
  if any(ng in text for ng in NG_KEYWORDS):
    return False
  return any(kw in text for kw in TARGET_KEYWORDS)


def fetch_rss_jobs(notified):
  found = []
  headers = {"User-Agent": "Mozilla/5.0"}
  for site_name, url in RSS_FEEDS:
    try:
      res = requests.get(url, headers=headers, timeout=15)
      if res.status_code != 200:
        continue
      root = ET.fromstring(res.content)
      for item in root.findall(".//item"):
        title_el = item.find("title")
        link_el = item.find("link")
        desc_el = item.find("description")
        if title_el is None or link_el is None:
          continue
        title = title_el.text.strip()
        link = link_el.text.strip().split("?")[0]
        desc = desc_el.text.strip() if (desc_el is not None and desc_el.text) else ""

        if link in notified:
          continue
        if is_target_job(title, desc):
          found.append((site_name, title, link))
          notified.add(link)
    except Exception as e:
      print(f"[{site_name}] 取得スキップ: {e}")
  return found


def fetch_coconala_jobs(notified):
  found = []
  url = "https://coconala.com"
  headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
  try:
    res = requests.get(url, headers=headers, timeout=15)
    if res.status_code == 200:
      matches = re.findall(r'href="(/requests/\d+)"[^>]*>([^<]{6,120})<', res.text)
      for path, raw_title in matches:
        title = raw_title.strip()
        link = f"https://coconala.com{path}"
        if link in notified or "公開依頼" in title:
          continue
        if is_target_job(title, ""):
          found.append(("ココナラ公開依頼", title, link))
          notified.add(link)
  except Exception as e:
    print(f"[ココナラ] 取得スキップ: {e}")
  return found


def send_slack(jobs):
  if not SLACK_WEBHOOK_URL:
    print("SLACK_URLが設定されていません")
    return

  jst = datetime.timezone(datetime.timedelta(hours=9))
  now_str = datetime.datetime.now(jst).strftime("%Y/%m/%d %H:%M")

  if not jobs:
    payload = {"text": f"🔍 *【3サイト定期パトロール完了】* ({now_str})\n・現在、条件に合う新着お宝案件は0件でした。次回また自動巡回します！"}
    requests.post(SLACK_WEBHOOK_URL, json=payload, timeout=10)
    return

  lines = [f"🎯 *【新着お宝案件アラート】{len(jobs)}件見つかりました！* ({now_str})\n"]
  for site, title, link in jobs[:10]:
    lines.append(f"・*[{site}]* {title}\n  👉 {link}")

  payload = {"text": "\n".join(lines)}
  requests.post(SLACK_WEBHOOK_URL, json=payload, timeout=10)


def main():
  notified = load_history()
  new_jobs = []
  new_jobs.extend(fetch_rss_jobs(notified))
  new_jobs.extend(fetch_coconala_jobs(notified))

  send_slack(new_jobs)
  save_history(notified)


if __name__ == "__main__":
  main()
