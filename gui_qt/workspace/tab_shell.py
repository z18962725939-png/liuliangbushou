# -*- coding: utf-8 -*-
"""四标签工作区外壳：自绘标签条 + 内容栈（不用 QTabWidget）。

设计依据：``docs/流量捕手1.31_四标签UI落地设计规范.md``（第 1 / 5 / 6 / 7 节）。
R1 退路方案：品牌色保持工程现状（橙），柠檬只用于四标签**选中态**与进度点缀，
不改 theme.py 品牌 token、不改 _validate_brand.py 断言。

为什么不用 QTabWidget：
  深色主题下 QTabWidget 页头发白，与现有 QSS 冲突。这里用
  QFrame(objectName=TabBar) + QToolButton(objectName=TabButton) + QStackedWidget
  自绘，objectName 固定为 ``TabBar`` / ``TabButton:checked``，QSS 完全可控。

页面实例的来源（关键）：
  · 四个标签承载的业务页**全部在本模块内 transit import 并构造**；
    main_window.py 不得出现 ``from gui_qt.pages.drama_page import ...`` 这类语句，
    否则 _validate_ui_copy 会把「已下线残留页被主窗口重新 import」判红。
  · 短剧 / 转文本页是非在册页（不在 PAGES 里），因此本模块构造它们时同样
    逐个 try/except，失败交给调用方传入的 fault_factory（主窗口的 _fault_page），
    单页构造异常不会拖垮整个窗口（R11 / _validate_startup）。
  · 页面按需构造（第一次切到该标签时才建），避免启动期把六个重页面全建一遍。

免费版只显示「短视频解析 / 直播录制监控」两个业务标签 —— 短剧 / 转文本
标签是 setVisible(False)（隐藏，不是灰显可点）。免费版的
FREE_NAV_GROUPS / _NAV_PINNED / _NAV_DEFAULT_COLLAPSED 一字未改。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from gui_qt.shell.shell import tokens
from gui_qt.pages._base import connect_guarded

# 业务页：本模块中转 import（main_window 不允许直接 import 这三个非在册页）
from gui_qt.pages.drama_page import DramaPage                    # 非在册
from gui_qt.pages.drama_parse_page import DramaParsePage         # 非在册
from gui_qt.pages.transcribe_page import TranscribePage          # 非在册
from gui_qt.pages.video_download_page import VideoDownloadPage   # 在册
from gui_qt.pages.wechat_channels_page import WechatChannelsPage  # 在册
from gui_qt.pages.live_page import LivePage                      # 在册（免费版入口）
from gui_qt.widgets.kit import Segmented

# ── 标签键与文案 ─────────────────────────────────────────────────────────
TAB_SHORT_VIDEO = "short_video"
TAB_DRAMA = "drama"
TAB_LIVE = "live"
TAB_TRANSCRIBE = "transcribe"

TAB_DEFS: tuple[tuple[str, str], ...] = (
    (TAB_SHORT_VIDEO, "短视频解析"),
    (TAB_DRAMA, "短剧工作台"),
    (TAB_LIVE, "直播录制监控"),
    (TAB_TRANSCRIBE, "本地转文本"),
)
TAB_LABELS: dict[str, str] = dict(TAB_DEFS)

# 免费版只保留这两个业务标签（短剧 / 转文本隐藏）
FREE_TAB_KEYS: frozenset[str] = frozenset({TAB_SHORT_VIDEO, TAB_LIVE})

# 页面名 → 标签键：供 switch_to(name) 做跨页跳转（短视频页「转文本」等）
NAME_TO_TAB: dict[str, str] = {
    "短视频解析": TAB_SHORT_VIDEO, "视频下载": TAB_SHORT_VIDEO,
    "视频号解析": TAB_SHORT_VIDEO,
    "短剧工作台": TAB_DRAMA, "短剧成片": TAB_DRAMA, "短剧解析": TAB_DRAMA,
    "直播录制监控": TAB_LIVE, "直播监控": TAB_LIVE,
    "本地转文本": TAB_TRANSCRIBE, "音视频转文本": TAB_TRANSCRIBE,
    "音频转文本": TAB_TRANSCRIBE, "转文本": TAB_TRANSCRIBE,
}


def _log_fault(name: str, exc: BaseException) -> None:
    """把单页构造异常写进日志（打包后没有控制台，日志是唯一线索）。"""
    try:
        from justoneapi_collector.logger import get_logger
        get_logger().error("标签页「%s」构造失败，已降级为占位页：%r", name, exc)
    except Exception:                                           # noqa: BLE001
        pass


class WorkspaceTabBar(QFrame):
    """自绘标签条：一行 checkable QToolButton + 1px 底线 / 选中态 2px 下划线。

    objectName 固定：本条为 ``TabBar``，按钮为 ``TabButton``；选中态由
    QSS 的 ``QToolButton#TabButton:checked`` 命中。选中强调色用柠檬
    （浅 #C4F13E / 深 #C8F751），只做下划线与淡底，不动品牌橙。
    """

    changed = Signal(str)

    def __init__(self, tabs=TAB_DEFS, mode: str = "light", parent=None):
        super().__init__(parent)
        self.setObjectName("TabBar")
        self._tabs = list(tabs)
        self._mode = str(mode or "light")
        self._buttons: dict[str, QToolButton] = {}
        self._order: list[str] = []
        self._current = ""
        self._free_mode = False

        lay = QHBoxLayout(self)
        lay.setObjectName("TabBarLayout")
        lay.setContentsMargins(12, 0, 12, 0)
        lay.setSpacing(4)
        lay.setAlignment(Qt.AlignmentFlag.AlignLeft)
        for key, label in self._tabs:
            btn = QToolButton(self)
            btn.setObjectName("TabButton")
            btn.setText(label)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            btn.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            connect_guarded(
                btn.clicked,
                lambda *_, k=key: self._on_button_clicked(k),
                on_error=lambda msg: None,
                label=f"标签[{label}]")
            lay.addWidget(btn)
            self._buttons[key] = btn
            self._order.append(key)
        lay.addStretch(1)

        if self._order:
            self._current = self._order[0]
            self._buttons[self._current].setChecked(True)
        self.apply_theme(self._mode)

    # ---- 主题 -----------------------------------------------------------
    def apply_theme(self, mode: str) -> None:
        """按主题重刷标签条/按钮内联样式（本组件不读全局 QSS）。"""
        self._mode = "dark" if str(mode).lower() == "dark" else "light"
        t = tokens(self._mode)
        # 柠檬：R1 退路方案里只用于选中态，不碰 theme.py 品牌 token。
        acid = "#C8F751" if self._mode == "dark" else "#C4F13E"
        acid_dim = "rgba(200,247,81,0.12)" if self._mode == "dark" else "#F2FAD9"
        acid_ink = "#0B0E14" if self._mode == "dark" else "#55701A"
        self.setStyleSheet(
            f"QFrame#TabBar {{ background:{t['panel']};"
            f" border-bottom:1px solid {t['line']}; }}"
            f"QToolButton#TabButton {{ background:transparent; border:0;"
            f" border-bottom:2px solid transparent;"
            f" color:{t['muted']}; font-size:13px; font-weight:600;"
            f" padding:10px 16px; }}"
            f"QToolButton#TabButton:hover {{ background:{t['panel2']};"
            f" color:{t['text']}; }}"
            f"QToolButton#TabButton:checked {{ background:{acid_dim};"
            f" border-bottom:2px solid {acid}; color:{acid_ink}; }}"
            f"QToolButton#TabButton:focus {{ outline:1px solid {acid};"
            f" outline-offset:2px; }}"
        )

    # ---- 选中态 ---------------------------------------------------------
    def is_visible_key(self, key: str) -> bool:
        """该标签当前是否可见（免费版会隐藏短剧 / 转文本）。

        用 isHidden() 而不是 isVisible()：窗口还没 show() 时所有子控件的
        isVisible() 都是 False，若据此判断会把首屏标签也当成不可见，
        导致初始页面根本没有挂载，截图时内容区一片空白。
        isHidden() 只反映「显式隐藏」，正是免费版 setVisible(False) 的状态。
        """
        btn = self._buttons.get(str(key))
        return bool(btn is not None and not btn.isHidden())

    def visible_keys(self) -> list[str]:
        return [k for k in self._order if self.is_visible_key(k)]

    def current_key(self) -> str:
        return self._current

    def _on_button_clicked(self, key: str) -> None:
        if not self.is_visible_key(key) or key == self._current:
            return
        self.set_current(key)
        self.changed.emit(key)

    def set_current(self, target) -> None:
        """按索引（可见标签序号）或标签键设置选中态，不发 changed。"""
        if isinstance(target, int):
            keys = self.visible_keys()
            if not (0 <= target < len(keys)):
                return
            key = keys[target]
        else:
            key = str(target)
            if key not in self._buttons or not self.is_visible_key(key):
                return
        self._current = key
        for k, btn in self._buttons.items():
            btn.blockSignals(True)
            btn.setChecked(k == key)
            btn.blockSignals(False)

    def set_free_mode(self, on: bool) -> None:
        """免费版隐藏短剧 / 转文本标签；若当前标签被隐藏则回落到短视频解析。"""
        self._free_mode = bool(on)
        for key, btn in self._buttons.items():
            btn.setVisible(not self._free_mode or key in FREE_TAB_KEYS)
        if not self.is_visible_key(self._current):
            keys = self.visible_keys()
            if keys:
                self.set_current(keys[0])


class WorkspaceTabs(QWidget):
    """四标签内容栈：TabBar + QStackedWidget，页面按需构造。

    对外接口：``set_current(int|str)`` / ``changed`` 信号 / ``set_free_mode(bool)``
    / ``switch_to(name)``。``fault_factory(name, where) -> QWidget`` 由主窗口注入
    （即 _fault_page），保证任一页构造异常都被隔离开。
    """

    changed = Signal(str)

    def __init__(self, ctx, fault_factory, mode: str = "light", parent=None):
        super().__init__(parent)
        self.setObjectName("WorkspaceTabs")
        self._ctx = ctx
        self._fault_factory = fault_factory
        self._mode = "dark" if str(mode).lower() == "dark" else "light"
        self._built: dict[str, QWidget] = {}
        self._hosts: dict[str, QWidget] = {}

        self._bar = WorkspaceTabBar(TAB_DEFS, mode=self._mode)
        self._bar.changed.connect(self._on_bar_changed)
        self._stack = QStackedWidget()
        self._stack.setObjectName("WorkspaceStack")
        for key, label in TAB_DEFS:
            host = QWidget()
            host.setObjectName("WorkspaceTabHost")
            self._stack.addWidget(host)
            self._hosts[key] = host

        lay = QVBoxLayout(self)
        lay.setObjectName("WorkspaceLayout")
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._bar)
        lay.addWidget(self._stack, 1)

        # 首屏先把短视频解析挂上（截图要看到真实页面，不是占位 host）
        first = self._bar.current_key()
        if first:
            self._mount(first)

    # ---- 页面构造（transit import 在本模块顶部） ------------------------
    def _safe_page(self, name: str, cls) -> QWidget:
        """构造业务页；异常走主窗口 _fault_page，单页炸不拖垮窗口。"""
        try:
            return cls(self._ctx)
        except Exception as exc:                                # noqa: BLE001
            _log_fault(name, exc)
            try:
                return self._fault_factory(name, "标签页构造")
            except Exception:                                   # noqa: BLE001
                lab = QLabel(f"「{name}」这一页暂时打不开")
                lab.setWordWrap(True)
                return lab

    def _make_pair(self, key: str, left, right) -> QWidget:
        """带 Segmented 子切换的双页容器（短视频 / 短剧两标签用）。"""
        root = QWidget()
        root.setObjectName("WorkspacePair")
        v = QVBoxLayout(root)
        v.setContentsMargins(16, 12, 16, 16)
        v.setSpacing(12)

        if key == TAB_SHORT_VIDEO:
            opts = [("视频下载", "download"), ("视频号解析", "channels")]
        else:
            opts = [("短剧成片", "clip"), ("短剧解析", "parse")]
        seg = Segmented(opts, mode=self._mode)
        v.addWidget(seg)

        inner = QStackedWidget()
        inner.setObjectName("WorkspacePairStack")
        w_left = self._safe_page(opts[0][0], left)
        w_right = self._safe_page(opts[1][0], right)
        inner.addWidget(w_left)
        inner.addWidget(w_right)
        connect_guarded(
            seg.changed,
            lambda k, *_, s=inner, opts=opts: s.setCurrentIndex(
                1 if k == opts[1][1] else 0),
            on_error=lambda msg: None,
            label=f"标签[{key}]子页切换")
        v.addWidget(inner, 1)
        return root

    def _build_tab(self, key: str) -> QWidget:
        if key == TAB_SHORT_VIDEO:
            return self._make_pair(key, VideoDownloadPage, WechatChannelsPage)
        if key == TAB_DRAMA:
            return self._make_pair(key, DramaPage, DramaParsePage)
        if key == TAB_LIVE:
            return self._safe_page("直播录制监控", LivePage)
        if key == TAB_TRANSCRIBE:
            return self._safe_page("本地转文本", TranscribePage)
        return QLabel("未知标签")

    def _mount(self, key: str) -> None:
        """第一次切到该标签时才构造页面，之后复用。"""
        if not key or not self._bar.is_visible_key(key):
            return
        if key not in self._built:
            self._built[key] = self._build_tab(key)
        page = self._built[key]
        host = self._hosts[key]
        lay = host.layout()
        if lay is None:
            lay = QVBoxLayout(host)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(0)
        if lay.count() == 0 or lay.itemAt(0).widget() is not page:
            while lay.count():
                item = lay.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.setParent(None)
            lay.addWidget(page)
        self._stack.setCurrentWidget(host)

    # ---- 对外接口 -------------------------------------------------------
    def _on_bar_changed(self, key: str) -> None:
        """标签条被点：挂载对应页面并把信号转发出去（信号只发一次）。"""
        self._mount(key)
        self.changed.emit(key)

    def _normalize(self, target) -> str | None:
        if isinstance(target, int):
            keys = self._bar.visible_keys()
            return keys[target] if 0 <= target < len(keys) else None
        name = str(target or "")
        if name in self._bar.visible_keys():
            return name
        return NAME_TO_TAB.get(name)

    def set_current(self, target) -> None:
        """切到标签（int 可见序号 / str 标签键或页面名），发 changed。"""
        key = self._normalize(target)
        if key is None:
            return
        changed = key != self._bar.current_key()
        self._bar.set_current(key)
        self._mount(key)
        if changed:
            self.changed.emit(key)

    def switch_to(self, name: str) -> bool:
        """页面名 → 标签；命中并切过去返回 True，否则 False。"""
        key = NAME_TO_TAB.get(str(name or ""))
        if key is None or not self._bar.is_visible_key(key):
            return False
        self.set_current(key)
        return True

    def set_free_mode(self, on: bool) -> None:
        self._bar.set_free_mode(on)
        key = self._bar.current_key()
        if key:
            self._mount(key)

    def apply_theme(self, mode: str) -> None:
        """主题切换：重刷标签条与已构造页面的自绘组件。"""
        self._mode = "dark" if str(mode).lower() == "dark" else "light"
        self._bar.apply_theme(self._mode)
        from gui_qt.widgets import kit
        for page in self._built.values():
            apply = getattr(page, "apply_theme", None)
            if callable(apply):
                try:
                    apply(self._mode)
                except Exception:                               # noqa: BLE001
                    pass
            for seg in page.findChildren(Segmented):
                seg.apply_theme(self._mode)
            for cls in (kit.Segmented, kit.ChoiceChips, kit.IconToggle,
                        kit.DisclosurePanel, kit.NodeTimeline, kit.MetricBoard):
                for w in page.findChildren(cls):
                    try:
                        w.apply_theme(self._mode)
                    except Exception:                           # noqa: BLE001
                        pass

    def current_key(self) -> str:
        return self._bar.current_key()

    def tab_bar(self) -> WorkspaceTabBar:
        return self._bar
