from datetime import datetime, timedelta, timezone
import os
import requests

# 金庫（Secrets）からSlack URLを安全に取り出す
slack_url = os.environ.get("SLACK_URL")

# 日本時間を取得する
jst = timezone(timedelta(hours=9))
now = datetime.now(jst).strftime("%Y/%m/%d %H:%M:%S")

# Slackへ送信するメッセージ
msg = (
    f"☁️【クラウド24時間ロボット稼働成功！】\n・実行時刻（日本時間）：{now}\n・あなたのパソコンではなく、GitHubのクラウドサーバーから自動送信されました！"
)

if slack_url:
  requests.post(slack_url, json={"text": msg})
  print("クラウドからの送信に成功しました！")
