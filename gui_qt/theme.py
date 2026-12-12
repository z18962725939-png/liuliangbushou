"""流量捕手 PySide6 主题管理：加载明暗 QSS、设置全局字体。"""
import os
import re
import sys
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QWidget

_HERE = os.path.dirname(os.path.abspath(__file__))
_STYLES_DIR = os.path.join(_HERE, "styles")

# ★ 2026-11-30：界面字族改成系统无衬线之后，离屏（QT_QPA_PLATFORM=offscreen）
#   环境默认**不加载**系统字体 —— 中文会整片画不出来，门禁里"标题可读"就
#   出现假失败。这里在 QApplication 构造之前补上字体目录（真机 windows
#   平台会忽略这个变量，不受影响）。
os.environ.setdefault(
    "QT_QPA_FONTDIR",
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

_DARK = "dark.qss"
_LIGHT = "light.qss"

# QSS 里图片资源的占位符：QSS 是纯文本读入后再 setStyleSheet 的，
# 相对 url() 会以「进程工作目录」为基准解析（而不是 QSS 文件所在目录），
# 打包后必然找不到 —— 所以统一在读取时替换成解析好的绝对 file:// URL。
# ---------------------------------------------------------------------------
# ★ 品牌色（2026-10-17 视觉改版）
#
# 改版前整套界面是 Tailwind 的 indigo 家族（#4F46E5 / #6366F1），那是"AI 默认
# 生成的紫色"，与官网 #0B0E14 + #C8F751 完全是两套视觉 —— 客户从官网下载、
# 打开软件，品牌资产等于白做。
#
# 分工（这是整套改版最重要的一条纪律）：
#   · 墨 #0B0E14 = 结构色：标题、主按钮底、导航选中、焦点框、图表主线。
#                  它承担"这是什么 / 我现在在哪"，要求稳、要求对比强。
#   · 柠檬 #C8F751 = 能量色：**只**用在"发生了什么"的地方 —— 进度、激活、
#                  新功能标、深色主题的强调。用多了会累，也就不值钱了。
#
# 浅色主题结构色用墨、能量色用柠檬；深色主题反过来让大面积用柠檬（深底上
# 柠檬是唯一的亮色，识别度最高）—— 两套主题都能保证选中态一眼可见。
# ---------------------------------------------------------------------------
BRAND_INK = "#0A0B0E"
BRAND_ACID = "#FF6A3D"
# 浅色主题的能量色单独调深一档：白底上 #FF6A3D 做描边/小字偏飘，
# #E8501F 更实，仍属同一支橙色。
BRAND_ACID_LIGHT = "#E8501F"

_ACCENT_BY_MODE = {
    "light": BRAND_ACID_LIGHT,
    "dark": BRAND_ACID,
}

# ---------------------------------------------------------------------------
# 状态色四档（2026-12-06）
#
# 为什么集中在这里：以前每个页面各自写死颜色，同一个「进行中」在下载页是琥珀、
# 在别处又是蓝色，客户跨页面看会以为状态含义不同。现在统一成一套语义色：
#   wait 待处理 = 中性灰（不抢眼，也不暗示失败）
#   run  进行中 = 品牌橙（跟进度条同一支能量色，一眼知道「在跑」）
#   done 完成   = 青绿（不是荧光绿，白底/深底都稳）
#   fail 失败   = 红（唯一允许的告警色）
# ---------------------------------------------------------------------------
STAGE_WAIT = "#8A8F98"
STAGE_RUN = BRAND_ACID
STAGE_DONE = "#2AA775"
STAGE_FAIL = "#D93F3F"

# 导航项（未选中）的图标/文字色：中性灰，不用纯灰（更耐看）
_NAV_TEXT_BY_MODE = {
    "light": "#4B5563",
    "dark": "#A4ACBC",
}

# 导航选中项：设计稿是「橙色淡填充 + 橙描边 + 暖白文字」，
# 所以图标直接用能量色，不再需要反白/反黑。
_NAV_ACTIVE_ICON_BY_MODE = {
    "light": "#E8501F",
    "dark": BRAND_ACID,
}


_CHECK_ICON_TOKEN = "__CHECK_ICON__"
# 深色主题勾选底是柠檬（高亮黄绿），白勾落在上面看不清 —— 用同一支线的墨色勾
_CHECK_ICON_DARK_TOKEN = "__CHECK_ICON_DARK__"
# 下拉箭头：一旦 QSS 碰了 ::drop-down，Qt 就不再画系统那个小三角，
#   必须自己喂一张图，否则下拉框看着跟只读输入框一样（客户看不出能点）。
_ARROW_DOWN_TOKEN = "__ARROW_DOWN__"
# 界面字族：QSS 里写占位符，运行时换成「内嵌字体 or 回退雅黑」的实际家族名
_APP_FONT_TOKEN = "__APP_FONT__"
_ARROW_DOWN_DARK_TOKEN = "__ARROW_DOWN_DARK__"


def _candidate_style_dirs():
    """QSS 目录候选路径（按优先级从高到低）。

    打包（PyInstaller）后 __file__ 不再可靠，数据文件落在 sys._MEIPASS 下，
    故优先从 _MEIPASS 解析；开发态回退到 __file__ 相对路径。
    """
    dirs = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(os.path.join(meipass, "gui_qt", "styles"))
        dirs.append(os.path.join(meipass, "styles"))
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        dirs.append(os.path.join(exe_dir, "_internal", "gui_qt", "styles"))
        dirs.append(os.path.join(exe_dir, "gui_qt", "styles"))
    dirs.append(os.path.join(_HERE, "styles"))
    return dirs


def _resolve_stylesheet(filename):
    """返回第一个真实存在的 QSS 路径；全部不存在则返回 None。"""
    for d in _candidate_style_dirs():
        p = os.path.join(d, filename)
        if os.path.isfile(p):
            return p
    return None


# QSS 全部缺失时的最小兜底样式：宁可界面朴素，也不要启动崩溃
_FALLBACK_QSS = """
QWidget { font-family: "__APP_FONT__"; font-size: 13px; }
QPushButton#NavItem { padding: 8px 12px; border: none; border-radius: 8px; }
"""

def _resolve_asset_url(filename: str) -> str:
    """把 styles/ 下的图片解析成 QSS 可用的绝对路径（正斜杠；找不到返回空串）。

    两个实测结论（见 tools/_probe_checkbox.py 的对照实验）：
      1. 必须用绝对路径 —— QSS 里的相对路径以「进程工作目录」为基准，
         打包后是用户双击 exe 的位置，必然找不到。
      2. 必须写成**纯文件路径**，不能写 file:/// URL —— QSS 内部按文件名
         加载（QPixmap 不认 URL），file:/// 形式一律加载失败。
    路径里的空格与中文不影响加载（Qt 直接当文件名用）。
    """
    for d in _candidate_style_dirs():
        p = os.path.join(d, filename)
        if os.path.isfile(p):
            return p.replace("\\", "/")
    return ""


# ★ 2026-11-30：界面字族回到系统无衬线（设计稿 app.css 的 --sans：
#   -apple-system / Segoe UI / PingFang SC / Microsoft YaHei）。
#   内嵌的 TrafficSans 是圆体，和设计稿的「工具软件」气质不符 ——
#   中文界面上雅黑的可读性也更好，且少 5MB 打包体积。
APP_FONT_FAMILY = "Microsoft YaHei UI"
_FALLBACK_FONT_FAMILY = "Microsoft YaHei UI"
# 保留字体加载链路（打包 spec 仍会带上 fonts/ 目录），但默认不启用。
_APP_FONT_FILES = ()
_app_font_ready = False

# ---------------------------------------------------------------------------
# ★ 负字距（Apple 的「紧排」）
#
# 苹果每个 17px 以上的标题都带 -0.12 ~ -0.374px 的收紧，这是「看起来像大厂
# 软件」最省力的一招：同样的字体、同样的大小，字距一松就是「网页表单」，
# 一紧就是「产品」。
#
# ★ 为什么不用 QSS 写：Qt 的样式表**没有 letter-spacing 属性**（写了不报错、
#   也不生效）。只能在设完 QSS 之后再用 QFont.setLetterSpacing 补一遍 ——
#   注意顺序，QSS 会重置字体，所以必须放在 setStyleSheet 之后。
_TRACKING = {
    "H1": -0.5,          # 页面大标题
    "PageTitle": -0.5,
    "H2": -0.25,         # 小节标题
    "StatValue": -0.6,   # 大数字
    "MetricValue": -0.6,
    "NavBrand": 0.2,
    # ★ 2026-11-30：设计稿的分组标题是 10.5px 大写 + 2px 字距（--nav-label），
    #   小节标题是 13px + 1.6px 字距。QSS 没有 letter-spacing，只能靠 QFont 补。
    "NavRoot": 2.0,
    "NavGroupTitle": 2.0,
    "SectionLabel": 1.6,
}

# 需要「表格数字」的控件（objectName）：数字滚动 / 实时刷新时，每一位宽度
# 必须固定，否则数字会在滚动中左右抖 —— 这是 number ticker 的硬性前提
# （Emil 的动效词汇表：Tabular numbers — essential for tickers, counters）。
_TABULAR_NAMES = ("StatValue", "MetricValue", "LiveChip", "StatDelta",
                  "MetricSub")

# 深色下要加一档字重的小字号：浅字压深底会显得比实际更细（impeccable
# typeset 的深色补偿三条：行高、字距、字重各补一点），小字号最明显。
_DARK_WEIGHT_BUMP = ("Caption", "Meta", "SectionLabel")

_TNUM_TAG = "tnum"


def apply_tracking(root, mode: str = "light") -> None:
    """给标题补字距、给数字开等宽、给深色下的小字加字重。

    ★ 三件事都只能走 QFont：QSS 没有 letter-spacing，也没有 font-feature，
      更没有"深色下变重"这回事。所以 QSS 设完之后，由这里统一收尾。
      调用顺序必须在 setStyleSheet 之后（QSS 会重置字体）。
    """
    try:
        from PySide6.QtWidgets import QWidget
    except Exception:                                        # noqa: BLE001
        return
    if not isinstance(root, QWidget):
        return
    dark = (mode == "dark")
    targets = [root] + root.findChildren(QWidget)
    for w in targets:
        name = w.objectName()
        px = _TRACKING.get(name)
        need_tabular = name in _TABULAR_NAMES
        need_bump = dark and name in _DARK_WEIGHT_BUMP
        if px is None and not need_tabular and not need_bump:
            continue
        f = w.font()
        if px is not None:
            f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, px)
        if need_bump and f.weight() < QFont.Weight.Medium:
            f.setWeight(QFont.Weight.Medium)
        if need_tabular:
            try:
                f.setFeature(_TNUM_TAG, 1)
            except Exception:                                # noqa: BLE001
                pass          # 字体没有 tnum 表就静静跳过，不影响其它排版
        w.setFont(f)


def install_app_fonts() -> bool:
    """把内嵌字体注册进 QFontDatabase。幂等，失败返回 False。

    ★ 为什么要这一步（2026-10-17 UI 诊断 P3）
      官网用的是思源（Noto Sans SC），软件却跑雅黑 —— 客户点开软件的一瞬间
      会觉得是「另一个产品」。现在把同一套字体的 GB2312 子集（约 5 MB，
      由 tools/build_app_font.py 生成）随包发出并在启动时注册，
      桌面端和官网才算同一种气质。

    ★ 注意 addApplicationFont 必须在 QGuiApplication 构造之后调用，
      返回负数表示这个 ttf 没被认出来（常见的坑是成品仍是 woff2）。
    """
    global _app_font_ready
    if _app_font_ready:
        return True
    app = QApplication.instance()
    if app is None:
        return False
    try:
        from PySide6.QtGui import QFontDatabase
        db = QFontDatabase()
        loaded = 0
        for rel in _APP_FONT_FILES:
            # ★ 必须走 _resolve_asset_url（底层是 _candidate_style_dirs），
            #   不能直接拼 _STYLES_DIR：_STYLES_DIR 是 __file__ 相对路径，
            #   只在「数据恰好落在同名目录」时成立（2026-10-17 实测过是成立的，
            #   但它依赖打包布局，改一下就静默退回雅黑、不报错、不看不出来）。
            #   _candidate_style_dirs 依次试 _MEIPASS / exe 同目录 / __file__，
            #   与 QSS 图标走同一条解析链，改动互不牵连。
            path = _resolve_asset_url(rel)
            if path and os.path.isfile(path) and db.addApplicationFont(path) >= 0:
                loaded += 1
        _app_font_ready = loaded > 0
    except Exception as exc:                                  # noqa: BLE001
        print(f"[流量捕手] 内嵌字体加载失败，回退系统字体：{exc}")
        _app_font_ready = False
    return _app_font_ready


def app_font_family() -> str:
    """当前该用的界面字族名（没装成功就是雅黑）。"""
    if install_app_fonts():
        return APP_FONT_FAMILY
    return _FALLBACK_FONT_FAMILY


def _inject_assets(text: str) -> str:
    """把 QSS 中的占位符替换为真实值。资源缺失时降级为空串（不抛异常）。

    长名字先替换（__X_DARK__ 在 __X__ 之前）—— 看起来多余，但两个占位符
    是「短的是长的前缀」的关系，顺序写反了将来改名字时很容易踩到。
    """
    if _CHECK_ICON_DARK_TOKEN in text:
        text = text.replace(_CHECK_ICON_DARK_TOKEN,
                            _resolve_asset_url("check_dark.png"))
    if _CHECK_ICON_TOKEN in text:
        text = text.replace(_CHECK_ICON_TOKEN, _resolve_asset_url("check.png"))
    if _ARROW_DOWN_DARK_TOKEN in text:
        text = text.replace(_ARROW_DOWN_DARK_TOKEN,
                            _resolve_asset_url("arrow_down_dark.png"))
    if _ARROW_DOWN_TOKEN in text:
        text = text.replace(_ARROW_DOWN_TOKEN, _resolve_asset_url("arrow_down.png"))
    if _APP_FONT_TOKEN in text:
        text = text.replace(_APP_FONT_TOKEN, app_font_family())
    return text


def load_stylesheet(mode: str) -> str:
    """读取对应模式的 QSS 文本。mode 非 'dark' 时默认浅色。

    找不到 QSS 时返回最小兜底样式（而不是抛异常）——打包后若资源缺失，
    表现为界面朴素但功能可用，远优于"双击没反应"的静默崩溃。
    """
    fn = _DARK if mode == "dark" else _LIGHT
    path = _resolve_stylesheet(fn)
    if path is None:
        return _FALLBACK_QSS
    try:
        with open(path, "r", encoding="utf-8") as fh:
            base = _inject_assets(fh.read())
    except OSError:
        base = _FALLBACK_QSS
    # ★ 2026-11-25 v3 外壳：只追加覆盖层，不改原 QSS。
    #   覆盖层只有导航/按钮/输入框这些"壳"的规则，页面控件不受影响；
    #   要回退，删掉这三行即可。
    try:
        from gui_qt.shell.overlay import overlay_qss
        base += "\n" + overlay_qss(mode)
    except Exception:                              # noqa: BLE001
        pass
    return base


def apply_theme(app: QApplication, mode: str = "light") -> None:
    """给 QApplication 套用主题样式与字体。"""
    app.setStyleSheet(load_stylesheet(mode))
    # ★ 字体走占位符解析后的家族名：装了内嵌字体就用思源，没装就雅黑。
    #   不能写死 "Microsoft YaHei UI" —— 那样 P3 等于没做；
    #   也不能写死新字体名 —— 打包万一漏了资源就是全局豆腐块。
    family = app_font_family()
    font = QFont(family, 10)
    font.setWeight(QFont.Weight.Normal)
    app.setFont(font)
    app.setProperty("theme_mode", mode)
    app.setProperty("app_font", family)
    app.setProperty("accent", _ACCENT_BY_MODE.get(mode, BRAND_INK))


def accent_color(mode: str = "light") -> str:
    return _ACCENT_BY_MODE.get(mode, BRAND_INK)


def nav_text_color(mode: str = "light") -> str:
    """导航项未选中时的图标/文字色。"""
    return _NAV_TEXT_BY_MODE.get(mode, "#5B6472")


def nav_active_icon_color(mode: str = "light") -> str:
    """导航项选中时的图标色 —— 必须与选中态背景反着来。

    改版后两种主题的选中底色不同（浅色墨底 / 深色柠檬底），所以图标色也
    不再是常量：墨底配白图标，柠檬底配墨图标。
    """
    return _NAV_ACTIVE_ICON_BY_MODE.get(mode, "#FFFFFF")


def ink_or_acid(mode: str = "light") -> str:
    """取当前主题的「结构色」：浅色用墨、深色用柠檬。

    自绘组件（指标卡、图表…）不能用 QSS 伪状态，需要显式拿到这个色值。
    """
    return BRAND_ACID if mode == "dark" else BRAND_INK


# ---------------------------------------------------------------------------
# 深色适配：内联样式的色值置换
#
# ★ 为什么需要这一层（2026-10-17 客户反馈「色系板块有点问题」时发现）：
#   14 个页面里有 130 多处 `setStyleSheet("color:#6B7280;...")`，都是浅色改版
#   时写死的。内联样式**优先级高于 QSS**，切深色时整片文字仍是深灰/近黑 ——
#   页面标题「工作台」直接变成黑底黑字，卡片标题整行消失。
#
#   逐个改 130 处调用点不现实（容易漏，且以后新代码还会犯）。改成切主题时
#   统一置换：首次见到某控件时把它当前的样式记为「浅色基线」，深色时按语义
#   表换成对应深色值，切回浅色则原样还原 —— 基线是可逆的，来回切不会漂移。
# ---------------------------------------------------------------------------

_SS_BASE = "_theme_base_ss"
_SS_APPLIED = "_theme_applied_ss"

# 文字色：浅色值 → 深色值（成对可逆，别只放单向，否则切回浅色会残留深色）
_TEXT_SWAP = {
    "#111827": "#E9ECF2",     # 主标题（近黑 → 近白）
    "#1f2937": "#DCE1EA",     # 正文
    "#374151": "#C9D0DC",     # 正文次强
    "#4b5563": "#A4ACBC",
    "#6b7280": "#A4ACBC",     # 次要说明（全软件出现最多的一档）
    "#9ca3af": "#7A8395",     # 更次要：深色下"更淡"= 更接近背景
    "#9d174d": "#F472B6",
    "#1565c0": "#60A5FA",
    "#2e7d32": "#34D399",     # 成功绿：深底上必须提亮，否则糊成一片
    "#dc2626": "#F87171",     # 错误红
    "#c62828": "#F87171",
    "#d32f2f": "#F87171",
    "#b45309": "#FBBF24",     # 警告黄
    "#ef6c00": "#FB923C",     # 试用橙（深底上提亮，避免发暗）
    # —— 品牌改版后新增的字面色（2026-10-17）——
    "#0b0e14": "#E9ECF2",     # 墨：做标题/正文时深底要反白
    "#5b6472": "#A4ACBC",     # 中性次要
    "#8b93a1": "#7A8395",     # 中性弱化
    "#c8f751": "#FF6A3D",     # 柠檬键位现在是橙：两套主题共用同一支能量色
    # —— v2 浅色色板新增的字面色（2026-11-16）——
    # 内联样式由 stat.py 的 palette() 生成（自绘组件不读 QSS），切深色时
    # 也必须能反白。漏掉任一条 = 深色下该处仍是浅色深字，整片看不见。
    "#12161f": "#E9ECF2",     # 主文（近黑 → 近白）
    "#566070": "#A4ACBC",     # 次级说明
    "#98a1af": "#7A8395",     # 纯装饰弱化档
    "#c4f13e": "#FF6A3D",     # 浅色能量色 → 深色能量色
    "#b7e731": "#FF8A5F",     # 橙 hover
    "#afdf2c": "#FF7A4F",     # 橙 pressed
    "#18a05e": "#3DDC97",     # 成功绿
    "#c98a12": "#F3C453",     # 警告黄
}

# 背景色：浅色值 → 深色值（只有内联写死的几处）
_BG_SWAP = {
    "#ffffff": "#141821",
    "#f9fafb": "#10131A",
    "#f3f4f6": "#1A1F28",
    "#fef3c7": "#3A2E12",
    "#eef2ff": "#242A4A",
    # —— 品牌改版后新增 ——
    # 墨做「按钮/标签底」时，深色主题下要换成能量色
    "#0b0e14": "#FF6A3D",
    "#f1f3f5": "#0C0E12",
    "#f2fcd9": "#2A1B16",     # 橙提示条浅底 → 深橙底
    "#f6f7f9": "#0A0B0E",     # 页面底
    # —— v2 浅色色板新增 ——
    "#f5f6f8": "#0A0B0E",     # 新页面底
    "#c4f13e": "#FF6A3D",     # 浅色能量底（按钮/徽标）→ 深色能量底
    "#b7e731": "#FF8A5F",
    "#afdf2c": "#FF7A4F",
}

_COLOR_TOKEN = re.compile(r"(color|background)\s*:\s*(#[0-9A-Fa-f]{6})")


def _swap_dark(ss: str) -> str:
    """把一段内联样式里的浅色字面量换成深色对应值（单次遍历，不做链式替换）。"""

    def repl(m):
        prop, val = m.group(1), m.group(2)
        table = _BG_SWAP if prop.startswith("background") else _TEXT_SWAP
        hit = table.get(val.lower())
        return f"{prop}:{hit}" if hit else m.group(0)

    return _COLOR_TOKEN.sub(repl, ss)


def restyle_tree(root: QWidget | None, mode: str = "light") -> int:
    """按主题重算整棵控件树里的内联样式，返回实际改动的控件数。

    调用时机：**先**调它，**再**调各页面的 apply_theme() ——
    页面自己用 palette 生成的样式优先级更高，会覆盖这里的粗粒度映射。
    """
    if root is None:
        return 0
    changed = 0
    widgets = [root]
    widgets.extend(root.findChildren(QWidget))
    for w in widgets:
        try:
            cur = w.styleSheet()
        except Exception:                                    # noqa: BLE001
            continue
        base = w.property(_SS_BASE)
        applied = w.property(_SS_APPLIED)
        # 代码在本轮主题下主动改过样式（状态文字变色等）→ 以它为新基线
        if base is None or (cur and cur != applied):
            base = cur
            w.setProperty(_SS_BASE, base)
        if not base:
            continue
        new = _swap_dark(base) if mode == "dark" else base
        if new != cur:
            w.setStyleSheet(new)
            changed += 1
        w.setProperty(_SS_APPLIED, new)
    return changed
