# -*- coding: utf-8 -*-
"""v3 外壳组件（P1）：标题栏 / 图标栏 / 详情栏 / 任务行。

设计约束（与现有工程一致）：
  · 不写 QWidget{background} 通配，避免污染子控件；
  · 字号只用 10.5 / 11 / 11.5 / 12.5 / 13.5 / 21 / 26；
  · 颜色全部走 token，深/浅两套只换变量。

这一层是**独立组件**，不依赖 main_window、page_registry、licensing。
接产品时由 main_window 组装，页面栈原样塞进 content 区域。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton,
    QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

DARK = dict(
    bg="#08090C", panel="#0E1116", panel2="#12161D",
    line="rgba(255,255,255,0.08)", text="#F1F4F8", muted="#9AA4B2", dim="#636D7C",
    lime="#D8FF47", lime_text="#D8FF47", lime_dim="rgba(216,255,71,0.13)", lime_ink="#0B0E05",
    blue="#6EA8FF", red="#FF6B6B", green="#7EE0A6", amber="#F2C14E",
)
LIGHT = dict(
    bg="#F1F2F4", panel="#FFFFFF", panel2="#F7F8FA",
    line="#E3E6EA", text="#0B0E13", muted="#4B5563", dim="#6E7885",
    lime="#C8F751", lime_text="#5F7D00", lime_dim="#F1FBD6", lime_ink="#141A05",
    blue="#2E7CF6", red="#D24545", green="#2E9E5B", amber="#B98100",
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
QFrame#v3Card {{ background: {t['panel']}; border: 1px solid {t['line']}; border-radius: 10px; }}
QToolButton#v3RailBtn {{
    border: 0; border-radius: 10px; color: {t['muted']}; font-size: 11.5px;
    padding: 0; background: transparent;
}}
QToolButton#v3RailBtn:hover {{ background: {t['panel2']}; color: {t['text']}; }}
QToolButton#v3RailBtn:checked {{ background: {t['lime_dim']}; color: {t['text']}; }}
QFrame#v3Cmd {{ background: {t['panel']}; border: 1px solid {t['line']}; border-radius: 10px; }}
QLineEdit#v3Input {{ background: transparent; border: 0; font-size: 13.5px; }}
QPushButton#v3Primary {{
    background: {t['lime']}; color: {t['lime_ink']}; border: 0; border-radius: 7px;
    padding: 7px 16px; font-weight: 600; font-size: 12.5px;
}}
QPushButton#v3Ghost {{
    background: transparent; color: {t['muted']}; border: 1px solid {t['line']};
    border-radius: 6px; padding: 3px 8px; font-size: 10.5px;
}}
QLabel#v3H1 {{ font-size: 21px; font-weight: 700; }}
QLabel#v3Sub {{ font-size: 11.5px; color: {t['dim']}; }}
QLabel#v3Sec {{ font-size: 11px; color: {t['dim']}; letter-spacing: 1px; }}
QLabel#v3Metric {{ font-size: 22px; font-weight: 700; }}
QLabel#v3Cap {{ font-size: 11.5px; color: {t['dim']}; }}
QLabel#v3RowTitle {{ font-size: 12.5px; font-weight: 600; }}
QLabel#v3RowMeta {{ font-size: 10.5px; color: {t['dim']}; }}
QLabel#v3Pill {{ font-size: 10.5px; border-radius: 5px; padding: 2px 7px; border: 1px solid {t['line']}; }}
QLabel#v3Big {{ font-size: 26px; font-weight: 700; }}
QProgressBar {{ background: {t['panel2']}; border: 0; border-radius: 2px; }}
QProgressBar::chunk {{ background: {t['lime']}; border-radius: 2px; }}
QProgressBar#v3Bad::chunk {{ background: {t['red']}; }}
QTextEdit#v3Log {{
    background: {t['bg']}; border: 1px solid {t['line']}; border-radius: 6px;
    color: {t['dim']}; font-family: "Cascadia Mono","Consolas"; font-size: 10.5px; padding: 6px;
}}
"""


class TitleBar(QFrame):
    searchClicked = Signal()

    def __init__(self, t: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("v3Title")
        self.setFixedHeight(40)
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 0, 8, 0)
        h.setSpacing(10)

        mark = QLabel("捕")
        mark.setFixedSize(16, 16)
        mark.setAlignment(Qt.AlignCenter)
        mark.setStyleSheet(
            f"background:{t['lime']}; color:{t['lime_ink']}; border-radius:5px;"
            f"font-size:10px; font-weight:800;"
        )
        brand = QLabel("流量捕手")
        brand.setStyleSheet("font-weight:700; font-size:12.5px;")
        ver = QLabel("v3.0 · 本地")
        ver.setStyleSheet(f"color:{t['dim']}; font-size:11px;")
        h.addWidget(mark); h.addWidget(brand); h.addWidget(ver)
        h.addStretch(1)

        crumb = QLabel("工作区 / 我的素材 / 今天")
        crumb.setStyleSheet(f"color:{t['dim']}; font-size:11.5px;")
        h.addWidget(crumb)
        h.addStretch(1)

        s = QPushButton("搜索  Ctrl K")
        s.setObjectName("v3Ghost")
        s.clicked.connect(self.searchClicked)
        h.addWidget(s)
        for g in ("—", "□", "✕"):
            b = QPushButton(g); b.setObjectName("v3Ghost"); b.setFixedWidth(28)
            h.addWidget(b)


class Rail(QFrame):
    changed = Signal(str)

    def __init__(self, t: dict, items, current="start", parent=None):
        super().__init__(parent)
        self.setObjectName("v3Rail")
        self.setFixedWidth(76)
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 10, 8, 10)
        v.setSpacing(4)
        self._btns = {}
        for i, (key, name) in enumerate(items):
            b = QToolButton()
            b.setObjectName("v3RailBtn")
            b.setText(name)
            b.setCheckable(True)
            b.setChecked(key == current)
            b.setFixedSize(60, 44)
            b.clicked.connect(lambda _=False, k=key: self._pick(k))
            v.addWidget(b)
            self._btns[key] = b
        v.addStretch(1)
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
            f"font-size:10.5px; font-weight:700; color:{t['muted']};"
        )
        h.addWidget(ico)

        col = QVBoxLayout(); col.setSpacing(1)
        a = QLabel(name); a.setObjectName("v3RowTitle")
        b = QLabel(meta); b.setObjectName("v3RowMeta")
        col.addWidget(a); col.addWidget(b)
        h.addLayout(col, 1)

        c = t["red"] if bad else t["lime_text"]
        s = QLabel(state)
        s.setStyleSheet(f"color:{c}; font-size:10.5px; font-weight:600;")
        h.addWidget(s)

        bar = QProgressBar()
        bar.setRange(0, 100); bar.setValue(pct); bar.setTextVisible(False)
        bar.setFixedSize(86, 4)
        if bad:
            bar.setObjectName("v3Bad")
        h.addWidget(bar)

        p = QLabel("失败" if bad else f"{pct}%")
        p.setFixedWidth(38)
        p.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        p.setStyleSheet(f"color:{c if bad else t['dim']}; font-size:10.5px;")
        h.addWidget(p)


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
            f"color:{t['dim']}; font-size:10.5px;"
        )
        v.addWidget(prev)

        row = QHBoxLayout(); row.setSpacing(6)
        big = QLabel("1,204"); big.setObjectName("v3Big")
        cap = QLabel("人在线 · 录制中"); cap.setStyleSheet(f"color:{t['dim']}; font-size:11px;")
        row.addWidget(big); row.addWidget(cap); row.addStretch(1)
        v.addLayout(row)

        bar = QProgressBar()
        bar.setRange(0, 100); bar.setValue(100); bar.setTextVisible(False)
        bar.setFixedHeight(4)
        v.addWidget(bar)

        for k, val in [("取流", "直链 FLV · 签名参数"), ("规格", "1080×1920 · 30fps"),
                       ("编码", "H.264 6.2 Mbps"), ("分段", "第 3 段（每 30 分钟）")]:
            r = QHBoxLayout(); r.setSpacing(8)
            kk = QLabel(k); kk.setFixedWidth(46)
            kk.setStyleSheet(f"color:{t['dim']}; font-size:11px;")
            vv = QLabel(val); vv.setStyleSheet("font-size:11px;")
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
