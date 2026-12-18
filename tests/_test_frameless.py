# -*- coding: utf-8 -*-
"""无边框自绘窗口内核 TDD 回归（先红后绿，只走公共 seam）。

依据 `流量捕手1.31_编码规约_MattPocockSkills.md` §2，动手前钉死的 seam 清单：

  seam 1 · `FramelessWindowMixin` 与 `QMainWindow` 多重继承构造
          抓：MRO / super() 链被 mixin 破坏。漏：真机窗口管理器行为。
  seam 2 · `init_frameless()` 之后的 `windowFlags()`
          抓：漏设 FramelessWindowHint 或丢掉保阴影的系统菜单/最小最大化标志。
          漏：DWM 实机阴影外观。
  seam 3 · `set_drag_widget()` + `is_drag_area(pos)` 命中判定
          抓：标题栏区域判定错、内容区被误判为可拖动。漏：startSystemMove 实机手势。
  seam 4 · `_edge_from_pos(pos, size, margin)` 八向 + 中心纯函数
          抓：八个方向漏判、角落与单边优先级写反。漏：WM_NCHITTEST 消息搬运。
  seam 5 · `minimize_window` / `toggle_maximize` / `close_window` / `is_maximized`
          抓：原语缺失或抛异常。漏：窗口管理器的真实响应。
  seam 6 · monkeypatch `sys.platform` 为非 win32 后全流程
          抓：非 Windows 分支崩在 ctypes / winId。漏：Win11 真机 DWM 返回码。
  seam 7 · `set_corner_preference()` / `apply_frameless_theme()` 非 Win11 静默
          抓：DWM 异常外泄、返回值不是 False。漏：真机圆角观感。

独立真值：HT_LEFT=10 / HT_RIGHT=11 / HT_TOP=12 / HT_TOPLEFT=13 /
HT_TOPRIGHT=14 / HT_BOTTOM=15 / HT_BOTTOMLEFT=16 / HT_BOTTOMRIGHT=17 /
HT_CLIENT=1 来自 winuser.h，不引用实现里的常量。

运行：QT_QPA_PLATFORM=offscreen C:/Python310/python.exe tests/_test_frameless.py
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtCore import QEvent, QPoint, QPointF, QSize, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent, QShowEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QMainWindow, QToolButton, QWidget  # noqa: E402

import gui_qt.frameless as frameless_module  # noqa: E402
from gui_qt.frameless import (  # noqa: E402
    FramelessWindowMixin,
    _edge_from_pos,
    _taskbar_exstyle,
)

PASS: list[str] = []
FAIL: list[str] = []


def chk(name: str, cond: bool, extra: str = "") -> None:
    """按工程既有 _test_*.py 约定记录一条断言。"""
    (PASS if cond else FAIL).append(name)
    line = f"{'✔' if cond else '✘'} {name}"
    if extra:
        line += f"  — {extra}"
    print(line)


class FramelessMain(FramelessWindowMixin, QMainWindow):
    """宿主形态：mixin 必须放在 QMainWindow 之前。"""


def main() -> int:
    app = QApplication.instance() or QApplication([])

    # seam 1：多重继承能构造，QMainWindow API 仍在。
    win = FramelessMain()
    win.resize(800, 600)
    chk("mixin 可与 QMainWindow 多重继承并构造", isinstance(win, QMainWindow))
    chk("mixin 不破坏 QMainWindow 基础接口", win.width() == 800 and win.height() == 600)

    # seam 2：窗口标志。
    win.init_frameless()
    flags = win.windowFlags()
    chk("init_frameless 后含 FramelessWindowHint", bool(flags & Qt.FramelessWindowHint))
    chk("init_frameless 保留 WindowSystemMenuHint", bool(flags & Qt.WindowSystemMenuHint))
    chk("init_frameless 保留 WindowMinMaxButtonsHint", bool(flags & Qt.WindowMinMaxButtonsHint))

    # 真机 P0：主窗口类型位 + 首次 show 不允许停在最小化态。
    chk("init_frameless 钉死 Qt.Window 主窗口语义",
        (win.windowFlags() & Qt.WindowType_Mask) == Qt.Window,
        f"type={int(win.windowFlags() & Qt.WindowType_Mask)}")
    chk("_taskbar_exstyle: 空样式补 APPWINDOW", _taskbar_exstyle(0) == 0x00040000)
    chk("_taskbar_exstyle: 清除 TOOLWINDOW", _taskbar_exstyle(0x00000080) == 0x00040000)
    chk("_taskbar_exstyle: 保留其它位", _taskbar_exstyle(0x00000100) == 0x00040100)

    restore = FramelessMain()
    restore.init_frameless()
    restore.showMinimized()                 # 复刻真机首屏异常最小化
    restore.show()
    app.processEvents()
    chk("首次 show 从异常最小化恢复为正常态", restore.isMinimized() is False)
    restore.close()

    # seam 3：拖动区域判定（标题栏区 True，内容区 False）。
    title = QWidget(win)
    title.setObjectName("DragTitle")
    title.setGeometry(0, 0, 800, 48)
    content = QWidget(win)
    content.setObjectName("Content")
    content.setGeometry(0, 48, 800, 552)
    win.set_drag_widget(title)
    chk("注册后标题栏局部坐标命中拖动区", win.is_drag_area(QPoint(100, 10)) is True)
    chk("注册后内容区不命中拖动区", win.is_drag_area(QPoint(100, 200)) is False)
    chk("注册后标题栏下边界外不命中", win.is_drag_area(QPoint(100, 49)) is False)

    named = QWidget(win)
    named.setObjectName("TitleBar")
    named.setGeometry(0, 0, 800, 40)
    chk("未注册时 titleBar objectName 兜底命中", win.is_drag_area(QPoint(20, 8)) is True)
    named.deleteLater()

    min_btn = QToolButton(title)   # 生产结构：窗口按钮是 TitleBar 的子控件
    min_btn.setObjectName("WinBtnMin")
    min_btn.setGeometry(10, 4, 24, 24)
    chk("窗口按钮区不判为拖动区（保住按钮点击）",
        win.is_drag_area(QPoint(20, 12)) is False)
    chk("同一标题栏非按钮区仍可拖动",
        win.is_drag_area(QPoint(60, 12)) is True)
    min_btn.deleteLater()

    # 工程真实 TitleBar 的 objectName=v3Title（未注册时也能兜底命中）。
    v3 = QWidget(win)
    v3.setObjectName("v3Title")
    v3.setGeometry(0, 0, 800, 44)
    win.set_drag_widget(None)
    chk("v3Title objectName 兜底命中", win.is_drag_area(QPoint(100, 10)) is True)
    win.set_drag_widget(title)
    v3.deleteLater()

    # seam 4：八向边缘纯函数。预期值来自 winuser.h，与实现无关。
    size = (200, 100)
    cases = (
        ((0, 50), 10, "左边缘"),
        ((199, 50), 11, "右边缘"),
        ((100, 0), 12, "上边缘"),
        ((100, 99), 15, "下边缘"),
        ((0, 0), 13, "左上角"),
        ((199, 0), 14, "右上角"),
        ((0, 99), 16, "左下角"),
        ((199, 99), 17, "右下角"),
        ((100, 50), 1, "中心为客户区"),
        ((5, 50), 10, "margin 内仍算左边缘"),
    )
    for pos, expected, label in cases:
        got = _edge_from_pos(pos, size, 6)
        chk(f"_edge_from_pos {label}", got == expected, f"pos={pos} got={got} want={expected}")
    chk("_edge_from_pos 接受 QPoint/QSize", _edge_from_pos(QPoint(0, 0), QSize(200, 100), 6) == 13)

    # seam 5：show 后句柄有效，再验窗口按钮原语（close 放最后）。
    win.show()
    app.processEvents()
    chk("show() 后 winId 有效", int(win.winId()) != 0)
    if (sys.platform == "win32" and os.environ.get("QT_QPA_PLATFORM") != "offscreen"
            and int(win.winId()) > 1):
        try:
            from ctypes import wintypes
            u32 = ctypes.windll.user32
            get_long = getattr(u32, "GetWindowLongPtrW", None) or u32.GetWindowLongW
            get_long.restype = ctypes.c_ssize_t
            get_long.argtypes = [wintypes.HWND, ctypes.c_int]
            exstyle = int(get_long(wintypes.HWND(int(win.winId())), -20))
            chk("Windows EXSTYLE 含 APPWINDOW 且无 TOOLWINDOW",
                bool(exstyle & 0x00040000) and not bool(exstyle & 0x00000080),
                f"exstyle=0x{exstyle:08X}")
        except Exception as exc:  # noqa: BLE001
            chk("Windows EXSTYLE 含 APPWINDOW 且无 TOOLWINDOW", False, repr(exc))
    else:
        print("SKIP: 非 Windows / offscreen 伪句柄跳过 EXSTYLE 真机断言（纯函数断言已覆盖位运算）")

    # 事件级回退：标题栏按下→移动→松开，真的把窗口挪走（非 Windows 主路径）。
    win.move(200, 200)
    app.processEvents()
    before_pos = QPoint(win.pos().x(), win.pos().y())
    for kind, local, global_pos, btn, buttons in (
        (QEvent.MouseButtonPress, (100, 20), (300, 220), Qt.LeftButton, Qt.LeftButton),
        (QEvent.MouseMove, (140, 50), (340, 250), Qt.NoButton, Qt.LeftButton),
        (QEvent.MouseButtonRelease, (140, 50), (340, 250), Qt.LeftButton, Qt.NoButton),
    ):
        app.sendEvent(win, QMouseEvent(kind, QPointF(*local), QPointF(*global_pos),
                                       btn, buttons, Qt.NoModifier))
    app.processEvents()
    delta = (win.pos().x() - before_pos.x(), win.pos().y() - before_pos.y())
    chk("标题栏拖动事件使窗口位移 +40/+30", delta == (40, 30), f"delta={delta}")

    # 事件级回退：右边缘拖动真的把宽度加大 40（八向纯函数之外的行为证据）。
    win.setGeometry(200, 200, 640, 480)
    app.processEvents()
    before_w = win.width()
    for kind, local, global_pos, btn, buttons in (
        (QEvent.MouseButtonPress, (638, 240), (838, 440), Qt.LeftButton, Qt.LeftButton),
        (QEvent.MouseMove, (678, 240), (878, 440), Qt.NoButton, Qt.LeftButton),
        (QEvent.MouseButtonRelease, (678, 240), (878, 440), Qt.LeftButton, Qt.NoButton),
    ):
        app.sendEvent(win, QMouseEvent(kind, QPointF(*local), QPointF(*global_pos),
                                       btn, buttons, Qt.NoModifier))
    app.processEvents()
    chk("右边缘拖动事件使宽度 +40", win.width() - before_w == 40,
        f"width {before_w} -> {win.width()}")

    for method in ("minimize_window", "toggle_maximize", "is_maximized"):
        try:
            getattr(win, method)()
            chk(f"{method}() 调用不抛异常", True)
        except Exception as exc:  # noqa: BLE001
            chk(f"{method}() 调用不抛异常", False, repr(exc))
    chk("is_maximized() 返回 bool", isinstance(win.is_maximized(), bool))
    try:
        win.close_window()
        chk("close_window() 调用不抛异常", True)
    except Exception as exc:  # noqa: BLE001
        chk("close_window() 调用不抛异常", False, repr(exc))

    # seam 6：非 Windows 全流程静默降级（只 patch 平台判断，不动 Qt）。
    other = FramelessMain()
    other.set_drag_widget(QWidget(other))
    with mock.patch.object(frameless_module.sys, "platform", "linux"):
        for label, call in (
            ("init_frameless", lambda: other.init_frameless()),
            ("is_drag_area", lambda: other.is_drag_area(QPoint(5, 5))),
            ("is_maximized", lambda: other.is_maximized()),
            ("toggle_maximize", lambda: other.toggle_maximize()),
            ("minimize_window", lambda: other.minimize_window()),
        ):
            try:
                call()
                chk(f"非 Windows 下 {label}() 不抛异常", True)
            except Exception as exc:  # noqa: BLE001
                chk(f"非 Windows 下 {label}() 不抛异常", False, repr(exc))

    # seam 7：DWM 相关 setter 在非 Win11 静默返回 False。
    with mock.patch.object(frameless_module.sys, "platform", "darwin"):
        chk("非 Win11 下 set_corner_preference() 静默 False",
            win.set_corner_preference() is False)
        chk("非 Win11 下 apply_frameless_theme() 静默 False",
            win.apply_frameless_theme("dark") is False)

    # P0 回归：应用级事件过滤器会让 QApplication 持有比窗口更久的 Python
    # 对象，解释器 teardown 悬空 → SIGSEGV（_validate_brand.py exit=139）。
    class FakeApp:
        def __init__(self):
            self.calls: list[object] = []

        def installEventFilter(self, obj):
            self.calls.append(obj)

    fake = FakeApp()
    probe = FramelessMain()
    with mock.patch.object(QApplication, "instance", return_value=fake):
        probe.init_frameless()
    chk("init_frameless 不安装应用级事件过滤器", fake.calls == [], f"calls={fake.calls}")
    source = (ROOT / "gui_qt" / "frameless.py").read_text(encoding="utf-8")
    chk("源码不含 app.installEventFilter", "app.installEventFilter" not in source)

    # 子进程复刻门禁场景：构造三个真实 MainWindow 后 del + gc.collect，
    # 旧实现稳定 SIGSEGV，修复后必须正常退出。
    child_code = f"""
import sys, gc
sys.path.insert(0, r"{ROOT}")
from PySide6.QtWidgets import QApplication
from gui_qt.pages._base import AppContext
from gui_qt.main_window import MainWindow
app = QApplication([])
for _ in range(3):
    w = MainWindow(AppContext())
    del w
gc.collect()
print("CHILD_WINDOWS_OK")
"""
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
    child = subprocess.run([sys.executable, "-c", child_code], capture_output=True,
                           text=True, env=env, timeout=180)
    chk("三个 MainWindow del+gc 子进程正常退出",
        child.returncode == 0 and "CHILD_WINDOWS_OK" in child.stdout,
        f"exit={child.returncode} out={child.stdout.strip()[-60:]} err={child.stderr.strip()[-100:]}")

    # 打包态 P0（第三次复现）：Qt.isMinimized() 假阴，原生 IsIconic=1
    # 必须触发 showNormal —— 这条能抓住「只看 Qt 状态」的回归。
    iconic_win = FramelessMain()
    iconic_win.init_frameless()
    restored: list[int] = []
    with mock.patch.object(iconic_win, "winId", return_value=987654), \
            mock.patch.object(ctypes.windll.user32, "IsIconic", return_value=1), \
            mock.patch.object(ctypes.windll.user32, "ShowWindow",
                              side_effect=lambda _h, cmd: restored.append(int(cmd))):
        iconic_win.showEvent(QShowEvent())
    chk("原生 IsIconic=1 用 ShowWindow(SW_RESTORE) 纠正（Qt 假阴回归）",
        any(cmd == 9 for cmd in restored), f"ShowWindow 调用 cmd={restored}")

    # 精确回归：恢复原语在 Windows 必须以 SW_RESTORE=9 调 ShowWindow，
    # 只调 showNormal / SetWindowPos 的旧实现这条必红。
    direct = FramelessMain()
    direct.init_frameless()
    direct_cmds: list[int] = []
    with mock.patch.object(direct, "winId", return_value=987655), \
            mock.patch.object(ctypes.windll.user32, "ShowWindow",
                              side_effect=lambda _h, cmd: direct_cmds.append(int(cmd))):
        direct._fm_restore_native()
    chk("_fm_restore_native 首选 ShowWindow(SW_RESTORE=9)",
        direct_cmds == [9], f"cmd={direct_cmds}")

    # 非 Windows 回退仍用 Qt.isMinimized()，同样必须纠正。
    fallback = FramelessMain()
    fallback.init_frameless()
    fb_restored: list[bool] = []
    with mock.patch.object(frameless_module.sys, "platform", "linux"), \
            mock.patch.object(fallback, "isMinimized", return_value=True), \
            mock.patch.object(fallback, "showNormal",
                              side_effect=lambda: fb_restored.append(True)):
        fallback.showEvent(QShowEvent())
    chk("非 Windows 用 Qt.isMinimized 回退纠正", len(fb_restored) >= 1)

    # 时序竞争 P0：兜底必须排 300/800/1500ms 三级，且最后一点仍做确认。
    seq_win = FramelessMain()
    seq_win.init_frameless()
    seq_win._fm_first_show_pending = False   # 隔离：不让 showNormal 再触发一次首屏流程
    delays: list[int] = []
    callbacks: list = []
    with mock.patch.object(frameless_module.QTimer, "singleShot",
                           side_effect=lambda ms, cb: (delays.append(int(ms)),
                                                       callbacks.append(cb))), \
            mock.patch.object(seq_win, "winId", return_value=987656), \
            mock.patch.object(ctypes.windll.user32, "IsIconic", return_value=1):
        seq_win._fm_check_first_show_iconic()
        while callbacks:
            callbacks.pop(0)()
    chk("延迟兜底序列包含 300/800/1500ms 三个时间点",
        delays[:3] == [300, 800, 1500], f"delays={delays}")

    final_win = FramelessMain()
    final_win.init_frameless()
    final_win._fm_first_show_pending = False
    final_calls: list[int] = []
    final_cbs: list = []
    # 前两次正常、最后 1500ms 才被异步最小化 —— 旧「异常才排下一次」会漏掉。
    with mock.patch.object(final_win, "_fm_is_iconic_native", side_effect=[0, 0, 1, 1]), \
            mock.patch.object(ctypes.windll.user32, "ShowWindow",
                              side_effect=lambda _h, cmd: final_calls.append(int(cmd))), \
            mock.patch.object(frameless_module.QTimer, "singleShot",
                              side_effect=lambda _ms, cb: final_cbs.append(cb)):
        final_win._fm_check_first_show_iconic()
        while final_cbs:
            final_cbs.pop(0)()
    chk("1500ms 最终确认能纠正异步最小化", final_calls == [9, 9],
        f"ShowWindow cmd={final_calls}")

    # 真机 P0 性能回归：2323 个控件量级下 is_drag_area 必须 O(1)。
    # 旧实现每次 findChildren 全树 + 字符串规范化，实测单次 465.6ms。
    from gui_qt.pages._base import AppContext  # noqa: E402
    from gui_qt.main_window import MainWindow  # noqa: E402

    perf_win = MainWindow(AppContext())
    widget_count = len(perf_win.findChildren(QWidget))
    t0 = time.perf_counter()
    perf_win.is_drag_area(QPoint(10, 10))       # 预热缓存；旧实现这里就会 465ms
    warm_ms = (time.perf_counter() - t0) * 1000
    if warm_ms >= 50:
        chk("is_drag_area 100 次 <200ms（O(1) 热路径）", False,
            f"单次预热 {warm_ms:.1f}ms，疑似全树遍历；控件数={widget_count}")
    else:
        t0 = time.perf_counter()
        for _ in range(100):
            perf_win.is_drag_area(QPoint(10, 10))
        elapsed_ms = (time.perf_counter() - t0) * 1000
        chk("is_drag_area 100 次 <200ms（O(1) 热路径）", elapsed_ms < 200.0,
            f"100 次 {elapsed_ms:.1f}ms，控件数={widget_count}")
    perf_win.close()

    total = len(PASS) + len(FAIL)
    print(f"\nFRAMELESS_TDD_RESULT: {len(PASS)}/{total} passed, {len(FAIL)} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
