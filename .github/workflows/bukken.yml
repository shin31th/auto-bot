name: Chihaya Bukken Watch

on:
  schedule:
    - cron: '0 0 * * *' # 毎日朝9時（日本時間）に自動実行
  workflow_dispatch:    # 手動テストボタンを有効化

jobs:
  watch:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.11'
      - name: Install dependencies
        run: |
          pip install playwright gspread google-auth requests
          playwright install chromium
      - name: Create key.json
        run: echo '${{ secrets.GOOGLE_KEY_JSON }}' > key.json
      - name: Run bukken watch
        env:
          SLACK_WEBHOOK_URL: ${{ secrets.SLACK_WEBHOOK_URL }}
        run: python bukken_watch.py
