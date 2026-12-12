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
    searchClicked = Signal()
    inspectorToggled = Signal(bool)

    def __init__(self, t: dict, brand: str = "流量捕手", ver: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("v3Title")
        self.setFixedHeight(40)
        self._t = t
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 0, 10, 0)
        h.setSpacing(10)

        self._mark = QLabel((brand or "捕")[:1])
        self._mark.setFixedSize(16, 16)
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

        s = QPushButton("搜索  Ctrl K")
        s.setObjectName("v3Ghost")
        s.clicked.connect(self.searchClicked)
        h.addWidget(s)

        # 详情栏开关：窄窗口自动收起，客户想看时能手动叫回来
        self._insp = QPushButton("详情栏")
        self._insp.setObjectName("v3Ghost")
        self._insp.setCheckable(True)
        self._insp.setChecked(True)
        self._insp.toggled.connect(self.inspectorToggled)
        h.addWidget(self._insp)
        self.apply_theme(t)

    def apply_theme(self, t: dict):
        self._t = t
        self._mark.setStyleSheet(
            f"background:{t['lime']}; color:{t['lime_ink']}; border-radius:5px;"
            f"font-size:12px; font-weight:800;"
        )
        self._brand.setStyleSheet("font-weight:700; font-size:13px;")
        self._ver.setStyleSheet(f"color:{t['dim']}; font-size:12px;")
        self._crumb.setStyleSheet(f"color:{t['dim']}; font-size:12px;")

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
