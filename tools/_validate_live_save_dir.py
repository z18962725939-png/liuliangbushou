# -*- coding: utf-8 -*-
"""门禁：直播录制保存目录「界面 / 引擎 / 录制历史」单一真相源。纯标准库。

★ 2026-11-28 真机事故：用户监控录制抖音直播 4 小时，产出 8.9GB 有效 mp4，
  但「打开保存目录」是空的、「录制历史」一条不显示，以为根本没录到。
  根因是两处默认值不一致：
    · LiveMonitor(save_dir=None) → 桌面/JustOneAPILiveRecordings
    · live_page._default_dir()   → 桌面/流量捕手直播
  引擎往前者写，界面扫后者。本门禁钉死以下事实，防止再次改崩：
    1. UI 常量 _ENGINE_DEFAULT_SUBDIR 与 LiveMonitor.SAVE_SUBDIR 完全一致；
    2. _default_dir() 优先取引擎实际 save_dir，兜底用引擎常量，绝不写死另一套；
    3. _refresh_history() 同时扫界面目录与引擎实际目录（合并去重），
       即使两处暂时不一致也能列出已录好的文件；
    4. record_history.scan_recordings_multi 真实行为：多目录合并 / 去重 /
       排除 .part / 空文件 / 按 mtime 倒序 / limit。

跑法：python tools/_validate_live_save_dir.py
负例：TC_VALIDATE_ROOT=<改坏后的副本目录> python tools/_validate_live_save_dir.py
"""
from __future__ import annotations

import ast
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

ROOT = os.environ.get("TC_VALIDATE_ROOT") or os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))
PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [OK ] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def find_func(src: str, name: str):
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    return None


def func_text(src: str, name: str) -> str:
    node = find_func(src, name)
    return ast.get_source_segment(src, node) or "" if node else ""


def code_strings(src: str, name: str) -> list[str]:
    """函数体里真正的代码字符串常量，排除 docstring（注释里的旧值不算回归）。"""
    node = find_func(src, name)
    if node is None:
        return []
    body = list(node.body)
    if (body and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)):
        body = body[1:]                       # 丢掉 docstring
    out: list[str] = []
    for stmt in body:
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                out.append(sub.value)
    return out


def module_str_const(src: str, name: str):
    for stmt in ast.parse(src).body:
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant):
            if any(isinstance(t, ast.Name) and t.id == name for t in stmt.targets):
                return stmt.value.value
    return None


def class_str_const(src: str, cls: str, name: str):
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ClassDef) and node.name == cls:
            for stmt in node.body:
                if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant):
                    if any(isinstance(t, ast.Name) and t.id == name for t in stmt.targets):
                        return stmt.value.value
    return None


LM = "justoneapi_collector/live_monitor.py"
LP = "gui_qt/pages/live_page.py"
RH = "justoneapi_collector/record_history.py"

print("== 1. 默认目录单一真相源（AST 读真常量，注释/字符串不算）==")
lm_src, lp_src, rh_src = read(LM), read(LP), read(RH)
engine_sub = class_str_const(lm_src, "LiveMonitor", "SAVE_SUBDIR")
ui_sub = module_str_const(lp_src, "_ENGINE_DEFAULT_SUBDIR")
check("引擎 LiveMonitor.SAVE_SUBDIR 存在且为字符串", isinstance(engine_sub, str))
check("UI 定义 _ENGINE_DEFAULT_SUBDIR 兜底常量", isinstance(ui_sub, str))
check("★ UI 兜底常量与引擎默认目录逐字一致", ui_sub == engine_sub,
      f"UI={ui_sub!r} 引擎={engine_sub!r}")
check("默认目录不是事故里的旧值『流量捕手直播』", engine_sub != "流量捕手直播")
check("引擎默认子目录确为 JustOneAPILiveRecordings",
      engine_sub == "JustOneAPILiveRecordings", repr(engine_sub))

print("\n== 2. _default_dir()：优先引擎实际目录，兜底用引擎常量 ==")
dd = func_text(lp_src, "_default_dir")
dd_strings = code_strings(lp_src, "_default_dir")
check("_default_dir 存在", bool(dd))
check("★ 优先读取引擎实际 save_dir（dm.save_dir / getattr）",
      "getattr" in dd and "save_dir" in dd and "dm" in dd)
check("★ 兜底引用 LiveMonitor.SAVE_SUBDIR（不是自己写死目录名）",
      "LiveMonitor.SAVE_SUBDIR" in dd or "SAVE_SUBDIR" in dd)
check("★ 代码里没有再写死『流量捕手直播』", "流量捕手直播" not in dd_strings,
      f"发现旧值：{[s for s in dd_strings if '流量捕手直播' in s]}")
check("桌面路径算法与引擎一致（Path.home()/Desktop）",
      'Path.home() / "Desktop"' in dd and "desktop.exists()" in dd)
check("引擎 save_dir 为 None 时也用同一子目录构造默认值",
      "desktop / subdir" in dd)
check("创建目录失败不让页面崩（try/except OSError）", "OSError" in dd)
hd = func_text(lp_src, "_history_dir")
check("录制历史目录回退到 _default_dir()", "_default_dir()" in hd)

print("\n== 3. _refresh_history()：界面目录 + 引擎实际目录合并 ==")
rh = func_text(lp_src, "_refresh_history")
check("_refresh_history 存在", bool(rh))
check("★ 调用 scan_recordings_multi（多目录合并）", "scan_recordings_multi" in rh)
check("★ 读取引擎实际 save_dir 并追加为第二个扫描目录",
      "getattr" in rh and "save_dir" in rh and "actual" in rh and "dirs.append" in rh)
check("★ 界面目录仍是第一个扫描目录", "_history_dir()" in rh)
check("不再只扫一个目录（没有裸 scan_recordings( 单目录调用）",
      "scan_recordings(" not in rh)
check("只读，不改动任何录制文件", "unlink" not in rh and "rename" not in rh and "replace(" not in rh)

print("\n== 4. record_history.scan_recordings_multi 真实行为（临时目录，不碰用户文件）==")
# 从被测 ROOT 直接加载模块，避免依赖工作区 sys.path（负例副本也能跑）
spec = importlib.util.spec_from_file_location("_tc_record_history_under_test",
                                              os.path.join(ROOT, RH))
mod = importlib.util.module_from_spec(spec)
# ★ dataclass 在 _process_class 里要查 sys.modules[cls.__module__].__dict__，
#   动态加载的模块必须先注册，否则抛 AttributeError: 'NoneType' has no attribute '__dict__'
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)
check("纯函数 scan_recordings_multi 存在", callable(getattr(mod, "scan_recordings_multi", None)))

with tempfile.TemporaryDirectory(prefix="tc_live_dir_") as tmp:
    a = Path(tmp) / "engine_dir"
    b = Path(tmp) / "ui_dir"
    a.mkdir(); b.mkdir()
    # 引擎目录：2 个有效 mp4 + 1 个 .part 残片 + 1 个空 mp4
    (a / "直播_A.mp4").write_bytes(b"\x00" * 2048)
    (a / "直播_B.mp4").write_bytes(b"\x00" * 4096)
    (a / "直播_C.mp4.part").write_bytes(b"\x00" * 9999)
    (a / "空文件.mp4").write_bytes(b"")
    (b / "直播_D.mp4").write_bytes(b"\x00" * 1024)
    # 指定不同 mtime，验证倒序
    now = 1_700_000_000
    for i, p in enumerate((a / "直播_A.mp4", a / "直播_B.mp4", b / "直播_D.mp4")):
        os.utime(p, (now + i * 100, now + i * 100))

    one = mod.scan_recordings(a)
    check("单目录扫描只列 2 个有效 mp4", len(one) == 2, str([r.name for r in one]))
    check("★ .part 残片被排除", all(not r.name.endswith(".part") for r in one))
    check("★ 空文件被排除", all(r.size > 0 for r in one))

    merged = mod.scan_recordings_multi([a, b])
    check("★ 合并扫描覆盖引擎目录 + 界面目录（3 个文件）", len(merged) == 3,
          str([r.name for r in merged]))
    check("★ 合并结果按修改时间倒序",
          [r.mtime for r in merged] == sorted((r.mtime for r in merged), reverse=True))
    check("★ 同一目录重复传入不会重复列出",
          len(mod.scan_recordings_multi([a, a, b, b])) == 3)
    check("★ 界面目录为空时仍能列出引擎目录里的录制（事故场景）",
          len(mod.scan_recordings_multi([b / "不存在的目录", a])) == 2)
    check("★ 只传界面空目录时确实为空（证明合并扫描是必要兜底）",
          len(mod.scan_recordings_multi([b / "不存在的目录"])) == 0)
    check("limit 生效", len(mod.scan_recordings_multi([a, b], limit=2)) == 2)
    check("空列表 / None 目录不抛异常",
          mod.scan_recordings_multi([]) == [] and mod.scan_recordings_multi([None, ""]) == [])
    check("结果只含 *.mp4（不含 .part）",
          all(r.name.lower().endswith(".mp4") for r in merged))

print("\n== 5. 事故产物仍在原处（只读确认，不移动不删除）==")
# 仅作提示，不作为通过条件：客户文件可能已被移走，门禁不能因为文件不在就报红
print("   （历史事故文件：桌面/JustOneAPILiveRecordings/直播_刘润_*.mp4，8.9GB，ffprobe 可读 4:13:12）")

print(f"\n结果：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
