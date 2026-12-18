# -*- coding: utf-8 -*-
"""drama_studio 发版阻断项修复的 TDD 钉子（脚本式 chk 断言）。

先红后绿：本文件先于 window.py / settings_dialog.py 的修复落地，跑一次记录
三条 P1 的红，再跑一次记录绿。主进程只做源码 / 纯数据断言；完整 QWidget
树一律在 --smoke 子进程里离屏构造（本机 Qt teardown 有段错误风险）。

钉死的三条 P1（外加两条 P2 的可见性）：
  P1-A headless 引擎：engine.isVisible() 必须为 False，且桥接 / 资产库 reparent
       / 9 个 out-tab / 动作按钮全都不被 hide() 连累；
  P1-B 「📋 分段复制后缀」是真模板编辑器，save_all 回写同一份 drama_prompts；
  P1-C 「刷新流程状态」emit 后 studio_status / studio_log / toast 至少一处变化；
  P2-4 一键全流程双栏面板（左勾选 / 右参数）存在且返回值语义与 extras 一致；
  P2-2 「导入分镜」按钮有与导入内容一致的说明。

运行：QT_QPA_PLATFORM=offscreen C:/Python310/python.exe tests/_test_drama_studio_spec.py
"""
from __future__ import annotations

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
    (PASS if cond else FAIL).append(name)
    line = f"{'OK ' if cond else 'XX '} {name}"
    if extra:
        line += f"  — {extra}"
    print(line)


def smoke_main() -> int:
    from PySide6.QtWidgets import (QApplication, QDialog, QPlainTextEdit,
                                   QPushButton, QWidget)
    from gui_qt.pages._base import AppContext
    import gui_qt.drama_studio as ds
    from gui_qt.drama_studio import settings_dialog as sd
    from gui_qt.drama_studio import tokens
    from gui_qt.drama_studio import window as sw
    StudioAutoFlowDialog = getattr(sw, "StudioAutoFlowDialog", None)

    app = QApplication.instance() or QApplication([])
    ctx = AppContext()
    win = ds.DramaStudioWindow(ctx)
    win.show()
    app.processEvents()
    e = win.engine

    def emit(key, value):
        print(f"SPEC {key}={value}")

    # ── P1-A ────────────────────────────────────────────────────
    emit("engine_visible", e.isVisible())
    emit("engine_hidden", e.isHidden())
    emit("engine_tree", len(e.findChildren(QWidget)))
    emit("bridged", win.bridged_count)
    emit("bridge_status", getattr(e, "status", None) is win.studio_status)
    emit("bridge_log", getattr(e, "log", None) is win.studio_log)
    emit("bridge_progress",
         getattr(e, "script_progress", None) is win.studio_progress)
    emit("bridge_work_status",
         getattr(e, "work_status", None) is win.studio_work_status)
    emit("actions", len(win.action_buttons))
    emit("action_map", len(tokens.ACTIONS))
    # 动作按钮全量接线完整性：每个映射文案都有按钮、每个按钮都进了接线清单
    all_action_btns = (set(win._action_by_label.values())
                       | set(win._studio_action_by_label.values()))
    emit("action_buttons_present",
         all(l in win._action_by_label for l, *_ in tokens.ACTIONS)
         and all(l in win._studio_action_by_label for l, *_ in tokens.STUDIO_ACTIONS))
    emit("action_buttons_wired",
         all(b in win.action_buttons for b in all_action_btns))
    # 9 个 out-tab 逐个点，验证 hide() 后仍旧能切页
    tabs_ok = True
    for b in win.out_tab_buttons:
        key = b.property("studio_tab_key")
        b.click()
        app.processEvents()
        if win.out_stack.currentWidget() is not win.out_panes[key]:
            tabs_ok = False
    emit("out_tabs", len(win.out_tab_buttons))
    emit("out_tabs_ok", tabs_ok)
    # 资产库：engine.assets_view reparent 到窗口后仍可见，二次调用不重复
    view = getattr(e, "assets_view", None)
    win._studio_assets()
    app.processEvents()
    n1 = win.assets_host_l.count()
    vis1 = bool(view is not None and view.isVisible()
                and view.parent() is win.assets_host)
    win._studio_assets()
    app.processEvents()
    n2 = win.assets_host_l.count()
    emit("assets_reparent_visible", vis1)
    emit("assets_host_count", n1)
    emit("assets_twice_stable", n1 == n2 and n1 >= 1)

    # ── P1-B ────────────────────────────────────────────────────
    dlg = sd.StudioSettingsDialog(win, ctx)
    dlg.show()
    app.processEvents()
    nav_names = tuple(dlg.nav.item(i).text() for i in range(dlg.nav.count()))
    emit("nav_count", dlg.nav.count())
    emit("panes", len(dlg.panes))
    emit("stack", dlg.stack.count())
    emit("nav_order", "|".join(nav_names) == "|".join(n[1] for n in tokens.SETTINGS_NAV))
    emit("nav_width", dlg.nav.width())
    pane = dlg.stack.widget(10)
    emit("copy_pane", isinstance(pane, getattr(sd, "_CopyPane", ())))
    emit("copy_editor", isinstance(getattr(pane, "copy_edit", None), QPlainTextEdit))
    emit("copy_not_params_mirror", not hasattr(pane, "edits"))
    emit("copy_hint", bool(getattr(pane, "hint", None) is not None
                          and pane.hint.text().strip()))
    # save_all 真回写：仅替换落盘动作为记录器，避免污染本机 config.json，
    # 同时验证 ctx.settings 被写入且 ctx.save_settings 确实被调用。
    saved = {"called": 0}
    real_save = ctx.save_settings
    ctx.save_settings = lambda: (saved.__setitem__("called", saved["called"] + 1), True)[1]
    try:
        if hasattr(pane, "copy_edit"):
            pane.copy_edit.setPlainText("后缀模板A-$index")
        dlg.save_all()
        emit("copy_saved_value",
             str((ctx.settings.get("drama_prompts") or {}).get(
                 getattr(sd, "COPY_SUFFIX_KEY", ""), "")))
        emit("copy_saved_called", saved["called"])
        dlg2 = sd.StudioSettingsDialog(win, ctx)
        emit("copy_roundtrip",
             hasattr(dlg2.stack.widget(10), "copy_edit")
             and dlg2.stack.widget(10).copy_edit.toPlainText() == "后缀模板A-$index")
        dlg2.deleteLater()
    finally:
        ctx.save_settings = real_save

    # ── P1-C ────────────────────────────────────────────────────
    btn = win._action_by_label.get("刷新流程状态")
    before = (win.studio_status.text(), win.studio_log.toPlainText(),
              win.toast.text(), win.toast.isVisible())
    if btn is not None:
        btn.click()
        app.processEvents()
    after = (win.studio_status.text(), win.studio_log.toPlainText(),
             win.toast.text(), win.toast.isVisible())
    changed = [x != y for x, y in zip(before, after)]
    emit("refresh_changed", "".join("1" if x else "0" for x in changed))
    emit("refresh_status_text", after[0][:80].replace("\n", " "))
    emit("refresh_log_lines", len(after[1].splitlines()))
    emit("flow_status_visible", hasattr(win, "flow_status_label")
         and win.flow_status_label.isVisible())
    emit("flow_counts_text",
         getattr(win, "flow_counts_label", None).text()[:60].replace("\n", " ")
         if hasattr(win, "flow_counts_label") else "")

    # ── P2-4 / P2-2 ─────────────────────────────────────────────
    af = StudioAutoFlowDialog(win) if StudioAutoFlowDialog is not None else None
    emit("panel_two_columns", bool(getattr(af, "step_column", None)
                                   and getattr(af, "field_column", None)))
    emit("panel_extras_keys", ",".join(sorted(af.extras().keys())) if af else "")
    emit("panel_mirrors_controls",
         bool(getattr(af, "sec_box", None) and getattr(af, "retry_spin", None)))
    imp = win._action_by_label.get("导入分镜")
    emit("import_hint", getattr(tokens, "IMPORT_STORYBOARD_HINT", "\0")[:12]
         in (imp.toolTip() if imp else ""))
    if af is not None:
        af.deleteLater()
    # 真实回调：点「一键全流程」→ 面板确认 → 引擎既有 _run_auto_flow 被调用，
    # 且面板 extras 在作用域内喂给引擎工厂；不改业务路径、不弹阻塞对话框。
    if StudioAutoFlowDialog is not None:
        import gui_qt.pages.drama_page as dp
        calls = []
        original_factory = dp._AutoFlowDialog
        original_run = e._run_auto_flow
        original_exec = StudioAutoFlowDialog.exec

        def fake_exec(self):
            self.step_boxes["video"].setChecked(True)
            self.field_suffix_edit.setText("CALLBACK_OK")
            for b in self.findChildren(QPushButton):
                if b.text() == "开始":
                    b.click()          # 走面板真实的「开始」回调（apply_params + accept）
                    break
            return QDialog.DialogCode.Accepted

        def fake_run():
            calls.append(dp._AutoFlowDialog(None).extras())

        StudioAutoFlowDialog.exec = fake_exec
        e._run_auto_flow = fake_run
        try:
            win._action_by_label["一键全流程"].click()
            app.processEvents()
        finally:
            StudioAutoFlowDialog.exec = original_exec
            e._run_auto_flow = original_run
        emit("panel_callback", str(calls))
        emit("panel_factory_restored", dp._AutoFlowDialog is original_factory)
        emit("panel_params_written", win.suffix_edit.text() == "CALLBACK_OK")
    dlg.close()
    win.close()
    print("SPEC_OK")
    return 0


def main() -> int:
    from gui_qt.drama_studio import tokens

    print("== 1. 静态契约（不需构造 Qt 树）==")
    chk("12 个 settings-nav 名称顺序固定",
        tuple(n[1] for n in tokens.SETTINGS_NAV) ==
        ("S01 纠错", "S02 洗稿", "S03 产品替换", "S04 分镜提取",
         "S05 角色提取", "S06 场景提取", "S07 道具提取",
         "S08 宫格分镜图", "S09 视频提示词", "S11 视频前后缀",
         "📋 分段复制后缀", "📡 API配置"))
    chk("9 个 out-tab 名称顺序固定",
        tuple(t[1] for t in tokens.OUT_TABS) ==
        ("洗稿", "产品", "分镜", "镜头优化", "角色", "场景", "道具", "画图", "剧本总览"))
    chk("「刷新流程状态」映射仍是 DramaPage 既有方法",
        any(l == "刷新流程状态" and m == "_refresh_flow_status"
            for l, m, _a, _g in tokens.ACTIONS))
    chk("「一键全流程」映射仍是 DramaPage 既有方法",
        any(l == "一键全流程" and m == "_run_auto_flow"
            for l, m, _a, _g in tokens.ACTIONS))
    src = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                    for p in sorted((ROOT / "gui_qt" / "drama_studio").glob("*.py")))
    chk("窗口构造里 setParent 后显式 hide 引擎", "self.engine.hide()" in src)
    chk("包内仍无子进程 / 联网 / 全局事件过滤器",
        not any(w in src for w in ("subprocess.", "QProcess", "requests.",
                                   "httpx.", "installEventFilter",
                                   "QTimer.singleShot", "QProgressBar(")))
    chk("包内不写 font-size / setFont", "font-size" not in src and "setFont(" not in src)

    print("\n== 2. 离屏实证（子进程隔离）==")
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
    stats = {}
    for line in out.splitlines():
        if line.startswith("SPEC "):
            k, _, v = line[5:].partition("=")
            stats[k] = v
    print("\n".join(out.strip().splitlines()[-24:])[:1800])
    chk("离屏子进程无异常且打印 SPEC_OK",
        "SPEC_OK" in out and r is not None and r.returncode == 0,
        f"rc={getattr(r, 'returncode', 'N/A')}")

    def hit(key, want="True"):
        return stats.get(key) == want

    print("\n== 3. P1-A headless 引擎 ==")
    chk("engine_visible=False（正常态不残留旧页）", hit("engine_visible", "False"),
        str(stats.get("engine_visible")))
    chk("engine_hidden=True", hit("engine_hidden", "True"))
    chk("engine 控件树仍在（不回收、不重建）",
        stats.get("engine_tree", "0").isdigit() and int(stats.get("engine_tree", "0")) > 100,
        f"tree={stats.get('engine_tree')}")
    chk("bridge 覆盖数 ≥ 65", stats.get("bridged", "0").isdigit()
        and int(stats.get("bridged", "0")) >= 65, f"bridged={stats.get('bridged')}")
    chk("状态桥接 status/log/progress/work_status 全 True",
        all(hit(k) for k in ("bridge_status", "bridge_log",
                             "bridge_progress", "bridge_work_status")))
    chk("动作按钮接线数 ≥ 映射条数",
        stats.get("actions", "0").isdigit()
        and int(stats.get("actions", "0")) >= int(stats.get("action_map", "1")))
    chk("所有动作按钮都有真实接线（文案→按钮→接线清单）",
        hit("action_buttons_present") and hit("action_buttons_wired"))
    chk("9 个 out-tab 全部可切页", stats.get("out_tabs") == "9" and hit("out_tabs_ok"))
    chk("assets_view reparent 后仍可见", hit("assets_reparent_visible"))
    chk("_studio_assets 二次调用不重复添加", hit("assets_twice_stable"),
        f"count={stats.get('assets_host_count')}")

    print("\n== 4. P1-B 分段复制后缀真编辑器 ==")
    chk("12 nav / 12 panes / 12 stack 且名称顺序一致",
        stats.get("nav_count") == "12" and stats.get("panes") == "12"
        and stats.get("stack") == "12" and hit("nav_order"))
    chk("nav_width=200", stats.get("nav_width") == "200")
    chk("第 11 页是真 _CopyPane（不是 3 个分镜参数镜像）",
        hit("copy_pane") and hit("copy_not_params_mirror"))
    chk("编辑器是 QPlainTextEdit 且有可见说明文案",
        hit("copy_editor") and hit("copy_hint"))
    chk("save_all 回写 ctx.settings['drama_prompts'] 专属键",
        stats.get("copy_saved_value") == "后缀模板A-$index"
        and stats.get("copy_saved_called") == "1")
    chk("重开设置弹窗能读回模板（同一份配置）", hit("copy_roundtrip"))

    print("\n== 5. P1-C 刷新流程状态可观测 ==")
    chk("emit 后 status / log / toast 至少一处变化",
        any(c == "1" for c in stats.get("refresh_changed", "0000")),
        f"changed={stats.get('refresh_changed')} text={stats.get('refresh_status_text')}")
    chk("窗口「流程配置」下有可见 flow_status_label",
        hit("flow_status_visible"), f"counts={stats.get('flow_counts_text')}")

    print("\n== 6. P2-4 / P2-2 ==")
    chk("一键全流程双栏面板（左勾选 / 右参数）存在", hit("panel_two_columns"))
    chk("面板 extras 语义与 _AutoFlowDialog 一致",
        stats.get("panel_extras_keys") == "clip,video,voice")
    chk("右栏参数镜像窗口既有控件", hit("panel_mirrors_controls"))
    chk("「导入分镜」按钮带与内容一致的说明", hit("import_hint"))
    chk("一键全流程点按后面板 extras 交给引擎真实方法",
        stats.get("panel_callback") ==
        "[{'video': True, 'voice': False, 'clip': False}]",
        str(stats.get("panel_callback")))
    chk("作用域内工厂替换已还原", hit("panel_factory_restored"))
    chk("右栏参数确认后写回工作台控件", hit("panel_params_written"))

    total = len(PASS) + len(FAIL)
    print(f"\nDRAMA_STUDIO_SPEC_RESULT: {len(PASS)}/{total} passed, {len(FAIL)} failed")
    if FAIL:
        print("失败项：" + "、".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    if "--smoke" in sys.argv:
        sys.exit(smoke_main())
    sys.exit(main())
