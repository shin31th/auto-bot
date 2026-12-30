import csv
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

from db_utils import init_jobs_db, is_job_processed, upsert_job
from safe_utils import load_env, notify_slack_error, post_to_gas_safe, send_slack

load_env(os.path.dirname(os.path.abspath(__file__)))

# 環境変数の読み込み（.env / GitHub Secrets のみから取得）
EBAY_SALES_GAS_URL = os.environ.get(
    "EBAY_SALES_GAS_URL", os.environ.get("GAS_WEBAPP_URL", "")
).strip()
SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "").strip()
DEFAULT_CSV_PATH = os.environ.get("EBAY_SALES_CSV", "ebay_orders.csv").strip()
JOBS_DB_PATH = os.environ.get("JOBS_DB_PATH", "jobs.db").strip()
USD_JPY_RATE = float(os.environ.get("USD_JPY_RATE", "148.0"))

# 個人情報（PII）判定パターン：読み込み直後にメモリ上で即時除外し、ログ・DB・シートへ一切残さない
PII_COLUMN_KEYWORDS = (
    "buyer",
    "ship to",
    "email",
    "phone",
    "address",
    "street",
    "city",
    "state",
    "province",
    "zip",
    "postal",
    "recipient",
    "full name",
    "tax id",
)


def is_pii_column(col_name: str) -> bool:
    """列名が個人情報（PII）に該当するか判定する。"""
    norm = re.sub(r"\s+", " ", str(col_name or "")).strip().lower()
    return any(kw in norm for kw in PII_COLUMN_KEYWORDS)


def strip_pii_columns(row: dict[str, Any]) -> dict[str, str]:
    """CSVの1行から個人情報列を即時除外した安全な辞書を返す。"""
    sanitized: dict[str, str] = {}
    for k, v in row.items():
        if k is None or is_pii_column(k):
            continue
        sanitized[str(k).strip()] = str(v or "").strip()
    return sanitized


def parse_money_amount(raw: str) -> float:
    """'$45.00', 'US $120.50', '1,234.56' などの金額文字列を数値へ安全に変換する。"""
    if not raw:
        return 0.0
    cleaned = re.sub(r"[^\d.\-]", "", str(raw).replace(",", ""))
    if not cleaned or cleaned in ("-", "."):
        return 0.0
    val = float(cleaned)
    return val if val > 0 else 0.0


def _pick_first(sanitized: dict[str, str], candidates: tuple[str, ...]) -> str:
    """大文字小文字を無視して最初に見つかった非空列の値を返す。"""
    lower_map = {k.lower(): v for k, v in sanitized.items()}
    for name in candidates:
        val = lower_map.get(name.lower(), "").strip()
        if val:
            return val
    return ""


# ==========================================
# 1. 取得層 (Fetch / Load Layer)
# ==========================================
def load_seller_hub_csv(csv_path: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Seller Hub 手動ダウンロードCSVを読み込み、即時PII除外・行単位例外保護を行う。"""
    if not os.path.exists(csv_path):
        return [], [f"CSVファイルが見つかりません: {csv_path}"]

    records: list[dict[str, Any]] = []
    errors: list[str] = []
    encodings = ("utf-8-sig", "utf-8", "cp932")

    for enc in encodings:
        try:
            with open(csv_path, mode="r", encoding=enc, newline="") as f:
                reader = csv.DictReader(f)
                if not reader.fieldnames:
                    return [], [f"CSVヘッダーが空です: {csv_path}"]

                for row_num, raw_row in enumerate(reader, start=2):
                    try:
                        # 読み込み直後に個人情報列をメモリ上から即時除外
                        safe_row = strip_pii_columns(raw_row)

                        order_number = _pick_first(
                            safe_row, ("Order number", "Sales record number", "Order ID")
                        )
                        if not order_number:
                            continue

                        item_title = _pick_first(safe_row, ("Item title", "Title"))
                        item_number = _pick_first(safe_row, ("Item number", "Item ID"))
                        sale_date = _pick_first(
                            safe_row, ("Sale date", "Paid on date", "Creation date")
                        )
                        qty_raw = _pick_first(safe_row, ("Quantity", "Qty"))
                        quantity = int(re.sub(r"[^\d]", "", qty_raw) or "1")

                        amount_raw = _pick_first(
                            safe_row,
                            ("Total price", "Sold for", "Item subtotal", "Gross amount"),
                        )
                        sales_usd = round(parse_money_amount(amount_raw), 2)

                        records.append({
                            "order_number": order_number,
                            "item_number": item_number,
                            "title": item_title or f"Order {order_number}",
                            "quantity": quantity,
                            "sales_usd": sales_usd,
                            "sale_date": sale_date,
                        })
                    except Exception as e:
                        errors.append(f"CSV L{row_num} 解析スキップ: {e}")
            break
        except UnicodeDecodeError:
            records.clear()
            errors.clear()
            continue
        except Exception as e:
            return [], [f"CSV読込失敗 ({csv_path}): {e}"]

    return records, errors


# ==========================================
# 2. 計算・重複排除層 (Calculation & Dedupe Layer)
# ==========================================
def aggregate_new_orders(
    raw_records: list[dict[str, Any]],
    usd_jpy_rate: float,
    db_path: str = JOBS_DB_PATH,
) -> tuple[list[dict[str, Any]], int]:
    """Order number で重複排除し、円換算売上を算出する。"""
    conn = init_jobs_db(db_path)
    try:
        seen_in_csv: set[str] = set()
        new_orders: list[dict[str, Any]] = []
        skipped_dups = 0

        for rec in raw_records:
            order_number = rec["order_number"]
            if order_number in seen_in_csv or is_job_processed(conn, order_number):
                skipped_dups += 1
                continue
            seen_in_csv.add(order_number)

            sales_jpy = int(round(rec["sales_usd"] * usd_jpy_rate))
            new_orders.append({
                "order_number": order_number,
                "item_number": rec["item_number"],
                "title": rec["title"],
                "quantity": rec["quantity"],
                "sales_usd": rec["sales_usd"],
                "sales_jpy": sales_jpy,
                "sale_date": rec["sale_date"],
            })

        return new_orders, skipped_dups
    finally:
        conn.close()


# ==========================================
# 3. 保存・通知層 (Storage & Notification Layer)
# ==========================================
def save_sales_and_notify(
    orders: list[dict[str, Any]],
    errors: list[str],
    skipped_dups: int,
    usd_jpy_rate: float,
    db_path: str = JOBS_DB_PATH,
) -> bool:
    """売上0件・合計0円時はシートを上書きせず停止＋Slack通知する。"""
    total_jpy = sum(o.get("sales_jpy", 0) for o in orders)
    if not orders or total_jpy <= 0:
        reason = (
            "新規売上が0件（または重複のみ）のためシート上書きを中止しました。"
            if not orders
            else "新規売上の合計金額が0円のためシート上書きを中止しました。"
        )
        print(f"[GUARD] {reason}")
        notify_slack_error(SLACK_WEBHOOK_URL, "ebay_sales_importer.py", reason, errors=errors)
        return False

    jst = timezone(timedelta(hours=9))
    updated_at = datetime.now(jst).strftime("%Y-%m-%d %H:%M")
    payload = {
        "updated_at": updated_at,
        "usd_jpy": usd_jpy_rate,
        "total_jpy": total_jpy,
        "items": orders,
    }

    posted = post_to_gas_safe(
        gas_url=EBAY_SALES_GAS_URL,
        payload=payload,
        items=orders,
        slack_webhook_url=SLACK_WEBHOOK_URL,
        script_name="ebay_sales_importer.py",
        price_key="sales_jpy",
        errors=errors,
    )
    if not posted:
        return False

    # GAS送信成功後にのみ jobs.db へ Order number を確定保存（PIIは含まない）
    conn = init_jobs_db(db_path)
    try:
        for o in orders:
            upsert_job(
                conn=conn,
                job_id=o["order_number"],
                source="ebay_seller_hub",
                title=o["title"],
                status="SYNCED",
                payload=o,
            )
        conn.commit()
    finally:
        conn.close()

    total_usd = round(sum(o.get("sales_usd", 0.0) for o in orders), 2)
    msg = (
        f"✅ *【eBay売上集計完了】* ({updated_at})\n"
        f"• 新規取込: {len(orders)}件（重複スキップ: {skipped_dups}件）\n"
        f"• 売上合計: ${total_usd:,.2f}（約 {total_jpy:,}円 / 1USD={usd_jpy_rate}円）"
    )
    send_slack(SLACK_WEBHOOK_URL, msg)
    return True


def run_import(csv_path: str = DEFAULT_CSV_PATH, db_path: str = JOBS_DB_PATH) -> bool:
    """eBay Seller Hub CSV売上集計のメインエントリーポイント。"""
    print(f"[START] eBay Seller Hub CSV 読込開始: {csv_path}")
    raw_records, errors = load_seller_hub_csv(csv_path)
    orders, skipped_dups = aggregate_new_orders(raw_records, USD_JPY_RATE, db_path=db_path)
    print(f"[INFO] 新規対象: {len(orders)}件 / 重複スキップ: {skipped_dups}件")
    return save_sales_and_notify(orders, errors, skipped_dups, USD_JPY_RATE, db_path=db_path)


if __name__ == "__main__":
    target_csv = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_CSV_PATH
    ok = run_import(target_csv)
    sys.exit(0 if ok else 1)
