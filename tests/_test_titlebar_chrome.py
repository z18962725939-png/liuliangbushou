# -*- coding: utf-8 -*-
"""自绘标题栏「窗口按钮融入顶栏」公共接口 TDD 回归。

依据 `流量捕手1.31_编码规约_MattPocockSkills.md` §2：
  · 只走 TitleBar 公共接口（信号 / QWidget 对象树 / 公开方法）；
  · 断言用独立真值（objectName 字面量、34×40、44px、五档字号集合），
    不引用实现常量重算；
  · 不 mock 内部协作者、不碰私有属性。

运行：QT_QPA_PLATFORM=offscreen C:/Python310/python.exe tests/_test_titlebar_chrome.py
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
os.environ.setdefault("TRAFFIC_NO_ANIM", "1")

from PySide6.QtCore import QEvent, QPointF, Qt                 # noqa: E402
from PySide6.QtGui import QMouseEvent                          # noqa: E402
from PySide6.QtWidgets import (                                # noqa: E402
    QApplication, QLabel, QToolButton, QWidget,
)

from gui_qt.shell.shell import DARK, LIGHT, TitleBar           # noqa: E402

# ---- 独立真值（来自 spec 字面量，不从实现导入） ----
WIN_BTNS = (
    ("WinBtnMin", "最小化"),
    ("WinBtnMax", "最大化"),
    ("WinBtnClose", "关闭"),
)
EXPECTED_BTN_W, EXPECTED_BTN_H = 34, 40
EXPECTED_BAR_H = 44
EXPECTED_MARK = 20
ALLOWED_FONT_SIZES = {12, 13, 16, 20, 26}

PASS: list[str] = []
FAIL: list[str] = []


def chk(name: str, cond: bool, extra: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    line = f"{'✔' if cond else '✘'} {name}"
    if extra:
        line += f"  — {extra}"
    print(line)


def _spy(bar: TitleBar, name: str) -> list:
    """接信号到计数闭包；信号不存在时返回空列表（让测试红而不崩）。"""
    hits: list = []
    sig = getattr(bar, name, None)
    if sig is not None:
        sig.connect(lambda *a: hits.append(a))
    return hits


def _dblclick(bar: TitleBar, pos: QPointF) -> None:
    ev = QMouseEvent(QEvent.MouseButtonDblClick, pos,
                     Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    bar.mouseDoubleClickEvent(ev)


def _non_button_point(bar: TitleBar) -> QPointF:
    """在标题栏上找一个「不是窗口按钮」的点，用于验空白区双击。"""
    for y in (4, bar.height() // 2, bar.height() - 4):
        for x in range(2, max(3, bar.width() - 2), 7):
            child = bar.childAt(x, y)
            if child is None or child.objectName() not in {n for n, _ in WIN_BTNS}:
                return QPointF(float(x), float(y))
    raise RuntimeError("标题栏上找不到非按钮点")


def main() -> int:
    app = QApplication.instance() or QApplication([])

    bar = TitleBar(DARK, "流量捕手", "v1.31")
    bar.resize(1100, EXPECTED_BAR_H)
    app.processEvents()

    # ① 构造 + 三个窗口按钮存在且 objectName / tooltip 正确
    chk("构造 TitleBar 成功", isinstance(bar, TitleBar))
    chk("标题栏 objectName 仍为 v3Title（拖动区契约）",
        bar.objectName() == "v3Title", bar.objectName())
    for name, tip in WIN_BTNS:
        found = [w for w in bar.findChildren(QToolButton)
                 if w.objectName() == name]
        chk(f"窗口按钮存在且唯一：{name}", len(found) == 1, str(len(found)))
        if found:
            btn = found[0]
            chk(f"{name} tooltip = {tip}", btn.toolTip() == tip, btn.toolTip())
            chk(f"{name} text 为空（图标自绘）", btn.text() == "", repr(btn.text()))
            chk(f"{name} 尺寸 34×40",
                btn.width() == EXPECTED_BTN_W and btn.height() == EXPECTED_BTN_H,
                f"{btn.width()}×{btn.height()}")

    # ② 顶栏高度 / 品牌 mark / 面包屑 / 搜索胶囊
    chk(f"顶栏高度提到 {EXPECTED_BAR_H}px",
        bar.height() == EXPECTED_BAR_H, str(bar.height()))
    marks = [w for w in bar.findChildren(QLabel)
             if w.text() == "流" and w.width() <= 30]
    if marks:
        m = marks[0]
        chk(f"品牌 mark 放大到 {EXPECTED_MARK}×{EXPECTED_MARK}",
            m.width() == EXPECTED_MARK and m.height() == EXPECTED_MARK,
            f"{m.width()}×{m.height()}")
        chk("品牌 mark 圆角 6px", "border-radius:6px" in m.styleSheet(),
            m.styleSheet()[:60])
    else:
        chk("品牌 mark 存在", False, "没找到品牌 mark")
    search = next((w for w in bar.findChildren(QWidget)
                   if w.objectName() == "v3Ghost" and "搜索" in w.text()), None)
    chk("搜索按钮仍叫 v3Ghost（门禁找它）", search is not None)
    if search is not None:
        chk("搜索按钮改胶囊样式（圆角 ≥ 14px）",
            "border-radius:14px" in search.styleSheet(),
            search.styleSheet()[:80])

    # ③ 三按钮各发对应信号
    for name, sig_name in (("WinBtnMin", "windowMinimizeRequested"),
                           ("WinBtnMax", "windowMaximizeRequested"),
                           ("WinBtnClose", "windowCloseRequested")):
        hits = _spy(bar, sig_name)
        btn = next((w for w in bar.findChildren(QToolButton)
                    if w.objectName() == name), None)
        chk(f"{sig_name} 信号已定义", hasattr(bar, sig_name))
        if btn is not None:
            btn.click()
            app.processEvents()
        chk(f"点 {name} 发 {sig_name}", len(hits) == 1, f"命中 {len(hits)} 次")

    # ④ 双击：空白发、按钮上不发
    dbl = _spy(bar, "titleDoubleClicked")
    chk("titleDoubleClicked 信号已定义", hasattr(bar, "titleDoubleClicked"))
    _dblclick(bar, _non_button_point(bar))
    app.processEvents()
    chk("标题栏空白区双击发 titleDoubleClicked", len(dbl) == 1,
        f"命中 {len(dbl)} 次")
    max_btn = next((w for w in bar.findChildren(QToolButton)
                    if w.objectName() == "WinBtnMax"), None)
    if max_btn is not None:
        p = max_btn.mapTo(bar, QPointF(max_btn.width() / 2, max_btn.height() / 2))
        _dblclick(bar, QPointF(p.x(), p.y()))
        app.processEvents()
    chk("窗口按钮上双击不发 titleDoubleClicked", len(dbl) == 1,
        f"命中 {len(dbl)} 次")
    # 只响应左键
    ev = QMouseEvent(QEvent.MouseButtonDblClick, _non_button_point(bar),
                     Qt.RightButton, Qt.RightButton, Qt.NoModifier)
    bar.mouseDoubleClickEvent(ev)
    app.processEvents()
    chk("右键双击不发 titleDoubleClicked", len(dbl) == 1,
        f"命中 {len(dbl)} 次")

    # ⑤ set_maximized(True/False)：不抛 + tooltip / 样式切换
    has_set = hasattr(bar, "set_maximized")
    chk("提供 set_maximized 方法", has_set)
    if has_set and max_btn is not None:
        tip_normal = max_btn.toolTip()
        try:
            bar.set_maximized(True)
            app.processEvents()
            tip_max = max_btn.toolTip()
            bar.set_maximized(False)
            app.processEvents()
            tip_back = max_btn.toolTip()
        except Exception as exc:                              # noqa: BLE001
            tip_max = tip_back = f"抛异常:{exc}"
        chk("set_maximized(True/False) 不抛", "抛异常" not in str(tip_max))
        chk("最大化后按钮 tooltip 切换（最大化→还原）",
            tip_max == "还原" and tip_back == tip_normal,
            f"{tip_normal}→{tip_max}→{tip_back}")

    # ⑥ apply_theme 两套 token：成功 + 按钮样式实际变化
    style_dark = max_btn.styleSheet() if max_btn is not None else ""
    close_btn = next((w for w in bar.findChildren(QToolButton)
                      if w.objectName() == "WinBtnClose"), None)
    close_dark = close_btn.styleSheet() if close_btn is not None else ""
    try:
        bar.apply_theme(LIGHT)
        app.processEvents()
        style_light = max_btn.styleSheet() if max_btn is not None else ""
        close_light = close_btn.styleSheet() if close_btn is not None else ""
        ok = True
    except Exception as exc:                                  # noqa: BLE001
        style_light = close_light = ""
        ok = False
        print(f"  apply_theme(LIGHT) 异常：{exc}")
    chk("apply_theme(LIGHT) 不抛", ok)
    chk("apply_theme 后最小化/最大化 hover 色随 token(panel3) 变化",
        bool(style_dark) and style_dark != style_light
        and LIGHT["panel3"] in style_light,
        f"dark={style_dark[:50]} light={style_light[:50]}")
    chk("apply_theme 后关闭 hover 危险色随 token(red) 变化",
        bool(close_dark) and close_dark != close_light
        and LIGHT["red"] in close_light,
        f"dark={close_dark[:50]} light={close_light[:50]}")

    # ⑦ drag_handle 返回自身
    chk("drag_handle() 返回 TitleBar 自身",
        hasattr(bar, "drag_handle") and bar.drag_handle() is bar)

    # ⑧ 字号扫描：内联 stylesheet 只用五档
    inline_sizes = set()
    for w in [bar] + list(bar.findChildren(QWidget)):
        try:
            ss = w.styleSheet()
        except Exception:                                     # noqa: BLE001
            continue
        inline_sizes |= {int(n) for n in re.findall(r"font-size:\s*(\d+)px", ss)}
    chk("内联字号全部落在五档 {12,13,16,20,26}",
        inline_sizes <= ALLOWED_FONT_SIZES,
        f"实际 {sorted(inline_sizes)}")

    print("\n" + "=" * 60)
    print(f"标题栏窗口按钮 TDD：{len(PASS)} 通过 / {len(FAIL)} 失败")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
