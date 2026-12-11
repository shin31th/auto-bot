import sqlite3
import subprocess
import pandas as pd
import streamlit as st

# ==========================================
# ページ基本設定
# ==========================================
st.set_page_config(
    page_title="AI物販リサーチ＆自律判定ダッシュボード",
    page_icon="🤖",
    layout="wide"
)

DB_PATH = "batch_history.db"

# ==========================================
# データベース読み込み関数
# ==========================================
def load_data() -> pd.DataFrame:
    try:
        conn = sqlite3.connect(DB_PATH)
        df = pd.read_sql_query("""
            SELECT 
                source_file AS ソース,
                title AS 商品名,
                jp_price AS 仕入円,
                est_usd AS 基準USD,
                recommended_usd AS AI推奨USD,
                rl_strategy AS 強化学習戦略,
                expected_profit AS 期待利益円,
                win_prob AS 勝率パーセント,
                decision AS 判定,
                english_title AS 英語タイトル,
                english_desc AS 英語説明文,
                updated_at AS 更新日時
            FROM evaluated_items_v2
            ORDER BY expected_profit DESC
        """, conn)
        conn.close()
        return df
    except Exception:
        return pd.DataFrame()

# ==========================================
# ヘッダー ＆ サイドバー操作パネル
# ==========================================
st.title("🤖 AI物販リサーチ＆自律利益判定ダッシュボード")
st.caption("Numba 100万回並列モンテカルロ演算 × 強化学習(Q学習) × ローカルLLM(Qwen2.5) 統合基盤")

with st.sidebar:
    st.header("⚙️ バッチ実行コントロール")
    st.write("フォルダ内の最新CSV（yahoo_gunpla.csv 等）を一括解析します。")
    
    if st.button("🚀 最新CSVを一括解析実行", type="primary", use_container_width=True):
        with st.spinner("Numba並列演算 ＆ 強化学習 ＆ ローカルLLM 稼働中..."):
            res = subprocess.run(["python", "batch_pipeline_v2.py"], capture_output=True, text=True)
            if res.returncode == 0:
                st.success("一括解析が完了しました！")
                st.rerun()
            else:
                st.error("実行エラーが発生しました")
                st.code(res.stderr)

    st.divider()
    st.subheader("🔍 表示フィルター")
    only_buy = st.checkbox("「★仕入れ対象(BUY_AND_LIST)」のみ表示", value=False)
    min_profit = st.slider("最低期待利益（円）", min_value=-5000, max_value=20000, value=0, step=500)
# ==========================================
# メイン画面：データ読み込み ＆ KPI表示
# ==========================================
df = load_data()

if df.empty:
    st.info("まだ解析データがありません。左の「🚀 最新CSVを一括解析実行」ボタンを押してください。")
else:
    # フィルター適用
    filtered_df = df[df["期待利益円"] >= min_profit]
    if only_buy:
        filtered_df = filtered_df[filtered_df["判定"] == "BUY_AND_LIST"]

    buy_df = df[df["判定"] == "BUY_AND_LIST"]

    # KPI メトリクス（4列表示）
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("総解析アイテム数", f"{len(df)} 件")
    col2.metric("★仕入れ推奨数", f"{len(buy_df)} 件")
    col3.metric("推奨品 合計見込利益", f"{int(buy_df['期待利益円'].sum()):,} 円" if not buy_df.empty else "0 円")
    col4.metric("推奨品 平均勝率", f"{buy_df['勝率パーセント'].mean():.1f} %" if not buy_df.empty else "0.0 %")

    st.divider()

    # ==========================================
    # 上位利益ランキング 棒グラフ
    # ==========================================
    st.subheader("📊 期待利益ランキング（上位10件）")
    top10 = filtered_df.head(10).set_index("商品名")
    if not top10.empty:
        st.bar_chart(top10["期待利益円"])

    # ==========================================
    # 解析結果一覧テーブル
    # ==========================================
    st.subheader("📋 全商品 AI判定・利益シミュレーション一覧")
    display_cols = ["ソース", "商品名", "仕入円", "AI推奨USD", "強化学習戦略", "期待利益円", "勝率パーセント", "判定"]
    st.dataframe(filtered_df[display_cols], use_container_width=True, hide_index=True)

    st.divider()

    # ==========================================
    # ローカルLLM生成 英語出品文 ワンクリックコピーカード
    # ==========================================
    st.subheader("✍️ eBay出品用 英語タイトル＆説明文（ローカルLLM自動生成）")
    if buy_df.empty:
        st.write("現在「BUY_AND_LIST」判定の商品はありません。")
    else:
        for _, row in buy_df.iterrows():
            with st.expander(f"【見込利益 {int(row['期待利益円']):,}円 / 勝率 {row['勝率パーセント']}%】 {row['商品名']}", expanded=True):
                c1, c2 = st.columns([1, 2])
                with c1:
                    st.write(f"**仕入価格:** {int(row['仕入円']):,} 円")
                    st.write(f"**AI推奨売価:** ${row['AI推奨USD']} ({row['強化学習戦略']})")
                with c2:
                    st.caption("英語タイトル（右上のコピーボタンで即コピー可能）")
                    st.code(row["英語タイトル"], language="text")
                    st.caption("英語商品説明文")
                    st.code(row["英語説明文"], language="text")
