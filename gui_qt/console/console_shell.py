# -*- coding: utf-8 -*-
"""效率控制台外壳：逐像素复刻预览 A 的 184px 常驻导航 + 顶栏 + 四标签 + 四 view。

与旧实现的根本区别：
  · 旧 ``WorkspaceTabs`` 把旧页面 QWidget 塞进 QStackedWidget —— 被明确否决；
  · 这里所有可见控件都在 ``console_views.py`` 自绘，view 用 setVisible 切换，
    **不**在主窗口的 ``self._stack`` 之前引入任何 QStackedWidget。

对外接口与旧 ``WorkspaceTabs`` 对齐（main_window 只调这五个）：
  changed / set_current / switch_to / set_free_mode / apply_theme
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from gui_qt.console import console_style as cs
from gui_qt.console import console_backend as _cb
from gui_qt.console.console_backend import ConsoleBackend
from gui_qt.console.console_views import (
    DramaView, LiveView, TextView, VideoView, restyle, set_palette,
)
from gui_qt.pages._base import connect_guarded

# 公共 seam（独立真值在 tests/_test_console_shell.py 里重复声明，不引用这里）
TAB_SHORT_VIDEO = "short_video"
TAB_DRAMA = "drama"
TAB_LIVE = "live"
TAB_TRANSCRIBE = "transcribe"
TAB_DEFS = (
    (TAB_SHORT_VIDEO, "短视频解析"),
    (TAB_DRAMA, "短剧工作台"),
    (TAB_LIVE, "直播录制监控"),
    (TAB_TRANSCRIBE, "本地转文本"),
)
FREE_TAB_KEYS = frozenset({TAB_SHORT_VIDEO, TAB_LIVE})

NAV_DEFS = (
    ("工作台", "▦"),
    ("短视频解析", "▶"),
    ("短剧工作台", "▤"),
    ("直播录制监控", "◉"),
    ("本地转文本", "≡"),
    ("设置", "⚙"),
)
NAME_TO_TAB = {
    "短视频解析": TAB_SHORT_VIDEO, "视频下载": TAB_SHORT_VIDEO,
    "视频号解析": TAB_SHORT_VIDEO,
    "短剧工作台": TAB_DRAMA, "短剧成片": TAB_DRAMA, "短剧解析": TAB_DRAMA,
    "直播录制监控": TAB_LIVE, "直播监控": TAB_LIVE,
    "本地转文本": TAB_TRANSCRIBE, "音视频转文本": TAB_TRANSCRIBE,
    "音频转文本": TAB_TRANSCRIBE, "转文本": TAB_TRANSCRIBE,
}


def _glyph_icon(glyph: str) -> QIcon:
    """把导航字形画成小图标（不依赖字体文件，离屏也能显示）。"""
    pix = QPixmap(20, 20)
    pix.fill(Qt.GlobalColor.transparent)
    pa = QPainter(pix)
    pa.setRenderHint(QPainter.RenderHint.Antialiasing)
    pa.setPen(QColor("#8B93A3"))
    f = QFont("Microsoft YaHei UI", 13)
    pa.setFont(f)
    pa.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, glyph)
    pa.end()
    return QIcon(pix)


class ConsoleShell(QWidget):
    """预览 A 的默认内容区。导航抽屉与注册页栈仍由 MainWindow 原样持有。"""

    changed = Signal(str)

    def __init__(self, ctx, *, pages=None, window=None, mode="light", parent=None):
        super().__init__(parent)
        self.setObjectName("ConsoleShell")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.ctx = ctx
        self._mode = "dark" if str(mode).lower() == "dark" else "light"
        self.p = cs.palette(self._mode)
        self._free_mode = False
        self._current = ""
        self._nav_btns: dict[str, QPushButton] = {}
        self._tab_btns: dict[str, QPushButton] = {}
        self._views: dict[str, QWidget] = {}
        # 首次安装只触发一次；用 self 持有的 QTimer（父对象=self），窗口销毁
        # 时随之销毁，不会把回调打到已销毁的 QWidget（Standards P1）。
        self._auto_install_done = False
        self._auto_install_timer = QTimer(self)
        self._auto_install_timer.setSingleShot(True)
        connect_guarded(
            self._auto_install_timer.timeout, lambda *_: self._run_auto_install(),
            on_error=lambda m: self.say(m, "error"), label="首次自动安装触发")
        self.backend = ConsoleBackend(ctx, pages=pages, window=window)
        self.backend.status = self.say
        self.backend.progress = self._show_progress
        self._build()
        if self._order():
            self.set_current(self._order()[0], emit=False)

    # ------------------------------------------------------------------ 构建
    def _build(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_rail())
        outer.addWidget(self._build_main(), 1)

    def _build_rail(self) -> QWidget:
        rail = QFrame(self)
        rail.setObjectName("ConsoleRail")
        rail.setFixedWidth(184)
        rail.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        v = QVBoxLayout(rail)
        v.setContentsMargins(12, 18, 12, 12)
        v.setSpacing(4)

        brand = QHBoxLayout()
        brand.setSpacing(10)
        mark = QLabel("流", rail)
        mark.setObjectName("ConsoleBrandMark")
        mark.setFixedSize(26, 26)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._style_brand(mark)
        brand.addWidget(mark)
        name = QLabel("流量捕手", rail)
        name.setObjectName("ConsoleBrandName")
        name.setStyleSheet(cs.text(self.p, 16, "text", True))
        brand.addWidget(name)
        brand.addStretch(1)
        v.addLayout(brand)
        v.addSpacing(14)

        for label, glyph in NAV_DEFS:
            b = QPushButton(label, rail)
            b.setObjectName("ConsoleNavItem")
            b.setCheckable(True)
            b.setIcon(_glyph_icon(glyph))
            b.setIconSize(QSize(18, 18))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            connect_guarded(
                b.clicked, lambda *_, _l=label: self._on_nav(_l),
                on_error=lambda m: self.say(m, "error"), label=f"导航[{label}]")
            b.setProperty("wired", True)
            v.addWidget(b)
            self._nav_btns[label] = b
        v.addStretch(1)

        foot = QFrame(rail)
        foot.setObjectName("ConsoleRailFoot")
        fv = QVBoxLayout(foot)
        fv.setContentsMargins(12, 10, 12, 0)
        fv.setSpacing(2)
        line = QFrame(foot)
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{self.p['line']};")
        fv.addWidget(line)
        fver = QLabel("v1.31.1", foot)
        fver.setStyleSheet(cs.text(self.p, 12, "dim"))
        fsub1 = QLabel("短视频 · 短剧", foot)
        fsub1.setStyleSheet(cs.text(self.p, 12, "dim"))
        fsub2 = QLabel("直播 · 转文本", foot)
        fsub2.setStyleSheet(cs.text(self.p, 12, "dim"))
        fv.addWidget(fver)
        fv.addWidget(fsub1)
        fv.addWidget(fsub2)
        v.addWidget(foot)
        self.rail = rail
        self._rail_parts = (mark, name, line, fver, fsub1, fsub2)
        self.apply_rail_style()
        return rail

    def _style_brand(self, mark: QLabel) -> None:
        mark.setStyleSheet(
            f"background:{self.p['acid']};color:#0B0E14;border-radius:7px;"
            "font-size:16px;font-weight:800;")

    def apply_rail_style(self) -> None:
        self.rail.setStyleSheet(
            f"QFrame#ConsoleRail {{ background:{self.p['rail']};"
            f"border-right:1px solid {self.p['line']}; }}"
            f"QPushButton#ConsoleNavItem {{ background:transparent;border:0;"
            f"border-radius:8px;color:{self.p['meta']};font-size:13px;"
            "text-align:left;padding:10px 12px; }"
            f"QPushButton#ConsoleNavItem:checked {{ background:{self.p['acid_dim']};"
            f"color:{self.p['acid']};font-weight:700; }}"
            f"QPushButton#ConsoleNavItem:hover {{ background:{self.p['panel2']};"
            f"color:{self.p['text']}; }}")
        self._style_brand(self._rail_parts[0])
        self._rail_parts[1].setStyleSheet(cs.text(self.p, 16, "text", True))
        self._rail_parts[2].setStyleSheet(f"background:{self.p['line']};")
        for w in self._rail_parts[3:]:
            w.setStyleSheet(cs.text(self.p, 12, "dim"))

    def _build_main(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setObjectName("ConsoleScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        main = QFrame(scroll)
        main.setObjectName("ConsoleMain")
        main.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        scroll.setWidget(main)
        v = QVBoxLayout(main)
        v.setContentsMargins(30, 0, 30, 40)
        v.setSpacing(0)

        top = QFrame(main)
        top.setObjectName("ConsoleTopbar")
        top.setFixedHeight(58)
        th = QHBoxLayout(top)
        th.setContentsMargins(0, 0, 0, 0)
        th.setSpacing(16)
        crumb = QLabel("工作台 /", top)
        crumb.setStyleSheet(cs.text(self.p, 12, "meta"))
        self.crumb_cur = QLabel("", top)
        self.crumb_cur.setObjectName("ConsoleCrumb")
        self.crumb_cur.setStyleSheet(cs.text(self.p, 12, "text", True))
        th.addWidget(crumb)
        th.addWidget(self.crumb_cur)
        th.addStretch(1)
        dot = QLabel("●", top)
        dot.setObjectName("ConsoleStatusDot")
        dot.setStyleSheet(cs.text(self.p, 12, "ok", True)
                          + "text-shadow:0 0 8px;")
        th.addWidget(dot)
        online = QLabel("本机引擎在线", top)
        online.setStyleSheet(cs.text(self.p, 12, "meta"))
        th.addWidget(online)
        v.addWidget(top)

        tabs = QFrame(main)
        tabs.setObjectName("ConsoleTabBar")
        th2 = QHBoxLayout(tabs)
        th2.setContentsMargins(0, 16, 0, 4)
        th2.setSpacing(6)
        for key, label in TAB_DEFS:
            b = QPushButton(label, tabs)
            b.setObjectName("ConsoleTabButton")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            connect_guarded(
                b.clicked, lambda *_, _k=key: self.set_current(_k),
                on_error=lambda m: self.say(m, "error"), label=f"标签[{label}]")
            b.setProperty("wired", True)
            th2.addWidget(b)
            self._tab_btns[key] = b
        th2.addStretch(1)
        v.addWidget(tabs)
        self.apply_tab_style()

        sep = QFrame(main)
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background:{self.p['line']};")
        v.addWidget(sep)

        host = QWidget(main)
        host.setObjectName("ConsoleViewHost")
        vh = QVBoxLayout(host)
        vh.setContentsMargins(0, 20, 0, 0)
        vh.setSpacing(0)
        for key, cls in ((TAB_SHORT_VIDEO, VideoView), (TAB_DRAMA, DramaView),
                         (TAB_LIVE, LiveView), (TAB_TRANSCRIBE, TextView)):
            view = cls(self)
            vh.addWidget(view)
            self._views[key] = view
        v.addWidget(host, 1)

        self.status_lab = QLabel("", main)
        self.status_lab.setObjectName("ConsoleStatus")
        self.status_lab.setWordWrap(True)
        self.status_lab.setVisible(False)
        v.addWidget(self.status_lab)

        self.main = main
        self.scroll = scroll
        self.apply_main_style(tabs, sep)
        return scroll

    def apply_tab_style(self) -> None:
        acid = self.p["acid"]
        self.findChild(QFrame, "ConsoleTabBar").setStyleSheet(
            f"QPushButton#ConsoleTabButton {{ background:transparent;border:0;"
            f"border-bottom:2px solid transparent;color:{self.p['meta']};"
            "font-size:13px;font-weight:700;padding:10px 16px; }"
            f"QPushButton#ConsoleTabButton:checked {{ color:{acid};"
            f"border-bottom-color:{acid}; }}"
            f"QPushButton#ConsoleTabButton:hover {{ color:{self.p['text']}; }}")

    def apply_main_style(self, tabs: QFrame, sep: QFrame) -> None:
        self.main.setStyleSheet(f"QFrame#ConsoleMain {{ background:{self.p['bg']}; }}")
        if sep is not None:
            sep.setStyleSheet(f"background:{self.p['line']};")
        top = self.findChild(QFrame, "ConsoleTopbar")
        if top is not None:
            top.setStyleSheet(
                f"QFrame#ConsoleTopbar {{ border-bottom:1px solid {self.p['line']};"
                "background:transparent; }")
        dot = self.findChild(QLabel, "ConsoleStatusDot")
        if dot is not None:
            dot.setStyleSheet(cs.text(self.p, 12, "ok", True))
        for lab in self.main.findChildren(QLabel):
            if lab.objectName() in ("ConsoleCrumb",):
                lab.setStyleSheet(cs.text(self.p, 12, "text", True))
            elif lab.objectName() == "ConsoleStatusDot":
                lab.setStyleSheet(cs.text(self.p, 12, "ok", True))
            elif lab.objectName() == "ConsoleStatus":
                lab.setStyleSheet(cs.text(self.p, 12, "meta"))

    # ------------------------------------------------------------ 公共接口
    def _order(self) -> tuple[str, ...]:
        return tuple(k for k, _label in TAB_DEFS
                     if not self._tab_btns.get(k, QWidget()).isHidden())

    def _on_nav(self, label: str) -> None:
        key = NAME_TO_TAB.get(label)
        if key and not self._free_hidden(key):
            self.set_current(key)
            return
        self.backend._navigate(label)
        self.say(f"已打开「{label}」")

    def _free_hidden(self, key: str) -> bool:
        return self._free_mode and key not in FREE_TAB_KEYS

    def current_key(self) -> str:
        return self._current

    def visible_keys(self) -> list[str]:
        return list(self._order())

    def set_current(self, target, emit: bool = True) -> None:
        if isinstance(target, int):
            keys = self._order()
            if not (0 <= target < len(keys)):
                return
            key = keys[target]
        else:
            key = NAME_TO_TAB.get(str(target), str(target))
        if key not in self._views or self._free_hidden(key):
            return
        changed = key != self._current
        self._current = key
        for k, b in self._tab_btns.items():
            b.blockSignals(True)
            b.setChecked(k == key)
            b.blockSignals(False)
        label = dict(TAB_DEFS).get(key, key)
        for nav, b in self._nav_btns.items():
            b.blockSignals(True)
            b.setChecked(nav == label)
            b.blockSignals(False)
        self.crumb_cur.setText(label)
        for k, view in self._views.items():
            view.setVisible(k == key)
        self._maybe_auto_install(key)
        if emit and changed:
            self.changed.emit(key)

    def _maybe_auto_install(self, key: str) -> None:
        """只在首次展示「本地转文本」标签时触发一次首次自动安装。

        判据严格复用 first_run_plan 的 done_flag 与 headless（由 text_install
        内部读取 ctx / first_run_plan 实现）；这里额外保证：
          · 离屏 / 无头（QT_QPA_PLATFORM=offscreen）一律不联网、不安装；
          · 只在转文本标签触发，短视频 / 短剧 / 直播标签绝不触发；
          · QTimer(0) 延后到事件循环，不阻塞窗口启动；
          · 一次性（_auto_install_done），不重复。
        """
        if key != TAB_TRANSCRIBE or self._auto_install_done:
            return
        self._auto_install_done = True
        view = self._views.get(TAB_TRANSCRIBE)
        if view is not None and hasattr(view, "on_first_shown"):
            # 本地重检（不联网）：环境卡内容始终来自真实探测
            try:
                view.on_first_shown()
            except Exception as exc:                           # noqa: BLE001
                self.say(f"环境重检失败：{exc}", "warn")
        if _cb.headless():
            self.say("离屏/无头环境：按规约跳过首次自动安装（不发网络请求）", "warn")
            return
        self._auto_install_timer.start(0)

    def _run_auto_install(self) -> None:
        # 真实进度与失败原因由 ConsoleBackend.text_install 落到状态栏
        self.backend.text_install()

    def switch_to(self, name: str) -> bool:
        key = NAME_TO_TAB.get(str(name or ""))
        if not key or self._free_hidden(key):
            return False
        self.set_current(key)
        return True

    def set_free_mode(self, on: bool) -> None:
        self._free_mode = bool(on)
        hidden = ("短剧工作台", "本地转文本") if self._free_mode else ()
        for label, b in self._nav_btns.items():
            b.setVisible(label not in hidden)
        for key, b in self._tab_btns.items():
            b.setVisible(not self._free_hidden(key))
        for key, view in self._views.items():
            # 只有当前标签对应的 view 可见；其余必须显式隐藏，否则切主题 /
            # set_free_mode(False) 之后四个 view 会同时出现在布局里。
            view.setVisible(not self._free_hidden(key) and key == self._current)
        if self._free_hidden(self._current):
            keys = self._order()
            if keys:
                self.set_current(keys[0], emit=False)

    def apply_theme(self, mode: str) -> None:
        self._mode = "dark" if str(mode).lower() == "dark" else "light"
        self.p = cs.palette(self._mode)
        set_palette(self.p)
        restyle(self, self.p)
        self.apply_rail_style()
        self.apply_tab_style()
        self.apply_main_style(self.findChild(QFrame, "ConsoleTabBar"), None)
        for view in self._views.values():
            view.apply_theme(self.p, self._mode)

    def closeEvent(self, event) -> None:                       # noqa: N802
        """窗口关闭时统一停掉所有延迟回调，避免打到已销毁的 QWidget。"""
        self._auto_install_timer.stop()
        self.backend.cancel_timers()
        for view in self._views.values():
            fn = getattr(view, "cancel_timers", None)
            if callable(fn):
                fn()
        super().closeEvent(event)

    def _show_progress(self, pct, msg: str = "") -> None:
        """首次安装的真实进度落到状态栏（不静默）。"""
        self.say(f"[{int(pct)}%] {msg}" if msg else f"安装进度 {int(pct)}%", "ok")

    def say(self, msg: str, tone: str = "idle") -> None:
        """统一状态反馈：真实失败原因落到控件底部一行，不靠裸 toast。"""
        self.status_lab.setText(str(msg or ""))
        self.status_lab.setVisible(bool(msg))
        self.status_lab.setToolTip(str(msg or ""))
