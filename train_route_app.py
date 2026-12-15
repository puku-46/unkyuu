"""
鉄道運行情報 + ルート検索アプリ (Streamlit)

起動:  pip install streamlit requests beautifulsoup4
       streamlit run train_route_app.py

設計方針
- 運行情報だけをYahoo!路線情報(関東)から取得する。
- ルート検索(鉄道/車)は結果をスクレイピングせず、検索結果ページへのリンクを生成する
  (画面構造の変更に強く、壊れにくいため)。
- 「ルート上の路線」を選ぶと、その路線の運行情報だけを照合して表示する。
"""
import re
import unicodedata
import urllib.parse
from datetime import datetime

import requests
import streamlit as st
from bs4 import BeautifulSoup

AREA_URL = "https://transit.yahoo.co.jp/diainfo/area/4"  # 4 = 関東
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
}
STATUS_WORDS = [
    "平常運転", "運転見合わせ", "運転状況", "遅延", "運休", "運転再開",
    "直通運転中止", "ダイヤ乱れ", "その他",
]
DEFAULT_COMMUTE = "横浜線\n東海道線\n京浜東北線"


# ---------------------------------------------------------------
# 運行情報の取得
# ---------------------------------------------------------------
@st.cache_data(ttl=120, show_spinner=False)
def fetch_status(url: str = AREA_URL):
    """関東の運行情報を {路線名: {status, detail, url}} で返す。"""
    res = requests.get(url, headers=HEADERS, timeout=10)
    res.raise_for_status()
    return parse_status(res.text, url), res.text


def parse_status(html: str, base_url: str = AREA_URL) -> dict:
    """HTMLの class 名に頼らず、/diainfo/ へのリンクと同じ行の文字列から読み取る。"""
    soup = BeautifulSoup(html, "html.parser")
    result = {}
    for a in soup.select('a[href*="/diainfo/"]'):
        href = a.get("href", "")
        if "/diainfo/area/" in href or "/diainfo/pref/" in href:
            continue
        name = a.get_text(strip=True)
        if len(name) < 2:
            continue
        if name in result and result[name]["status"] != "不明":
            continue  # 状態が読み取れた方を優先
        row = a.find_parent(["tr", "li"])
        text = row.get_text(" ", strip=True) if row else ""
        rest = text.replace(name, "", 1).strip()
        status = ""
        if row is not None and row.name == "tr":
            cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
            if len(cells) >= 2:
                status = cells[1]          # 2列目 = 状態
                rest = " ".join(cells[2:]).strip()
        if not status:
            status = next((w for w in STATUS_WORDS if w in rest), "")
        if not status and rest:
            status = rest.split()[0]
        result[name] = {
            "status": status or "不明",
            "detail": rest,
            "url": urllib.parse.urljoin(base_url, href),
        }
    return result


# ---------------------------------------------------------------
# 路線名の照合
# ---------------------------------------------------------------
def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"[（(\[［].*?[）)\]］]", "", s)   # (各停) [東京~熱海] などを除去
    s = re.sub(r"JR|東日本|[・\s]", "", s)
    return s


def core(s: str) -> str:
    """「東海道線」「東海道本線」を同じ「東海道」にそろえる。"""
    return re.sub(r"(本線|線|ライン)$", "", norm(s))


def match_lines(target: str, status: dict) -> list:
    """完全一致 → 前方一致 → 部分一致 の順に探し、最初に見つかった段階の結果だけ返す。"""
    key = core(target)
    if not key:
        return []
    cands = []
    for name, info in status.items():
        if "新幹線" in name and "新幹線" not in target:
            continue  # 「東海道線」で新幹線を拾わない
        cands.append((name, info, core(name)))
    tiers = [
        [(n, i) for n, i, c in cands if c == key],            # 完全一致
        [(n, i) for n, i, c in cands if c.startswith(key)],   # 前方一致
        [(n, i) for n, i, c in cands if key in c],            # 部分一致
    ]
    for hits in tiers:
        if hits:
            return hits
    return []


def is_normal(info: dict) -> bool:
    return "平常" in info["status"]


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
with tab1:
    text = st.text_area("登録路線（1行に1路線）", DEFAULT_COMMUTE, height=110)
    if st.button("チェック", key="commute"):
        for target in [t.strip() for t in text.splitlines() if t.strip()]:
            hits = match_lines(target, status)
            if not hits:
                st.markdown(f"❓ **{target}**　該当する路線が見つかりません")
            for name, info in hits:
                show_line(name, info)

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
