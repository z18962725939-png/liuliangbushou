# -*- coding: utf-8 -*-
"""效率控制台（预览 A）公共接口 TDD 回归。

依据 `流量捕手1.31_编码规约_MattPocockSkills.md` §2：
  · 测试只走 ConsoleShell 公共接口与 QWidget 对象树上的 objectName / 文案；
  · 断言用独立真值（预览 A 里的已知字面量），不引用实现常量重算；
  · 不 mock 内部协作者、不测私有方法。

运行：QT_QPA_PLATFORM=offscreen C:/Python310/python.exe tests/_test_console_shell.py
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

from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QLabel, QLineEdit, QPushButton, QWidget,
)

from gui_qt.pages._base import AppContext  # noqa: E402
from gui_qt.console.console_shell import ConsoleShell  # noqa: E402

# 独立真值：来自预览 A 的 DOM，不从实现模块导入。
ALL_NAV = ("工作台", "短视频解析", "短剧工作台",
           "直播录制监控", "本地转文本", "设置")
ALL_TABS = ("短视频解析", "短剧工作台", "直播录制监控", "本地转文本")
VIEW_NAMES = ("ConsoleViewVideo", "ConsoleViewDrama",
              "ConsoleViewLive", "ConsoleViewText")
HIDDEN_IN_FREE = ("短剧工作台", "本地转文本")
FREE_NAV = ("工作台", "短视频解析", "直播录制监控", "设置")
FREE_TABS = ("短视频解析", "直播录制监控")

PASS: list[str] = []
FAIL: list[str] = []


def chk(name: str, cond: bool, extra: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    line = f"{'✔' if cond else '✘'} {name}"
    if extra:
        line += f"  — {extra}"
    print(line)


def _named_texts(root: QWidget, name: str) -> tuple[str, ...]:
    return tuple(w.text() for w in root.findChildren(QPushButton)
                 if w.objectName() == name and not w.isHidden())


def _view(root: QWidget, name: str) -> QWidget | None:
    return next((w for w in root.findChildren(QWidget)
                 if w.objectName() == name), None)


def main() -> int:
    app = QApplication.instance() or QApplication([])
    shell = ConsoleShell(AppContext(), mode="light")
    shell.resize(1180, 940)
    shell.show()
    app.processEvents()

    # ① 常驻左导航 6 项（预览 A 的 .nav a）
    chk("左导航 rail 恰好 6 项且文案与预览 A 一致",
        _named_texts(shell, "ConsoleNavItem") == ALL_NAV,
        str(_named_texts(shell, "ConsoleNavItem")))

    # ② 顶部四标签（预览 A 的 .tabs button）
    chk("四标签恰好 4 项且文案与预览 A 一致",
        _named_texts(shell, "ConsoleTabButton") == ALL_TABS,
        str(_named_texts(shell, "ConsoleTabButton")))

    # ③ 四个 view 都在对象树上（不靠 QStackedWidget 抢主栈）
    for name in VIEW_NAMES:
        found = [w for w in shell.findChildren(QWidget)
                 if w.objectName() == name]
        chk(f"四个 view 存在：{name}", len(found) == 1, str(len(found)))
    from PySide6.QtWidgets import QStackedWidget
    chk("ConsoleShell 内部不引入 QStackedWidget（不抢主栈 first-child）",
        not shell.findChildren(QStackedWidget),
        str(len(shell.findChildren(QStackedWidget))))

    # ④ 短视频双模式切换：真实改输入框 placeholder 与提示
    inp = next((w for w in shell.findChildren(QLineEdit)
                if w.objectName() == "ConsoleVideoInput"), None)
    chk("短视频输入框存在", inp is not None)
    mode_btns = [w for w in shell.findChildren(QPushButton)
                 if w.objectName() == "ConsoleModeButton"]
    account = next((b for b in mode_btns if "主页" in b.text()), None)
    single = next((b for b in mode_btns if "单视频" in b.text()), None)
    chk("双模式切换按钮存在", bool(account and single),
        str([b.text() for b in mode_btns]))
    if account and inp:
        account.click()
        app.processEvents()
        chk("切到主页模式后 placeholder 变为「主页 / 账号链接」",
            "主页" in inp.placeholderText() and "账号" in inp.placeholderText(),
            inp.placeholderText())
    if single and inp:
        single.click()
        app.processEvents()
        chk("切回单视频模式后 placeholder 变为「分享链接 / 批量导入」",
            "分享链接" in inp.placeholderText() and "批量导入" in inp.placeholderText(),
            inp.placeholderText())

    # ⑤ 集数网格：未加载真实 eps 前不预生成任何假格子（Spec 轴 P0-1）
    drama = _view(shell, "ConsoleViewDrama")
    total = next((w for w in shell.findChildren(QLabel)
                  if w.objectName() == "ConsoleDramaTotal"), None)
    pub_lab = next((w for w in shell.findChildren(QLabel)
                    if w.objectName() == "ConsoleDramaPublic"), None)
    sel_all = next((b for b in shell.findChildren(QPushButton)
                    if "全选全集" in b.text()), None)
    cnt = next((w for w in shell.findChildren(QWidget)
                if w.objectName() == "ConsoleEpSelected"), None)
    chk("总集数标签存在", total is not None)
    chk("初始总集数不是写死的 67（未加载前为占位）",
        total is not None and total.text() != "67",
        total.text() if total is not None else "N/A")
    ep_btns0 = [w for w in shell.findChildren(QPushButton)
                if w.objectName() == "ConsoleEpisode"]
    chk("初始不预生成 67 个固定分集格子", len(ep_btns0) == 0,
        str(len(ep_btns0)))
    chk("全选按钮无真实数据时不带假集数",
        sel_all is not None and "67" not in sel_all.text(),
        sel_all.text() if sel_all is not None else "N/A")
    chk("全选按钮与计数标签存在", bool(sel_all and cnt))

    # 真实 eps 驱动：show_eps 后集数 / 格子 / 全选文案全部按 len(eps) 同步
    sample = [{"ep": i, "playable": i <= 3} for i in range(1, 6)]
    if drama is not None and hasattr(drama, "show_eps"):
        drama.show_eps(sample)
        app.processEvents()
    chk("show_eps 后总集数 == len(eps)（真实 5 集，不是 67）",
        total is not None and total.text() == "5",
        total.text() if total is not None else "N/A")
    chk("show_eps 后公开可播 == min(3, len(eps))",
        pub_lab is not None and pub_lab.text() == "3",
        pub_lab.text() if pub_lab is not None else "N/A")
    ep_btns = [w for w in shell.findChildren(QPushButton)
               if w.objectName() == "ConsoleEpisode"]
    chk("show_eps 后按 len(eps) 动态生成 5 个格子",
        len(ep_btns) == 5, str(len(ep_btns)))
    chk("show_eps 后全选文案带真实集数（5）",
        sel_all is not None and "5" in sel_all.text(),
        sel_all.text() if sel_all is not None else "N/A")
    pub = [b for b in ep_btns if b.property("public") is True]
    chk("公开可播恰好前 3 集（试看防线不破）",
        len(pub) == 3 and [b.text() for b in pub] == ["1", "2", "3"],
        str([b.text() for b in pub]))
    if sel_all and cnt:
        sel_all.click()
        app.processEvents()
        chk("全选后计数为真实 5 集（并提示不等于全部可下）",
            "5" in cnt.text(), cnt.text())
        chk("全选后只有前 3 集真可下载（试看防线）",
            sum(1 for b in ep_btns if b.property("public") is True) == 3)

    # ⑧ Spec 轴 3 个 P0 的回归断言 -------------------------------------
    # P0-1 封面：show_series 必须把真实 cover 传给 PosterArt，且不造假集数
    art = _view(shell, "ConsoleDramaArt")
    chk("封面控件 PosterArt 存在", art is not None)
    if drama is not None and hasattr(drama, "show_series"):
        # 隔离真实详情网络请求（离屏禁止联网），只验证 cover 派发与不造假
        load_calls: list[dict] = []
        shell.backend.drama_load_eps = lambda s, sink: load_calls.append(s)
        drama.show_series([{
            "series_id": "sid-1", "name": "测试短剧",
            "cover": "https://cdn.example.com/cover.jpg",
        }])
        app.processEvents()
        chk("show_series 把真实 cover 传入 PosterArt",
            art is not None and art.property("cover_url")
            == "https://cdn.example.com/cover.jpg",
            str(art.property("cover_url")) if art is not None else "N/A")
        chk("show_series 走真实 drama_load_eps 通道（不写死集数）",
            len(load_calls) == 1 and load_calls[0].get("series_id") == "sid-1")
        chk("show_series 后总集数仍为占位（等真实 eps 回填）",
            total is not None and total.text() != "67",
            total.text() if total is not None else "N/A")

    # P0-3 三个列表初始 0 行 + 环境卡真实探测
    rooms = [w for w in shell.findChildren(QWidget)
             if w.objectName() == "ConsoleRoom"]
    live_rows = [w for w in shell.findChildren(QWidget)
                 if w.objectName() == "ConsoleLiveQueueRow"]
    text_rows = [w for w in shell.findChildren(QWidget)
                 if w.objectName() == "ConsoleTextQueueRow"]
    chk("直播间卡片初始 0 间（无演示假数据）", len(rooms) == 0, str(len(rooms)))
    chk("录制任务队列初始 0 行", len(live_rows) == 0, str(len(live_rows)))
    chk("转录队列初始 0 行", len(text_rows) == 0, str(len(text_rows)))
    live_v = _view(shell, "ConsoleViewLive")
    text_v = _view(shell, "ConsoleViewText")
    chk("直播 view 提供 show_rooms / show_record_queue 回填方法",
        live_v is not None and callable(getattr(live_v, "show_rooms", None))
        and callable(getattr(live_v, "show_record_queue", None)))
    chk("转文本 view 提供 show_queue 回填方法",
        text_v is not None and callable(getattr(text_v, "show_queue", None)))
    # 本机真有 N 卡时真实探测结果本就含显卡型号，不能拿「文本里没有 RTX 3060」
    # 当断言。改为双轴：① 源码里不得有硬编码字面量；② 运行时四格文本
    # 必须逐格等于 backend.text_env() 的真实探测结果。
    views_src = (ROOT / "gui_qt" / "console" / "console_views.py").read_text(encoding="utf-8")
    chk("环境卡源码无「RTX 3060」/「CUDA 可用 ·」硬编码字面量",
        "RTX 3060" not in views_src and "CUDA 可用 ·" not in views_src)
    env = shell.backend.text_env()
    env_labs = {k: next((w for w in shell.findChildren(QLabel)
                         if w.objectName() == "ConsoleEnv" + k), None)
                for k in ("gpu", "cpu", "ffmpeg", "model")}
    chk("环境卡四格内容逐格等于真实 text_env() 探测结果",
        all(w is not None and w.text() == env.get(k + "_text", "")
            for k, w in env_labs.items()),
        str({k: (w.text() if w is not None else "N/A") for k, w in env_labs.items()}))
    gpu_lab = env_labs["gpu"]
    chk("环境卡显卡格初始值不等于假的「CUDA 可用 · RTX 3060 12GB」",
        gpu_lab is not None and gpu_lab.text() != "CUDA 可用 · RTX 3060 12GB",
        gpu_lab.text() if gpu_lab is not None else "N/A")
    model_row = next((b for b in shell.findChildren(QPushButton)
                      if b.objectName() == "ConsoleSettingRow"
                      and ("模型" in (b.text() or "") or b.text() != "turbo ▾")),
                     None)
    setting_rows = [b.text() for b in shell.findChildren(QPushButton)
                    if b.objectName() == "ConsoleSettingRow"]
    chk("模型设置行不硬编码 turbo ▾（读真实当前模型）",
        "turbo ▾" not in setting_rows, str(setting_rows))

    # P0-2 首次展示「本地转文本」标签触发自动安装；headless 一律不触发
    import gui_qt.console.console_backend as cb
    orig_headless = cb.headless
    try:
        cb.headless = lambda: True                     # 模拟离屏 / 无头
        s_headless = ConsoleShell(AppContext(), mode="light")
        calls_h: list[int] = []
        s_headless.backend.text_install = lambda: calls_h.append(1)
        s_headless.show()
        app.processEvents()
        s_headless.set_current("本地转文本")
        app.processEvents()
        chk("headless 首次展示转文本标签不触发 text_install（零联网）",
            len(calls_h) == 0, str(len(calls_h)))
        s_headless.close()

        cb.headless = lambda: False                    # 模拟真实桌面首次使用
        s_desktop = ConsoleShell(AppContext(), mode="light")
        calls_d: list[int] = []
        s_desktop.backend.text_install = lambda: calls_d.append(1)
        s_desktop.show()
        app.processEvents()
        s_desktop.set_current("本地转文本")
        app.processEvents()
        chk("非 headless 首次展示转文本标签触发一次 text_install",
            len(calls_d) == 1, str(len(calls_d)))
        # 只在转文本标签触发：短视频 / 短剧 / 直播不得触发
        s_desktop.set_current("短视频解析")
        app.processEvents()
        s_desktop.set_current("短剧工作台")
        app.processEvents()
        s_desktop.set_current("直播录制监控")
        app.processEvents()
        chk("其他三个标签不触发首次安装（且只触发一次）",
            len(calls_d) == 1, str(len(calls_d)))
        s_desktop.close()
    finally:
        cb.headless = orig_headless

    # ⑥ 免费版隐藏短剧 / 本地转文本，且三入口常驻
    shell.set_free_mode(True)
    app.processEvents()
    nav_free = _named_texts(shell, "ConsoleNavItem")
    tabs_free = _named_texts(shell, "ConsoleTabButton")
    chk("免费版左导航隐藏两项", nav_free == FREE_NAV, str(nav_free))
    chk("免费版四标签隐藏两项", tabs_free == FREE_TABS, str(tabs_free))
    for label in HIDDEN_IN_FREE:
        chk(f"免费版导航项「{label}」不可见",
            all(w.text() != label for w in shell.findChildren(QPushButton)
                if w.objectName() == "ConsoleNavItem" and not w.isHidden()))
    shell.set_free_mode(False)
    app.processEvents()

    # ⑦ 无空壳按钮：每个 QPushButton 都有 clicked 连接
    orphans = [b.text() or b.objectName()
               for b in shell.findChildren(QPushButton)
               if b.property("wired") is not True]
    chk("所有 QPushButton 都有真实 clicked 连接（无空壳按钮）",
        not orphans, "、".join(orphans))

    shell.close()
    print()
    print(f"结果: {len(PASS)} 通过 / {len(FAIL)} 失败")
    if FAIL:
        print("失败项: " + ", ".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
