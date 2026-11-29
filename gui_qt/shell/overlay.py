# -*- coding: utf-8 -*-
"""v3 皮肤覆盖层：不重写现有 QSS，只在其后追加一段"改视觉"的规则。

为什么用覆盖层而不是重写 light.qss / dark.qss：
  · 现有 QSS 有 25–29KB、几百条选择器，重写等于把两年的修补全部推倒；
  · 覆盖层只动导航、按钮、输入框这些"看得见"的壳，风险可控；
  · 将来要回退，删掉 load_stylesheet() 里那两行即可。

覆盖层放在 QSS 末尾，同级选择器后者生效 —— 但**不要**写
QWidget{...} 这类通配，会把页面里的子控件一起染色。
"""
from __future__ import annotations

from .shell import tokens


def overlay_qss(mode: str) -> str:
    t = tokens(mode)
    return f"""
/* ── v3 外壳覆盖层（2026-11-25） ── */
QMainWindow {{ background: {t['bg']}; }}

QFrame#NavBar {{
    background: {t['panel']};
    border-right: 1px solid {t['line']};
}}
QPushButton#NavItem {{
    padding: 8px 10px;
    border: 0;
    border-radius: 8px;
    font-size: 12.5px;
    color: {t['muted']};
    background: transparent;
}}
QPushButton#NavItem:hover {{
    background: {t['panel2']};
    color: {t['text']};
}}
QPushButton#NavItem:checked {{
    background: {t['lime_dim']};
    color: {t['text']};
    font-weight: 600;
}}
QPushButton#NavRoot {{
    padding: 6px 10px;
    border: 0;
    border-radius: 7px;
    font-size: 11px;
    color: {t['dim']};
    background: transparent;
}}
QPushButton#NavRoot:hover {{ color: {t['text']}; }}
QFrame#NavGroupBody {{ border-left: 1px solid {t['line']}; }}

QPushButton#Primary, QPushButton#Accent {{
    background: {t['lime']};
    color: {t['lime_ink']};
    border: 0;
    border-radius: 7px;
    padding: 7px 14px;
    font-weight: 600;
}}
QLineEdit, QComboBox, QSpinBox {{
    border: 1px solid {t['line']};
    border-radius: 7px;
    padding: 5px 8px;
    background: {t['panel']};
    color: {t['text']};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{
    border-color: {t['lime_text']};
}}
"""
