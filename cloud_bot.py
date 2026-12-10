import json
import os
import urllib.parse
import urllib.request

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")


def generate_proposal(job_title: str) -> str:
  if not GEMINI_API_KEY:
    return "エラー: GEMINI_API_KEY が設定されていません。"

  url = urllib.parse.urlunparse((
      "https",
      "https://googleapis.com",
      "/v1beta/models/gemini-2.5-flash:generateContent",
      "",
      urllib.parse.urlencode({"key": GEMINI_API_KEY}),
      "",
  ))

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


if __name__ == "__main__":
  sample_title = (
      "【Python】ECサイトの価格と在庫を毎日自動取得してSlack通知するツール作成"
  )
  print("--- テスト実行開始 ---")
  result = generate_proposal(sample_title)
  print(result)
