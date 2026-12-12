# -*- coding: utf-8 -*-
"""转文本「首次进入自动检测 + 自动装 CPU 引擎」的回归测试。

Seam（动手前钉死，逐条垂直切片推进）：
  seam 1. 模块级纯函数 ``first_run_plan(...) -> dict``
    —— 能抓到：全新客户自动装引擎、已跑过不再打扰、引擎就绪只提示模型、
       有 N 卡只提示 CUDA 可选、离屏不联网；
    漏掉：页面是否把这个判定接到真实触发时机（由 seam 2 覆盖）。
  seam 2. ``TranscribePage`` 的触发时机 / gpu_label / _problem_label / 离屏零联网。

断言一律写死独立真值（期望 dict / 期望字符串字面量），不从被测代码重算、
不 mock 内部协作者、不测私有方法。offscreen 下构造，不发任何网络请求。

跑法：C:/Python310/python.exe tests/_test_transcribe_first_run.py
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

PASS: list[str] = []
FAIL: list[str] = []


def chk(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  [{'OK ' if ok else 'FAIL'}] {name}" + (f"  {detail}" if not ok else ""))


def report() -> None:
    print()
    print(f"结果: {len(PASS)} 通过 / {len(FAIL)} 失败")
    if FAIL:
        print("失败项:")
        for f in FAIL:
            print("  " + f)
        sys.exit(1)
    sys.exit(0)


# ---------------------------------------------------------------- seam 1
print("== seam 1：first_run_plan 纯函数（5 个独立真值场景）==")
try:
    from gui_qt.pages.transcribe_page import first_run_plan  # noqa: E402
except ImportError as exc:
    chk("first_run_plan 可导入（实现须落地在 transcribe_page 模块级）", False, str(exc))
    report()

chk("first_run_plan 可导入（实现须落地在 transcribe_page 模块级）", True)

# 独立真值：期望 dict 全部写死，不从被测模块读取、不用同款算法重算。
# 键名即 seam 对外契约：是否自动装引擎 / 是否提示模型 / 是否提示 CUDA 可选。
_EXPECT_FRESH = {"auto_install_engine": True, "prompt_model": True, "prompt_cuda": False}
_EXPECT_DONE = {"auto_install_engine": False, "prompt_model": False, "prompt_cuda": False}
_EXPECT_ENGINE_READY = {"auto_install_engine": False, "prompt_model": True, "prompt_cuda": False}
_EXPECT_GPU = {"auto_install_engine": True, "prompt_model": True, "prompt_cuda": True}
_EXPECT_HEADLESS = {"auto_install_engine": False, "prompt_model": False, "prompt_cuda": False}

chk("① 全新客户（引擎/模型都没、无首次标记）→ 自动装 CPU 引擎 + 提示模型，不提示 CUDA",
    first_run_plan(False, False, False, False) == _EXPECT_FRESH,
    repr(first_run_plan(False, False, False, False)))
chk("② 已跑过首次（done_flag=True）→ 什么都不自动做",
    first_run_plan(False, False, True, True) == _EXPECT_DONE,
    repr(first_run_plan(False, False, True, True)))
chk("③ 引擎已就绪但模型缺 → 只提示模型，不自动装引擎",
    first_run_plan(True, False, False, False) == _EXPECT_ENGINE_READY,
    repr(first_run_plan(True, False, False, False)))
chk("④ 有 N 卡（gpu_found=True）→ 提示 CUDA 可选，但绝不自动装（引擎仍自动装 CPU）",
    first_run_plan(False, False, True, False) == _EXPECT_GPU,
    repr(first_run_plan(False, False, True, False)))
chk("⑤ 离屏环境（headless=True）→ 三项全关，绝不自动联网",
    first_run_plan(False, False, False, False, headless=True) == _EXPECT_HEADLESS,
    repr(first_run_plan(False, False, False, False, headless=True)))


# ---------------------------------------------------------------- seam 2
print()
print("== seam 2：TranscribePage 触发时机 / 离屏零联网 / 引导文本 ==")
import socket  # noqa: E402

from PySide6.QtWidgets import QApplication  # noqa: E402
from gui_qt.pages._base import AppContext  # noqa: E402
from gui_qt.pages.transcribe_page import TranscribePage  # noqa: E402

app = QApplication.instance() or QApplication([])

_connects: list = []
_orig_connect = socket.socket.connect
_orig_create = socket.create_connection


def _deny_connect(self, addr):
    _connects.append(("connect", repr(addr)))
    raise AssertionError(f"离屏环境禁止联网：socket.connect({addr!r})")


def _deny_create(*a, **k):
    _connects.append(("create_connection", repr(a)))
    raise AssertionError(f"离屏环境禁止联网：create_connection({a!r})")


socket.socket.connect = _deny_connect
socket.create_connection = _deny_create
try:
    # 类级 spy：构造期 QTimer 排队的也是它，能真正验证「构造不触发」。
    calls: list[int] = []
    orig_cls_bootstrap = TranscribePage._bootstrap_engine
    TranscribePage._bootstrap_engine = lambda self: calls.append(1)
    try:
        ctx = AppContext()
        page = TranscribePage(ctx)
        app.processEvents()
        chk("构造期不触发首次自动安装（不拖慢启动）", len(calls) == 0, repr(calls))
        calls.clear()   # 分阶段计数：构造期的调用不能冒充 show 触发
        page.show()
        app.processEvents()
        chk("首次 show（页面真正可见）才触发一次", len(calls) == 1, repr(calls))
        calls.clear()
        page.hide()
        page.show()
        app.processEvents()
        chk("再次 show 不重复触发（一次性）", len(calls) == 0, repr(calls))
    finally:
        TranscribePage._bootstrap_engine = orig_cls_bootstrap

    chk("离屏构造 + show 全程零联网", len(_connects) == 0, repr(_connects[:3]))
    chk("gpu_label 初始为「显卡：未检测」",
        page.gpu_label.text() == "显卡：未检测", repr(page.gpu_label.text()))
    chk("引擎未就绪时 _problem_label 给出含「安装」的修复入口",
        (not page._problem_label.isVisible()) or "安装" in page._problem_label.text(),
        repr(page._problem_label.text()))

    # 恢复真实方法后直接触发一次：离屏必须早退，绝不发起任何 socket 联网。
    # 先清掉一次性标记，避免「已尝试过」掩盖掉本该被早退拦住的联网尝试。
    ctx.settings.pop("transcribe_first_run_done", None)
    page._bootstrap_engine()
    app.processEvents()
    chk("离屏下真实 _bootstrap_engine 零联网（socket hook 全程未触发）",
        len(_connects) == 0, repr(_connects[:3]))
    page.hide()
finally:
    socket.socket.connect = _orig_connect
    socket.create_connection = _orig_create


# ---------------------------------------------------------------- seam 3
print()
print("== seam 3：_start 双设备预检（干掉「成功 0/N」哑失败）==")
import gui_qt.pages.transcribe_page as tp  # noqa: E402
from PySide6.QtWidgets import QMessageBox  # noqa: E402

page2 = TranscribePage(AppContext())
page2.files = [Path(__file__)]
page2.ctx.client = object()   # demo 是只读 property，给 client 假对象即令 demo=False

_boxes: list[tuple[str, str, str]] = []
_orig_req = tp.require_feature
_orig_ep = tp.engine_problem
_orig_mr = tp.model_ready
_orig_warn = QMessageBox.warning
_orig_info = QMessageBox.information


def _fake_warn(parent, title, text, *a, **k):
    _boxes.append(("warning", str(title), str(text)))
    return QMessageBox.StandardButton.Ok


def _fake_info(parent, title, text, *a, **k):
    _boxes.append(("information", str(title), str(text)))
    return QMessageBox.StandardButton.Ok


tp.require_feature = lambda *a, **k: True
tp.engine_problem = lambda dev: "CPU 引擎不完整（缺 whisper.dll），点「检测显卡并一键安装」重新装一次即可"
tp.model_ready = lambda key: False
QMessageBox.warning = _fake_warn
QMessageBox.information = _fake_info
try:
    page2._start()
finally:
    tp.require_feature = _orig_req
    tp.engine_problem = _orig_ep
    tp.model_ready = _orig_mr
    QMessageBox.warning = _orig_warn
    QMessageBox.information = _orig_info

chk("CPU 默认路径：开跑前即弹出引擎/模型未就绪提示", len(_boxes) >= 1, repr(_boxes))
chk("提示指向三个现成入口（检测显卡并一键安装 / 下载模型 / 导入本地引擎包）",
    any(all(k in t for k in ("检测显卡并一键安装", "下载模型", "导入本地引擎包"))
        for _, _, t in _boxes), repr(_boxes))
chk("预检拦下后不进入真实转写（无「成功 0/N」哑失败）",
    page2._running is False, repr(page2._running))


# ---------------------------------------------------------------- seam 4
print()
print("== seam 4：文案一致性（能力层按钮名 + 无显卡弹窗可取消）==")
_src = (ROOT / "justoneapi_collector" / "transcribe.py").read_text(encoding="utf-8")
_page_src = (ROOT / "gui_qt" / "pages" / "transcribe_page.py").read_text(encoding="utf-8")

chk("能力层不再出现『请先点「一键安装」』（按钮实际是「检测显卡并一键安装」）",
    "请先点「一键安装」" not in _src)
_after = _page_src.split("def _after_gpu_probe")[1].split("def _install_engine_async")[0]
chk("无显卡分支不再用 information（只有确定按钮却写「可取消」）",
    "QMessageBox.information" not in _after and "网络受限可取消后点" not in _after)
chk("无显卡分支改为 question，否=不下载并回落手动入口",
    "QMessageBox.question" in _after and "不会下载" in _after)

report()
