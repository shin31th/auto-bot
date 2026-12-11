import csv
import hashlib
import json
import os
import re
import sqlite3
import time
import urllib.request
import numpy as np
from numba import njit, prange

# ==========================================
# 設定定数（制約厳守：URLは文字列連結）
# ==========================================
OLLAMA_URL = "http://" + "host.docker." + "internal:11434/api/chat"
MODEL_NAME = "qwen2.5:3b"
DB_PATH = "batch_history.db"
OUTPUT_CSV = "batch_results_v2.csv"

USD_JPY_RATE = 152.0
EBAY_FEE_RATE = 0.135

# 実データから抽出した実戦NGワード（在庫リスク・低単価赤字リスク排除）
NG_WORDS = [
    "ジャンク", "組立済", "欠品", "破損", "箱なし", "現状品",
    "予約商品", "予約", "入荷待ち", "お取り寄せ", "デカール", "説明書のみ", "空箱"
]

# ==========================================
# 1. SQLite データベース初期化
# ==========================================
def init_db():
    conn = sqlite3.connect(DB_PATH)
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

# ==========================================
# 2. 実戦仕様 決定論NGフィルター
# ==========================================
def check_ng_filter(title: str) -> tuple[bool, str]:
    for word in NG_WORDS:
        if word in title:
            return True, f"NGワード({word})"
    return False, "PASS"

# ==========================================
# 3. グレード別・重量＆海外基準相場推定（API承認前の自動補完）
# ==========================================
def estimate_specs_from_title(title: str, jp_price: int) -> tuple[int, float]:
    t_upper = title.upper()
    if "PG " in t_upper or "PERFECT GRADE" in t_upper:
        weight_g = 3200
        mult = 1.95
    elif "MGEX" in t_upper or "METAL BUILD" in t_upper:
        weight_g = 2000
        mult = 1.90
    elif "MG " in t_upper or "1/100" in t_upper:
        weight_g = 1400
        mult = 1.85
    elif "RG " in t_upper:
        weight_g = 650
        mult = 1.95
    elif "HG " in t_upper or "1/144" in t_upper:
        weight_g = 480
        mult = 2.05
    else:
        weight_g = 800
        mult = 1.80

    est_usd = round((jp_price * mult) / USD_JPY_RATE, 2)
    return weight_g, est_usd

def estimate_shipping_jpy(weight_g: int) -> float:
    if weight_g <= 500:
        return 1800.0
    elif weight_g <= 1000:
        return 2600.0
    elif weight_g <= 2000:
        return 3900.0
    else:
        return 5500.0

# ==========================================
# 4. Numba 並列モンテカルロ演算 ＆ 強化学習（Q学習）エンジン
# ==========================================
@njit(parallel=True)
def simulate_profit_mc(jp_price: float, target_usd: float, shipping_jpy: float, n_sims: int = 1000000):
    profits = np.empty(n_sims, dtype=np.float64)
    win_count = 0
    for i in prange(n_sims):
        rate_noise = 1.0 + np.random.normal(0.0, 0.03)
        price_noise = 1.0 + np.random.normal(0.0, 0.07)
        gross_jpy = (target_usd * price_noise) * (USD_JPY_RATE * rate_noise)
        net_profit = gross_jpy * (1.0 - EBAY_FEE_RATE) - jp_price - shipping_jpy
        profits[i] = net_profit
        if net_profit >= 2000.0:
            win_count += 1
    return np.mean(profits), (win_count / n_sims) * 100.0

@njit
def train_q_table(episodes: int = 200000):
    # State: 0=低価格帯(<3000円), 1=中価格帯(3000-8000円), 2=高価格帯(>8000円)
    # Action: 0=見送り, 1=即売り(-5%価格), 2=標準(基準価格), 3=強気(+10%価格)
    q_table = np.zeros((3, 4), dtype=np.float64)
    alpha = 0.1
    gamma = 0.9
    epsilon = 0.2

    for ep in range(episodes):
        state = ep % 3
        if np.random.random() < epsilon:
            action = np.random.randint(0, 4)
        else:
            action = np.argmax(q_table[state])

        # 価格帯別の成約確率と期待報酬のシミュレーション
        base_cost = 2000.0 if state == 0 else (5500.0 if state == 1 else 13000.0)
        ship = 1800.0 if state == 0 else (2600.0 if state == 1 else 3900.0)
        base_rev = base_cost * 1.95

        if action == 0:
            reward = 0.0
        else:
            mult = 0.95 if action == 1 else (1.00 if action == 2 else 1.10)
            sell_prob = 0.85 if action == 1 else (0.70 if action == 2 else 0.48)
            if state == 0 and action == 3:
                sell_prob = 0.30
            if np.random.random() < sell_prob:
                reward = (base_rev * mult) * (1.0 - EBAY_FEE_RATE) - base_cost - ship
            else:
                reward = -base_cost * 0.15  # 在庫滞留ペナルティ

        q_table[state, action] += alpha * (reward - q_table[state, action])

    return q_table
# ==========================================
# 5. 実データCSV自動判別＆クレンジング読み込み
# ==========================================
def load_and_normalize_csv(filepath: str) -> list[dict]:
    if not os.path.exists(filepath):
        return []
    normalized = []
    with open(filepath, mode="r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        for row in reader:
            # パターン1: yahoo_gunpla.csv (取得日時,商品名,価格(円),ショップ名,商品URL)
            if "商品名" in headers and "価格(円)" in headers:
                title = re.sub(r"\s+", " ", row["商品名"]).strip()
                price_str = re.sub(r"[^\d]", "", str(row["価格(円)"]))
                jp_price = int(price_str) if price_str else 0
                if title and jp_price > 0:
                    normalized.append({"source": filepath, "title": title, "jp_price": jp_price, "ebay_avg_usd": None})

            # パターン2: research_result.csv (キーワード,商品名,価格（現在/即決）,URL)
            elif "商品名" in headers and "価格（現在/即決）" in headers:
                title = re.sub(r"\s+", " ", row["商品名"]).strip()
                raw_price = str(row["価格（現在/即決）"])
                nums = [int(n.replace(",", "")) for n in re.findall(r"[\d,]+", raw_price)]
                # 現在/即決/送料 の並びから、即決価格(または現在価格)＋送料を算出
                if len(nums) >= 3:
                    jp_price = nums[1] + nums[2]
                elif len(nums) == 2:
                    jp_price = nums[1]
                elif len(nums) == 1:
                    jp_price = nums[0]
                else:
                    jp_price = 0
                if title and jp_price > 0:
                    normalized.append({"source": filepath, "title": title, "jp_price": jp_price, "ebay_avg_usd": None})

            # パターン3: input_items.csv (item_id,title,jp_price,ebay_avg_usd,...)
            elif "title" in headers and "jp_price" in headers:
                title = re.sub(r"\s+", " ", row["title"]).strip()
                jp_price = int(row["jp_price"])
                ebay_usd = float(row["ebay_avg_usd"]) if row.get("ebay_avg_usd") else None
                normalized.append({"source": filepath, "title": title, "jp_price": jp_price, "ebay_avg_usd": ebay_usd})

    return normalized

# ==========================================
# 6. ローカルLLM (Ollama) 英語出品文生成
# ==========================================
def generate_ebay_listing(title: str) -> tuple[str, str]:
    prompt = (
        f"You are an expert eBay seller from Japan. Create an optimized English eBay listing title (max 80 chars) "
        f"and a short 3-line English description for this brand new Japanese item: '{title}'. "
        f"Respond strictly in JSON format with keys 'title' and 'description'."
    )
    payload = {
        "model": MODEL_NAME,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "format": "json"
    }
    req = urllib.request.Request(
        OLLAMA_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            body = json.loads(res.read().decode("utf-8"))
            content = json.loads(body["message"]["content"])
            return content.get("title", title), content.get("description", "")
    except Exception as e:
        return f"[LLM Error] {title}", str(e)

# ==========================================
# 7. メイン統合バッチ処理
# ==========================================
def run_v2_batch():
    start_all = time.time()
    print("=== 実戦統合バッチ v2 開始 ===")

    # 強化学習(Q学習) 20万エピソード事前学習＆Numba JITウォームアップ
    t_rl = time.time()
    q_table = train_q_table(200000)
    _ = simulate_profit_mc(1000.0, 20.0, 1000.0, n_sims=100)
    print(f"[AI基盤] Q学習(20万回)＆Numba JIT起動完了 ({time.time() - t_rl:.2f}秒)")

    # 対象CSVをすべて自動読み込み（存在するファイルのみ処理）
    target_files = ["yahoo_gunpla.csv", "research_result.csv", "input_items.csv"]
    all_items = []
    for tf in target_files:
        loaded = load_and_normalize_csv(tf)
        if loaded:
            print(f"[読込] {tf}: {len(loaded)}件")
            all_items.extend(loaded)

    conn = init_db()
    cur = conn.cursor()
    results = []
    action_names = {0: "見送り(SKIP)", 1: "即売り戦略(-5%)", 2: "標準戦略(基準値)", 3: "強気戦略(+10%)"}
    action_mults = {0: 0.0, 1: 0.95, 2: 1.00, 3: 1.10}

    for idx, item in enumerate(all_items, 1):
        title = item["title"]
        jp_price = item["jp_price"]
        source = item["source"]
        item_hash = hashlib.md5(f"{title}_{jp_price}".encode("utf-8")).hexdigest()[:12]

        # SQLite 重複チェック（処理済みならスキップ）
        cur.execute("SELECT decision, expected_profit, win_prob, rl_strategy, recommended_usd, english_title, english_desc FROM evaluated_items_v2 WHERE item_hash = ?", (item_hash,))
        cached = cur.fetchone()
        if cached:
            print(f"[{idx}/{len(all_items)}] キャッシュ済スキップ: {title[:35]}...")
            results.append({
                "source": source, "title": title, "jp_price": jp_price,
                "expected_profit": cached[1], "win_prob": cached[2],
                "rl_strategy": cached[3], "recommended_usd": cached[4],
                "decision": cached[0], "english_title": cached[5], "english_desc": cached[6]
            })
            continue

        # Step A: 実戦NGフィルター
        is_ng, reason = check_ng_filter(title)
        if is_ng:
            print(f"[{idx}/{len(all_items)}] NG除外 ({reason}): {title[:35]}...")
            results.append({
                "source": source, "title": title, "jp_price": jp_price,
                "expected_profit": 0, "win_prob": 0.0, "rl_strategy": "NG除外",
                "recommended_usd": 0.0, "decision": f"NG: {reason}",
                "english_title": "", "english_desc": ""
            })
            continue

        # Step B: スペック推定 ＆ 強化学習(Q学習)による最適価格アクション決定
        weight_g, base_usd = estimate_specs_from_title(title, jp_price)
        if item["ebay_avg_usd"]:
            base_usd = item["ebay_avg_usd"]

        state = 0 if jp_price < 3000 else (1 if jp_price <= 8000 else 2)
        best_action = int(np.argmax(q_table[state]))
        rl_strategy = action_names[best_action]
        target_usd = round(base_usd * action_mults[best_action], 2) if best_action > 0 else base_usd

        # Step C: Numba 100万回モンテカルロ演算
        shipping_jpy = estimate_shipping_jpy(weight_g)
        mean_profit, win_prob = simulate_profit_mc(jp_price, target_usd, shipping_jpy, n_sims=1000000)

        # Step D: 総合判定 ＆ ローカルLLM英語出品文生成
        if best_action > 0 and win_prob >= 60.0 and mean_profit >= 2500.0:
            decision = "BUY_AND_LIST"
            print(f"[{idx}/{len(all_items)}] ★仕入れ対象 [{rl_strategy}] 利益:{int(mean_profit):,}円 (勝率{win_prob:.1f}%) -> LLM生成中...")
            en_title, en_desc = generate_ebay_listing(title)
        else:
            decision = "HOLD_LOW_MARGIN"
            print(f"[{idx}/{len(all_items)}] 見送り [{rl_strategy}] 利益:{int(mean_profit):,}円 (勝率{win_prob:.1f}%)")
            en_title, en_desc = "", ""

        # SQLite 保存
        cur.execute("""
            INSERT INTO evaluated_items_v2 (
                item_hash, source_file, title, jp_price, est_usd, expected_profit,
                win_prob, rl_strategy, recommended_usd, decision, english_title, english_desc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (item_hash, source, title, jp_price, base_usd, int(mean_profit), round(win_prob, 1), rl_strategy, target_usd, decision, en_title, en_desc))

        results.append({
            "source": source, "title": title, "jp_price": jp_price,
            "expected_profit": int(mean_profit), "win_prob": round(win_prob, 1),
            "rl_strategy": rl_strategy, "recommended_usd": target_usd,
            "decision": decision, "english_title": en_title, "english_desc": en_desc
        })

    conn.commit()
    conn.close()

    # 結果CSV出力（Excel文字化け防止 utf-8-sig）
    fieldnames = [
        "source", "title", "jp_price", "expected_profit", "win_prob",
        "rl_strategy", "recommended_usd", "decision", "english_title", "english_desc"
    ]
    with open(OUTPUT_CSV, mode="w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(results)

    print(f"\n=== 全実データ一括処理完了（合計 {time.time() - start_all:.2f}秒） ===")
    print(f"出力ファイル: {OUTPUT_CSV} / キャッシュDB: {DB_PATH}")

if __name__ == "__main__":
    run_v2_batch()
