"""
鉄道運行情報 + ルート検索アプリ (Streamlit)

起動:  pip install streamlit requests beautifulsoup4
       streamlit run train_route_app.py

運行情報の取得・照合は train_core.py(通知スクリプトと共通)にある。
同じ場所に train_core.py を置くこと。
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import commute_store
from train_core import fetch_status as _fetch_status, is_normal, match_lines
import route_search as rs

DEFAULT_COMMUTE = "横浜線\n東海道線\n京浜東北線"

fetch_status = st.cache_data(ttl=120, show_spinner=False)(_fetch_status)
JST = ZoneInfo("Asia/Tokyo")
fetch_rail_html = st.cache_data(ttl=300, show_spinner=False)(rs.fetch_rail_html)
car_estimate = st.cache_data(ttl=3600, show_spinner=False)(rs.car_estimate)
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
    f"取得路線数: {len(status)} ／ 取得時刻: {datetime.now(JST):%H:%M:%S}（2分キャッシュ）"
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
def line_icon(info) -> str:
    if is_normal(info):
        return "✅"
    return "ℹ️" if info["status"] == "その他" else "⚠️"


def hhmm_plus(when: datetime, minutes: int, sign: int = 1) -> str:
    return (when + sign * timedelta(minutes=minutes)).strftime("%H:%M")


def do_search(origin, dest, when, arrive):
    out = {"origin": origin, "dest": dest, "when": when, "arrive": arrive,
           "rail": [], "rail_error": None, "rail_html": "",
           "car": None, "car_error": None}
    try:
        out["rail_html"] = fetch_rail_html(origin, dest, when, arrive)
        out["rail"] = rs.parse_routes(out["rail_html"], status)
    except Exception as e:  # noqa: BLE001
        out["rail_error"] = f"{type(e).__name__}: {e}"
    try:
        out["car"] = car_estimate(origin, dest)
    except Exception as e:  # noqa: BLE001
        out["car_error"] = str(e)
    return out


with tab2:
    now = datetime.now(JST)
    c1, c2 = st.columns(2)
    origin = c1.text_input("出発地", "新宿")
    dest = c2.text_input("目的地", "町田")
    c3, c4, c5 = st.columns(3)
    d = c3.date_input("日付", now.date())
    t = c4.time_input("時刻", now.time().replace(second=0, microsecond=0))
    arrive = c5.radio("時刻の意味", ["出発", "到着"], horizontal=True) == "到着"
    when = datetime.combine(d, t)

    if st.button("🔍 検索", type="primary", key="outing_search"):
        with st.spinner("検索中…"):
            st.session_state["outing"] = do_search(origin.strip(), dest.strip(), when, arrive)

    res = st.session_state.get("outing")
    if res:
        st.caption(
            f"{res['origin']} → {res['dest']} ／ {res['when']:%m/%d %H:%M}"
            f"{'着' if res['arrive'] else '発'}"
        )

        # ---- 鉄道 ----
        st.subheader("🚃 鉄道")
        if res["rail_error"]:
            st.warning(f"鉄道ルートを取得できませんでした（{res['rail_error']}）")
        elif not res["rail"]:
            st.info(
                "鉄道ルートを読み取れませんでした。駅名を確認するか、"
                "下のボタンでYahoo!乗換案内を開いてください。"
            )
        for n, r in enumerate(res["rail"], 1):
            bad = any(
                not is_normal(h[1]) and h[1]["status"] != "その他"
                for ln in r["lines"] for h in ln["hits"][:1]
            )
            with st.container(border=True):
                meta = []
                if r["minutes"] is not None:
                    meta.append(f"{r['minutes']}分")
                if r["transfers"] is not None:
                    meta.append(f"乗換{r['transfers']}回")
                if r["fare"]:
                    meta.append(f"{r['fare']}円")
                head = f"**候補{n}　{r['dep']}発 → {r['arr']}着**"
                if meta:
                    head += "　" + "・".join(meta)
                if bad:
                    head += "　⚠️ 遅延の可能性あり"
                st.markdown(head)
                for ln in r["lines"]:
                    if ln["hits"]:
                        name, info = ln["hits"][0]
                        st.markdown(
                            f"　{line_icon(info)} {ln['label']}　{info['status']}"
                            + ("" if is_normal(info) else f"　{info['detail']}")
                        )
                    else:
                        st.markdown(f"　ℹ️ {ln['label']}　運行情報の対象外")
        st.link_button(
            "Yahoo!乗換案内で開く",
            rs.yahoo_transit_url(res["origin"], res["dest"], res["when"], res["arrive"]),
        )

        # ---- 車 ----
        st.subheader("🚗 車")
        car = res["car"]
        if car:
            if res["arrive"]:
                timing = f"出発の目安 **{hhmm_plus(res['when'], car['minutes'], -1)}** → {res['when']:%H:%M}着"
            else:
                timing = f"{res['when']:%H:%M}発 → 到着の目安 **{hhmm_plus(res['when'], car['minutes'])}**"
            with st.container(border=True):
                st.markdown(f"**約{car['minutes']}分・{car['km']}km**　{timing}")
                st.caption(
                    "渋滞・信号待ち・休憩は含まない目安です。実際の所要時間はGoogleマップで確認してください。"
                )
                st.caption(
                    f"検索した地点: {car['from_name'][:36]} → {car['to_name'][:36]}"
                    "（場所が違うときは、地名や住所を詳しく入力してください）"
                )
        else:
            st.warning(f"車の所要時間を計算できませんでした（{res['car_error']}）")
        g1, g2, _ = st.columns([2, 2, 1])
        g1.link_button("🗺️ Googleマップで開く（高速利用）",
                       rs.gmap_url(res["origin"], res["dest"]))
        g2.link_button("🗺️ 下道優先で開く",
                       rs.gmap_url(res["origin"], res["dest"], avoid_tolls=True))
        st.caption(
            "高速道路の規制・渋滞: "
            "[JARTIC 道路交通情報](https://www.jartic.or.jp/) ／ "
            "[NEXCO東日本 交通情報](https://www.driveplaza.com/)"
        )

        if res["rail_html"]:
            with st.expander("🔧 鉄道の取得結果（読み取れないとき用）"):
                st.write(f"HTML文字数: {len(res['rail_html'])} ／ 読み取れた候補数: {len(res['rail'])}")
                st.download_button("取得したHTMLを保存", res["rail_html"],
                                   "rail_debug.html", "text/html")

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
