# -*- coding: utf-8 -*-
"""系统托盘常驻 TDD 回归（先红后绿，只走公共 seam）。

依据 `流量捕手1.31_编码规约_MattPocockSkills.md` §1/§2，动手前钉死的 seam 清单：

  seam 1 · get_autostart() / set_autostart() 在非 Windows / winreg 抛异常时
           静默 False、绝不抛
           抓：离屏或权限异常把 MainWindow 构造带崩。漏：真机 UAC/组策略。
  seam 2 · 假 winreg 下启用写 HKCU Run 键、禁用删键、读状态正确，
           冻结态写 exe 自身、源码态写 -m gui_qt.app
           抓：写错键、删不净、命令拼错。漏：真机注册表持久化。
  seam 3 · TrayManager(win, ctx, on_quit) 在托盘不可用（离屏）时构造不崩，
           is_tray_supported()=False
           抓：无桌面环境把主窗口构造带崩。漏：真机任务栏图标外观。
  seam 4 · 菜单四项文字 + 快捷操作子菜单三项 + 可勾选自启 + 退出回调
           抓：漏项、改名、藏进私有属性。漏：真机右键菜单布局。
  seam 5 · hide_to_tray() 调 win.hide()（真隐藏不是 minimize），
           气泡提示首次只弹一次
           抓：只最小化没真隐藏、每次都弹气泡。漏：气泡视觉位置。
  seam 6 · toggle_window() 可见→hide、隐藏→showNormal+raise_+activate
           抓：唤不回、反复 hide。漏：多显示器/最小化态真机行为。
  seam 7 · MainWindow.closeEvent：托盘可用→ignore+hide_to_tray；
           托盘不可用→super() 真退出
           抓：× 直接杀进程 / 托盘退出被再次拦截成隐藏。漏：WM_CLOSE 真机来源。
  seam 8 · 托盘「退出」→ on_quit → _quit_from_tray 绕开 closeEvent，
           shutdown + QApplication.quit
           抓：托盘退出卡死成隐藏。漏：进程残留的 OS 级细节。

独立真值：注册表路径 Software\\Microsoft\\Windows\\CurrentVersion\\Run、
值名「流量捕手」来自 Windows Run 键规范 + branding.APP_NAME；菜单文字来自
team-lead 已拍板的需求原句；不引用实现里的常量反推预期。

运行：QT_QPA_PLATFORM=offscreen C:/Python310/python.exe tests/_test_tray.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtGui import QCloseEvent  # noqa: E402
from PySide6.QtWidgets import (QApplication, QSystemTrayIcon)  # noqa: E402

# 红 phase：本 import 在 gui_qt/tray.py 落地前必然失败 —— 这是期望的 RED。
from gui_qt.tray import TrayManager, get_autostart, set_autostart  # noqa: E402
import gui_qt.tray as tray_module  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def chk(name: str, cond: bool, extra: str = "") -> None:
    """按工程既有 _test_*.py 约定记录一条断言。"""
    (PASS if cond else FAIL).append(name)
    line = f"{'✔' if cond else '✘'} {name}"
    if extra:
        line += f"  — {extra}"
    print(line)


class FakeWin:
    """只实现 TrayManager 用到的 QWidget 公共接口，抓 hide/show 调用。"""

    def __init__(self, visible: bool = True):
        self._visible = visible
        self.hide_calls = 0
        self.show_normal_calls = 0
        self.raise_calls = 0
        self.activate_calls = 0

    def isVisible(self) -> bool:
        return self._visible

    def hide(self) -> None:
        self.hide_calls += 1
        self._visible = False

    def showNormal(self) -> None:
        self.show_normal_calls += 1
        self._visible = True

    def raise_(self) -> None:
        self.raise_calls += 1

    def activateWindow(self) -> None:
        self.activate_calls += 1


class FakeTray:
    """closeEvent / _quit_from_tray 的托盘协作者替身。"""

    def __init__(self, supported: bool):
        self.supported = supported
        self.hid = 0
        self.shutdowned = 0

    def is_tray_supported(self) -> bool:
        return self.supported

    def hide_to_tray(self) -> None:
        self.hid += 1

    def shutdown(self) -> None:
        self.shutdowned += 1


class _FakeKey:
    def __init__(self, store: dict):
        self.store = store

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeWinreg:
    """标准库 winreg 的最小假实现：只认 HKCU Run 键，值存内存字典。"""

    HKEY_CURRENT_USER = object()
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1
    RUN_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"

    def __init__(self):
        self.store: dict = {}

    def OpenKey(self, root, path, reserved, access):
        if path != self.RUN_PATH:
            raise AssertionError(f"写错注册表键：{path}")
        return _FakeKey(self.store)

    def QueryValueEx(self, key, name):
        if name not in key.store:
            raise FileNotFoundError(name)
        return (key.store[name], self.REG_SZ)

    def SetValueEx(self, key, name, reserved, typ, value):
        key.store[name] = value

    def DeleteValue(self, key, name):
        if name not in key.store:
            raise FileNotFoundError(name)
        del key.store[name]


class BoomWinreg:
    """一 OpenKey 就抛权限异常的假 winreg。"""

    HKEY_CURRENT_USER = object()
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def OpenKey(self, *a, **k):
        raise OSError("permission denied")


def main() -> int:
    app = QApplication.instance() or QApplication([])

    # ---- seam 1：非 Windows / winreg 异常静默 False ----
    with mock.patch("gui_qt.tray.os.name", "posix"):
        chk("get_autostart 非 Windows 静默 False", get_autostart() is False)
        chk("set_autostart 非 Windows 静默 False", set_autostart(True) is False)

    with mock.patch.dict(sys.modules, {"winreg": BoomWinreg()}), \
            mock.patch("gui_qt.tray.os.name", "nt"):
        chk("winreg 抛异常时 get_autostart 静默 False", get_autostart() is False)
        chk("winreg 抛异常时 set_autostart 静默 False",
            set_autostart(True) is False)

    # ---- seam 2：假 winreg 读写删 ----
    reg = FakeWinreg()
    with mock.patch.dict(sys.modules, {"winreg": reg}), \
            mock.patch("gui_qt.tray.os.name", "nt"):
        chk("set_autostart(True) 返回 True", set_autostart(True) is True)
        cmd = reg.store.get("流量捕手", "")
        chk("启用写入 HKCU Run 值名「流量捕手」", bool(cmd), f"cmd={cmd!r}")
        chk("源码态命令含 sys.executable", sys.executable in cmd, f"cmd={cmd!r}")
        chk("源码态命令含 -m gui_qt.app", "-m gui_qt.app" in cmd, f"cmd={cmd!r}")
        chk("get_autostart 读到 True", get_autostart() is True)
        chk("set_autostart(False) 返回 True", set_autostart(False) is True)
        chk("禁用删掉 Run 值", "流量捕手" not in reg.store)
        chk("禁用后 get_autostart 为 False", get_autostart() is False)
        chk("重复禁用不抛且返回 True", set_autostart(False) is True)

    with mock.patch.dict(sys.modules, {"winreg": reg}), \
            mock.patch("gui_qt.tray.os.name", "nt"), \
            mock.patch("gui_qt.tray.sys.frozen", True, create=True), \
            mock.patch("gui_qt.tray.sys.executable", r"D:\App\流量捕手.exe"):
        chk("冻结态 set_autostart(True) 返回 True", set_autostart(True) is True)
        chk("冻结态写 exe 自身并带引号",
            reg.store.get("流量捕手") == r'"D:\App\流量捕手.exe"',
            f"cmd={reg.store.get('流量捕手')!r}")

    # ---- seam 3：托盘不可用构造不崩 ----
    from gui_qt.pages._base import AppContext  # noqa: E402
    ctx = AppContext()
    quit_calls: list[int] = []
    w = FakeWin(visible=True)
    mgr = TrayManager(w, ctx, on_quit=lambda *_: quit_calls.append(1))
    chk("托盘不可用仍能构造 TrayManager", isinstance(mgr, TrayManager))
    chk("is_tray_supported 返回 bool", isinstance(mgr.is_tray_supported(), bool))
    if not QSystemTrayIcon.isSystemTrayAvailable():
        chk("离屏 is_tray_supported()=False", mgr.is_tray_supported() is False)
    else:
        chk("有托盘环境 is_tray_supported()=True", mgr.is_tray_supported() is True)

    # ---- seam 4：菜单四项 + 快捷操作子菜单 ----
    acts = list(mgr.menu.actions())
    texts = [a.text() for a in acts]
    chk("托盘菜单恰好四项", len(acts) == 4, str(texts))
    chk("四项文字=显示/隐藏主窗口·开机自启动·快捷操作·退出",
        texts == ["显示/隐藏主窗口", "开机自启动", "快捷操作", "退出"], str(texts))
    quick = next((a for a in acts if a.text() == "快捷操作"), None)
    sub_texts = [a.text() for a in (quick.menu().actions() if quick and quick.menu() else [])]
    chk("快捷操作含检查更新/打开下载目录/反馈与日志",
        sub_texts == ["检查更新", "打开下载目录", "反馈与日志"], str(sub_texts))
    auto = next((a for a in acts if a.text() == "开机自启动"), None)
    chk("开机自启动是可勾选 QAction", bool(auto and auto.isCheckable()))
    exit_act = next((a for a in acts if a.text() == "退出"), None)
    if exit_act is not None:
        exit_act.trigger()
    chk("退出菜单触发 on_quit 回调", len(quit_calls) == 1, str(quit_calls))

    # ---- seam 5：hide_to_tray 真隐藏 + 气泡一次 ----
    w2 = FakeWin(visible=True)
    mgr2 = TrayManager(w2, ctx, on_quit=lambda *_: None)
    with mock.patch.object(QSystemTrayIcon, "showMessage") as sm:
        mgr2.hide_to_tray()
        chk("hide_to_tray 调 win.hide()", w2.hide_calls == 1)
        mgr2.hide_to_tray()
        chk("首次隐藏气泡只弹一次", sm.call_count == 1,
            f"call_count={sm.call_count}")

    # ---- seam 6：toggle_window 显隐切换 ----
    w3 = FakeWin(visible=True)
    mgr3 = TrayManager(w3, ctx, on_quit=lambda *_: None)
    mgr3.toggle_window()
    chk("可见时 toggle_window → hide",
        w3.hide_calls == 1 and w3.show_normal_calls == 0)
    mgr3.toggle_window()
    chk("隐藏时 toggle_window → showNormal+raise_+activate",
        w3.show_normal_calls == 1 and w3.raise_calls == 1
        and w3.activate_calls == 1 and w3.isVisible())

    # ---- seam 7：closeEvent 两分支 ----
    from gui_qt.main_window import MainWindow  # noqa: E402
    real = MainWindow(AppContext())
    t_ok = FakeTray(supported=True)
    real._tray = t_ok
    ev1 = QCloseEvent()
    MainWindow.closeEvent(real, ev1)
    chk("托盘可用 closeEvent → ignore()+hide_to_tray",
        (not ev1.isAccepted()) and t_ok.hid == 1,
        f"accepted={ev1.isAccepted()} hid={t_ok.hid}")
    t_no = FakeTray(supported=False)
    real._tray = t_no
    ev2 = QCloseEvent()
    ev2.ignore()
    MainWindow.closeEvent(real, ev2)
    chk("托盘不可用 closeEvent → super() 真退出",
        ev2.isAccepted() and t_no.hid == 0,
        f"accepted={ev2.isAccepted()} hid={t_no.hid}")

    # ---- seam 8：_quit_from_tray 绕开 closeEvent ----
    t_quit = FakeTray(supported=True)
    real._tray = t_quit
    with mock.patch.object(QApplication, "quit") as q:
        MainWindow._quit_from_tray(real)
        chk("托盘退出先 shutdown()", t_quit.shutdowned == 1)
        chk("托盘退出调 QApplication.quit()", q.call_count == 1)
        chk("托盘退出不触发 hide_to_tray（未绕 closeEvent 会中招）",
            t_quit.hid == 0)

    total = len(PASS) + len(FAIL)
    print(f"\nTRAY_TDD_RESULT: {len(PASS)}/{total} passed, {len(FAIL)} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
