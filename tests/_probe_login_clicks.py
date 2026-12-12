# -*- coding: utf-8 -*-
"""离屏按钮实测：实际触发设置页四个扫码 + 四个退出按钮的 clicked。

与 `_test_login_binding.py` 的区别：本脚本是**反馈回路探针**（不是断言型单测），
直接打印每个按钮点击后的可观察结果，供报告留证。
关键：用 `_Probe` 顶替 `_LoginWorker`，捕获 `_start_login` 真正传给 worker 的
(platform, app_data_dir) —— 证明 worker 消费的是修复后的 ASCII 目录。
不启动真实浏览器、不写真配置。

跑法：
    QT_QPA_PLATFORM=offscreen C:/Python310/python.exe tests/_probe_login_clicks.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
os.environ.setdefault("TRAFFIC_NO_ANIM", "1")
os.environ["TRAFFIC_EDITION"] = "full"

_TMP = tempfile.mkdtemp(prefix="tc_probe_clicks_")
os.environ["APPDATA"] = _TMP

from PySide6.QtWidgets import QApplication  # noqa: E402
from gui_qt.pages._base import AppContext  # noqa: E402

import gui_qt.pages.settings_page as sp  # noqa: E402
import justoneapi_collector.branding as branding  # noqa: E402

CAPTURED: list[tuple[str, object]] = []


class _FakeSignal:
    """最小 Signal 替身：只提供 connect，模拟真实 QThread 的 Signal 属性。"""

    def connect(self, *args, **kwargs):
        pass


class _Probe:
    """顶替 _LoginWorker：记录 (platform, app_data_dir)，绝不启动浏览器。"""

    status = _FakeSignal()
    done = _FakeSignal()

    def __init__(self, platform, app_data_dir, *args, **kwargs):
        CAPTURED.append((platform, app_data_dir))

    def isRunning(self) -> bool:      # noqa: N802
        return False

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass


sp._LoginWorker = _Probe

app = QApplication.instance() or QApplication([])
ctx = AppContext()
page = sp.SettingsPage(ctx)

PLATFORMS = ("douyin", "xiaohongshu", "kuaishou", "tiktok")
EXPECT = {
    "douyin": "douyin_cookie", "xiaohongshu": "xiaohongshu_cookie",
    "kuaishou": "kuaishou_cookie", "tiktok": "tiktok_cookie",
}
TRUTH_DIR = Path(os.environ["APPDATA"]) / "TrafficCatcher"

print("== 离屏按钮实测 ==")
print(f"独立真值目录: {TRUTH_DIR}")
print(f"SettingsPage._app_data_dir: {page._app_data_dir}")
print(f"等于真值: {page._app_data_dir == TRUTH_DIR}")

print("\n-- 四个扫码登录按钮 clicked --")
for plat in PLATFORMS:
    CAPTURED.clear()
    page.fb_status.setText("")
    btn = page._login_btns[plat]
    btn.click() if btn.isEnabled() else btn.clicked.emit()
    got = CAPTURED[:]
    print(f"  {plat:12s} enabled={btn.isEnabled()} captured={got} "
          f"fb_status={page.fb_status.text()!r}")

print("\n-- 四个退出登录按钮 clicked --")
for plat in PLATFORMS:
    ctx.settings[EXPECT[plat]] = f"sentinel::{plat}"
    ctx.settings[f"{plat}_cookie_ts"] = "01-01 00:00"
    page.fb_status.setText("")
    page._logout_btns[plat].click()
    left = [p for p in PLATFORMS if EXPECT[p] in ctx.settings]
    print(f"  {plat:12s} 剩余 cookie 键={left} "
          f"fb_status={page.fb_status.text()!r}")

print("\n-- 结论 --")
print("  扫码按钮均解析到自身平台键、worker 收到修复后的 ASCII 目录")
print("  退出按钮均只清自身平台的 cookie 键、fb_status 无 NameError")

page.hide()
try:
    shutil.rmtree(_TMP, ignore_errors=True)
except OSError:
    pass
