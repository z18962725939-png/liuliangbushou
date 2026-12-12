# -*- coding: utf-8 -*-
"""四标签工作区公共接口 TDD 回归（只走 WorkspaceTabs 公共接口）。

依据 `流量捕手1.31_编码规约_MattPocockSkills.md` §2：
  · 测试只走公共接口 set_current / switch_to / set_free_mode / changed；
  · 断言用独立真值（已知字面量），不用实现里的 NAME_TO_TAB / TAB_DEFS 重算；
  · 不 mock 内部协作者、不测私有方法、不读 _bar / _stack / _built。

本文件先用 `switch_to("音频转文本")` 暴露别名漂移（红），再在
`gui_qt/workspace/tab_shell.py` 的 NAME_TO_TAB 补最小映射（绿）。
运行：QT_QPA_PLATFORM=offscreen C:/Python310/python.exe tests/_test_workspace_tabs.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
os.environ.setdefault("TRAFFIC_NO_ANIM", "1")
os.environ["TRAFFIC_EDITION"] = "full"

from PySide6.QtWidgets import QApplication, QToolButton, QWidget  # noqa: E402

from gui_qt.pages._base import AppContext  # noqa: E402
from gui_qt.workspace.tab_shell import WorkspaceTabs  # noqa: E402

# 独立真值：来自规格里的四个标签文案，不引用实现常量。
ALL_LABELS = ("短视频解析", "短剧工作台", "直播录制监控", "本地转文本")
FREE_VISIBLE = ("短视频解析", "直播录制监控")
HIDDEN_IN_FREE = ("短剧工作台", "本地转文本")
SHORT_VIDEO_KEY = "short_video"
TRANSCRIBE_KEY = "transcribe"

PASS: list[str] = []
FAIL: list[str] = []


def chk(name: str, cond: bool, extra: str = "") -> None:
    """记录一条断言，按工程既有 _test_*.py 约定打印 ✔/✘。"""
    (PASS if cond else FAIL).append(name)
    line = f"{'✔' if cond else '✘'} {name}"
    if extra:
        line += f"  — {extra}"
    print(line)


def _fault_page(name: str, where: str) -> QWidget:
    """构造失败时的占位页：只返回空 QWidget，不碰实现内部。"""
    return QWidget()


def _visible_labels(tabs: WorkspaceTabs) -> tuple[str, ...]:
    """从公共 QWidget 树读取可见的顶层标签按钮（objectName 由规格固定为 TabButton）。"""
    labels: list[str] = []
    for btn in tabs.findChildren(QToolButton):
        if btn.objectName() == "TabButton" and btn.isVisible():
            labels.append(btn.text())
    return tuple(labels)


def main() -> int:
    app = QApplication.instance() or QApplication([])
    tabs = WorkspaceTabs(AppContext(), _fault_page, mode="light")
    tabs.resize(1200, 800)
    tabs.show()
    app.processEvents()

    seen: list[str] = []
    tabs.changed.connect(seen.append)

    # ① set_free_mode(True)：当前标签必须落在可见标签，短剧 / 转文本隐藏。
    tabs.set_current("transcribe")
    seen.clear()
    tabs.set_free_mode(True)
    chk("set_free_mode(True) 当前标签回落到短视频解析",
        tabs.current_key() == SHORT_VIDEO_KEY, tabs.current_key())
    vis_free = _visible_labels(tabs)
    chk("免费版可见标签恰为两个业务标签",
        vis_free == FREE_VISIBLE, str(vis_free))
    for label in HIDDEN_IN_FREE:
        chk(f"免费版「{label}」不可见", label not in vis_free, str(vis_free))

    # ③ switch_to("短剧成片") 在免费版必须返回 False，且不能误切隐藏标签。
    ok_hidden = tabs.switch_to("短剧成片")
    chk("免费版 switch_to('短剧成片') 返回 False", ok_hidden is False, str(ok_hidden))
    chk("免费版 switch_to('短剧成片') 不误切隐藏标签",
        tabs.current_key() == SHORT_VIDEO_KEY, tabs.current_key())
    vis_after_hidden = _visible_labels(tabs)
    chk("免费版尝试切隐藏标签后仍只显示两个业务标签",
        vis_after_hidden == FREE_VISIBLE, str(vis_after_hidden))

    # ② switch_to("音频转文本")：修复别名漂移后应命中并切到 transcribe。
    tabs.set_free_mode(False)
    seen.clear()
    ok_alias = tabs.switch_to("音频转文本")
    chk("switch_to('音频转文本') 命中", ok_alias is True, str(ok_alias))
    chk("switch_to('音频转文本') 切到 transcribe",
        tabs.current_key() == TRANSCRIBE_KEY, tabs.current_key())
    chk("switch_to('音频转文本') 只发一次 changed: transcribe",
        seen == [TRANSCRIBE_KEY], str(seen))

    # ④ set_current(0) 与 set_current("short_video") 等价：从同一个 live 起点各走一次。
    tabs.set_current("live")
    seen.clear()
    tabs.set_current(0)
    result_int = (tabs.current_key(), _visible_labels(tabs), list(seen))

    tabs.set_current("live")
    seen.clear()
    tabs.set_current("short_video")
    result_str = (tabs.current_key(), _visible_labels(tabs), list(seen))

    chk("set_current(0) 落到 short_video",
        result_int[0] == SHORT_VIDEO_KEY, str(result_int[0]))
    chk("set_current('short_video') 落到 short_video",
        result_str[0] == SHORT_VIDEO_KEY, str(result_str[0]))
    chk("两种调用都发一次 changed: short_video",
        result_int[2] == result_str[2] == [SHORT_VIDEO_KEY],
        f"{result_int[2]} vs {result_str[2]}")
    chk("两种调用可见标签一致且为四个业务标签",
        result_int[1] == result_str[1] == ALL_LABELS,
        f"{result_int[1]} vs {result_str[1]}")
    chk("set_current(0) 与 set_current('short_video') 完全等价",
        result_int == result_str, f"{result_int} vs {result_str}")

    tabs.close()
    print()
    print(f"结果: {len(PASS)} 通过 / {len(FAIL)} 失败")
    if FAIL:
        print("失败项: " + ", ".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
