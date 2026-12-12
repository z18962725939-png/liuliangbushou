# -*- coding: utf-8 -*-
"""效率控制台（预览 A）配色与自绘样式工厂。

设计依据：``流量捕手1.31_三核心工作台预览A_效率控制台.html`` 的 :root token。
纪律（工程规约 §6）：字号只用 12 / 13 / 16 / 20 / 26 五档；不写
``QWidget{background}`` 通配；深色柠檬 #C8F751 / 浅色 #C4F13E 只做选中态与
进度点缀，品牌橙 #FF6A3D 保持不动。

每个样式函数返回一段可直接 ``setStyleSheet`` 的字符串；视图把
「控件 → 样式工厂」登记进 ``_styled``，切主题时重跑工厂即可，不重建控件。
"""
from __future__ import annotations

DARK = dict(
    bg="#0B0E14", rail="#0E121A", panel="#141821", panel2="#1B202B",
    line="#262B36", text="#E8ECF1", meta="#8B93A3", dim="#5A6373",
    acid="#C8F751", acid_dim="rgba(200,247,81,0.12)", acid_ink="#C8F751",
    warn="#F5C451", warn_dim="rgba(245,196,81,0.10)", ok="#5AD19A",
    danger="#F0645E", info="#6BA6E0", art1="#1c2740", art2="#121722",
)
LIGHT = dict(
    bg="#F1F2F4", rail="#FFFFFF", panel="#FFFFFF", panel2="#F2F4F7",
    line="#E3E6EA", text="#0B0E13", meta="#6E7885", dim="#8B93A3",
    acid="#C4F13E", acid_dim="#EDF8CE", acid_ink="#3D5410",
    warn="#B98100", warn_dim="#FFF6DF", ok="#2E9E5B", danger="#D24545",
    info="#2E7CF6", art1="#1c2740", art2="#121722",
)


def palette(mode: str) -> dict:
    return LIGHT if str(mode).lower() == "light" else DARK


def card(p: dict, radius: int = 10, pad: int = 16) -> str:
    return (f"background:{p['panel']};border:1px solid {p['line']};"
            f"border-radius:{radius}px;padding:{pad}px;")


def text(p: dict, size: int = 13, color: str = "text",
         bold: bool = False) -> str:
    weight = "700" if bold else "400"
    return (f"background:transparent;color:{p[color]};font-size:{size}px;"
            f"font-weight:{weight};")


def button(p: dict, kind: str = "ghost") -> str:
    """kind: primary / ghost / plain / danger / tab / nav / mode / plat / ep."""
    acid, ink = p["acid"], p["acid_ink"]
    if kind == "primary":
        return (f"background:{acid};color:#0B0E14;border:0;border-radius:7px;"
                "font-size:13px;font-weight:700;padding:9px 14px;")
    if kind == "danger":
        return (f"background:{p['danger']};color:#FFFFFF;border:0;"
                "border-radius:6px;font-size:13px;font-weight:700;padding:8px 12px;")
    if kind == "plain":
        return (f"background:{p['panel2']};color:{p['meta']};"
                f"border:1px solid {p['line']};border-radius:7px;"
                "font-size:12px;font-weight:600;padding:7px 12px;")
    if kind == "tab":
        return (f"QPushButton {{ background:transparent;border:0;"
                f"border-bottom:2px solid transparent;color:{p['meta']};"
                "font-size:13px;font-weight:700;padding:10px 16px; }"
                f"QPushButton:checked {{ color:{acid};border-bottom-color:{acid}; }}"
                f"QPushButton:hover {{ color:{p['text']}; }}")
    if kind == "nav":
        return (f"QPushButton {{ background:transparent;border:0;border-radius:8px;"
                f"color:{p['meta']};font-size:13px;text-align:left;"
                "padding:10px 12px; }"
                f"QPushButton:checked {{ background:{p['acid_dim']};color:{acid};"
                "font-weight:700; }"
                f"QPushButton:hover {{ background:{p['panel2']};color:{p['text']}; }}")
    if kind == "mode":
        return (f"QPushButton {{ background:{p['panel']};color:{p['meta']};"
                f"border:1px solid {p['line']};border-radius:7px;"
                "font-size:13px;font-weight:700;padding:8px 18px; }"
                f"QPushButton:checked {{ background:{p['acid_dim']};"
                f"border-color:{acid};color:{ink};font-weight:700; }}")
    if kind == "plat":
        return (f"QPushButton {{ background:{p['panel']};color:{p['meta']};"
                f"border:1px solid {p['line']};border-radius:20px;"
                "font-size:12px;padding:5px 12px; }"
                f"QPushButton:checked {{ background:{p['acid_dim']};"
                f"border-color:{acid};color:{ink};font-weight:700; }}")
    if kind == "ep":
        return (f"QPushButton {{ background:{p['panel2']};color:{p['text']};"
                f"border:1px solid {p['line']};border-radius:6px;"
                "font-size:12px; }"
                f"QPushButton:checked {{ background:{p['acid_dim']};"
                f"border-color:{acid};color:{acid};font-weight:700; }}")
    # ghost（默认）
    return (f"background:{p['panel2']};color:{p['text']};"
            f"border:1px solid {p['line']};border-radius:7px;"
            "font-size:13px;font-weight:600;padding:8px 12px;")


def pill(p: dict, tone: str = "acid") -> str:
    bg = {
        "acid": p["acid_dim"], "gray": p["panel2"],
        "danger": "rgba(240,100,94,0.15)", "off": p["panel2"],
        "ok": "rgba(90,209,154,0.14)", "warn": p["warn_dim"],
    }.get(tone, p["acid_dim"])
    fg = {
        "acid": p["acid"], "gray": p["dim"], "danger": p["danger"],
        "off": p["meta"], "ok": p["ok"], "warn": p["warn"],
    }.get(tone, p["acid"])
    return (f"background:{bg};color:{fg};border-radius:20px;"
            "font-size:12px;font-weight:700;padding:3px 9px;")


def guard(p: dict, tone: str = "info") -> str:
    if tone == "warn":
        return (f"background:{p['warn_dim']};border:1px solid {p['warn']};"
                f"border-left:3px solid {p['warn']};border-radius:8px;"
                f"padding:10px 14px;color:{p['warn']};font-size:12px;")
    return (f"background:rgba(90,150,220,0.08);border:1px solid {p['info']};"
            f"border-left:3px solid {p['info']};border-radius:8px;"
            f"padding:10px 14px;color:{p['info']};font-size:12px;")


def input_box(p: dict) -> str:
    return (f"background:{p['panel']};border:1px solid {p['line']};"
            f"border-radius:8px;color:{p['text']};font-size:13px;padding:9px 12px;")


def sub(p: dict) -> str:
    return f"background:transparent;color:{p['meta']};font-size:12px;"
