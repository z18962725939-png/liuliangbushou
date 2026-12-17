# -*- coding: utf-8 -*-
"""v3 外壳组件（P1）：标题栏 / 图标栏 / 详情栏 / 任务行。

设计约束（与现有工程一致）：
  · 不写 QWidget{background} 通配，避免污染子控件；
  · 字号五档铁律：只用 12 / 13 / 16 / 20 / 26；
  · 颜色全部走 token，深/浅两套只换变量。

这一层是**独立组件**，不依赖 main_window、page_registry、licensing。
接产品时由 main_window 组装，页面栈原样塞进 content 区域。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from gui_qt.widgets.progress import FlowProgressBar

# ★ 2026-11-30：整套 token 换成「内容中控台」设计稿（public/assets/css/app.css）。
#   结构：bg / panel / panel2 / panel3 四级面，line / line_soft 两级线；
#   能量色统一为橙 #FF6A3D（旧键名 lime 保留，避免动到太多调用点，
#   但它现在就是 accent，不是柠檬）。
DARK = dict(
    bg="#0A0B0E", panel="#121419", panel2="#171A21", panel3="#1D212A",
    line="#262B36", line_soft="#1C202A",
    text="#E9ECF2", muted="#A4ACBC", dim="#7A8395",
    lime="#FF6A3D", lime_text="#FF8A5F", lime_dim="#2A1B16", lime_ink="#1C0E07",
    blue="#5B9DFF", red="#FF5D6C", green="#3DDC97", amber="#F3C453",
    accent="#FF6A3D", accent2="#FF8A5F", accent_soft="rgba(255,106,61,0.13)",
    nav_label="#59606E", active_text="#FFD9CB", radius=14,
)
LIGHT = dict(
    bg="#F1F2F4", panel="#FFFFFF", panel2="#F7F8FA", panel3="#F1F3F5",
    line="#E3E6EA", line_soft="#EDEFF3",
    text="#0B0E13", muted="#4B5563", dim="#6E7885",
    lime="#FF6A3D", lime_text="#D2501C", lime_dim="#FFF0EB", lime_ink="#FFFFFF",
    blue="#2E7CF6", red="#D24545", green="#2E9E5B", amber="#B98100",
    accent="#FF6A3D", accent2="#FF8A5F", accent_soft="rgba(255,106,61,0.10)",
    nav_label="#8A93A0", active_text="#C2440F", radius=14,
)


def tokens(mode: str) -> dict:
    return LIGHT if str(mode).lower() == "light" else DARK


def build_qss(t: dict) -> str:
    return f"""
QWidget {{ color: {t['text']}; font-family: "Microsoft YaHei UI","Segoe UI"; font-size: 13px; }}
QWidget#v3Root {{ background: {t['bg']}; }}
QFrame#v3Title {{ background: {t['panel']}; border-bottom: 1px solid {t['line']}; }}
QFrame#v3Rail {{ background: {t['panel']}; border-right: 1px solid {t['line']}; }}
QFrame#v3Insp {{ background: {t['panel']}; border-left: 1px solid {t['line']}; }}
QFrame#v3Card {{ background: {t['panel']}; border: 1px solid {t['line']}; border-radius: 14px; }}
QToolButton#v3RailBtn {{
    border: 0; border-radius: 10px; color: {t['muted']}; font-size: 12px;
    padding: 0; background: transparent;
}}
QToolButton#v3RailBtn:hover {{ background: {t['panel2']}; color: {t['text']}; }}
QToolButton#v3RailBtn:checked {{ background: {t['lime_dim']}; color: {t['text']}; }}
QFrame#v3Cmd {{ background: {t['panel']}; border: 1px solid {t['line']}; border-radius: 10px; }}
QLineEdit#v3Input {{ background: transparent; border: 0; font-size: 13px; }}
QPushButton#v3Primary {{
    background: {t['lime']}; color: {t['lime_ink']}; border: 0; border-radius: 7px;
    padding: 7px 16px; font-weight: 600; font-size: 13px;
}}
QPushButton#v3Ghost {{
    background: transparent; color: {t['muted']}; border: 1px solid {t['line']};
    border-radius: 6px; padding: 3px 8px; font-size: 12px;
}}
QLabel#v3H1 {{ font-size: 20px; font-weight: 600; }}
QLabel#v3Sub {{ font-size: 13px; color: {t['dim']}; }}
QLabel#v3Sec {{ font-size: 12px; color: {t['nav_label']}; letter-spacing: 2px; }}
QLabel#v3Metric {{ font-size: 26px; font-weight: 600; }}
QLabel#v3Cap {{ font-size: 12px; color: {t['dim']}; }}
QLabel#v3RowTitle {{ font-size: 13px; font-weight: 600; }}
QLabel#v3RowMeta {{ font-size: 12px; color: {t['dim']}; }}
QLabel#v3Pill {{ font-size: 12px; border-radius: 5px; padding: 2px 7px; border: 1px solid {t['line']}; }}
QLabel#v3Big {{ font-size: 26px; font-weight: 700; }}
QTextEdit#v3Log {{
    background: {t['bg']}; border: 1px solid {t['line']}; border-radius: 6px;
    color: {t['dim']}; font-family: "Cascadia Mono","Consolas"; font-size: 12px; padding: 6px;
}}
"""


class TitleBar(QFrame):
    """自绘标题栏：品牌 / 面包屑 / Ctrl+K / 详情栏 + 最右三枚窗口按钮。

    深模块：窗口管理原语（minimize / maximize / close）不在这里实现，
    只发信号；由主窗口集成时用 FramelessWindowMixin 的原语接线。
    这样本模块不依赖 frameless.py / backdrop.py，模块缺失也能导入。
    """
    searchClicked = Signal()
    inspectorToggled = Signal(bool)
    windowMinimizeRequested = Signal()
    windowMaximizeRequested = Signal()
    windowCloseRequested = Signal()
    titleDoubleClicked = Signal()

    class _ChromeButton(QToolButton):
        """窗口按钮：QPainter 自绘横线 / 方块 / 叉，颜色随主题 token。

        深模块：外部只给 kind（min/max/close）与 color_getter，
        绘制、hover 底色、最大化态全封在这里；按钮自身不接拖动逻辑，
        mixin 按 objectName（WinBtn*）做 hit-test 排除。
        """
        _NAMES = {"min": "WinBtnMin", "max": "WinBtnMax", "close": "WinBtnClose"}
        _TIPS = {"min": "最小化", "max": "最大化", "close": "关闭"}

        def __init__(self, kind: str, color_getter, parent=None):
            super().__init__(parent)
            self._kind = kind
            self._color_getter = color_getter
            self._maximized = False
            self.setObjectName(self._NAMES[kind])
            self.setFixedSize(34, 40)
            self.setText("")
            self.setToolTip(self._TIPS[kind])
            self.setCursor(Qt.ArrowCursor)

        def set_maximized(self, on: bool):
            """切单方块 ↔ 双方块图标，并同步 tooltip（公共可观察状态）。"""
            self._maximized = bool(on)
            self.setToolTip("还原" if self._maximized else "最大化")
            self.update()

        def paintEvent(self, e):
            # 先让 QSS 画 hover 底色（关闭=红、其余=panel3），再叠自绘图标
            super().paintEvent(e)
            from PySide6.QtCore import QPointF, QRectF
            from PySide6.QtGui import QColor, QPainter, QPen

            t = self._color_getter() or {}
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            pen = QPen(QColor(t.get("text", "#E9ECF2")), 1.3)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            cx, cy = self.width() / 2.0, self.height() / 2.0
            if self._kind == "min":
                p.drawLine(QPointF(cx - 6, cy + 4), QPointF(cx + 6, cy + 4))
            elif self._kind == "close":
                p.drawLine(QPointF(cx - 5, cy - 5), QPointF(cx + 5, cy + 5))
                p.drawLine(QPointF(cx + 5, cy - 5), QPointF(cx - 5, cy + 5))
            elif self._maximized:
                p.drawRect(QRectF(cx - 7, cy - 6, 9, 9))
                p.drawRect(QRectF(cx - 2, cy - 1, 9, 9))
            else:
                p.drawRect(QRectF(cx - 6, cy - 6, 12, 12))
            p.end()

    def __init__(self, t: dict, brand: str = "流量捕手", ver: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("v3Title")
        self.setFixedHeight(44)
        self._t = t
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 0, 0, 0)  # 右侧 0：窗口按钮贴边
        h.setSpacing(10)

        self._mark = QLabel((brand or "捕")[:1])
        self._mark.setFixedSize(20, 20)
        self._mark.setAlignment(Qt.AlignCenter)
        self._brand = QLabel(brand)
        self._ver = QLabel(ver)
        h.addWidget(self._mark); h.addWidget(self._brand)
        if ver:
            h.addWidget(self._ver)
        h.addStretch(1)

        # 面包屑：当前分组 / 当前页面，由主窗口在切页时推送
        self._crumb = QLabel("")
        h.addWidget(self._crumb)
        h.addStretch(1)

        self._search = QPushButton("搜索  Ctrl K")
        self._search.setObjectName("v3Ghost")  # 门禁按此 objectName 找它
        self._search.clicked.connect(self.searchClicked)
        h.addWidget(self._search)

        # 详情栏开关：窄窗口自动收起，客户想看时能手动叫回来
        self._insp = QPushButton("详情栏")
        self._insp.setObjectName("v3Ghost")
        self._insp.setCheckable(True)
        self._insp.setChecked(True)
        self._insp.toggled.connect(self.inspectorToggled)
        h.addWidget(self._insp)

        # 窗口按钮区：最右三枚 34×40，零间距一组，融入顶栏
        chrome = QWidget()
        cb = QHBoxLayout(chrome)
        cb.setContentsMargins(0, 0, 0, 0)
        cb.setSpacing(0)
        self._btn_min = self._ChromeButton("min", self._token)
        self._btn_max = self._ChromeButton("max", self._token)
        self._btn_close = self._ChromeButton("close", self._token)
        self._btn_min.clicked.connect(self.windowMinimizeRequested)
        self._btn_max.clicked.connect(self.windowMaximizeRequested)
        self._btn_close.clicked.connect(self.windowCloseRequested)
        for b in (self._btn_min, self._btn_max, self._btn_close):
            cb.addWidget(b)
        chrome.setFixedSize(34 * 3, 40)
        h.addWidget(chrome)
        self.apply_theme(t)

    def _token(self) -> dict:
        """给自绘按钮供色的稳定入口（主题切换后自动取到新 token）。"""
        return self._t

    def drag_handle(self) -> QWidget:
        """主窗口 set_drag_widget(titlebar.drag_handle()) 用；按钮按名排除。"""
        return self

    def set_maximized(self, on: bool):
        """由主窗口在窗口状态变化时调用，切最大化 / 还原图标。"""
        self._btn_max.set_maximized(bool(on))

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            child = self.childAt(e.position().toPoint())
            win_names = {self._btn_min.objectName(), self._btn_max.objectName(),
                         self._btn_close.objectName()}
            if child is None or child.objectName() not in win_names:
                self.titleDoubleClicked.emit()
        super().mouseDoubleClickEvent(e)

    def apply_theme(self, t: dict):
        self._t = t
        self._mark.setStyleSheet(
            f"background:{t['lime']}; color:{t['lime_ink']}; border-radius:6px;"
            f"font-size:12px; font-weight:800;"
        )
        self._brand.setStyleSheet("font-weight:700; font-size:13px;")
        self._ver.setStyleSheet(f"color:{t['dim']}; font-size:12px;")
        self._crumb.setStyleSheet(f"color:{t['dim']}; font-size:12px;")
        self._search.setStyleSheet(
            f"background:transparent; color:{t['muted']};"
            f"border:1px solid {t['line']}; border-radius:14px;"
            f"padding:4px 14px; font-size:12px;"
        )
        # 关闭=危险色 hover；最小化/最大化=panel3 hover，切主题即时生效
        for btn, hover in ((self._btn_min, t["panel3"]),
                           (self._btn_max, t["panel3"]),
                           (self._btn_close, t["red"])):
            name = btn.objectName()
            btn.setStyleSheet(
                f"QToolButton#{name} {{ background:transparent; border:0; }}"
                f"QToolButton#{name}:hover {{ background:{hover}; }}"
            )
        self.update()

    def set_crumb(self, text: str):
        self._crumb.setText(text)

    def set_inspector_checked(self, on: bool):
        """外部（窄窗口自动收起）改写开关状态，不回弹信号。"""
        self._insp.blockSignals(True)
        self._insp.setChecked(bool(on))
        self._insp.blockSignals(False)


class Rail(QFrame):
    changed = Signal(str)

    def __init__(self, t: dict, items, current="start", with_settings=True,
                 width: int = 76, parent=None):
        super().__init__(parent)
        self.setObjectName("v3Rail")
        self.setFixedWidth(width)
        v = QVBoxLayout(self)
        # 按钮固定 60 宽，横向留白按栏宽均分（68 → 左右各 4）
        side = max(2, (width - 60) // 2)
        v.setContentsMargins(side, 10, side, 10)
        v.setSpacing(4)
        self._btns = {}
        for i, (key, name) in enumerate(items):
            b = QToolButton()
            b.setObjectName("v3RailBtn")
            b.setText(name)
            b.setToolTip(key)
            b.setCheckable(True)
            b.setChecked(key == current)
            b.setFixedSize(60, 44)
            b.clicked.connect(lambda _=False, k=key: self._pick(k))
            v.addWidget(b)
            self._btns[key] = b
        v.addStretch(1)
        # 内置「设置」入口：导航本身已有「设置」分组时不要重复（主窗口传 False）
        if with_settings:
            self._settings = QToolButton()
            self._settings.setObjectName("v3RailBtn")
            self._settings.setText("设置")
            self._settings.setCheckable(True)
            self._settings.setFixedSize(60, 44)
            self._settings.clicked.connect(lambda: self._pick("settings"))
            v.addWidget(self._settings)
            self._btns["settings"] = self._settings

    def _pick(self, key: str):
        for k, b in self._btns.items():
            b.setChecked(k == key)
        self.changed.emit(key)

    def buttons(self) -> dict:
        return dict(self._btns)

    def set_current(self, key: str):
        """外部同步选中态（切页 / Ctrl+K 跳转），不触发 changed。"""
        for k, b in self._btns.items():
            b.blockSignals(True)
            b.setChecked(k == key)
            b.blockSignals(False)


class JobRow(QWidget):
    def __init__(self, t: dict, name: str, meta: str, pct: int, state: str, bad=False, parent=None):
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(12)

        ico = QLabel(name[:1])
        ico.setFixedSize(26, 26)
        ico.setAlignment(Qt.AlignCenter)
        ico.setStyleSheet(
            f"background:{t['panel2']}; border:1px solid {t['line']}; border-radius:7px;"
            f"font-size:12px; font-weight:700; color:{t['muted']};"
        )
        h.addWidget(ico)

        col = QVBoxLayout(); col.setSpacing(1)
        a = QLabel(name); a.setObjectName("v3RowTitle")
        b = QLabel(meta); b.setObjectName("v3RowMeta")
        col.addWidget(a); col.addWidget(b)
        h.addLayout(col, 1)

        c = t["red"] if bad else t["lime_text"]
        s = QLabel(state)
        s.setStyleSheet(f"color:{c}; font-size:12px; font-weight:600;")
        h.addWidget(s)

        bar = FlowProgressBar()
        bar.setRange(0, 100)
        bar.setValue(0 if bad else pct)
        bar.setFixedWidth(132)
        if bad:
            bar.setText("失败")
        h.addWidget(bar)


class ContextPanel(QFrame):
    """右侧详情栏：只展示主窗口推来的真实信息，不自造指标。

    与 Inspector 的区别：Inspector 是 demo 里的直播示意稿，写死了
    「1,204 人在线」这类假数字；产品里必须显示真实状态，所以单独一个类。
    """

    actionClicked = Signal(str)

    def __init__(self, t: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("v3Insp")
        self.setFixedWidth(260)
        self._t = t
        self._rows_data: list[tuple[str, str]] = []

        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(10)

        head = QHBoxLayout()
        self._title = QLabel("")
        self._title.setStyleSheet("font-size:12px; font-weight:600;")
        head.addWidget(self._title)
        head.addStretch(1)
        self._pill = QLabel("本地")
        self._pill.setObjectName("v3Pill")
        head.addWidget(self._pill)
        v.addLayout(head)

        sec = QLabel("本页信息")
        sec.setObjectName("v3Sec")
        v.addWidget(sec)

        host = QWidget()
        self._rows = QVBoxLayout(host)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(6)
        v.addWidget(host)

        sec2 = QLabel("最近日志")
        sec2.setObjectName("v3Sec")
        v.addWidget(sec2)
        self._log = QTextEdit()
        self._log.setObjectName("v3Log")
        self._log.setReadOnly(True)
        self._log.setFixedHeight(150)
        v.addWidget(self._log)

        v.addStretch(1)
        btns = QHBoxLayout()
        btns.setSpacing(6)
        for text, action in (("导出日志", "log"), ("使用教程", "guide")):
            b = QPushButton(text)
            b.setObjectName("v3Ghost")
            b.setFixedHeight(28)
            b.clicked.connect(lambda _=False, a=action: self.actionClicked.emit(a))
            btns.addWidget(b, 1)
        v.addLayout(btns)

        self.apply_theme(t)

    def apply_theme(self, t: dict):
        self._t = t
        self._pill.setStyleSheet(
            f"color:{t['lime_text']}; border-color:{t['lime_text']};")
        self._render_rows()

    def set_context(self, title: str, rows, log_text: str, pill: str = "本地"):
        self._title.setText(title)
        self._pill.setText(pill)
        self._rows_data = [(str(k), str(v)) for k, v in rows]
        self._render_rows()
        self._log.setPlainText(log_text)

    def _render_rows(self):
        while self._rows.count():
            item = self._rows.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        t = self._t
        for k, val in self._rows_data:
            row = QWidget()
            rr = QHBoxLayout(row)
            rr.setContentsMargins(0, 0, 0, 0)
            rr.setSpacing(8)
            kk = QLabel(k)
            kk.setFixedWidth(52)
            kk.setStyleSheet(f"color:{t['dim']}; font-size:12px;")
            vv = QLabel(val)
            vv.setStyleSheet("font-size:12px;")
            vv.setWordWrap(True)
            rr.addWidget(kk)
            rr.addWidget(vv, 1)
            self._rows.addWidget(row)


class Inspector(QFrame):
    def __init__(self, t: dict, title="任务 J101", state="录制中", parent=None):
        super().__init__(parent)
        self.setObjectName("v3Insp")
        self.setFixedWidth(330)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(10)

        h = QHBoxLayout()
        a = QLabel(title); a.setStyleSheet("font-size:12px; font-weight:600;")
        h.addWidget(a); h.addStretch(1)
        pill = QLabel(state)
        pill.setObjectName("v3Pill")
        pill.setStyleSheet(f"color:{t['lime_text']}; border-color:{t['lime_text']};")
        h.addWidget(pill)
        v.addLayout(h)

        prev = QLabel()
        prev.setFixedHeight(148)
        prev.setAlignment(Qt.AlignCenter)
        prev.setText("画面预览")
        prev.setStyleSheet(
            f"background:{t['panel2']}; border:1px solid {t['line']}; border-radius:8px;"
            f"color:{t['dim']}; font-size:12px;"
        )
        v.addWidget(prev)

        row = QHBoxLayout(); row.setSpacing(6)
        big = QLabel("1,204"); big.setObjectName("v3Big")
        cap = QLabel("人在线 · 录制中"); cap.setStyleSheet(f"color:{t['dim']}; font-size:12px;")
        row.addWidget(big); row.addWidget(cap); row.addStretch(1)
        v.addLayout(row)

        bar = FlowProgressBar()
        bar.setRange(0, 100)
        bar.setValue(100)
        v.addWidget(bar)

        for k, val in [("取流", "直链 FLV · 签名参数"), ("规格", "1080×1920 · 30fps"),
                       ("编码", "H.264 6.2 Mbps"), ("分段", "第 3 段（每 30 分钟）")]:
            r = QHBoxLayout(); r.setSpacing(8)
            kk = QLabel(k); kk.setFixedWidth(46)
            kk.setStyleSheet(f"color:{t['dim']}; font-size:12px;")
            vv = QLabel(val); vv.setStyleSheet("font-size:12px;")
            r.addWidget(kk); r.addWidget(vv, 1)
            v.addLayout(r)

        log = QTextEdit()
        log.setObjectName("v3Log")
        log.setReadOnly(True)
        log.setFixedHeight(96)
        log.setPlainText("解析直播间 room_id\nroom/info 返回 status=2\n选流 origin · FLV\nffmpeg 启动（-c copy）")
        v.addWidget(log)

        v.addStretch(1)
        btns = QHBoxLayout(); btns.setSpacing(6)
        for txt in ("停止", "重连"):
            b = QPushButton(txt); b.setObjectName("v3Ghost"); b.setFixedHeight(28)
            btns.addWidget(b, 1)
        ob = QPushButton("打开目录"); ob.setObjectName("v3Primary"); ob.setFixedHeight(28)
        btns.addWidget(ob, 1)
        v.addLayout(btns)
