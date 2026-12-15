"""
平日の朝に登録路線の運行情報を確認し、遅延などがあるときだけ LINE(Make Webhook)へ通知する。

環境変数
  WEBHOOK_URL : Make の Webhook URL(GitHub の Secrets に登録する)
  DRY_RUN=1   : 送信せず、送る内容を表示するだけ(テスト用)
  FORCE=1     : 土日・祝日でも実行する(テスト用)
  NOTIFY_OTHER=1 : 「その他」(臨時ダイヤ等)も通知する(既定は通知しない)
"""
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import jpholiday
import requests

from train_core import fetch_status, is_normal, match_lines

LINES_FILE = Path(__file__).with_name("commute_lines.txt")
MIN_EXPECTED_LINES = 50   # これより少ない=取得失敗(正常時は150路線前後)


def load_lines() -> list:
    out = []
    for raw in LINES_FILE.read_text(encoding="utf-8").splitlines():
        t = raw.strip()
        if t and not t.startswith("#"):
            out.append(t)
    return out


def send(text: str):
    if os.environ.get("DRY_RUN") == "1":
        print("[DRY_RUN] 送信内容:\n" + text)
        return
    url = os.environ.get("WEBHOOK_URL")
    if not url:
        raise RuntimeError("WEBHOOK_URL が設定されていません")
    res = requests.post(url, json={"message": text}, timeout=15)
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

        alerts, missing = [], []
        for target in load_lines():
            hits = match_lines(target, status)
            if not hits:
                missing.append(target)
            for name, info in hits:
                if should_alert(info):
                    alerts.append((name, info))

        if not alerts and not missing:
            print("遅延情報なし。通知しません。")
            return 0

        lines = [f"🚃 通勤路線の運行情報({now:%m/%d %H:%M})"]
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
