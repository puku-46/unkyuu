"""
運行情報の取得・路線名の照合(アプリと通知スクリプトの共通部品)
Streamlit には依存しない。
"""
import re
import unicodedata
import urllib.parse

import requests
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


# ---------------------------------------------------------------
# 運行情報の取得
# ---------------------------------------------------------------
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
