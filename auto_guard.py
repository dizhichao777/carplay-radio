"""本机静默云端触发守护脚本（无需第三方注册、无需 Token，复用本机 Git 凭证 2 秒唤醒 GitHub 云端出片）。

工作原理：
1. 读取线上 https://dizhichao777.github.io/carplay-radio/feed.rss，检查今日应发布的节目是否已经上线；
2. 若已上线，1 秒静默退出；
3. 若 GitHub 免费定时漏单未出片，自动更新 .github/trigger/<type>.txt 并 git push，
   直接唤醒 GitHub 云端服务器在 90 秒内完成晓晓播报合成与上线（本机零算力占用）。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import subprocess
import sys

import httpx


ROOT = Path(__file__).resolve().parent
FEED_URL = "https://dizhichao777.github.io/carplay-radio/feed.rss"


def _fetch_live_feed() -> str:
    r = httpx.get(FEED_URL, timeout=15.0, follow_redirects=True)
    r.raise_for_status()
    return r.text


def _trigger_cloud(show_type: str, today: str) -> None:
    subprocess.run(["git", "-C", str(ROOT), "pull", "--rebase", "--autostash", "origin", "main"], check=True)
    trig = ROOT / ".github" / "trigger" / f"{show_type}.txt"
    trig.parent.mkdir(parents=True, exist_ok=True)
    trig.write_text(
        f"auto-guard trigger {today} {show_type} at {datetime.now().isoformat(timespec='seconds')}\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(ROOT), "add", str(trig)], check=True)
    subprocess.run(
        ["git", "-C", str(ROOT), "commit", "-m", f"chore(guard): trigger {today} {show_type}"],
        check=True,
    )
    subprocess.run(["git", "-C", str(ROOT), "push", "origin", "main"], check=True)
    print(f"[TRIGGERED] 已远程唤醒 GitHub 云端生成 {today}_{show_type}")


def main() -> None:
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    weekday = now.weekday()  # 0=Mon .. 6=Sun
    hour = now.hour

    feed_text = _fetch_live_feed()
    needed: list[str] = []

    # 每天 05:30 后应已有当日早报
    if hour >= 5 and f"{today}_daily.mp3" not in feed_text:
        needed.append("daily")
    # 每周五 11:30 后应已有本周深度复盘
    if weekday == 4 and hour >= 11 and f"{today}_weekly.mp3" not in feed_text:
        needed.append("weekly")
    # 每周二/四/六 17:20 后应已有热点专题
    if weekday in (1, 3, 5) and hour >= 17 and f"{today}_special.mp3" not in feed_text:
        needed.append("special")

    if not needed:
        print(f"[OK] {today} 应发布节目已全部在线，无需补发。")
        return

    for st in needed:
        _trigger_cloud(st, today)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ERR] auto_guard 运行异常: {exc}", file=sys.stderr)
        sys.exit(1)
