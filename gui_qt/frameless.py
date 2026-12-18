# -*- coding: utf-8 -*-
"""无边框自绘窗口内核（拖动 / 双击最大化 / 八向缩放 / Win11 圆角 / HiDPI 降级）。

★ 为什么单独一个模块
  `titlebar.py` 选择「系统标题栏跟随主题」，它的注释说明了不做自绘的理由：
  拖动、双击最大化、边缘缩放、贴靠分屏、Win11 圆角阴影、多屏 DPI 都要补。
  用户现在明确要求自绘，所以这里把这些能力集中成一个深模块：宿主只需
  `class MainWindow(FramelessWindowMixin, QMainWindow)` 并在 __init__ 里
  调一次 `init_frameless()` / `set_drag_widget(title_bar)`，其余复杂度都藏在
  本模块内。本模块不 import 任何业务模块，与 `titlebar.py` 共存、互不破坏。

★ 主路径与回退
  Windows：nativeEvent 拦截 WM_NCHITTEST，直接把八条边返回成 HT* 代码，
  把标题栏返回成 HTCAPTION —— 拖动、Aero Snap 贴靠、双击最大化、缩放全部
  由系统原生完成，这是最完整也最省代码的路径。
  非 Windows / 消息不可用：eventFilter + mousePress/Move/Release 手写拖动与
  八向缩放，startSystemMove() 可用时优先交给平台。

★ 兜底纪律
  任何 ctypes / DWM / winId / 平台差异异常一律 try/except 静默降级，返回
  False 或直接放行给 super()，绝不因为外壳装饰把主窗口拖崩。非 Windows
  全部安全降级，DWM 相关调用直接跳过。

★ 常量出处（独立真值）
  HT_* 来自 winuser.h 的 WM_NCHITTEST 返回值；DWMWA_* / DWMWCP_* /
  DWM_SYSTEMBACKDROP_TYPE 来自微软 dwmapi.h 文档
  （https://learn.microsoft.com/en-us/windows/win32/api/dwmapi/ne-dwmapi-dwmwindowattribute）。
  DWMWA_WINDOW_CORNER_PREFERENCE=33、DWMWCP_ROUND=2，Win11 Build 22000+；
  DWMWA_SYSTEMBACKDROP_TYPE=38（Mica 材质，供云母模块复用，本模块不施加）；
  DWMWA_USE_HOSTBACKDROPBRUSH=17 为 host backdrop / elevation 相关属性。

★ 函数体内 import（后续登记 PyInstaller hiddenimports 用）
  `ctypes`、`ctypes.wintypes` —— 仅在 nativeEvent / set_corner_preference /
  apply_frameless_theme 内部按需导入，非 Windows 不会触发。
  其余依赖（sys、PySide6.QtCore、PySide6.QtWidgets）在模块顶层导入。

用法示例（宿主 QMainWindow.__init__）：

    class MainWindow(FramelessWindowMixin, QMainWindow):
        def __init__(self, ctx):
            super().__init__()
            self.init_frameless()
            title = TitleBarWidget(self)        # 自绘标题栏，按钮放这里
            self.setCentralWidget(...)
            self.set_drag_widget(title)         # 只有标题栏可拖，内容区不拖
            title.min_btn.clicked.connect(self.minimize_window)
            title.max_btn.clicked.connect(self.toggle_maximize)
            title.close_btn.clicked.connect(self.close_window)
            # show() 之后自动施加 Win11 圆角；主题变化时可显式调用：
            # self.apply_frameless_theme("dark")
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSlider,
    QApplication,
    QComboBox,
    QLineEdit,
    QMainWindow,
    QTextEdit,
    QWidget,
)

# ---- WM_NCHITTEST 返回值（winuser.h）----
_HTNOWHERE = 0
_HTCLIENT = 1
_HTCAPTION = 2
_HTLEFT = 10
_HTRIGHT = 11
_HTTOP = 12
_HTTOPLEFT = 13
_HTTOPRIGHT = 14
_HTBOTTOM = 15
_HTBOTTOMLEFT = 16
_HTBOTTOMRIGHT = 17
_WM_NCHITTEST = 0x0084

# ---- DWM 属性号（dwmapi.h / 微软文档）----
_DWMWA_USE_HOSTBACKDROPBRUSH = 17            # host backdrop / elevation
_DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWA_BORDER_COLOR = 34
_DWMWA_CAPTION_COLOR = 35
_DWMWA_TEXT_COLOR = 36
_DWMWA_SYSTEMBACKDROP_TYPE = 38              # Mica / Acrylic 材质，云母模块复用

# DWM_WINDOW_CORNER_PREFERENCE
_DWMWCP_DEFAULT = 0
_DWMWCP_DONOTROUND = 1
_DWMWCP_ROUND = 2
_DWMWCP_ROUNDSMALL = 3

# DWM_SYSTEMBACKDROP_TYPE（本模块只定义，不施加）
_DWMSBT_NONE = 1
_DWMSBT_MAINWINDOW = 2                       # Mica
_DWMSBT_TRANSIENTWINDOW = 3                  # Acrylic
_DWMSBT_TABBEDWINDOW = 4                     # Mica Alt

_DRAG_OBJECT_NAMES = frozenset({"titlebar", "dragbar", "v3title"})  # objectName 兜底识别（v3Title 为工程 TitleBar 实名）
# 顶栏窗口按钮：即使落在标题栏矩形内也不能被判为拖动区，否则 Windows 的
# HTCAPTION 会把按钮点击吞掉。名字由 TitleBar(drag_handle) 约定。
_WINDOW_BUTTON_NAMES = frozenset({"winbtnmin", "winbtnmax", "winbtnclose"})
_EDGE_MARGIN_PX = 6                          # 逻辑像素；HiDPI 下乘 devicePixelRatioF()

# 任务栏 / 窗口类型（winuser.h）。真机 P0：Frameless 窗口首次 show 时若
# EXSTYLE=0（无 WS_EX_APPWINDOW，也无 WS_EX_TOOLWINDOW），Win10 会把它当
# 工具窗处理并带 WS_MINIMIZE 显示 —— 用户看到的就是「双击后卡死」。
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_APPWINDOW = 0x00040000
_GWL_EXSTYLE = -20
# SetWindowPos：只触发非客户区/样式刷新，不动位置、尺寸、Z 序、激活态。
_SWP_FRAME_REFRESH = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020
# 首屏后兜底检查点（毫秒）：竞争是「先正常后被异步最小化」，必须查到最后一点。
_FM_ICONIC_CHECK_DELAYS = (300, 800, 1500)
_MOUSE_EVENT_TYPES = frozenset({
    QEvent.MouseButtonPress,
    QEvent.MouseButtonDblClick,
    QEvent.MouseMove,
    QEvent.MouseButtonRelease,
})
_INTERACTIVE_TYPES = (QAbstractButton, QAbstractSlider, QLineEdit, QTextEdit, QComboBox)


def _as_point(value) -> tuple[int, int] | None:
    """把 QPoint / (x, y) 统一成整数二元组；失败返回 None。"""
    try:
        return int(value.x()), int(value.y())
    except Exception:
        pass
    try:
        return int(value[0]), int(value[1])
    except Exception:
        return None


def _as_size(value) -> tuple[int, int] | None:
    """把 QSize / (w, h) 统一成整数二元组；失败返回 None。"""
    try:
        return int(value.width()), int(value.height())
    except Exception:
        pass
    try:
        return int(value[0]), int(value[1])
    except Exception:
        return None


def _taskbar_exstyle(current: int) -> int:
    """纯函数：保留原有扩展样式位，置 WS_EX_APPWINDOW、清 WS_EX_TOOLWINDOW。

    独立真值来自 winuser.h：APPWINDOW=0x00040000，TOOLWINDOW=0x00000080。
    """
    try:
        value = int(current)
    except Exception:
        value = 0
    return (value | _WS_EX_APPWINDOW) & ~_WS_EX_TOOLWINDOW


def _edge_from_pos(pos, size, margin: float = _EDGE_MARGIN_PX) -> int:
    """纯函数：把局部坐标判成八向缩放代码之一，中心返回 HTCLIENT。

    参数 pos/size 既接受 QPoint/QSize 也接受二元组，便于脱离 Qt 单测。
    先判角落再判单边，否则左上角会先被当成左边。距离用 >= / < 与 margin
    比较，margin 外的点一律客户区，避免标题栏按钮误触发缩放。
    """
    point = _as_point(pos)
    dims = _as_size(size)
    if point is None or dims is None:
        return _HTCLIENT
    width, height = dims
    if width <= 0 or height <= 0:
        return _HTCLIENT
    try:
        edge = max(0.0, float(margin))
    except Exception:
        return _HTCLIENT
    x, y = point
    left = x < edge
    right = x >= width - edge
    top = y < edge
    bottom = y >= height - edge
    if top and left:
        return _HTTOPLEFT
    if top and right:
        return _HTTOPRIGHT
    if bottom and left:
        return _HTBOTTOMLEFT
    if bottom and right:
        return _HTBOTTOMRIGHT
    if left:
        return _HTLEFT
    if right:
        return _HTRIGHT
    if top:
        return _HTTOP
    if bottom:
        return _HTBOTTOM
    return _HTCLIENT


class FramelessWindowMixin:
    """无边框窗口内核 mixin；必须放在 QMainWindow 之前多重继承。

    公共 seam（宿主与测试只依赖这些）：
      init_frameless()              设置窗口标志（不装应用级事件过滤器）
      set_drag_widget(widget)       注册可拖动标题栏
      is_drag_area(pos)             局部坐标是否落在拖动区
      minimize_window/toggle_maximize/close_window/is_maximized
      set_corner_preference(pref)   Win11 圆角；非 Win11 静默 False
      apply_frameless_theme(mode)   圆角 + 深色边框；非 Win11 静默 False

    宿主自己的 setMinimumSize / sizeHint 不受影响，本 mixin 不覆盖它们。
    """

    def init_frameless(self) -> bool:
        """启用无边框并保留 Windows 原生阴影所需标志。

        保留 WindowSystemMenuHint / WindowMinMaxButtonsHint：它们在 Windows
        上映射到 WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX，DWM 据此继续
        绘制原生阴影；只加 FramelessWindowHint 去掉系统标题栏，客户区完全自绘。
        必须在宿主 __init__ 的 super().__init__() 之后调用（示例见模块 docstring）。

        返回是否成功设置标志；任何异常静默 False。
        """
        try:
            # 显式钉死主窗口类型位：清掉 Tool/Popup/SplashScreen 等类型位，
            # 防止无边框窗口被系统当成工具窗（EXSTYLE=0 + 首次 show 最小化）。
            flags = (self.windowFlags() & ~Qt.WindowType_Mask) | Qt.Window
            self.setWindowFlags(
                flags
                | Qt.FramelessWindowHint
                | Qt.WindowSystemMenuHint
                | Qt.WindowMinMaxButtonsHint
            )
        except Exception:
            return False
        if not hasattr(self, "_fm_drag_widget"):
            self._fm_drag_widget = None
        self._fm_dragging = False
        self._fm_resizing = _HTCLIENT
        self._fm_drag_offset_phys = QPoint(0, 0)
        self._fm_resize_origin_phys = QPoint(0, 0)
        self._fm_resize_origin_geom = QRect()
        self._fm_corner_pending = True
        self._fm_first_show_pending = True   # 只在首次 show 纠正异常最小化态
        self._fm_startup_guard_active = True # 用户主动最小化/托盘 hide 后置 False
        self._fm_hit_dirty = True             # 命中矩形缓存脏标记（惰性重建）
        self._fm_drag_rects: tuple[QRect, ...] = ()
        self._fm_button_rects: tuple[QRect, ...] = ()
        # 绝不把窗口自己装成 QApplication 的全局事件过滤器：QApplication 活得
        # 比窗口久，门禁那种「构造多个 MainWindow 后不显式销毁」的场景下，
        # 解释器 teardown 会留下悬空 Python 过滤器 → SIGSEGV（brand 门禁 139）。
        # 子控件事件由 set_drag_widget() 在标题栏 widget 上装的过滤器覆盖，
        # 其余交给 mixin 自身的 mousePress/Move/Release/nativeEvent。
        return True

    # ---------- 注册与命中判定 ----------
    def set_drag_widget(self, widget: QWidget | None) -> None:
        """注册标题栏 QWidget；只有它（及其按 objectName 识别的同伴）可拖。

        参数可以是 None（清空注册）。只在这个标题栏 widget 上装事件过滤器
        ——过滤器与窗口同生命周期，绝不挂到 QApplication 上，避免 teardown
        悬空指针。标题栏之外的边缘按下由 mixin 的 mouse/nativeEvent 处理。
        """
        self._fm_drag_widget = widget
        self._fm_hit_dirty = True            # 注册变化 → 矩形缓存失效
        if widget is None:
            return
        try:
            widget.installEventFilter(self)
        except Exception:
            pass

    def _fm_ensure_hit_cache(self) -> None:
        """惰性重建命中矩形（窗口局部坐标），脏标记避免 resize 风暴里反复算。

        生产路径已注册 TitleBar：只扫这一棵小子树（几枚按钮），**不遍历主窗口**
        2323 个控件；只有未注册时的 objectName 兜底才做一次全树扫描。
        字符串规范化也不在热路径里。
        """
        if not getattr(self, "_fm_hit_dirty", True):
            return
        drag_widgets: list[QWidget] = []
        registered = getattr(self, "_fm_drag_widget", None)
        if registered is not None:
            drag_widgets.append(registered)
        else:
            try:
                for child in self.findChildren(QWidget):
                    name = (child.objectName() or "").lower().replace("_", "").replace("-", "")
                    if name in _DRAG_OBJECT_NAMES:
                        drag_widgets.append(child)
            except Exception:
                pass
        drag_rects: list[QRect] = []
        button_rects: list[QRect] = []
        for widget in drag_widgets:
            try:
                drag_rects.append(QRect(widget.mapTo(self, QPoint(0, 0)), widget.size()))
            except Exception:
                pass
            # 只在这棵小子树里找按钮：WinBtn* 与搜索/详情按钮都在此排除。
            try:
                buttons = list(widget.findChildren(QAbstractButton))
                if isinstance(widget, QAbstractButton):
                    buttons.append(widget)
                for btn in buttons:
                    button_rects.append(QRect(btn.mapTo(self, QPoint(0, 0)), btn.size()))
            except Exception:
                pass
        self._fm_drag_rects = tuple(drag_rects)
        self._fm_button_rects = tuple(button_rects)
        self._fm_hit_dirty = False

    def is_drag_area(self, pos) -> bool:
        """O(1) 矩形判定：局部点是否落在标题栏拖动区；内容区与按钮 False。

        WM_NCHITTEST / MouseMove 每次都调这里，所以只做缓存矩形的 contains，
        绝不 findChildren / objectName 字符串处理。
        """
        point = _as_point(pos)
        if point is None:
            return False
        try:
            self._fm_ensure_hit_cache()
        except Exception:
            return False
        x, y = point
        for rect in self._fm_button_rects:       # 按钮优先，保住点击
            if rect.contains(x, y):
                return False
        for rect in self._fm_drag_rects:
            if rect.contains(x, y):
                return True
        return False

    # ---------- 坐标 / DPI ----------
    def _device_ratio(self) -> float:
        try:
            ratio = float(self.devicePixelRatioF())
            return ratio if ratio > 0 else 1.0
        except Exception:
            return 1.0

    @staticmethod
    def _fm_event_point(event) -> QPoint:
        try:
            p = event.position()
            return QPoint(int(p.x()), int(p.y()))
        except Exception:
            try:
                p = event.pos()
                return QPoint(int(p.x()), int(p.y()))
            except Exception:
                return QPoint(0, 0)

    @staticmethod
    def _fm_global_point(event) -> QPoint:
        try:
            p = event.globalPosition()
            return QPoint(int(p.x()), int(p.y()))
        except Exception:
            try:
                p = event.globalPos()
                return QPoint(int(p.x()), int(p.y()))
            except Exception:
                return QPoint(0, 0)

    def _fm_to_window_pos(self, obj, event) -> QPoint:
        """把子控件收到的鼠标坐标换算成顶层窗口局部坐标。"""
        local = self._fm_event_point(event)
        try:
            if obj is not self:
                return obj.mapTo(self, local)
        except Exception:
            pass
        return local

    @staticmethod
    def _fm_interactive(obj) -> bool:
        """按钮 / 输入框等交互控件优先收点击，不被拖动吞掉。"""
        try:
            node = obj
            while node is not None:
                if isinstance(node, _INTERACTIVE_TYPES):
                    return True
                node = node.parent()
        except Exception:
            return True                      # 判断不了就保守放行给子控件
        return False

    def _fm_edge_code(self, local: QPoint) -> int:
        """局部坐标判八向：全程物理像素，HiDPI 用 devicePixelRatioF 换算。

        逻辑坐标与 size 都乘当前 dpr，margin 也乘 dpr —— 任意 DPI 下抓手
        宽度都是约 6 逻辑像素；dpr 每次事件现取，跨屏不沿用旧屏比例。
        """
        ratio = self._device_ratio()
        pos_phys = (int(round(local.x() * ratio)), int(round(local.y() * ratio)))
        size_phys = (int(round(self.width() * ratio)), int(round(self.height() * ratio)))
        return _edge_from_pos(pos_phys, size_phys, _EDGE_MARGIN_PX * ratio)

    # ---------- 拖动 / 缩放手势 ----------
    def _fm_begin_drag(self, event, local: QPoint) -> bool:
        if not self.is_drag_area(local):
            return False
        try:
            handle = self.windowHandle()
            if handle is not None and hasattr(handle, "startSystemMove"):
                if bool(handle.startSystemMove()):
                    self._fm_dragging = False     # 平台原生接管，无需手写 move
                    return True
        except Exception:
            pass
        try:
            ratio = self._device_ratio()
            origin = self.mapToGlobal(QPoint(0, 0))
            global_pos = self._fm_global_point(event)
            self._fm_drag_offset_phys = QPoint(
                int(round((global_pos.x() - origin.x()) * ratio)),
                int(round((global_pos.y() - origin.y()) * ratio)),
            )
            self._fm_dragging = True
            return True
        except Exception:
            self._fm_dragging = False
            return False

    def _fm_begin_resize(self, event, local: QPoint) -> bool:
        edge = self._fm_edge_code(local)
        if edge == _HTCLIENT:
            return False
        try:
            ratio = self._device_ratio()
            global_pos = self._fm_global_point(event)
            self._fm_resize_origin_phys = QPoint(
                int(round(global_pos.x() * ratio)),
                int(round(global_pos.y() * ratio)),
            )
            self._fm_resize_origin_geom = QRect(self.geometry())
            self._fm_resizing = edge
            return True
        except Exception:
            self._fm_resizing = _HTCLIENT
            return False

    def _fm_apply_gesture(self, event) -> bool:
        """返回 True 表示本次 mouse move 已被消费。"""
        try:
            ratio = self._device_ratio()
            global_pos = self._fm_global_point(event)
            phys = QPoint(
                int(round(global_pos.x() * ratio)),
                int(round(global_pos.y() * ratio)),
            )
            if self._fm_dragging:
                dx = (phys.x() - self._fm_drag_offset_phys.x()) / ratio
                dy = (phys.y() - self._fm_drag_offset_phys.y()) / ratio
                self.move(int(round(dx)), int(round(dy)))
                return True
            edge = self._fm_resizing
            if edge == _HTCLIENT:
                return False
            dx = (phys.x() - self._fm_resize_origin_phys.x()) / ratio
            dy = (phys.y() - self._fm_resize_origin_phys.y()) / ratio
            base = self._fm_resize_origin_geom
            rect = QRect(base)
            if edge in (_HTLEFT, _HTTOPLEFT, _HTBOTTOMLEFT):
                rect.setLeft(base.left() + int(round(dx)))
            if edge in (_HTRIGHT, _HTTOPRIGHT, _HTBOTTOMRIGHT):
                rect.setRight(base.right() + int(round(dx)))
            if edge in (_HTTOP, _HTTOPLEFT, _HTTOPRIGHT):
                rect.setTop(base.top() + int(round(dy)))
            if edge in (_HTBOTTOM, _HTBOTTOMLEFT, _HTBOTTOMRIGHT):
                rect.setBottom(base.bottom() + int(round(dy)))
            self.setGeometry(rect)              # 宿主 setMinimumSize 仍生效
            return True
        except Exception:
            return False

    def _fm_end_gesture(self) -> None:
        self._fm_dragging = False
        self._fm_resizing = _HTCLIENT

    def _fm_edge_cursor(self, local: QPoint) -> None:
        """非 Windows 边缘反馈：鼠标形状跟随八向代码。"""
        try:
            edge = self._fm_edge_code(local)
            shape = {
                _HTLEFT: Qt.SizeHorCursor, _HTRIGHT: Qt.SizeHorCursor,
                _HTTOP: Qt.SizeVerCursor, _HTBOTTOM: Qt.SizeVerCursor,
                _HTTOPLEFT: Qt.SizeFDiagCursor, _HTBOTTOMRIGHT: Qt.SizeFDiagCursor,
                _HTTOPRIGHT: Qt.SizeBDiagCursor, _HTBOTTOMLEFT: Qt.SizeBDiagCursor,
            }.get(edge, Qt.ArrowCursor)
            self.setCursor(shape)
        except Exception:
            pass

    # ---------- Qt 事件钩子 ----------
    def mousePressEvent(self, event) -> None:
        try:
            if event.button() == Qt.LeftButton:
                local = self._fm_to_window_pos(self, event)
                if self._fm_begin_drag(event, local) or self._fm_begin_resize(event, local):
                    event.accept()
                    return
        except Exception:
            pass
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        try:
            if self._fm_dragging or self._fm_resizing != _HTCLIENT:
                if self._fm_apply_gesture(event):
                    event.accept()
                    return
            self._fm_edge_cursor(self._fm_to_window_pos(self, event))
        except Exception:
            pass
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        try:
            if self._fm_dragging or self._fm_resizing != _HTCLIENT:
                self._fm_end_gesture()
                event.accept()                  # 手势结束，子控件不吃这次 click
                return
        except Exception:
            pass
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        try:
            if event.button() == Qt.LeftButton and self.is_drag_area(
                self._fm_to_window_pos(self, event)
            ):
                self.toggle_maximize()
                event.accept()
                return
        except Exception:
            pass
        super().mouseDoubleClickEvent(event)

    def eventFilter(self, obj, event):
        """标题栏 widget 上的局部过滤器；非本窗口一律放行（绝不挂 QApplication）。"""
        try:
            # 标题栏自身几何/子按钮变化 → 命中矩形缓存失效（只置 bool）。
            watched = getattr(self, "_fm_drag_widget", None)
            if obj is watched and event.type() in (
                QEvent.Resize, QEvent.ChildAdded, QEvent.ChildRemoved
            ):
                self._fm_hit_dirty = True
        except Exception:
            pass
        try:
            if isinstance(obj, QWidget) and obj.window() is self and event.type() in _MOUSE_EVENT_TYPES:
                local = self._fm_to_window_pos(obj, event)
                if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                    if not self._fm_interactive(obj):
                        if self._fm_begin_drag(event, local) or self._fm_begin_resize(event, local):
                            return True
                elif event.type() == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
                    if not self._fm_interactive(obj) and self.is_drag_area(local):
                        self.toggle_maximize()
                        return True
                elif event.type() == QEvent.MouseMove:
                    if self._fm_dragging or self._fm_resizing != _HTCLIENT:
                        self._fm_apply_gesture(event)
                        return True
                    self._fm_edge_cursor(local)
                elif event.type() == QEvent.MouseButtonRelease:
                    if self._fm_dragging or self._fm_resizing != _HTCLIENT:
                        self._fm_end_gesture()
                        return True
        except Exception:
            pass
        return super().eventFilter(obj, event)

    def childEvent(self, event) -> None:
        """窗口直接子控件增删（如运行时加按钮）只置脏标记，不遍历。"""
        super().childEvent(event)
        try:
            if event.type() in (QEvent.ChildAdded, QEvent.ChildRemoved):
                self._fm_hit_dirty = True
        except Exception:
            pass

    def resizeEvent(self, event) -> None:
        """窗口缩放只置脏标记，真正重建留给下一次命中判定（惰性、抗 resize 风暴）。"""
        super().resizeEvent(event)
        try:
            self._fm_hit_dirty = True
        except Exception:
            pass

    def nativeEvent(self, eventType, message):
        """Windows：WM_NCHITTEST 交给系统，八向缩放 + 贴靠 + 拖动全原生。"""
        if sys.platform != "win32":
            return super().nativeEvent(eventType, message)
        try:
            if "generic_MSG" not in bytes(eventType).decode("ascii", "ignore"):
                return super().nativeEvent(eventType, message)

            import ctypes
            from ctypes import wintypes

            class _MSG(ctypes.Structure):
                _fields_ = [
                    ("hwnd", wintypes.HWND),
                    ("message", wintypes.UINT),
                    ("wParam", wintypes.WPARAM),
                    ("lParam", wintypes.LPARAM),
                    ("time", wintypes.DWORD),
                    ("pt", wintypes.POINT),
                    ("lPrivate", wintypes.DWORD),
                ]

            try:
                msg = ctypes.cast(int(message), ctypes.POINTER(_MSG)).contents
            except Exception:
                msg = ctypes.cast(message, ctypes.POINTER(_MSG)).contents
            if int(msg.message) != _WM_NCHITTEST:
                return super().nativeEvent(eventType, message)

            bits = int(msg.lParam) & 0xFFFFFFFF
            x, y = bits & 0xFFFF, (bits >> 16) & 0xFFFF
            if x >= 0x8000:
                x -= 0x10000                    # 负坐标：多屏左侧显示器
            if y >= 0x8000:
                y -= 0x10000
            ratio = self._device_ratio()        # 物理坐标 -> 逻辑坐标
            origin = self.mapToGlobal(QPoint(0, 0))
            local = QPoint(
                int(round(x / ratio - origin.x())),
                int(round(y / ratio - origin.y())),
            )
            if not self.rect().contains(local):
                return super().nativeEvent(eventType, message)
            edge = self._fm_edge_code(local)
            if edge != _HTCLIENT:
                return True, edge
            if self.is_drag_area(local):
                return True, _HTCAPTION          # 原生拖动 / Snap / 双击最大化
            return False, _HTNOWHERE             # 交回客户区，子控件正常收事件
        except Exception:
            return super().nativeEvent(eventType, message)

    def _fm_ensure_taskbar_style(self) -> bool:
        """Windows：补 WS_EX_APPWINDOW、清 WS_EX_TOOLWINDOW，并读回验证。

        必须在 show 之后调用（此时 winId 才是真实 HWND）。工具窗样式会让
        窗口不进任务栏、首屏被最小化；DWM 可能随后抹掉 WINDOWEDGE，这里
        不去争那个位，只保任务栏语义。任何异常静默 False。
        """
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            from ctypes import wintypes

            hwnd = int(self.winId())
            if not hwnd:
                return False
            user32 = ctypes.windll.user32
            get_fn = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
            set_fn = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
            long_ptr = ctypes.c_ssize_t
            get_fn.restype = long_ptr
            get_fn.argtypes = [wintypes.HWND, ctypes.c_int]
            set_fn.restype = long_ptr
            set_fn.argtypes = [wintypes.HWND, ctypes.c_int, long_ptr]
            current = int(get_fn(wintypes.HWND(hwnd), _GWL_EXSTYLE))
            desired = _taskbar_exstyle(current)
            if desired != current:
                set_fn(wintypes.HWND(hwnd), _GWL_EXSTYLE, long_ptr(desired))
                # 只改 GWL_EXSTYLE 不会通知 Explorer 刷新任务栏按钮，
                # 补一次 SWP_FRAMECHANGED（不动位置尺寸）让样式真正生效。
                try:
                    user32.SetWindowPos(
                        wintypes.HWND(hwnd), None, 0, 0, 0, 0, _SWP_FRAME_REFRESH)
                except Exception:
                    pass
            readback = int(get_fn(wintypes.HWND(hwnd), _GWL_EXSTYLE))
            return bool(readback & _WS_EX_APPWINDOW) and not bool(readback & _WS_EX_TOOLWINDOW)
        except Exception:
            return False

    def _fm_is_iconic_native(self) -> bool | None:
        """Windows 原生 IsIconic；非 Windows / 句柄无效 / 异常返回 None。

        打包态实测 Qt.isMinimized() 假阴（False）而原生 IsIconic=1，
        所以首屏纠正必须以此为准，Qt 只作补充/非 Windows 回退。
        """
        if sys.platform != "win32":
            return None
        try:
            import ctypes
            from ctypes import wintypes

            hwnd = int(self.winId())
            if not hwnd:
                return None
            # 不改 WinDLL 共享函数的 argtypes/restype，避免影响其它模块。
            return bool(ctypes.windll.user32.IsIconic(wintypes.HWND(hwnd)))
        except Exception:
            return None

    def _fm_window_rect_native(self) -> tuple[int, int, int, int] | None:
        """原生 GetWindowRect；用于验证窗口已离开 (-32000,-32000)。"""
        if sys.platform != "win32":
            return None
        try:
            import ctypes
            from ctypes import wintypes

            class _RECT(ctypes.Structure):
                _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                            ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

            hwnd = int(self.winId())
            if not hwnd:
                return None
            rect = _RECT()
            # 不设 argtypes：别把私有 _RECT 结构钉到共享 WinDLL 函数上，
            # 否则其它模块用自己的 RECT 调 GetWindowRect 会 ArgumentError。
            if not ctypes.windll.user32.GetWindowRect(
                    wintypes.HWND(hwnd), ctypes.byref(rect)):
                return None
            return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
        except Exception:
            return None

    def _fm_restore_native(self) -> None:
        """Windows 首选原生 ShowWindow(SW_RESTORE=9)；非 Windows 回退 showNormal。

        打包态真机实验：showNormal() + SetWindowPos(SWP_SHOWWINDOW) 都无法清除
        WS_MINIMIZE；ShowWindow(hwnd, 9) 一次就把 IsIconic 1→0、rect 回正常。
        """
        # showNormal 保留给非 Windows / 伪句柄回退（离屏、异常场景也能恢复）。
        try:
            self.showNormal()
        except Exception:
            pass
        # Windows 必须以 ShowWindow(SW_RESTORE=9) 为准：打包态实测它才是
        # 唯一能清掉 WS_MINIMIZE 的调用；showNormal / SetWindowPos 都无效。
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes

                hwnd = int(self.winId())
                if hwnd:
                    ctypes.windll.user32.ShowWindow(wintypes.HWND(hwnd), 9)  # SW_RESTORE
            except Exception:
                pass

    @staticmethod
    def _fm_offscreen_rect(rect: tuple[int, int, int, int] | None) -> bool:
        """最小化窗口的典型坐标：左上角 -32000 附近。"""
        return rect is not None and rect[0] <= -30000 and rect[1] <= -30000

    def _fm_delayed_iconic_check(self, step: int = 0) -> None:
        """首屏后的三级兜底（300/800/1500ms）。

        竞争形态是「先正常、后被异步最小化」，所以即使本次检查正常，也必须
        继续排到最后一个时间点做最终确认；最多 3 次，绝不无限循环。
        用户主动最小化 / 托盘 hide() 会把 startup guard 置 False，不再纠正。
        """
        try:
            if not getattr(self, "_fm_startup_guard_active", False):
                return
            delays = _FM_ICONIC_CHECK_DELAYS
            if step < 0 or step >= len(delays):
                return
            native = self._fm_is_iconic_native()
            qt = bool(self.isMinimized())
            iconic = qt if native is None else (native or qt)
            offscreen = self._fm_offscreen_rect(self._fm_window_rect_native())
            if iconic or offscreen:
                self._fm_restore_native()
                # 每次纠正都读回验证；仍异常再补一次。
                native2 = self._fm_is_iconic_native()
                qt2 = bool(self.isMinimized())
                still = qt2 if native2 is None else (native2 or qt2)
                if still or self._fm_offscreen_rect(self._fm_window_rect_native()):
                    self._fm_restore_native()
            if step + 1 < len(delays):                # 无条件推进到最终确认
                nxt = step + 1
                QTimer.singleShot(delays[nxt], lambda s=nxt: self._fm_delayed_iconic_check(s))
        except Exception:
            pass

    def _fm_check_first_show_iconic(self) -> None:
        """首屏自检 + 无条件启动 300/800/1500ms 三级延迟兜底。"""
        native = self._fm_is_iconic_native()
        qt = bool(self.isMinimized())
        iconic = qt if native is None else (native or qt)
        if iconic or self._fm_offscreen_rect(self._fm_window_rect_native()):
            self._fm_restore_native()
            native_still = self._fm_is_iconic_native()
            qt_still = bool(self.isMinimized())
            still = qt_still if native_still is None else (native_still or qt_still)
            if still or self._fm_offscreen_rect(self._fm_window_rect_native()):
                self._fm_restore_native()       # 二次纠正
        # 竞争可能在首屏检查之后才发生，必须排延迟序列（含最终确认）。
        self._fm_startup_guard_active = True
        try:
            QTimer.singleShot(_FM_ICONIC_CHECK_DELAYS[0],
                              lambda: self._fm_delayed_iconic_check(0))
        except Exception:
            pass

    def showEvent(self, event) -> None:
        super().showEvent(event)
        try:
            if getattr(self, "_fm_first_show_pending", False):
                self._fm_first_show_pending = False
                # 真机 P0（第三次复现）：打包态 Qt.isMinimized() 假阴，
                # 必须用原生 IsIconic + 离屏坐标判定；只纠正首次 show。
                self._fm_ensure_taskbar_style()
                self._fm_check_first_show_iconic()
        except Exception:
            pass
        try:
            if getattr(self, "_fm_corner_pending", False):
                self._fm_corner_pending = False
                self.set_corner_preference()
        except Exception:
            pass

    # ---------- 窗口按钮原语 ----------
    def minimize_window(self) -> bool:
        self._fm_startup_guard_active = False   # 用户主动最小化，兜底不再纠正
        try:
            self.showMinimized()
            return True
        except Exception:
            return False

    def hideEvent(self, event) -> None:
        """托盘 hide() 属于用户意图，关闭首屏兜底，避免把隐藏窗口拉回来。"""
        self._fm_startup_guard_active = False
        super().hideEvent(event)

    def toggle_maximize(self) -> bool:
        try:
            if self.isMaximized():
                self.showNormal()
            else:
                self.showMaximized()
            return True
        except Exception:
            return False

    def close_window(self) -> bool:
        try:
            self.close()
            return True
        except Exception:
            return False

    def is_maximized(self) -> bool:
        try:
            return bool(self.isMaximized())
        except Exception:
            return False

    # ---------- Win11 外观（静默降级）----------
    def set_corner_preference(self, preference: int = _DWMWCP_ROUND) -> bool:
        """DWMWA_WINDOW_CORNER_PREFERENCE：Win11 圆角，其它系统静默 False。

        Win10 上该属性号会返回非零 HRESULT，等同于「不是 Win11 / 不支持」，
        因此不做显式 build 判断，靠 API 返回码自然降级。
        """
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            from ctypes import wintypes

            hwnd = int(self.winId())
            if not hwnd:
                return False
            value = ctypes.c_int(int(preference))
            hr = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                wintypes.HWND(hwnd), _DWMWA_WINDOW_CORNER_PREFERENCE,
                ctypes.byref(value), ctypes.sizeof(value))
            return hr == 0
        except Exception:
            return False

    def apply_frameless_theme(self, mode: str = "dark") -> bool:
        """圆角 + 深色边框跟随主题；非 Win11 静默 False，不影响 titlebar.py。"""
        if sys.platform != "win32":
            return False
        self.set_corner_preference()
        try:
            import ctypes
            from ctypes import wintypes

            hwnd = int(self.winId())
            if not hwnd:
                return False
            value = ctypes.c_int(1 if str(mode).lower() == "dark" else 0)
            dwm = ctypes.windll.dwmapi
            hr = dwm.DwmSetWindowAttribute(
                wintypes.HWND(hwnd), _DWMWA_USE_IMMERSIVE_DARK_MODE,
                ctypes.byref(value), ctypes.sizeof(value))
            if hr != 0:
                hr = dwm.DwmSetWindowAttribute(
                    wintypes.HWND(hwnd), _DWMWA_USE_IMMERSIVE_DARK_MODE_OLD,
                    ctypes.byref(value), ctypes.sizeof(value))
            return hr == 0
        except Exception:
            return False


__all__ = ["FramelessWindowMixin", "_edge_from_pos", "_taskbar_exstyle"]
