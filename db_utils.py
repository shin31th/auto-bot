import hashlib
import json
import re
import sqlite3
from typing import Any


def init_jobs_db(db_path: str = "jobs.db") -> sqlite3.Connection:
    """案件・ジョブ管理用の jobs.db を初期化する（job_id を主キーとして重複排除）。"""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            job_id TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            title TEXT,
            url TEXT,
            status TEXT DEFAULT 'PROCESSED',
            payload_json TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    return conn


def is_job_processed(conn: sqlite3.Connection, job_id: str) -> bool:
    """指定された job_id がすでに登録済みかどうかを返す。"""
    if not job_id:
        return False
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM jobs WHERE job_id = ?", (str(job_id).strip(),))
    return cur.fetchone() is not None


def upsert_job(
    conn: sqlite3.Connection,
    job_id: str,
    source: str,
    title: str = "",
    url: str = "",
    status: str = "PROCESSED",
    payload: dict[str, Any] | None = None,
) -> None:
    """job_id を主キーとして案件・ジョブを安全にUPSERTする。"""
    clean_id = str(job_id).strip()
    if not clean_id:
        raise ValueError("job_id は空にできません")
    payload_str = json.dumps(payload, ensure_ascii=False) if payload is not None else None
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO jobs (job_id, source, title, url, status, payload_json, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(job_id) DO UPDATE SET
            source = excluded.source,
            title = excluded.title,
            url = excluded.url,
            status = excluded.status,
            payload_json = excluded.payload_json,
            updated_at = CURRENT_TIMESTAMP
    """, (clean_id, source, title, url, status, payload_str))


def build_item_unique_id(item: dict[str, Any], source: str = "") -> str:
    """商品一意IDを生成する。
    明示的な item_id / order_number があればそれを優先し、
    無ければ正規化タイトル（+ソース）から決定論的ハッシュを生成する。
    """
    explicit_id = str(item.get("item_id") or item.get("order_number") or "").strip()
    if explicit_id:
        return explicit_id

    norm_title = re.sub(r"\s+", " ", str(item.get("title", ""))).strip().lower()
    src = str(source or item.get("source", "")).strip()
    raw = f"{src}::{norm_title}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def init_evaluated_items_db(db_path: str = "batch_history.db") -> sqlite3.Connection:
    """商品分析結果テーブル（evaluated_items_v2）を初期化する。"""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS evaluated_items_v2 (
            item_hash TEXT PRIMARY KEY,
            source_file TEXT,
            title TEXT,
            jp_price INTEGER,
            est_usd REAL,
            expected_profit INTEGER,
            win_prob REAL,
            rl_strategy TEXT,
            recommended_usd REAL,
            decision TEXT,
            english_title TEXT,
            english_desc TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    return conn


def get_cached_evaluated_item(
    conn: sqlite3.Connection, item_hash: str
) -> tuple[Any, ...] | None:
    """一意ID（item_hash）でキャッシュ済み分析結果を取得する。"""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT decision, expected_profit, win_prob, rl_strategy,
               recommended_usd, english_title, english_desc
        FROM evaluated_items_v2
        WHERE item_hash = ?
        """,
        (item_hash,),
    )
    return cur.fetchone()


def upsert_evaluated_item(
    conn: sqlite3.Connection,
    item_hash: str,
    source_file: str,
    title: str,
    jp_price: int,
    est_usd: float,
    expected_profit: int,
    win_prob: float,
    rl_strategy: str,
    recommended_usd: float,
    decision: str,
    english_title: str,
    english_desc: str,
) -> None:
    """一意ID（item_hash）を主キーとして商品分析結果をUPSERTする。"""
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO evaluated_items_v2 (
            item_hash, source_file, title, jp_price, est_usd, expected_profit,
            win_prob, rl_strategy, recommended_usd, decision, english_title, english_desc, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(item_hash) DO UPDATE SET
            source_file = excluded.source_file,
            title = excluded.title,
            jp_price = excluded.jp_price,
            est_usd = excluded.est_usd,
            expected_profit = excluded.expected_profit,
            win_prob = excluded.win_prob,
            rl_strategy = excluded.rl_strategy,
            recommended_usd = excluded.recommended_usd,
            decision = excluded.decision,
            english_title = excluded.english_title,
            english_desc = excluded.english_desc,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            item_hash,
            source_file,
            title,
            jp_price,
            est_usd,
            expected_profit,
            win_prob,
            rl_strategy,
            recommended_usd,
            decision,
            english_title,
            english_desc,
        ),
    )
