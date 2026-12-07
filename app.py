import time
import urllib.parse
import xml.etree.ElementTree as ET
import pandas as pd
import requests
import streamlit as st
import yfinance as yf

st.set_page_config(page_title="台股全因子多空雷達", layout="wide")
st.title("台股全因子多空即時雷達")
st.caption("整合全球宏觀、即時新聞情緒、三大法人籌碼、盤中報價與 3 AI 辯論")

# 手機友善操作區（直接放在主畫面上方，免開側邊欄）
with st.expander("設定參數與 Gemini API Key（點此展開）", expanded=False):
    try:
        gemini_key = st.secrets["GEMINI_API_KEY"]
        st.success("已從雲端保險箱自動載入 Gemini API Key")
    except Exception:
        gemini_key = st.text_input("輸入你的免費 Gemini API Key（開啟 AI 討論用）", type="password")
    c_set1, c_set2 = st.columns(2)
    with c_set1:
        min_val_m = st.slider("最低成交金額（百萬元）", 10, 300, 50, step=10)
    with c_set2:
        news_weight = st.slider("個股新聞加權倍數", 0, 10, 5, step=1)

if st.button("立即重新抓取最新資料", type="primary", use_container_width=True):
    st.cache_data.clear()


@st.cache_data(ttl=120, show_spinner="正在連線美股、新聞與證交所即時行情...")
def fetch_all_data(min_trade_val, nw_weight):
    # 1. 全球五大宏觀指標
    macro_tickers = {
        "費城半導體(^SOX)": "^SOX",
        "那斯達克(^IXIC)": "^IXIC",
        "台積電ADR(TSM)": "TSM",
        "美元/台幣(TWD=X)": "TWD=X",
        "美債10年殖利率(^TNX)": "^TNX",
    }
    macro_rows = []
    macro_score = 0.0
    for label, sym in macro_tickers.items():
        try:
            hist = yf.Ticker(sym).history(period="5d")
            if len(hist) >= 2:
                prev_c = float(hist["Close"].iloc[-2])
                last_c = float(hist["Close"].iloc[-1])
                pct = round((last_c - prev_c) / prev_c * 100, 2)
                macro_rows.append({"指標": label, "最新數值": round(last_c, 2), "變動(%)": pct})
                macro_score += pct * 2.0 if sym in ("^SOX", "^IXIC", "TSM") else -pct * 1.5
        except Exception:
            pass
    df_macro = pd.DataFrame(macro_rows)

    # 2. 即時台股新聞情緒（含防呆保護）
    pos_words = ["大漲", "創高", "買超", "利多", "法說報喜", "訂單", "擴產", "AI", "優於預期", "強彈", "升評"]
    neg_words = ["大跌", "重挫", "賣超", "利空", "砍單", "下修", "衰退", "關稅", "通膨", "升息", "破底", "降評"]
    news_list = []
    market_news_score = 0
    try:
        query = urllib.parse.quote("台股 外資 台積電")
        rss_url = f"https://news.google.com/rss/search?q={query}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
        rss_res = requests.get(rss_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        root = ET.fromstring(rss_res.content)
        for item in root.findall(".//item")[:20]:
            title = item.findtext("title", "")
            s = sum(1 for w in pos_words if w in title) - sum(1 for w in neg_words if w in title)
            market_news_score += s
            sentiment = "偏多" if s > 0 else ("偏空" if s < 0 else "中性")
            news_list.append({"情緒": sentiment, "分數": s, "即時新聞標題": title})
    except Exception:
        pass
    df_news = pd.DataFrame(news_list)
    env_total = round(macro_score + market_news_score * 1.5, 1)

    # 3. 證交所收盤總表 ＋ 三大法人買賣超
    df_price = pd.DataFrame(requests.get("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", timeout=30).json())
    for col in ["ClosingPrice", "Change", "TradeVolume", "TradeValue"]:
        df_price[col] = pd.to_numeric(df_price[col], errors="coerce")

    roc_date = str(df_price["Date"].dropna().iloc[0]).strip()
    iso_date = f"{int(roc_date[:-4]) + 1911}{roc_date[-4:]}"

    t86_json = requests.get(
        f"https://www.twse.com.tw/rwd/zh/fund/T86?response=json&date={iso_date}&selectType=ALLBUT0999",
        timeout=30,
    ).json()
    df_chip = pd.DataFrame(t86_json["data"], columns=t86_json["fields"])
    df_chip["Code"] = df_chip["證券代號"].astype(str).str.strip()
    for col in ["外陸資買賣超股數(不含外資自營商)", "投信買賣超股數", "三大法人買賣超股數"]:
        df_chip[col] = pd.to_numeric(df_chip[col].astype(str).str.replace(",", ""), errors="coerce")

    df = pd.merge(df_price, df_chip, on="Code", how="inner")
    df = df[df["TradeValue"] >= min_trade_val * 1_000_000].copy()
    df["類型"] = df["Code"].apply(lambda c: "ETF" if str(c).startswith("00") else "個股")

    df["外資(張)"] = (df["外陸資買賣超股數(不含外資自營商)"] / 1000).round(1)
    df["投信(張)"] = (df["投信買賣超股數"] / 1000).round(1)
    df["法人買超佔量(%)"] = (df["三大法人買賣超股數"] / df["TradeVolume"] * 100).round(2)
    df["昨日籌碼分數"] = (
        df["法人買超佔量(%)"] * 2.0
        + (df["外資(張)"] > 0).astype(int) * 15
        + (df["投信(張)"] > 0).astype(int) * 20
        - (df["外資(張)"] < 0).astype(int) * 15
        - (df["投信(張)"] < 0).astype(int) * 20
    ).round(1)

    df_stk_pool = df[df["類型"] == "個股"]
    df_etf_pool = df[df["類型"] == "ETF"]
    focus_df = pd.concat([
        df_stk_pool.sort_values("昨日籌碼分數", ascending=False).head(25),
        df_stk_pool.sort_values("昨日籌碼分數", ascending=True).head(25),
        df_etf_pool.sort_values("昨日籌碼分數", ascending=False).head(10),
        df_etf_pool.sort_values("昨日籌碼分數", ascending=True).head(10),
    ]).drop_duplicates(subset=["Code"])

    # 4. 證交所盤中即時報價 (MIS)
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})
    ex_list = [f"tse_{c}.tw" for c in focus_df["Code"].tolist()]
    rt_rows = []
    for i in range(0, len(ex_list), 50):
        batch = "|".join(ex_list[i:i+50])
        res = session.get(f"https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch={batch}&json=1&delay=0", timeout=15).json()
        for item in res.get("msgArray", []):
            z_raw = item.get("z", "-")
            if z_raw == "-" or not z_raw:
                b_first = str(item.get("b", "")).split("_")[0]
                z_raw = b_first if b_first not in ("", "-") else item.get("o", "-")
            rt_rows.append({
                "Code": item.get("c"),
                "今日日期": item.get("d"),
                "報價時間": item.get("t"),
                "昨收": pd.to_numeric(item.get("y"), errors="coerce"),
                "開盤": pd.to_numeric(item.get("o"), errors="coerce"),
                "即時價": pd.to_numeric(z_raw, errors="coerce"),
                "累積張數": pd.to_numeric(item.get("v"), errors="coerce"),
            })
        time.sleep(0.4)

    df_live = pd.merge(focus_df[["類型", "Code", "Name", "外資(張)", "投信(張)", "昨日籌碼分數"]], pd.DataFrame(rt_rows), on="Code", how="inner")
    df_live["即時漲跌(%)"] = ((df_live["即時價"] - df_live["昨收"]) / df_live["昨收"] * 100).round(2)
    df_live["開盤強弱(%)"] = ((df_live["即時價"] - df_live["開盤"]) / df_live["開盤"] * 100).round(2)

    all_titles = " ".join(df_news["即時新聞標題"].tolist()) if not df_news.empty else ""
    def news_bonus(name):
        if not name or name not in all_titles:
            return 0
        matched = df_news[df_news["即時新聞標題"].str.contains(name, regex=False)]
        return int(matched["分數"].sum()) * nw_weight

    df_live["新聞加減分"] = df_live["Name"].apply(news_bonus)
    df_live["全因子總分"] = (
        df_live["昨日籌碼分數"]
        + df_live["即時漲跌(%)"].clip(-5, 5) * 4.0
        + df_live["開盤強弱(%)"].clip(-3, 3) * 3.0
        + df_live["新聞加減分"]
        + env_total * 0.5
    ).round(1)
    df_live = df_live.rename(columns={"Code": "代號", "Name": "名稱"})
    return df_macro, df_news, env_total, macro_score, market_news_score, df_live


try:
    df_macro, df_news, env_total, macro_score, market_news_score, df_live = fetch_all_data(min_val_m, news_weight)
    env_label = "偏多環境" if env_total > 3 else ("偏空環境" if env_total < -3 else "震盪整理")

    c1, c2, c3 = st.columns(3)
    c1.metric("今日大盤風向", env_label, f"{env_total:+} 分")
    c2.metric("全球宏觀分", f"{macro_score:+.1f} 分")
    c3.metric("即時新聞分", f"{market_news_score:+} 分")

    cols = ["代號", "名稱", "即時價", "即時漲跌(%)", "外資(張)", "投信(張)", "新聞加減分", "全因子總分", "報價時間"]
    stocks = df_live[df_live["類型"] == "個股"]
    etfs = df_live[df_live["類型"] == "ETF"]

    tab1, tab2, tab3, tab4, tab5 = st.tabs(["個股多空", "ETF 流向", "全球宏觀", "即時新聞", "AI 投研室"])

    with tab1:
        st.subheader("個股｜做多觀察前 10 名")
        st.dataframe(stocks[cols].sort_values("全因子總分", ascending=False).head(10), use_container_width=True, hide_index=True)
        st.subheader("個股｜做空觀察前 10 名")
        st.dataframe(stocks[cols].sort_values("全因子總分", ascending=True).head(10), use_container_width=True, hide_index=True)

    with tab2:
        st.subheader("ETF｜法人資金淨流入前 5 名")
        st.dataframe(etfs[cols].sort_values("全因子總分", ascending=False).head(5), use_container_width=True, hide_index=True)
        st.subheader("ETF｜法人資金淨流出前 5 名")
        st.dataframe(etfs[cols].sort_values("全因子總分", ascending=True).head(5), use_container_width=True, hide_index=True)

    with tab3:
        st.dataframe(df_macro, use_container_width=True, hide_index=True)

    with tab4:
        if df_news.empty:
            st.info("本次新聞來源暫時無法讀取，已安全略過。")
        else:
            st.dataframe(df_news, use_container_width=True, hide_index=True)

    with tab5:
        st.subheader("多 AI 投資委員會即時辯論")
        if not gemini_key.strip():
            st.info("請點開最上方的「設定參數與 Gemini API Key」貼入金鑰，即可召開 3 個 AI 討論。")
        elif st.button("召開 AI 委員會並生成推薦名單", type="primary", use_container_width=True):
            try:
                from google import genai
                client = genai.Client(api_key=gemini_key.strip())

                long_txt = stocks[cols].sort_values("全因子總分", ascending=False).head(8).to_string(index=False)
                short_txt = stocks[cols].sort_values("全因子總分", ascending=True).head(8).to_string(index=False)
                macro_txt = df_macro.to_string(index=False)
                news_txt = "\n".join(df_news["即時新聞標題"].head(8).tolist()) if not df_news.empty else "暫無新聞"
                context_data = f"大盤風向：{env_label}（{env_total:+}分）\n全球宏觀：\n{macro_txt}\n即時新聞：\n{news_txt}\n做多候選：\n{long_txt}\n做空候選：\n{short_txt}"

                with st.spinner("三位 AI 正在檢視數據並展開辯論..."):
                    res1 = client.models.generate_content(
                        model="gemini-2.5-flash",
                        contents=f"你是台股「多方籌碼分析師」。請根據數據挑出 2 到 3 檔最適合做多的個股並簡述理由（繁體中文，150字內）：\n{context_data}",
                    ).text
                    res2 = client.models.generate_content(
                        model="gemini-2.5-flash",
                        contents=f"你是台股「空方與風控專家」。請根據數據與多方發言，指出風險陷阱，並推薦 2 到 3 檔適合觀察放空的弱勢個股（繁體中文，150字內）：\n數據：{context_data}\n多方發言：{res1}",
                    ).text
                    res3 = client.models.generate_content(
                        model="gemini-2.5-flash",
                        contents=f"你是「投資委員會主席」。請綜合多空辯論，產出今日最終【做多推薦】與【做空推薦】各 2 檔，並附停損提醒（繁體中文，200字內）：\n多方：{res1}\n空方：{res2}",
                    ).text

                with st.chat_message("assistant"):
                    st.markdown("**AI 1｜多方籌碼分析師**\n\n" + res1)
                with st.chat_message("assistant"):
                    st.markdown("**AI 2｜空方與風控專家**\n\n" + res2)
                with st.chat_message("assistant"):
                    st.success("**AI 3｜委員會主席最終決議**\n\n" + res3)
            except Exception as ai_err:
                st.error(f"AI 討論發生錯誤（請檢查金鑰是否有效）：{ai_err}")

    csv_bytes = df_live.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")
    st.download_button("下載今日完整報表 (CSV)", data=csv_bytes, file_name="tw_stock_live.csv", mime="text/csv", use_container_width=True)

except Exception as e:
    st.error(f"暫時無法取得完整資料（可能證交所系統維護或連線逾時）：{e}")
