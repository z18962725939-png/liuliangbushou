"""短剧独立工作台（点击「短剧生成」弹出的专用窗口）。

对外契约（另一 worker 按此接线，签名不得改）::

    from gui_qt.drama_studio import open_drama_studio
    open_drama_studio(main_window)          # 幂等：已存在则前置激活并返回

    class DramaStudioWindow(QDialog):
        def __init__(self, ctx, parent=None): ...

只做壳与信息架构，业务一律复用 gui_qt.pages.drama_page.DramaPage。
"""
from __future__ import annotations

from .window import DramaStudioWindow

__all__ = ["open_drama_studio", "DramaStudioWindow"]


def open_drama_studio(main_window, ctx=None) -> DramaStudioWindow:
    """幂等弹出短剧独立工作台：已存在则 raise_()/activateWindow() 后返回，
    否则构造并 show()。ctx 缺省时取 main_window.ctx。
    """
    existing = getattr(main_window, "_drama_studio", None)
    if existing is not None:
        try:
            if not existing.isVisible():
                existing.show()
            existing.raise_()
            existing.activateWindow()
            return existing
        except RuntimeError:                    # C++ 侧已销毁，按首次构造处理
            try:
                main_window._drama_studio = None
            except Exception:                  # noqa: BLE001
                pass
    context = ctx if ctx is not None else getattr(main_window, "ctx", None)
    if context is None:
        from gui_qt.pages._base import AppContext
        context = AppContext()
    win = DramaStudioWindow(context, parent=main_window)
    main_window._drama_studio = win
    win.show()
    # 入口在 _switch 里早退（不切导航态），但内容栈仍须把该页放成当前页：
    # QStackedWidget 只给 currentWidget 完整布局，隐藏页的 viewport 会缩到
    # 630px，比该页 798px 的最小宽还窄，宽度门禁会报出 168px 的假性横向
    # 滚动条。这里只动内容栈、不动导航按钮 / 面包屑，独立窗口叠在底衬之上。
    try:
        scroll = (getattr(main_window, "_scrolls", {}) or {}).get("短剧成片")
        stack = getattr(main_window, "_stack", None)
        if scroll is not None and stack is not None:
            stack.setCurrentWidget(scroll)
    except Exception:                                       # noqa: BLE001
        pass
    return win
