"""
鉄道運行情報 + ルート検索アプリ (Streamlit)

起動:  pip install streamlit requests beautifulsoup4
       streamlit run train_route_app.py

運行情報の取得・照合は train_core.py(通知スクリプトと共通)にある。
同じ場所に train_core.py を置くこと。
"""
from datetime import datetime
import urllib.parse

import pandas as pd
import streamlit as st

import commute_store
from train_core import fetch_status as _fetch_status, is_normal, match_lines

DEFAULT_COMMUTE = "横浜線\n東海道線\n京浜東北線"

fetch_status = st.cache_data(ttl=120, show_spinner=False)(_fetch_status)
load_commute_rows = st.cache_data(ttl=60, show_spinner=False)(commute_store.load_rows)


def show_line(name: str, info: dict):
    if is_normal(info):
        icon = "✅"
    elif info["status"] == "その他":
        icon = "ℹ️"
    else:
        icon = "⚠️"
    text = f"{icon} **{name}**　{info['status']}"
    if not is_normal(info):
        text += f"\n\n　{info['detail']}"
    st.markdown(f"{text}　[詳細]({info['url']})")


# ---------------------------------------------------------------
# ルート検索リンク
# ---------------------------------------------------------------
def yahoo_transit_url(origin: str, dest: str, when: datetime, arrive: bool) -> str:
    q = {
        "from": origin, "to": dest,
        "y": when.year, "m": f"{when.month:02d}", "d": f"{when.day:02d}",
        "hh": when.hour, "m1": when.minute // 10, "m2": when.minute % 10,
        "type": 4 if arrive else 1,   # 1=出発 4=到着
    }
    return "https://transit.yahoo.co.jp/search/result?" + urllib.parse.urlencode(q)


def gmap_url(origin: str, dest: str, mode: str, avoid_tolls: bool = False) -> str:
    q = {"api": 1, "origin": origin, "destination": dest, "travelmode": mode}
    if avoid_tolls:
        q["avoid"] = "tolls"
    return "https://www.google.com/maps/dir/?" + urllib.parse.urlencode(q)


# ---------------------------------------------------------------
# 画面
# ---------------------------------------------------------------
st.set_page_config(page_title="運行情報＆ルート検索", page_icon="🚃")
st.title("🚃 運行情報 ＆ ルート検索")

try:
    status, raw_html = fetch_status()
except Exception as e:  # noqa: BLE001
    st.error(f"運行情報を取得できませんでした: {e}")
    status, raw_html = {}, ""

col1, col2 = st.columns([3, 1])
col1.caption(
    f"取得路線数: {len(status)} ／ 取得時刻: {datetime.now():%H:%M:%S}（2分キャッシュ）"
)
if col2.button("🔄 更新"):
    fetch_status.clear()
    st.rerun()

if status and not any(not is_normal(i) for i in status.values()):
    st.caption("※ 現在、遅延・運休の路線は見当たりません。")

tab1, tab2, tab3 = st.tabs(["① 通勤ルート", "② 外出ルート", "③ 全路線の異常"])

# ① 通勤ルート ---------------------------------------------------
def run_check(targets):
    for target in targets:
        hits = match_lines(target, status)
        if not hits:
            st.markdown(f"❓ **{target}**　該当する路線が見つかりません")
        for name, info in hits:
            show_line(name, info)


with tab1:
    rows = None
    if commute_store.is_configured():
        try:
            rows = load_commute_rows(create=True)
        except Exception as e:  # noqa: BLE001
            st.warning(f"スプレッドシートを読み込めませんでした({type(e).__name__})。仮の入力欄を表示します。")

    if rows is None:
        text = st.text_area("登録路線（1行に1路線）", DEFAULT_COMMUTE, height=110)
        if st.button("チェック", key="commute"):
            run_check([t.strip() for t in text.splitlines() if t.strip()])
    else:
        st.caption(
            "登録路線はスプレッドシートの「commute」タブと共通です。"
            "朝の自動通知にもこのリストが使われます。"
        )
        df = pd.DataFrame(rows, columns=commute_store.HEADER)
        edited = st.data_editor(
            df, num_rows="dynamic", hide_index=True, use_container_width=True,
            column_config={
                "路線": st.column_config.TextColumn("路線", required=True),
                "有効": st.column_config.CheckboxColumn("有効", default=True),
                "曜日": st.column_config.TextColumn(
                    "曜日", help="空欄=毎日。「月水金」「平日」などで限定できます"),
            },
            key="commute_editor",
        )
        edited_rows = edited.fillna("").to_dict("records")
        b1, b2, _ = st.columns([1, 1, 3])
        if b1.button("チェック", key="commute"):
            run_check(commute_store.active_lines(
                [{"路線": r["路線"], "有効": bool(r["有効"]), "曜日": ""}
                 for r in edited_rows if str(r["路線"]).strip()]
            ))
        if b2.button("💾 保存", key="commute_save"):
            try:
                commute_store.save_rows(edited_rows)
                load_commute_rows.clear()
                st.success("保存しました。次回の朝の通知から反映されます。")
            except Exception as e:  # noqa: BLE001
                st.error(f"保存に失敗しました: {e}")

# ② 外出ルート ---------------------------------------------------
with tab2:
    c1, c2 = st.columns(2)
    origin = c1.text_input("出発地", "新宿")
    dest = c2.text_input("目的地", "町田")
    c3, c4, c5 = st.columns(3)
    d = c3.date_input("日付", datetime.now().date())
    t = c4.time_input("時刻", datetime.now().time().replace(second=0, microsecond=0))
    arrive = c5.radio("時刻の意味", ["出発", "到着"], horizontal=True) == "到着"
    when = datetime.combine(d, t)

    st.subheader("ルートを開く")
    b1, b2, b3 = st.columns(3)
    b1.link_button("🚃 鉄道（Yahoo!乗換案内）", yahoo_transit_url(origin, dest, when, arrive))
    b2.link_button("🚗 車（Googleマップ）", gmap_url(origin, dest, "driving"))
    b3.link_button("🚗 車・下道優先", gmap_url(origin, dest, "driving", avoid_tolls=True))
    st.caption(
        "高速道路の規制・渋滞: "
        "[JARTIC 道路交通情報](https://www.jartic.or.jp/) ／ "
        "[NEXCO東日本 交通情報](https://www.driveplaza.com/)"
    )

    st.subheader("使う路線の運行状況")
    st.caption("経路を開いて確認した路線を選ぶと、その運行情報を照合します。")
    chosen = st.multiselect("利用する路線", sorted(status.keys()))
    for name in chosen:
        show_line(name, status[name])

# ③ 全路線の異常 -------------------------------------------------
with tab3:
    troubled = {n: i for n, i in status.items() if not is_normal(i)}
    if not status:
        st.info("運行情報を取得できていません。")
    elif not troubled:
        st.success("遅延・運休の路線はありません。")
    for name, info in troubled.items():
        show_line(name, info)

# デバッグ（取得できないとき用）-----------------------------------
with st.expander("🔧 デバッグ（取得に失敗するときに開く）"):
    st.write(f"HTML文字数: {len(raw_html)} ／ 解析できた路線数: {len(status)}")
    if raw_html:
        st.download_button("取得したHTMLを保存", raw_html, "debug.html", "text/html")
        st.code(raw_html[:1500])
