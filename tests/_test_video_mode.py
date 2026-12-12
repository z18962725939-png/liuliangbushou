# -*- coding: utf-8 -*-
"""短视频解析页显式双模式切换的回归测试。

Seam（要测的公共接口，动手前钉死）：
  1. 模块级纯函数 ``mode_copy(mode) -> (placeholder, hint)``
     —— 能抓到：single/account 两种模式的文案是否正确、未知模式是否回退；
        漏掉：页面有没有把它接到控件上（由 seam 2 覆盖）。
  2. ``VideoDownloadPage`` 的模式状态 ``mode`` / ``mode_switch`` / ``set_mode``
     —— 能抓到：切换后状态、输入框 placeholder、提示语、两个入口是否仍可用；
        漏掉：后端解析行为（spec 明确「不改变任何后端行为」，不在本测试范围）。

断言一律用独立真值（写死的中文字符串字面量），不用实现里的字典重算预期；
不 mock 内部协作者、不测私有方法，只走模块级函数与 Qt 公共接口。

跑法：C:/Python310/python.exe tests/_test_video_mode.py
不联网、不写真配置、不起真浏览器；页面在 offscreen 下构造。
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


# 独立真值：期望文案直接写死，不从被测模块读取、不重算。
_SINGLE_PLACEHOLDER = "粘贴抖音 / 小红书 / 快手 / 视频号作品链接（也认分享文案），一次可以粘多条"
_SINGLE_HINT = "解析一条分享链接，提取无水印直链"
_ACCOUNT_PLACEHOLDER = "粘贴博主主页 / 账号链接，拉取公开作品列表…"
_ACCOUNT_HINT = "拉取主页公开作品 → 勾选 → 批量下载 / 转文本"


# ---- seam 1：模块级纯函数 mode_copy（模式 → (placeholder, hint)）----------
from gui_qt.pages.video_download_page import (  # noqa: E402
    MODE_ACCOUNT, MODE_SINGLE, mode_copy,
)

print("== 1. mode_copy 文案映射 ==")
chk("single 模式返回作品链接 placeholder + 解析提示语",
    mode_copy("single") == (_SINGLE_PLACEHOLDER, _SINGLE_HINT),
    repr(mode_copy("single")))
chk("account 模式返回主页链接 placeholder + 拉取列表提示语",
    mode_copy("account") == (_ACCOUNT_PLACEHOLDER, _ACCOUNT_HINT),
    repr(mode_copy("account")))
chk("未知模式回退到 single 文案（不是抛异常/返回空）",
    mode_copy("__not_a_mode__") == (_SINGLE_PLACEHOLDER, _SINGLE_HINT),
    repr(mode_copy("__not_a_mode__")))
chk("空模式回退到 single 文案",
    mode_copy("") == (_SINGLE_PLACEHOLDER, _SINGLE_HINT))
chk("用模块常量调用与字面量调用结果一致",
    mode_copy(MODE_SINGLE) == mode_copy("single")
    and mode_copy(MODE_ACCOUNT) == mode_copy("account")
    and MODE_SINGLE == "single" and MODE_ACCOUNT == "account")


# ---- seam 2：页面模式状态（走真实 Segmented.changed 公共信号，不 mock）----
from PySide6.QtWidgets import QApplication  # noqa: E402
from gui_qt.pages.video_download_page import VideoDownloadPage  # noqa: E402

print("== 2. VideoDownloadPage 模式状态 ==")
app = QApplication.instance() or QApplication([])
page = VideoDownloadPage(None)


def _both_entries_usable() -> bool:
    """两个输入入口始终可用：不隐藏、不禁用、输入框可编辑。"""
    return (page.url_edit.isEnabled() and page.resolve_btn.isEnabled()
            and page.list_url_edit.isEnabled() and page.fetch_list_btn.isEnabled()
            and not page.url_edit.isReadOnly()
            and not page.list_url_edit.isReadOnly())


chk("默认处于单视频模式", getattr(page, "mode", None) == "single",
    repr(getattr(page, "mode", None)))
chk("默认 placeholder 维持作品链接语义",
    page.url_edit.placeholderText() == _SINGLE_PLACEHOLDER,
    repr(page.url_edit.placeholderText()))
chk("默认提示语说明「解析一条分享链接」",
    getattr(page, "mode_hint", None) is not None
    and page.mode_hint.text() == _SINGLE_HINT)
chk("默认两个入口都可用", _both_entries_usable())

# 通过公共 UI 信号切换（真实 Segmented.changed → set_mode），不 mock 协作者
page.mode_switch.set_value("account")
app.processEvents()
chk("切到主页账号后模式状态为 account", page.mode == "account",
    repr(page.mode))
chk("切到主页账号后按钮状态与模式同步",
    page.mode_switch.value() == "account")
chk("切到主页账号后 placeholder 改为主页语义",
    page.url_edit.placeholderText() == _ACCOUNT_PLACEHOLDER,
    repr(page.url_edit.placeholderText()))
chk("切到主页账号后提示语改为「拉取主页公开作品」",
    page.mode_hint.text() == _ACCOUNT_HINT,
    repr(page.mode_hint.text()))
chk("主页账号模式下两个入口仍然都可用", _both_entries_usable())

# 切回 single：文案幂等恢复
page.mode_switch.set_value("single")
app.processEvents()
chk("切回单视频后模式状态为 single", page.mode == "single")
chk("切回单视频后 placeholder 恢复原文",
    page.url_edit.placeholderText() == _SINGLE_PLACEHOLDER)
chk("切回单视频后提示语恢复",
    page.mode_hint.text() == _SINGLE_HINT)
chk("单视频模式下两个入口仍然都可用", _both_entries_usable())

# 程序化 set_mode 走同一个公共接口，未知值回退到 single（不抛异常）
page.set_mode("__unknown__")
chk("set_mode 未知值回退到 single 状态", page.mode == "single")
chk("set_mode 未知值后 placeholder 仍是单视频语义",
    page.url_edit.placeholderText() == _SINGLE_PLACEHOLDER)

# 程序化切换（不经按钮点击）也要把按钮选中态一起带过去，且不递归
page.set_mode("account")
chk("程序化 set_mode(account) 后按钮选中态同步",
    page.mode_switch.value() == "account")
chk("程序化 set_mode(account) 后提示语同步",
    page.mode_hint.text() == _ACCOUNT_HINT)
page.set_mode("single")
chk("程序化 set_mode(single) 后按钮选中态同步",
    page.mode_switch.value() == "single")

page.hide()


print()
print(f"结果: {len(PASS)} 通过 / {len(FAIL)} 失败")
if FAIL:
    print("失败项:")
    for f in FAIL:
        print("  " + f)
    sys.exit(1)
