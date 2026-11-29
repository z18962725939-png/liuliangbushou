# -*- coding: utf-8 -*-
"""v3 外壳演示（P1）：不接产品逻辑，只看壳。

    D:\\tcvenv\\Scripts\\python.exe gui_qt\\shell\\demo.py
    set THEME=light && ... demo.py
    set SHOT=D:\\out.png && ... demo.py      # 离屏截图
"""
import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QVBoxLayout, QWidget,
)

from shell import Inspector, JobRow, Rail, TitleBar, build_qss, tokens

MODE = os.environ.get("THEME", "dark").lower()
T = tokens(MODE)


def _card(title: str, value: str) -> QWidget:
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(1)
    a = QLabel(value); a.setObjectName("v3Metric")
    b = QLabel(title); b.setObjectName("v3Cap")
    v.addWidget(a); v.addWidget(b)
    return w


def build() -> QWidget:
    root = QWidget()
    root.setObjectName("v3Root")
    root.resize(1440, 900)
    root.setStyleSheet(build_qss(T))
    v = QVBoxLayout(root)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(0)

    bar = TitleBar(T)
    v.addWidget(bar)

    body = QHBoxLayout()
    body.setContentsMargins(0, 0, 0, 0)
    body.setSpacing(0)
    v.addLayout(body, 1)

    rail = Rail(T, [("start", "开始"), ("collect", "采集"), ("live", "直播"),
                    ("process", "加工"), ("assets", "素材")], "start")
    body.addWidget(rail)

    main = QWidget()
    mv = QVBoxLayout(main)
    mv.setContentsMargins(22, 16, 22, 20)
    mv.setSpacing(12)

    head = QHBoxLayout()
    col = QVBoxLayout(); col.setSpacing(2)
    h1 = QLabel("晚上好，轩总"); h1.setObjectName("v3H1")
    sub = QLabel("11 月 25 日 周二 · 4 个任务在跑 · 1 个失败待处理"); sub.setObjectName("v3Sub")
    col.addWidget(h1); col.addWidget(sub)
    head.addLayout(col); head.addStretch(1)
    quota = QLabel("额度 1,240 · 本月")
    quota.setStyleSheet(
        f"border:1px solid {T['line']}; border-radius:7px; padding:5px 9px;"
        f"color:{T['dim']}; font-size:11.5px;"
    )
    head.addWidget(quota)
    mv.addLayout(head)

    cmd = QFrame(); cmd.setObjectName("v3Cmd"); cmd.setFixedHeight(52)
    ch = QHBoxLayout(cmd); ch.setContentsMargins(14, 0, 6, 0); ch.setSpacing(10)
    ic = QLabel("↗"); ic.setStyleSheet(f"color:{T['dim']}; font-size:15px;")
    ch.addWidget(ic)
    edit = QLineEdit(); edit.setObjectName("v3Input")
    edit.setPlaceholderText("粘贴链接、拖入文件，或输入一个选题关键词")
    ch.addWidget(edit, 1)
    for p in ("抖音", "快手", "小红书", "视频号"):
        lb = QLabel(p)
        lb.setStyleSheet(
            f"color:{T['dim']}; border:1px solid {T['line']}; border-radius:5px;"
            f"padding:2px 6px; font-size:10.5px;"
        )
        ch.addWidget(lb)
    go = QPushButton("开始"); go.setObjectName("v3Primary")
    ch.addWidget(go)
    mv.addWidget(cmd)

    metrics = QHBoxLayout(); metrics.setSpacing(30)
    for val, cap in [("24", "今日任务"), ("18", "成功"), ("3", "失败"), ("186", "消耗次数")]:
        metrics.addWidget(_card(cap, val))
    metrics.addStretch(1)
    mv.addLayout(metrics)

    flow = QHBoxLayout(); flow.setSpacing(2)
    for i, (t, s) in enumerate([("找选题", "热榜 · 对标号"), ("扒文案", "链接 → 正文"),
                                ("仿写", "换说法不撞句"), ("下载", "原片 · 去水印"),
                                ("成片", "高光 · 字幕")]):
        step = QVBoxLayout(); step.setSpacing(0)
        n = QLabel(f"0{i + 1}"); n.setStyleSheet(f"color:{T['dim']}; font-size:10px;")
        a = QLabel(t); a.setStyleSheet("font-size:12.5px; font-weight:600;")
        b = QLabel(s); b.setStyleSheet(f"color:{T['dim']}; font-size:10.5px;")
        step.addWidget(n); step.addWidget(a); step.addWidget(b)
        flow.addLayout(step, 1)
    mv.addLayout(flow)

    sec = QHBoxLayout()
    lab = QLabel("任务流"); lab.setObjectName("v3Sec")
    more = QLabel("全部 →"); more.setStyleSheet(f"color:{T['dim']}; font-size:10.5px;")
    sec.addWidget(lab); sec.addStretch(1); sec.addWidget(more)
    mv.addLayout(sec)

    card = QFrame(); card.setObjectName("v3Card")
    cv = QVBoxLayout(card); cv.setContentsMargins(0, 0, 0, 0); cv.setSpacing(0)
    for r in [("抖音 · 咖啡店探店", "运行中 · 2 次 · 01:12", 62, "运行中", False),
              ("快手 · 老张说房", "完成 · 3 次 · 00:38", 100, "完成", False),
              ("小红书 · 深夜食堂", "失败 · 0 次 · 02:05", 100, "失败", True),
              ("TikTok · 街拍合集", "运行中 · 2 次 · 00:56", 34, "运行中", False)]:
        cv.addWidget(JobRow(T, *r))
    mv.addWidget(card)
    mv.addStretch(1)

    body.addWidget(main, 1)
    body.addWidget(Inspector(T))
    return root


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 9))
    w = build()
    w.show()
    app.processEvents()

    shot = os.environ.get("SHOT", "")
    if shot:
        w.grab().save(shot)
        print("saved", shot)
        return 0
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
