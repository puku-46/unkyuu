"""
通勤路線リストを Googleスプレッドシートの「commute」タブで管理する共通部品。
(アプリ・通知スクリプトの両方から使う)

シートの列:  路線 | 有効 | 曜日
  有効 : TRUE/FALSE(空欄=有効)
  曜日 : 空欄=毎日 / 「月水金」「月,水」「平日」などで限定

認証情報の探し方(上から順)
  1. 環境変数 GSHEETS_TOML : Streamlit の Secrets にある [connections.gsheets] の
     内容をそのまま貼り付けたもの(GitHub Actions 用。スプレッドシートの指定も含む)
  2. 環境変数 GCP_SERVICE_ACCOUNT_JSON(サービスアカウントのJSONキーの中身)
  3. Streamlit secrets の [connections.gsheets](株主優待アプリと同じ書き方)
スプレッドシートの指定
  1. 上記の spreadsheet 項目
  2. 環境変数 GSHEET_URL(URLまたはID)
"""
import json
import os

import gspread
from google.oauth2.service_account import Credentials

WORKSHEET = "commute"
HEADER = ["路線", "有効", "曜日"]
DEFAULT_ROWS = [
    {"路線": "横浜線", "有効": True, "曜日": ""},
    {"路線": "東海道線", "有効": True, "曜日": ""},
    {"路線": "京浜東北線", "有効": True, "曜日": ""},
]
DAYS = "月火水木金土日"
OFF_WORDS = {"false", "0", "×", "x", "no", "off", "無効", "いいえ", "停止"}


class NotConfigured(Exception):
    """認証情報またはスプレッドシートの指定がない。"""


# ---------------- 設定の取得 ----------------
def _secrets_block():
    try:
        import streamlit as st
        return dict(st.secrets["connections"]["gsheets"])
    except Exception:  # noqa: BLE001  (streamlit未導入・secretsなし等)
        return None


def _toml_block(text: str):
    import tomllib
    data = tomllib.loads(text)
    return dict(data.get("connections", {}).get("gsheets", data))


def _config():
    blk = {}
    toml_text = os.environ.get("GSHEETS_TOML")
    if toml_text and toml_text.strip():
        blk = _toml_block(toml_text)
    else:
        blk = _secrets_block() or {}
    info = None
    raw = os.environ.get("GCP_SERVICE_ACCOUNT_JSON")
    if blk.get("private_key"):
        info = {k: v for k, v in blk.items() if k not in ("spreadsheet", "worksheet")}
    elif raw:
        info = json.loads(raw)
    ref = blk.get("spreadsheet") or os.environ.get("GSHEET_URL")
    if not info or not ref:
        raise NotConfigured("認証情報またはスプレッドシートの指定がありません")
    return info, ref


def is_configured() -> bool:
    try:
        _config()
        return True
    except NotConfigured:
        return False
    except Exception:  # noqa: BLE001
        return True   # 設定はあるが中身が不正 → 読み込み時にエラー表示させる


def _worksheet(create: bool = False, readonly: bool = False):
    info, ref = _config()
    scope = (
        "https://www.googleapis.com/auth/spreadsheets.readonly"
        if readonly else "https://www.googleapis.com/auth/spreadsheets"
    )
    creds = Credentials.from_service_account_info(info, scopes=[scope])
    gc = gspread.authorize(creds)
    sh = gc.open_by_url(ref) if str(ref).startswith("http") else gc.open_by_key(ref)
    try:
        return sh.worksheet(WORKSHEET)
    except gspread.WorksheetNotFound:
        if not create:
            raise
        ws = sh.add_worksheet(WORKSHEET, rows=50, cols=3)
        _write(ws, DEFAULT_ROWS)
        return ws


# ---------------- 読み書き ----------------
def _to_bool(v) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() not in OFF_WORDS


def load_rows(create: bool = False, readonly: bool = False) -> list:
    ws = _worksheet(create=create, readonly=readonly)
    values = ws.get_all_values()
    rows = []
    for r in values[1:]:                      # 1行目はヘッダー
        r = list(r) + [""] * (3 - len(r))
        if not str(r[0]).strip():
            continue
        rows.append({"路線": r[0].strip(), "有効": _to_bool(r[1]) if str(r[1]).strip() else True,
                     "曜日": str(r[2]).strip()})
    return rows


def _write(ws, rows: list):
    values = [HEADER] + [
        [r["路線"], "TRUE" if r["有効"] else "FALSE", r.get("曜日", "")] for r in rows
    ]
    ws.clear()
    ws.update(range_name="A1", values=values, value_input_option="USER_ENTERED")


def save_rows(rows: list):
    clean = [
        {"路線": str(r.get("路線", "")).strip(), "有効": _to_bool(r.get("有効", True)),
         "曜日": str(r.get("曜日", "") or "").strip()}
        for r in rows if str(r.get("路線", "")).strip()
    ]
    _write(_worksheet(create=True), clean)


# ---------------- 対象路線の絞り込み ----------------
def parse_days(s: str) -> set:
    s = (s or "").strip()
    if not s or "毎日" in s:
        return set(DAYS)
    days = {c for c in s if c in DAYS}
    if "平日" in s:
        days |= set("月火水木金")
    return days or set(DAYS)


def active_lines(rows: list, weekday_char=None) -> list:
    """有効な路線名のリスト。weekday_char(「月」など)を渡すとその曜日の分だけ。"""
    out = []
    for r in rows:
        if not r["有効"]:
            continue
        if weekday_char and weekday_char not in parse_days(r["曜日"]):
            continue
        out.append(r["路線"])
    return out
