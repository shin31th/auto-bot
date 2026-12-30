import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass


def load_env(base_dir: str | None = None) -> None:
    """同じフォルダ（または指定ディレクトリ）の .env から環境変数を安全に読み込む。
    すでに環境変数（GitHub Secrets 等）が設定されている場合は上書きしない。
    """
    target_dir = base_dir or os.path.dirname(os.path.abspath(__file__))
    env_path = os.path.join(target_dir, ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


@dataclass
class FetchResult:
    """外部データ取得の結果を保持する構造体（通信失敗と0円を明確に区別する）。"""
    ok: bool
    status_code: int | None
    html: str
    error_type: str
    error_detail: str


def fetch_html_safe(
    url: str,
    timeout: int = 20,
    retries: int = 2,
    retry_delay: float = 3.0,
) -> FetchResult:
    """HTMLを安全に取得し、ブロック・通信エラー・空レスポンスを検知して返す。"""
    import time

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
    }

    last_result = FetchResult(
        ok=False, status_code=None, html="", error_type="UNKNOWN", error_detail="未実行"
    )

    for attempt in range(retries):
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                status = getattr(res, "status", 200)
                html = res.read().decode("utf-8", errors="ignore")
                if not html.strip():
                    return FetchResult(
                        ok=False,
                        status_code=status,
                        html="",
                        error_type="EMPTY_RESPONSE",
                        error_detail="レスポンスボディが空です",
                    )
                lower_head = html[:4000].lower()
                if len(html) < 5000 and any(
                    marker in lower_head
                    for marker in ("captcha", "access denied", "verify you are human")
                ):
                    return FetchResult(
                        ok=False,
                        status_code=status,
                        html="",
                        error_type="CAPTCHA_OR_BLOCK",
                        error_detail="ブロックまたはCAPTCHA画面が返却されました",
                    )
                return FetchResult(
                    ok=True,
                    status_code=status,
                    html=html,
                    error_type="OK",
                    error_detail="",
                )
        except urllib.error.HTTPError as e:
            is_block = e.code in (403, 429, 503)
            last_result = FetchResult(
                ok=False,
                status_code=e.code,
                html="",
                error_type="HTTP_BLOCKED" if is_block else "HTTP_ERROR",
                error_detail=f"HTTP {e.code}: {e.reason}",
            )
            if e.code == 403:
                break
        except (urllib.error.URLError, TimeoutError, Exception) as e:
            last_result = FetchResult(
                ok=False,
                status_code=None,
                html="",
                error_type="NETWORK_ERROR",
                error_detail=str(e),
            )

        if attempt < retries - 1:
            time.sleep(retry_delay * (attempt + 1))

    return last_result


def send_slack(webhook_url: str, message: str) -> bool:
    """Slack Webhook へメッセージを送信する。"""
    if not webhook_url or not webhook_url.startswith("http"):
        print("[WARN] SLACK_WEBHOOK_URL が未設定のためSlack通知をスキップします")
        return False

    data = json.dumps({"text": message}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            print(f"[INFO] Slack通知完了: {res.status}")
            return True
    except Exception as e:
        print(f"[ERROR] Slack通知失敗: {e}")
        return False


def notify_slack_error(
    webhook_url: str,
    script_name: str,
    summary: str,
    errors: list[str] | None = None,
) -> bool:
    """シート上書き中止や取得エラーの概要をSlackへ通知する。"""
    lines = [
        f"🚨 *【安全停止・エラー通知】* `{script_name}`",
        f"• 概要: {summary}",
        "• 対応: 既存スプレッドシートの上書きを中止し、処理を安全に停止しました。",
    ]
    if errors:
        lines.append("• 詳細（最大5件）:")
        for err in errors[:5]:
            lines.append(f"  - {err}")
    return send_slack(webhook_url, "\n".join(lines))


def validate_sheet_payload(
    items: list[dict],
    price_key: str = "jp_price",
) -> tuple[bool, str]:
    """シート上書き前の安全検証（0件・空データ・全件0円をブロック）。"""
    if not items:
        return False, "取得件数が0件のためシート上書きを中止しました。"

    non_empty = [
        item for item in items
        if isinstance(item, dict) and any(str(v).strip() for v in item.values() if v is not None)
    ]
    if not non_empty:
        return False, "空データのみのためシート上書きを中止しました。"

    has_positive_price = any((item.get(price_key) or 0) > 0 for item in non_empty)
    if not has_positive_price:
        return False, f"有効な価格（{price_key} > 0円）が0件のためシート上書きを中止しました。"

    return True, ""


def post_to_gas_safe(
    gas_url: str,
    payload: dict,
    items: list[dict],
    slack_webhook_url: str,
    script_name: str,
    price_key: str = "jp_price",
    errors: list[str] | None = None,
) -> bool:
    """検証を通過した場合のみGASへPOSTし、異常時はシートを上書きせずSlackへ通知する。"""
    is_valid, reason = validate_sheet_payload(items, price_key=price_key)
    if not is_valid:
        print(f"[GUARD] {reason}")
        notify_slack_error(slack_webhook_url, script_name, reason, errors=errors)
        return False

    if not gas_url or "ここに" in gas_url:
        print("[WARN] GAS URL が未設定のため送信をスキップします")
        return False

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        gas_url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            body = res.read().decode("utf-8", errors="ignore")
            print(f"[INFO] GAS送信完了 ({res.status}): {body}")
            return True
    except Exception as e:
        err_msg = f"GAS送信失敗: {e}"
        print(f"[ERROR] {err_msg}")
        notify_slack_error(slack_webhook_url, script_name, err_msg, errors=errors)
        return False
