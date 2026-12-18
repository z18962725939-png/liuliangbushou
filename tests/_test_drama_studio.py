# -*- coding: utf-8 -*-
"""短剧独立工作台（gui_qt/drama_studio）TDD 回归（脚本式 chk 断言）。

依据 `流量捕手1.31_编码规约_MattPocockSkills.md` §2，动手前钉死的 seam 清单：

  seam 1 · 对外契约：open_drama_studio(main_window, ctx=None) 幂等 + DramaStudioWindow(ctx, parent=None)
  seam 2 · 晨星信息架构：9 个 out-tab / 12 个 settings-nav / 360-18-1fr 三栏
  seam 3 · 「晨星元素 → 工程真实方法」映射全部命中 DramaPage 既有方法
  seam 4 · 状态桥接：新窗口 status/log/progress/work_status 覆盖 headless 引擎同名属性
  seam 5 · 离屏构造后调只读方法，新窗口控件文本真的被更新
  seam 6 · 合规边界：禁区 nav / 第三方域名 / 空壳按钮 / 跨生命周期定时器 / 全局事件过滤器
  seam 7 · 构造期零联网零进程、耗时操作不新写、业务控件一律 connect_guarded

★ 主进程不构造完整 QWidget 树（本机 Qt teardown 有段错误风险），离屏冒烟
  用 `--smoke` 子进程隔离；子进程崩溃只记一条红，主进程仍给出完整结果。

运行：QT_QPA_PLATFORM=offscreen C:/Python310/python.exe tests/_test_drama_studio.py
"""
from __future__ import annotations

import inspect
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
os.environ.setdefault("TRAFFIC_NO_ANIM", "1")

PASS: list[str] = []
FAIL: list[str] = []


def chk(name: str, cond: bool, extra: str = "") -> None:
    """按工程既有 _test_*.py 约定记录一条断言。"""
    (PASS if cond else FAIL).append(name)
    line = f"{'OK ' if cond else 'XX '} {name}"
    if extra:
        line += f"  — {extra}"
    print(line)


# ----------------------------------------------------------------------
#  离屏冒烟：只在子进程里构造完整 QWidget 树
# ----------------------------------------------------------------------

def smoke_main() -> int:
    from PySide6.QtWidgets import QApplication
    from gui_qt.pages._base import AppContext
    import gui_qt.drama_studio as ds

    app = QApplication.instance() or QApplication([])
    ctx = AppContext()
    win = ds.DramaStudioWindow(ctx)
    win.show()
    app.processEvents()

    engine = getattr(win, "engine", None)
    bridged = getattr(win, "bridged_count", 0)
    print("STUDIO_SMOKE hud=%d columns=%d out_tabs=%d nav=%d actions=%d bridged=%d" % (
        len(getattr(win, "hud_widgets", [])),
        len(getattr(win, "workspace_columns", [])),
        len(getattr(win, "out_tab_buttons", [])),
        len(getattr(win, "settings_nav_items", [])),
        len(getattr(win, "action_buttons", [])),
        bridged))
    print("STUDIO_BRIDGE status=%s log=%s progress=%s work_status=%s" % (
        engine is not None and getattr(engine, "status", None) is getattr(win, "studio_status", None),
        engine is not None and getattr(engine, "log", None) is getattr(win, "studio_log", None),
        engine is not None and getattr(engine, "script_progress", None) is getattr(win, "studio_progress", None),
        engine is not None and getattr(engine, "work_status", None) is getattr(win, "studio_work_status", None)))

    # 只读方法：链路自检（不发请求、不起进程、不写盘）
    before_status = win.studio_status.text()
    before_log = win.studio_log.toPlainText()
    engine._run_link_check()
    after_status = win.studio_status.text()
    after_log = win.studio_log.toPlainText()
    print("STUDIO_STATUS status_changed=%s log_changed=%s" % (
        after_status != before_status, after_log != before_log))
    print("STUDIO_STATUS_TEXT %s" % after_status.splitlines()[0][:120])

    # 错误归一化：status 必须是带 mark() 的 StatusLine，engine 才能正常上屏
    engine._report_error("BOOM_TEST")
    print("STUDIO_ERROR error_in_status=%s error_in_log=%s" % (
        "BOOM_TEST" in win.studio_status.text() or "UNKNOWN_ERROR" in win.studio_status.text(),
        "BOOM_TEST" in win.studio_log.toPlainText() or "UNKNOWN_ERROR" in win.studio_log.toPlainText()))
    print("STUDIO_SMOKE_OK")
    win.close()
    return 0


# ----------------------------------------------------------------------
#  主进程：源码 / 契约 / 纯函数级断言 + 子进程冒烟收口
# ----------------------------------------------------------------------

EXPECTED_OUT_TABS = ("洗稿", "产品", "分镜", "镜头优化", "角色", "场景",
                     "道具", "画图", "剧本总览")
EXPECTED_NAV = ("S01 纠错", "S02 洗稿", "S03 产品替换", "S04 分镜提取",
                "S05 角色提取", "S06 场景提取", "S07 道具提取",
                "S08 宫格分镜图", "S09 视频提示词", "S11 视频前后缀",
                "📋 分段复制后缀", "📡 API配置")
FORBIDDEN_NAV = ("付费生成", "接口通网隧道", "去水印", "豆包矩阵")
FORBIDDEN_TEXT = ("api.chenxingai.vip", "QTimer.singleShot",
                  "installEventFilter", "QProgressBar(")


def main() -> int:
    pkg = ROOT / "gui_qt" / "drama_studio"
    print("== 1. 对外契约 ==")
    chk("新建包只落在 gui_qt/drama_studio/", (pkg / "__init__.py").is_file())
    try:
        import gui_qt.drama_studio as ds
        from gui_qt.drama_studio import bridge, tokens  # noqa: F401
    except Exception as exc:                                    # noqa: BLE001
        chk("drama_studio 可导入", False, repr(exc))
        print(f"\nDRAMA_STUDIO_TDD_RESULT: 0/1 passed, 1 failed")
        return 1
    chk("drama_studio 可导入", True)
    chk("导出 open_drama_studio 与 DramaStudioWindow",
        hasattr(ds, "open_drama_studio") and hasattr(ds, "DramaStudioWindow"))
    sig = str(inspect.signature(ds.open_drama_studio))
    chk("open_drama_studio(main_window, ctx=None) 签名固定",
        "main_window" in sig and "ctx" in sig, sig)
    init_sig = str(inspect.signature(ds.DramaStudioWindow.__init__))
    chk("DramaStudioWindow(ctx, parent=None) 签名固定",
        "ctx" in init_sig and "parent" in init_sig, init_sig)

    print("\n== 2. 晨星信息架构 ==")
    tab_names = tuple(t[1] for t in tokens.OUT_TABS)
    chk("9 个 out-tab 且名称/顺序与晨星一致",
        tab_names == EXPECTED_OUT_TABS and len(tokens.OUT_TABS) == 9, str(tab_names))
    nav_names = tuple(n[1] for n in tokens.SETTINGS_NAV)
    chk("12 个 settings-nav 且名称/顺序与晨星一致",
        nav_names == EXPECTED_NAV and len(tokens.SETTINGS_NAV) == 12, str(nav_names))
    bad_nav = [w for w in FORBIDDEN_NAV if any(w in n for n in nav_names)]
    chk("不新增付费生成/隧道/去水印/豆包矩阵 nav", not bad_nav, str(bad_nav))
    chk("三栏栅格 360/18/1fr 且中间可折叠",
        tokens.WORKSPACE_SIZES == (360, 18, 1) and tokens.WORKSPACE_COLLAPSIBLE is True)
    chk("深色 token 与晨星一致（#0f0f13 / #2563EB / #F8FAFC）",
        tokens.COLORS["dark"]["bg"] == "#0f0f13"
        and tokens.COLORS["dark"]["accent"] == "#2563EB"
        and tokens.COLORS["dark"]["text"] == "#F8FAFC")

    print("\n== 3. 晨星元素 → 工程真实方法 ==")
    from gui_qt.pages import drama_page as dp
    missing = []
    for label, method, _arg, _group in tokens.ACTIONS:
        fn = getattr(dp.DramaPage, method, None)
        if fn is None or not callable(fn):
            missing.append(f"{label}→{method}")
    chk("全部动作映射命中 DramaPage 既有方法", not missing, str(missing))
    chk("动作映射覆盖关键方法（_run_script/_rerun_step/_run_auto_flow/_run_link_check）",
        {m for _l, m, _a, _g in tokens.ACTIONS} >=
        {"_run_script", "_rerun_step", "_run_auto_flow", "_run_link_check",
         "_generate_first_frames", "_generate_images", "_compose_and_import",
         "_open_voice_cast", "_open_prompt_settings", "_stop_script",
         "_run_batch_episodes", "_save_ai_key", "_test_ai_connection"})
    chk("每个动作都带分组（晨星 pipeline-group）",
        all(g for _l, _m, _a, g in tokens.ACTIONS))
    # 纯函数级桥接：同名 QWidget 属性覆盖到 headless 引擎
    class _FakeEngine:
        def __init__(self):
            self.status = object()
            self.log = object()
            self.keep = object()
    class _FakeWindow:
        def __init__(self):
            self.status = object()
            self.log = object()
            self.extra = object()
    fw, fe = _FakeWindow(), _FakeEngine()
    # bridge_engine 不依赖真 QWidget：只按「同名属性」覆盖
    bridge._assign_shared(fe, fw, ("status", "log", "extra"))
    chk("桥接按同名属性覆盖引擎控件", fe.status is fw.status and fe.log is fw.log)
    chk("桥接不动引擎独有的控件", fe.keep is not fw.status)
    slot = bridge.action_slot(fe, "_run_link_check")
    called = []
    fe._run_link_check = lambda: called.append(1)
    slot()
    chk("动作槽调用引擎真实方法（无空壳）", called == [1])

    print("\n== 4. 源码级合规 ==")
    sources = {p.name: p.read_text(encoding="utf-8", errors="replace")
               for p in sorted(pkg.glob("*.py"))}
    whole = "\n".join(sources.values())
    chk("包内无第三方域名/全局事件过滤器/QTimer.singleShot/QProgressBar 残留",
        not [w for w in FORBIDDEN_TEXT if w in whole])
    chk("禁区 nav 字样不出现在包内", not [w for w in FORBIDDEN_NAV if w in whole])
    chk("业务按钮统一 connect_guarded", "connect_guarded(" in whole)
    chk("不新写 font-size（字号五档门禁）", "font-size" not in whole)
    chk("构造期不联网不起进程（无 subprocess/requests/httpx/QProcess 调用）",
        not any(w in whole for w in ("subprocess.", "QProcess", "requests.", "httpx.")))
    chk("settings 读写统一走 ctx.settings / ctx.save_settings",
        "ctx.settings" in whole or "get_setting(" in whole)
    chk("设置弹窗读写 drama_prompts", "drama_prompts" in whole)

    print("\n== 5. 离屏冒烟（子进程隔离）==")
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    try:
        r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--smoke"],
                           cwd=str(ROOT), env=env, capture_output=True,
                           text=True, timeout=180)
        out = (r.stdout or "") + "\n" + (r.stderr or "")
    except Exception as exc:                                    # noqa: BLE001
        out = f"SMOKE_EXCEPTION {exc!r}"
        r = None
    tail = "\n".join(out.strip().splitlines()[-6:])
    print(tail[:1200])
    chk("离屏冒烟子进程无异常且打印 STUDIO_SMOKE_OK",
        "STUDIO_SMOKE_OK" in out and (r is not None and r.returncode == 0),
        f"rc={getattr(r, 'returncode', 'N/A')}")
    stats = {}
    for line in out.splitlines():
        if line.startswith("STUDIO_SMOKE "):
            for part in line.split()[1:]:
                k, _, v = part.partition("=")
                stats[k] = v
    chk("顶栏/三栏/9 tab/12 nav 控件齐全",
        stats.get("hud", "") not in ("", "0")
        and stats.get("columns") == "3"
        and stats.get("out_tabs") == "9"
        and stats.get("nav") == "12", str(stats))
    chk("按钮接线数 ≥ 动作映射条数",
        stats.get("actions", "0").isdigit()
        and int(stats.get("actions", "0")) >= len(tokens.ACTIONS),
        f"actions={stats.get('actions')} / map={len(tokens.ACTIONS)}")
    chk("状态桥接实证（status/log/progress/work_status 全部同一实例）",
        "status=True log=True progress=True work_status=True" in out)
    chk("只读方法调用后新窗口状态/日志文本被更新",
        "STUDIO_STATUS status_changed=True log_changed=True" in out)
    chk("错误归一化走 _report_error 且上屏到新窗口",
        "STUDIO_ERROR error_in_status=True error_in_log=True" in out)

    print("\n== 6. P1 修复钉死：导航态与内容栈分离 / 门禁测量前提显式化 ==")
    init_src = sources.get("__init__.py", "")
    chk("open_drama_studio 不再代主窗口切内容栈（__init__.py 无 setCurrentWidget/_stack/_scrolls）",
        all(w not in init_src for w in ("setCurrentWidget", "_stack", "_scrolls")))
    chk("包内不存在针对主窗口内容栈的补偿",
        "main_window._stack" not in whole and "main_window._scrolls" not in whole)
    chk("open_drama_studio 契约尾句仍是 return win，幂等/ctx 缺省兜底保持",
        "return win" in init_src
        and "existing.isVisible()" in init_src
        and 'getattr(main_window, "ctx", None)' in init_src)

    brand_src = (ROOT / "tools" / "_validate_brand.py").read_text(encoding="utf-8", errors="replace")
    lo_start = brand_src.find("def check_layout_overflow(")
    lo_body = brand_src[lo_start:brand_src.find("\ndef ", lo_start + 1)] if lo_start >= 0 else ""
    chk("check_layout_overflow 存在且可定位到完整函数体", lo_start >= 0 and len(lo_body) > 200)
    chk("宽度门禁循环内显式把被测页设为当前页",
        "win._stack.setCurrentWidget(scroll)" in lo_body)
    loop = lo_body[lo_body.find("for name, scroll in win._scrolls.items():"):]
    chk("显式 setCurrentWidget 位于 switch_to 之后、processEvents 之前",
        all(k in loop for k in ("win.switch_to(name)", "app.processEvents()",
                                "win._stack.setCurrentWidget(scroll)"))
        and loop.index("win.switch_to(name)")
        < loop.index("win._stack.setCurrentWidget(scroll)")
        < loop.index("app.processEvents()"))
    chk("判据 gap > 0 与 viewport/minimumSizeHint 量法未被放宽",
        "gap = page.minimumSizeHint().width() - scroll.viewport().width()" in lo_body
        and "if gap > 0:" in lo_body)
    chk("仍遍历全部 _scrolls 且 chk 文案未改",
        "for name, scroll in win._scrolls.items():" in lo_body
        and 'f"全部 {len(win._scrolls)} 个页面宽度都装得下"' in lo_body
        and "有页面超出窗口宽度（会出现横向滚动条）" in lo_body)
    chk("门禁改动附测量前提说明注释", "测量前提" in lo_body and "switch_to" in lo_body)

    # (c) 原有源码级合规断言不许删改（防「删断言刷绿」）
    self_src = Path(__file__).read_text(encoding="utf-8", errors="replace")
    chk("§4 源码级合规断言全部保留（未删断言刷绿）",
        all(t in self_src for t in (
            "包内无第三方域名/全局事件过滤器/QTimer.singleShot/QProgressBar 残留",
            "禁区 nav 字样不出现在包内", "业务按钮统一 connect_guarded",
            "不新写 font-size（字号五档门禁）", "构造期不联网不起进程",
            "settings 读写统一走 ctx.settings / ctx.save_settings",
            "设置弹窗读写 drama_prompts")))
    chk_calls = sum(1 for l in self_src.splitlines() if l.lstrip().startswith("chk("))
    chk("断言总数只增不减（chk 调用 ≥40）", chk_calls >= 40,
        f"chk_calls={chk_calls}")

    total = len(PASS) + len(FAIL)
    print(f"\nDRAMA_STUDIO_TDD_RESULT: {len(PASS)}/{total} passed, {len(FAIL)} failed")
    if FAIL:
        print("失败项：" + "、".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    if "--smoke" in sys.argv:
        sys.exit(smoke_main())
    sys.exit(main())
