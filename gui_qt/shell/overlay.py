# -*- coding: utf-8 -*-
"""v3 皮肤覆盖层：不重写现有 QSS，只在其后追加一段"改视觉"的规则。

为什么用覆盖层而不是重写 light.qss / dark.qss：
  · 现有 QSS 有 25–29KB、几百条选择器，重写等于把两年的修补全部推倒；
  · 覆盖层只动导航、按钮、输入框这些"看得见"的壳，风险可控；
  · 将来要回退，删掉 load_stylesheet() 里那两行即可。

覆盖层放在 QSS 末尾，同级选择器后者生效 —— 但**不要**写
QWidget{...} 这类通配，会把页面里的子控件一起染色。

★ 2026-11-30 全量重写：色值与字号全部对齐「内容中控台」设计稿
  （public/assets/css/app.css）。三档面（bg / panel / panel2）、两档线
  （line / line_soft）、能量色橙 #FF6A3D，导航是"一栏分组列表 + 橙色
  选中块"，不是一排带描边的卡片。
"""
from __future__ import annotations

from .shell import tokens


def overlay_qss(mode: str) -> str:
    t = tokens(mode)
    dark = str(mode).lower() != "light"
    # 卡片是「面上再抬一档」的极轻渐变（设计稿 card 的 14161c→101217）。
    # 浅色下不用渐变，纯白卡在白画布上靠描边分层。
    card_bg = ("qlineargradient(x1:0, y1:0, x2:0, y2:1,"
               " stop:0 #14161C, stop:1 #101217)") if dark else t["panel"]
    rail_bg = ("qlineargradient(x1:0, y1:0, x2:0, y2:1,"
               " stop:0 #121419, stop:1 #0A0B0E)") if dark else t["panel"]
    # 输入面：设计稿里输入框比卡片**更暗**（凹进去），不是更亮。
    input_bg = "#0C0E12" if dark else "#FFFFFF"
    return f"""
/* ── v3 外壳覆盖层（2026-11-30，对齐内容中控台设计稿） ── */
QMainWindow {{ background: {t['bg']}; }}

QWidget#v3Root, QFrame#ContentArea,
QScrollArea#PageScroll, QScrollArea#PageScroll > QWidget > QWidget {{
    background: {t['bg']};
}}

/* ═══════════════════════ 左栏 ═══════════════════════ */
QFrame#NavBar {{
    background: {rail_bg};
    border: none;
    border-right: 1px solid {t['line_soft']};
}}
QScrollArea#NavScroll, QScrollArea#NavScroll > QWidget > QWidget {{
    background: transparent;
    border: none;
}}
QScrollArea#NavScroll QScrollBar:vertical {{
    width: 6px;
    background: transparent;
}}
QPushButton#NavRoot {{
    background: transparent;
    border: 0;
    border-radius: 6px;
    padding: 14px 10px 6px;
    font-size: 10.5px;
    font-weight: 500;
    color: {t['nav_label']};
    text-align: left;
}}
QPushButton#NavRoot:hover {{ color: {t['muted']}; }}
QPushButton#NavRoot[current="true"] {{
    color: {t['muted']};
    font-weight: 600;
}}
QFrame#NavGroupBody, QWidget#NavGroupBody {{ background: transparent; border: 0; }}
QLabel#NavGroupTitle {{
    font-size: 10.5px;
    color: {t['nav_label']};
    padding: 2px 10px 6px;
}}

/* 品牌块（设计稿 .brand）：34px 橙渐变方块 + 名称 + 小字 */
QWidget#NavBrandBlock {{ background: transparent; }}
QLabel#NavBrand {{
    font-size: 14.5px;
    font-weight: 600;
    color: {t['text']};
}}
QLabel#NavBrandSub {{
    font-size: 10.5px;
    color: {t['dim']};
}}
QFrame#NavFoot {{ background: transparent; border: 0; }}
QLabel#NavStatus {{
    font-size: 11.5px;
    color: {t['muted']};
    padding-top: 2px;
}}
QLabel#NavNote {{
    font-size: 10.5px;
    color: {t['nav_label']};
    padding-left: 14px;
    font-family: "Cascadia Mono", "Consolas", monospace;
}}

QPushButton#NavItem {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 8px 10px;
    min-height: 18px;
    font-size: 13px;
    font-weight: 400;
    color: {t['muted']};
    text-align: left;
    spacing: 10px;
    qproperty-iconSize: 17px 17px;
}}
QPushButton#NavItem:hover {{
    background: {t['panel2']};
    border-color: transparent;
    color: {t['text']};
}}
QPushButton#NavItem:focus {{
    border-color: {t['accent_soft']};
}}
QPushButton#NavItem:checked {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 rgba(255, 106, 61, 0.16), stop:1 rgba(255, 106, 61, 0.03));
    border: 1px solid rgba(255, 106, 61, 0.28);
    color: {t['active_text']};
    font-weight: 500;
}}
QPushButton#NavItem:checked:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 rgba(255, 106, 61, 0.20), stop:1 rgba(255, 106, 61, 0.05));
    color: {t['active_text']};
}}

/* ═══════════════════════ 文字层级 ═══════════════════════ */
QLabel#H1 {{ font-size: 19px; font-weight: 650; color: {t['text']}; }}
QLabel#H2 {{ font-size: 14px; font-weight: 600; color: {t['text']}; }}
QLabel#Body {{ font-size: 13px; color: {t['text']}; }}
QLabel#Caption {{ font-size: 12px; color: {t['muted']}; }}
QLabel#Meta {{ font-size: 11.5px; color: {t['dim']}; }}
QLabel#StatValue {{ font-size: 25px; font-weight: 600; color: {t['text']}; }}
QLabel#SectionLabel {{
    font-size: 12.5px;
    font-weight: 500;
    color: {t['muted']};
}}
QLabel#SectionIndex {{
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 10.5px;
    color: {t['accent']};
    border: 1px solid rgba(255, 106, 61, 0.35);
    border-radius: 5px;
    padding: 0px 5px;
    max-height: 15px;
}}
QLabel#Badge {{
    font-size: 11px;
    font-weight: 600;
    color: {t['lime_ink']};
    background: {t['lime']};
    border-radius: 999px;
    padding: 2px 8px;
}}
QLabel#LiveChip {{
    font-size: 11.5px;
    font-weight: 600;
    color: {t['text']};
    background: {t['panel3']};
    border-radius: 999px;
    padding: 2px 8px;
}}

/* ═══════════════════════ 卡片 / 面板 ═══════════════════════ */
QFrame#Card, QFrame#Panel, QFrame#PanelFlat {{
    background: {card_bg};
    border: 1px solid {t['line']};
    border-radius: 14px;
}}
QFrame#Card QFrame#Card {{ background: {t['panel2']}; border-radius: 10px; }}
/* ★ 2026-12-04：卡头 / 卡身是普通 QWidget，会被全局 `QWidget{{background}}`
   刷成画布色 —— 卡片的渐变面被自己的孩子盖住，整页只剩一圈描边。
   这里显式透明，让卡面真正透出来。 */
QFrame#Card > QWidget, QWidget#CardBody, QWidget#CardHead {{
    background: transparent;
}}
QWidget#StepFlow, QFrame#StepCell {{ background: transparent; }}
QFrame#HSep, QFrame#VLine {{ background: {t['line_soft']}; border: none; }}

/* 提示条（设计稿 .notice）：细边 + 低饱和底，不抢卡片 */
QLabel#NoticeWarn {{
    border: 1px solid rgba(243, 196, 83, 0.26);
    background: rgba(243, 196, 83, 0.07);
    color: #f0d79c;
    border-radius: 10px;
    padding: 10px 13px;
    font-size: 12.5px;
}}
QLabel#NoticeDanger {{
    border: 1px solid rgba(255, 93, 108, 0.26);
    background: rgba(255, 93, 108, 0.07);
    color: #ffb7bd;
    border-radius: 10px;
    padding: 10px 13px;
    font-size: 12.5px;
}}
QLabel#NoticeInfo {{
    border: 1px solid {t['line']};
    background: {t['panel2']};
    color: {t['dim']};
    border-radius: 10px;
    padding: 10px 13px;
    font-size: 12.5px;
}}

/* 空态（设计稿 .empty）：46px 圆角图标块 + 两行字 */
QLabel#EmptyGlyph {{
    background: {t['panel2']};
    border: 1px solid {t['line']};
    border-radius: 13px;
    color: #495261;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 18px;
}}
QLabel#EmptyTitle {{
    color: {t['dim']};
    font-size: 13.5px;
    font-weight: 500;
}}
QLabel#EmptyBody, QLabel#EmptyText {{
    color: {t['muted']};
    font-size: 12.5px;
}}

/* ═══════════════════════ 按钮 ═══════════════════════ */
QPushButton {{
    background: {t['panel2']};
    border: 1px solid {t['line']};
    border-radius: 9px;
    padding: 8px 14px;
    min-height: 18px;
    font-size: 12.5px;
    color: {t['text']};
}}
QPushButton:hover {{
    background: {t['panel3']};
    border-color: #303747;
    color: {t['text']};
}}
QPushButton:pressed {{ background: {t['panel3']}; }}
QPushButton:focus {{ border-color: rgba(255, 106, 61, 0.55); color: {t['text']}; }}
QPushButton:disabled {{
    background: {t['panel2']};
    border-color: {t['line_soft']};
    color: {t['dim']};
}}
QPushButton#Primary, QPushButton#Accent {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #FF6A3D, stop:1 #FF8F52);
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 8px 14px;
    color: {t['lime_ink']};
    font-weight: 600;
}}
QPushButton#Primary:hover, QPushButton#Accent:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #FF7A4F, stop:1 #FFA065);
    border-color: transparent;
    color: {t['lime_ink']};
}}
QPushButton#Primary:pressed, QPushButton#Accent:pressed {{
    background: #F2551F;
    color: {t['lime_ink']};
}}
QPushButton#Primary:disabled {{
    background: {t['panel3']};
    border-color: {t['line']};
    color: {t['dim']};
}}
QPushButton#GhostLink {{
    background: transparent;
    border: 0;
    color: {t['muted']};
    font-size: 11.5px;
    font-weight: 400;
    padding: 0 2px;
    min-height: 16px;
}}
QPushButton#GhostLink:hover {{ color: {t['text']}; }}
QPushButton#GhostIcon, QPushButton#EmptyAction {{
    background: transparent;
    border: 1px solid {t['line']};
    color: {t['muted']};
}}

/* ═══════════════════════ 输入 / 下拉 ═══════════════════════ */
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {input_bg};
    border: 1px solid {t['line']};
    border-radius: 9px;
    padding: 8px 11px;
    color: {t['text']};
    selection-background-color: rgba(255, 106, 61, 0.28);
    selection-color: {t['text']};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: rgba(255, 106, 61, 0.55);
}}

/* ═══════════════════════ 表格 ═══════════════════════ */
QTableWidget {{
    background: {t['panel']};
    border: 1px solid {t['line']};
    border-radius: 12px;
    gridline-color: {t['line_soft']};
    selection-background-color: rgba(255, 106, 61, 0.13);
    selection-color: {t['text']};
}}
QHeaderView::section {{
    background: transparent;
    border: none;
    border-bottom: 1px solid {t['line']};
    color: {t['muted']};
    font-size: 11.5px;
    font-weight: 500;
    padding: 9px 12px;
}}

/* ── 工作台命令条 / 额度胶囊 ── */
QFrame#CmdBar {{
    background: {card_bg};
    border: 1px solid {t['line']};
    border-radius: 12px;
}}
QLineEdit#CmdInput {{
    background: transparent;
    border: 0;
    padding: 0 2px;
    font-size: 13px;
}}
/* 工作台命令条：独立 ID，不吃命令面板那条「聚焦橙边 + 大内边距」。
   焦点反馈交给光标和「开始」按钮，框线保持安静。 */
QLineEdit#HomeCmd {{
    background: transparent;
    border: 0;
    padding: 0;
    font-size: 13px;
    color: {t['text']};
    selection-background-color: rgba(255, 106, 61, 0.28);
}}
QLineEdit#HomeCmd:focus {{
    background: transparent;
    border: 0;
}}
/* 平台提示是一句说明，不是一排按钮：无边框、无底色，只降一档亮度。 */
QLabel#PlatformChip {{
    color: {t['dim']};
    background: transparent;
    border: 0;
    padding: 0;
    font-size: 11.5px;
}}

/* ── 页面顶部「使用提示」入口：页头右上角的一枚小胶囊（不是一块灰底广告位） ── */
QFrame#GuideBanner {{
    background: transparent;
    border: none;
}}
QPushButton#GuideChip {{
    background: transparent;
    border: 1px solid {t['line']};
    border-radius: 999px;
    padding: 4px 10px;
    color: {t['muted']};
    font-size: 11.5px;
    min-height: 16px;
}}
QPushButton#GuideChip:hover {{
    border-color: #303747;
    color: {t['text']};
    background: {t['panel2']};
}}
QLabel#GuideTitle {{
    color: {t['dim']};
    font-size: 11.5px;
    font-weight: 400;
    background: transparent;
}}
QLabel#GuideStep, QLabel#GuideTip {{
    color: {t['muted']};
    font-size: 11.5px;
    background: transparent;
}}

/* ── 滚动条：设计稿是 10px 圆角拇指贴在画布上 ── */
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: {t['line']};
    border-radius: 5px;
    min-height: 32px;
}}
QScrollBar::handle:vertical:hover {{ background: #3B4252; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{
    background: {t['line']};
    border-radius: 5px;
    min-width: 32px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
"""