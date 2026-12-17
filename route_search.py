"""
外出ルート検索の共通部品(Streamlit非依存)

- 鉄道: Yahoo!乗換案内の検索結果ページから、候補ごとの出発/到着時刻・所要時間・
        乗換回数・運賃・利用路線を読み取る(ページ構造が変わると読めなくなる)
- 車  : 住所/地名を OpenStreetMap(Nominatim)で座標にし、OSRM で所要時間と距離を出す。
        渋滞・信号待ち・休憩は含まない「目安」。
"""
import re
import urllib.parse
from datetime import datetime

import requests
from bs4 import BeautifulSoup

from train_core import HEADERS, match_lines

OSM_HEADERS = {"User-Agent": "train-route-app/1.0 (personal use; Streamlit)"}
YAHOO_RESULT = "https://transit.yahoo.co.jp/search/result"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
OSRM = "https://router.project-osrm.org/route/v1/driving"

KINDS = (
    "快速急行|通勤快速|通勤準急|特別快速|区間急行|区間準急|各駅停車|"
    "快速|急行|準急|特急|各停|普通|ライナー"
)


# ---------------------------------------------------------------
# リンク
# ---------------------------------------------------------------
def yahoo_transit_url(origin: str, dest: str, when: datetime, arrive: bool) -> str:
    q = {
        "from": origin, "to": dest,
        "y": when.year, "m": f"{when.month:02d}", "d": f"{when.day:02d}",
        "hh": when.hour, "m1": when.minute // 10, "m2": when.minute % 10,
        "type": 4 if arrive else 1,   # 1=出発 4=到着
    }
    return f"{YAHOO_RESULT}?" + urllib.parse.urlencode(q)


def gmap_url(origin: str, dest: str, mode: str = "driving", avoid_tolls: bool = False) -> str:
    q = {"api": 1, "origin": origin, "destination": dest, "travelmode": mode}
    if avoid_tolls:
        q["avoid"] = "tolls"
    return "https://www.google.com/maps/dir/?" + urllib.parse.urlencode(q)


# ---------------------------------------------------------------
# 鉄道
# ---------------------------------------------------------------
def fetch_rail_html(origin: str, dest: str, when: datetime, arrive: bool) -> str:
    res = requests.get(yahoo_transit_url(origin, dest, when, arrive),
                       headers=HEADERS, timeout=15)
    res.raise_for_status()
    return res.text


def _base_line(raw: str) -> str:
    t = re.sub(r"\[.*?\]", "", raw)
    t = re.sub(r"[（(].*?[）)]", "", t)
    parts = t.split()
    t = parts[0] if parts else ""
    return re.sub(rf"(線|ライン)({KINDS}).*", r"\1", t)


def _minutes(text: str):
    m = re.search(r"(?:(\d+)時間)?\s*(\d+)分", text)
    if not m:
        return None
    return int(m.group(1) or 0) * 60 + int(m.group(2))


def parse_routes(html: str, status: dict) -> list:
    """検索結果ページ → [{dep, arr, minutes, transfers, fare, lines:[{label,hits}]}]"""
    soup = BeautifulSoup(html, "html.parser")
    routes = []
    for i in range(1, 6):
        div = soup.select_one(f"div#route0{i}")
        if div is None:
            continue
        summary = div.select_one("div.routeSummary") or div
        stext = summary.get_text(" ", strip=True)
        full = div.get_text(" ", strip=True)

        dep = arr = None
        m = re.search(r"(\d{1,2}:\d{2})\s*[→発〜~\-]+\s*(\d{1,2}:\d{2})", stext)
        if m:
            dep, arr = m.group(1), m.group(2)
        else:
            times = re.findall(r"\d{1,2}:\d{2}", full)
            if len(times) >= 2:
                dep, arr = times[0], times[-1]

        minutes = _minutes(stext)
        tm = re.search(r"乗(?:り)?換[^\d]{0,3}(\d+)回", stext)
        fm = re.search(r"([\d,]+)円", stext)

        labels = []
        for tr in div.select(".transport"):
            label = _base_line(tr.get_text(" ", strip=True))
            if label and "徒歩" not in label and label not in labels:
                labels.append(label)
        lines = [{"label": lb, "hits": match_lines(lb, status)} for lb in labels]

        if dep and arr:
            routes.append({
                "dep": dep, "arr": arr, "minutes": minutes,
                "transfers": int(tm.group(1)) if tm else None,
                "fare": fm.group(1) if fm else None,
                "lines": lines,
            })
    return routes


# ---------------------------------------------------------------
# 車
# ---------------------------------------------------------------
def geocode(query: str) -> dict:
    res = requests.get(
        NOMINATIM,
        params={"q": query, "format": "jsonv2", "limit": 1, "countrycodes": "jp",
                "accept-language": "ja"},
        headers=OSM_HEADERS, timeout=15,
    )
    res.raise_for_status()
    data = res.json()
    if not data:
        raise ValueError(f"「{query}」の場所が見つかりませんでした")
    return {"lat": float(data[0]["lat"]), "lon": float(data[0]["lon"]),
            "name": data[0].get("display_name", query)}


def car_estimate(origin: str, dest: str) -> dict:
    a, b = geocode(origin), geocode(dest)
    url = f"{OSRM}/{a['lon']},{a['lat']};{b['lon']},{b['lat']}"
    res = requests.get(url, params={"overview": "false"}, headers=OSM_HEADERS, timeout=20)
    res.raise_for_status()
    data = res.json()
    if data.get("code") != "Ok" or not data.get("routes"):
        raise ValueError("車のルートを計算できませんでした")
    r = data["routes"][0]
    return {
        "minutes": round(r["duration"] / 60),
        "km": round(r["distance"] / 1000, 1),
        "from_name": a["name"], "to_name": b["name"],
    }
