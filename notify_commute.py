"""
平日の朝に登録路線の運行情報を確認し、遅延などがあるときだけ LINE(Make Webhook)へ通知する。

環境変数
  WEBHOOK_URL : Make の Webhook URL(GitHub の Secrets に登録する)
  DRY_RUN=1   : 送信せず、送る内容を表示するだけ(テスト用)
  FORCE=1     : 土日・祝日でも実行する(テスト用)
  NOTIFY_OTHER=1 : 「その他」(臨時ダイヤ等)も通知する(既定は通知しない)
  GCP_SERVICE_ACCOUNT_JSON / GSHEET_URL : 路線リスト(Googleスプレッドシート)の読み込み用。
      未設定、または読めない場合は commute_lines.txt を使う。
"""
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import jpholiday
import requests

import commute_store
from train_core import fetch_status, is_normal, match_lines

LINES_FILE = Path(__file__).with_name("commute_lines.txt")
MIN_EXPECTED_LINES = 50   # これより少ない=取得失敗(正常時は150路線前後)


def load_file_lines() -> list:
    out = []
    for raw in LINES_FILE.read_text(encoding="utf-8").splitlines():
        t = raw.strip()
        if t and not t.startswith("#"):
            out.append(t)
    return out


def load_lines(weekday_char):
    """(路線リスト, 警告文 or None)。スプレッドシート優先、だめなら commute_lines.txt。"""
    try:
        rows = commute_store.load_rows(readonly=True)
        if rows:
            return commute_store.active_lines(rows, weekday_char), None
        return load_file_lines(), "スプレッドシートの路線リストが空でした"
    except commute_store.NotConfigured:
        return load_file_lines(), None            # 未設定なら静かにファイルを使う
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return load_file_lines(), f"スプレッドシートを読めませんでした({type(e).__name__})"


def send(text: str):
    if os.environ.get("DRY_RUN") == "1":
        print("[DRY_RUN] 送信内容:\n" + text)
        return
    url = os.environ.get("WEBHOOK_URL")
    if not url:
        raise RuntimeError("WEBHOOK_URL が設定されていません")
    res = requests.post(url, json={"text": text}, timeout=15)   # Make側のフィルターが text を見る
    res.raise_for_status()
    print("送信しました:", res.status_code)


def should_alert(info: dict) -> bool:
    if is_normal(info):
        return False
    if info["status"] == "その他" and os.environ.get("NOTIFY_OTHER") != "1":
        return False
    return True


def main() -> int:
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    if os.environ.get("FORCE") != "1":
        if now.weekday() >= 5 or jpholiday.is_holiday(now.date()):
            print("土日・祝日のためスキップ:", now.date())
            return 0

    try:
        status, _ = fetch_status()
        if len(status) < MIN_EXPECTED_LINES:
            raise RuntimeError(
                f"運行情報の取得件数が少なすぎます({len(status)}路線)。"
                "Yahoo!のページ構造が変わった可能性があります。"
            )

        weekday_char = None if os.environ.get("FORCE") == "1" else commute_store.DAYS[now.weekday()]
        targets, warning = load_lines(weekday_char)
        if not targets and not warning:
            print("今日の対象路線がありません。")
            return 0

        alerts, missing = [], []
        for target in targets:
            hits = match_lines(target, status)
            if not hits:
                missing.append(target)
            for name, info in hits:
                if should_alert(info):
                    alerts.append((name, info))

        if not alerts and not missing and not warning:
            print("遅延情報なし。通知しません。")
            return 0

        lines = [f"🚃 通勤路線の運行情報({now:%m/%d %H:%M})"]
        if warning:
            lines.append(f"⚠️ {warning}。commute_lines.txt の路線で確認しました。")
        for name, info in alerts:
            lines.append(f"\n⚠️ {name}\n状況: {info['status']}")
            if info["detail"]:
                lines.append(info["detail"])
            lines.append(info["url"])
        if missing:
            lines.append("\n❓ 路線が見つかりません: " + "、".join(missing))
        send("\n".join(lines))
        return 0

    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        try:
            send(f"❌ 通勤路線チェックでエラー({now:%m/%d %H:%M})\n{e}")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        return 1   # GitHub Actions 側でも失敗として記録される


if __name__ == "__main__":
    sys.exit(main())
