# -*- coding: utf-8 -*-
"""登录认证接线回归测试：按钮回调平台键绑定 + 浏览器 profile 目录一致性。

依据 `流量捕手1.31_编码规约_MattPocockSkills.md` §1/§2：
  · Seam 1：`SettingsPage` 登录卡按钮的 clicked 回调 —— 四个平台各自解析出
    自己的平台键（不是全指向最后一个）。能抓到「`p` 未定义」与「闭包晚绑定」；
    漏掉：真实浏览器能否拉起（本测试不启动浏览器）。
  · Seam 2：`SettingsPage._app_data_dir` / `LoginGateDialog._app_data_dir`
    —— 必须与 `branding.app_data_dir()` 同一目录，保证启动门与设置页共享登录态。
    能抓到：中文硬编码 `流量捕手` vs ASCII `TrafficCatcher`；漏掉：目录是否可写。
  · Seam 3：`login_gate.cookie_key(platform)` —— 键名规则。

断言一律用独立真值（写死的字面量），不用被测模块常量重算预期；
不 mock 内部协作者、不测私有方法，只走模块级函数与 Qt 公共信号 clicked。
测试用 `_RunningProbe` 作为「该平台登录已在运行」的夹具，让 `_start_login`
在第一行早退，从而在不启动真实浏览器的前提下观察回调解析出的平台键。

跑法（全路径）：
    cd D:/trafficcatcher-src/justoneapi-collector
    C:/Python310/python.exe tests/_test_login_binding.py
不联网、不写真配置、不起真浏览器；页面在 offscreen 下构造。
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

# 把 APPDATA 指到临时目录：既隔离真实 config.json 写入，又给目录 seam 一个
# 可知的独立真值（<APPDATA>/TrafficCatcher）。
_TMP_APPDATA = tempfile.mkdtemp(prefix="tc_login_binding_")
os.environ["APPDATA"] = _TMP_APPDATA

PASS: list[str] = []
FAIL: list[str] = []


def chk(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    line = f"{'✔' if ok else '✘'} {name}"
    if detail:
        line += f"  — {detail}"
    print(line)


# ---- 独立真值（spec/勘查报告 §2.2 明确写死，不从实现重算）----------------
PLATFORMS = ("douyin", "xiaohongshu", "kuaishou", "tiktok")
EXPECTED_COOKIE_KEY = {
    "douyin": "douyin_cookie",          # 抖音保留历史键名
    "xiaohongshu": "xiaohongshu_cookie",
    "kuaishou": "kuaishou_cookie",
    "tiktok": "tiktok_cookie",
}
EXPECTED_DIR = Path(os.environ["APPDATA"]) / "TrafficCatcher"   # ASCII 品牌目录


# ======================================================================
#  Seam 3：cookie_key 键名规则（模块级纯函数）
# ======================================================================
from gui_qt.login_gate import cookie_key  # noqa: E402

print("== 1. cookie_key 键名映射 ==")
for plat in PLATFORMS:
    chk(f"cookie_key({plat!r}) == {EXPECTED_COOKIE_KEY[plat]!r}",
        cookie_key(plat) == EXPECTED_COOKIE_KEY[plat],
        repr(cookie_key(plat)))


# ======================================================================
#  构造离屏页面（AppContext 真实依赖，配置路径已被 APPDATA 隔离到临时目录）
# ======================================================================
from PySide6.QtWidgets import QApplication  # noqa: E402
from gui_qt.login_gate import LoginGateDialog  # noqa: E402
from gui_qt.pages._base import AppContext  # noqa: E402
from gui_qt.pages.settings_page import SettingsPage  # noqa: E402
import justoneapi_collector.branding as branding  # noqa: E402

app = QApplication.instance() or QApplication([])
ctx = AppContext()
page = SettingsPage(ctx)
dialog = LoginGateDialog(ctx)


# ======================================================================
#  Seam 2：两处 profile 目录一致性
# ======================================================================
print("== 2. 浏览器 profile 目录一致性 ==")
chk("branding.app_data_dir() == 独立真值 <APPDATA>/TrafficCatcher",
    branding.app_data_dir() == EXPECTED_DIR, str(branding.app_data_dir()))
chk("SettingsPage._app_data_dir == 独立真值",
    page._app_data_dir == EXPECTED_DIR, str(page._app_data_dir))
chk("LoginGateDialog._app_data_dir == 独立真值",
    dialog._app_data_dir == EXPECTED_DIR, str(dialog._app_data_dir))
chk("启动门与设置页共享同一份目录（两处相等）",
    page._app_data_dir == dialog._app_data_dir,
    f"{page._app_data_dir} vs {dialog._app_data_dir}")


# ======================================================================
#  Seam 1a：退出登录按钮 —— 四个平台各自回调自己的平台键
#  可观察行为：点击后只有该平台的 cookie 键与时间戳被清掉。
# ======================================================================
print("== 3. 退出登录按钮回调解析出的平台键 ==")


def _seed_cookies() -> None:
    """给四个平台各写一组哨兵值，便于观察到底清掉了谁。"""
    ctx.settings.clear()
    for plat in PLATFORMS:
        ctx.settings[EXPECTED_COOKIE_KEY[plat]] = f"sentinel::{plat}"
        ctx.settings[f"{plat}_cookie_ts"] = "01-01 00:00"


for plat in PLATFORMS:
    _seed_cookies()
    page.fb_status.setText("")            # 清空错误回显，便于断言
    page._logout_btns[plat].click()       # 走公共 Qt 信号，真实触发 clicked
    gone = [p for p in PLATFORMS
            if EXPECTED_COOKIE_KEY[p] not in ctx.settings]
    survivors = [p for p in PLATFORMS
                 if ctx.settings.get(EXPECTED_COOKIE_KEY[p]) == f"sentinel::{p}"]
    err = page.fb_status.text()
    chk(f"点「{plat}」退出登录只清掉自己的 cookie 键（实际清掉：{gone}）",
        gone == [plat] and survivors == [p for p in PLATFORMS if p != plat],
        f"gone={gone} survivors={survivors}")
    chk(f"点「{plat}」退出登录没有 NameError 回显",
        "NameError" not in err and "logout出错" not in err, repr(err))


# ======================================================================
#  Seam 1b：扫码登录按钮 —— 回调解析出的平台键
#  夹具 `_RunningProbe.isRunning()` 返回 True，令 `_start_login` 第一行早退，
#  于是既不启动真实浏览器，又能记录「哪个平台的线程被查询」。
# ======================================================================
print("== 4. 扫码登录按钮回调解析出的平台键 ==")


class _RunningProbe:
    def __init__(self, key: str, log: list[str]):
        self.key = key
        self.log = log

    def isRunning(self) -> bool:           # noqa: N802
        self.log.append(self.key)
        return True


# TikTok 因 domestic_blocked 被刻意禁用（无回调），按既有设计不参与点击测试。
LOGIN_PLATFORMS = ("douyin", "xiaohongshu", "kuaishou")
for plat in LOGIN_PLATFORMS:
    probed: list[str] = []
    page._login_threads = {p: _RunningProbe(p, probed) for p in PLATFORMS}
    page.fb_status.setText("")
    page._login_btns[plat].click()
    err = page.fb_status.text()
    chk(f"点「{plat}」扫码登录回调解析到自己的平台键（实际查询：{probed}）",
        probed == [plat], f"probed={probed}")
    chk(f"点「{plat}」扫码登录没有 NameError 回显",
        "NameError" not in err and "start login出错" not in err, repr(err))

chk("TikTok 扫码按钮按既有设计保持禁用（国内屏蔽，未接回调）",
    not page._login_btns["tiktok"].isEnabled())

page.hide()
dialog.hide()

try:
    shutil.rmtree(_TMP_APPDATA, ignore_errors=True)
except OSError:
    pass

print()
print(f"结果: {len(PASS)} 通过 / {len(FAIL)} 失败")
if FAIL:
    print("失败项:")
    for f in FAIL:
        print("  " + f)
    sys.exit(1)
