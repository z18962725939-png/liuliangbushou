"""状态桥接与动作接线：把新窗口的控件接到 headless DramaPage 上。

设计要点（Deep Module）
----------------------
`DramaPage` 是本窗口的业务控制器，构造后不 show。它的方法读的是
`self.status / self.log / self.script_progress / self.work_status`，以及
一整套同名的参数控件（script_edit / ai_engine_box / dur_box / ...）。
如果新窗口另建一套参数，就会和原页出现「两套配置漂移」。

所以桥接是**双向共用一套控件**：
  1. 新窗口按晨星骨架建控件，属性名与 DramaPage 保持同名同类型；
  2. `bridge_engine()` 遍历引擎已有的 QWidget 属性，凡窗口有同名控件
     就覆盖过去 —— 引擎方法的反馈直接落到新窗口，参数也只此一份；
  3. 引擎独有的控件保持原样（headless，不显示，也不被回收），
     这样 `_launch_script_task` / `_set_operational` 之类方法访问任何
     `self.xxx` 都不会 AttributeError。

动作接线统一走 `action_slot()` + `_base.connect_guarded`：槽里抛异常
由工程既有守卫兜住并写日志，绝不出现「点了没反应」的空壳按钮。
"""
from __future__ import annotations

from PySide6.QtWidgets import QWidget

from gui_qt.pages._base import connect_guarded


def _assign_shared(engine, window, names) -> int:
    """把 window 的同名属性覆盖到 engine 上（只动 engine 已有的属性）。

    纯赋值、不依赖 Qt 对象是否构造过，便于脚本式单测直接验证桥接语义。
    返回实际覆盖条数。
    """
    n = 0
    for name in names:
        if not hasattr(engine, name) or not hasattr(window, name):
            continue
        setattr(engine, name, getattr(window, name))
        n += 1
    return n


def bridge_engine(window, engine) -> int:
    """把新窗口控件赋给 headless 引擎的同名属性，返回覆盖条数。

    只认 `QWidget` 实例：字符串 / 字典 / 锁 / 状态位等业务字段一律不碰，
    避免把 `_script_lock`、`_flow` 这类内部状态误覆盖。
    """
    names = [name for name, value in vars(engine).items()
             if isinstance(value, QWidget)]
    return _assign_shared(engine, window, names)


def action_slot(engine, method: str, arg=None):
    """返回一个调用引擎真实方法的槽。arg 为 None 时零参调用。"""
    if arg is None:
        return lambda *_a: getattr(engine, method)()
    return lambda *_a: getattr(engine, method)(arg)


def connect_action(button, engine, method: str, arg=None, *,
                   label: str = "", on_error=None):
    """业务按钮接线：一律 connect_guarded，异常统一回写引擎状态栏。"""
    err = on_error if on_error is not None else \
        (lambda msg: engine._report_error(msg))
    connect_guarded(button.clicked, action_slot(engine, method, arg),
                    on_error=err, label=label or method)
    return button


def connect_studio(button, window, name: str, *, label: str = ""):
    """窗口层组合动作的接线（内部仍调用引擎真实方法 / 既有视图类）。"""
    connect_guarded(button.clicked, lambda *_a: getattr(window, name)(),
                    on_error=lambda msg: window.engine._report_error(msg),
                    label=label or name)
    return button
