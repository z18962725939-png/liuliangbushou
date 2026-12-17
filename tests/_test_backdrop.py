# -*- coding: utf-8 -*-
"""Win11 Mica 云母背景模块的 TDD 回归测试（先红后绿）。

动手前钉死的 Seam（要测的公共接口）：
  1. ``is_win11_22000_plus() -> bool``
     能抓到：Win10/Win11/边界/非 Windows/build 解析失败各分支；
     漏掉：真实系统 DWM 是否渲染 Mica（由 seam 2 假 dwmapi 覆盖）。
  2. ``apply_mica(win, mode='dark') -> bool``
     能抓到：Win11 设 38/2、best-effort 设 17/1、非 Win11/非 Windows 短路、
             无效句柄、任何异常一律静默 False；
     漏掉：真机 DWM 渲染结果（系统边界无法在单元测试里验证）。
  3. ``on_theme_changed(win, mode)``
     能抓到：dark/light 都能走、重设 Mica、同步沉浸式标题栏、调用链不抛；
     漏掉：用户肉眼看到的主题效果。
  4. ``read_backdrop(win) -> int | None``
     能抓到：假实现返回值透传、失败/异常/非 Windows 返回 None；
     漏掉：真实 DWM 状态。
  5. 五个 DWM 命名常量
     能抓到：常量值被误改成魔法数字或错号；漏掉：常量语义是否合用（文档审查）。

断言一律用独立真值（写死的整数/字符串字面量），不从被测模块读取、不重算。
DWM 是真系统边界，用两个 adapter（假 dwmapi / 真 dwmapi）构成真 seam；
只注入假 dwmapi，不改任何真实系统状态、不改任何现有源文件。

跑法：C:/Python310/python.exe tests/_test_backdrop.py
"""
from __future__ import annotations

import ctypes
import platform
import sys
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PASS: list[str] = []
FAIL: list[str] = []


def chk(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  [{'OK ' if ok else 'FAIL'}] {name}" + (f"  {detail}" if not ok else ""))


@contextmanager
def patched(obj, attr: str, value):
    """临时替换模块属性，退出时无条件恢复——避免测试间互相污染。"""
    old = getattr(obj, attr)
    setattr(obj, attr, value)
    try:
        yield
    finally:
        setattr(obj, attr, old)


# 红阶段：模块尚未实现，这里会 ModuleNotFoundError，exit 1（真实 stdout 入报告）。
import gui_qt.backdrop as backdrop  # noqa: E402
from gui_qt import titlebar as titlebar_mod  # noqa: E402


def _ver(version: str, build: str) -> tuple:
    return (version, build, "SP0", "Multiprocessor Free")


class FakeWin:
    """给出可控 winId() 的窗口替身。"""

    def __init__(self, hwnd: int = 0x1234):
        self._hwnd = hwnd

    def winId(self):
        return self._hwnd


class BoomWin:
    """winId() 直接抛异常的窗口替身。"""

    def winId(self):
        raise RuntimeError("no hwnd")


class CountingDwmapi:
    """仅断言「不应被调用」：任何调用都计数并抛错以暴露误调用。"""

    def __init__(self):
        self.calls = 0

    def DwmSetWindowAttribute(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError("不应调用 DWM")

    def DwmGetWindowAttribute(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError("不应调用 DWM")


class FakeDwmapi:
    """假 dwmapi：记录调用参数、可注入返回值/失败码/异常。"""

    def __init__(self, set_hr=0, get_value=None, get_hr=0,
                 raise_set=False, raise_get=False, fail_attrs=()):
        self.set_hr = set_hr
        self.get_value = get_value
        self.get_hr = get_hr
        self.raise_set = raise_set
        self.raise_get = raise_get
        self.fail_attrs = set(fail_attrs)
        self.set_calls: list[tuple] = []
        self.get_calls: list[tuple] = []

    @staticmethod
    def _read(ptr) -> int:
        return ctypes.cast(ptr, ctypes.POINTER(ctypes.c_int)).contents.value

    @staticmethod
    def _write(ptr, value: int) -> None:
        ctypes.cast(ptr, ctypes.POINTER(ctypes.c_int)).contents.value = value

    def DwmSetWindowAttribute(self, hwnd, attr, ptr, size):
        self.set_calls.append((attr, self._read(ptr), size))
        if self.raise_set:
            raise RuntimeError("dwmapi set boom")
        if attr in self.fail_attrs:
            return 1
        return self.set_hr

    def DwmGetWindowAttribute(self, hwnd, attr, ptr, size):
        self.get_calls.append((attr, size))
        if self.raise_get:
            raise RuntimeError("dwmapi get boom")
        if self.get_value is not None:
            self._write(ptr, self.get_value)
        return self.get_hr


# ---- Seam 5：DWM 常量（独立真值：直接写死整数）---------------------------
print("== 5. DWM 命名常量 ==")
chk("DWMWA_SYSTEMBACKDROP_TYPE == 38",
    backdrop.DWMWA_SYSTEMBACKDROP_TYPE == 38,
    str(backdrop.DWMWA_SYSTEMBACKDROP_TYPE))
chk("DWMSBT_MAINWINDOW == 2",
    backdrop.DWMSBT_MAINWINDOW == 2, str(backdrop.DWMSBT_MAINWINDOW))
chk("DWMSBT_TRANSIENTWINDOW == 3",
    backdrop.DWMSBT_TRANSIENTWINDOW == 3, str(backdrop.DWMSBT_TRANSIENTWINDOW))
chk("DWMWA_USE_HOSTBACKDROPBRUSH == 17",
    backdrop.DWMWA_USE_HOSTBACKDROPBRUSH == 17,
    str(backdrop.DWMWA_USE_HOSTBACKDROPBRUSH))
chk("DWMWA_USE_IMMERSIVE_DARK_MODE == 20",
    backdrop.DWMWA_USE_IMMERSIVE_DARK_MODE == 20,
    str(backdrop.DWMWA_USE_IMMERSIVE_DARK_MODE))


# ---- Seam 1：版本探测 ----------------------------------------------------
print("== 1. is_win11_22000_plus 版本探测 ==")
with patched(sys, "platform", "win32"), patched(platform, "win32_ver", lambda: _ver("10", "19045")):
    chk("Win10 build 19045 → False（静默降级）",
        backdrop.is_win11_22000_plus() is False)
with patched(sys, "platform", "win32"), patched(platform, "win32_ver", lambda: _ver("11", "22000")):
    chk("Win11 build 22000 → True",
        backdrop.is_win11_22000_plus() is True)
with patched(sys, "platform", "win32"), patched(platform, "win32_ver", lambda: _ver("10", "10.0.19041")):
    chk("真机格式 build='10.0.19041' → False",
        backdrop.is_win11_22000_plus() is False)
with patched(sys, "platform", "win32"), patched(platform, "win32_ver", lambda: _ver("10", "10.0.22631")):
    chk("真机格式 build='10.0.22631' → True",
        backdrop.is_win11_22000_plus() is True)
with patched(sys, "platform", "win32"), patched(platform, "win32_ver", lambda: _ver("11", "21999")):
    chk("build 21999（临界下）→ False",
        backdrop.is_win11_22000_plus() is False)
with patched(sys, "platform", "win32"), patched(platform, "win32_ver", lambda: _ver("11", "22000")):
    chk("build 22000（临界）→ True",
        backdrop.is_win11_22000_plus() is True)
with patched(sys, "platform", "darwin"), patched(platform, "win32_ver", lambda: _ver("11", "22000")):
    chk("非 Windows 即使 build=22000 → False",
        backdrop.is_win11_22000_plus() is False)
with patched(sys, "platform", "win32"), patched(platform, "win32_ver", lambda: _ver("11", "")):
    chk("build 为空 → False（解析失败不抛）",
        backdrop.is_win11_22000_plus() is False)
with patched(sys, "platform", "win32"), patched(platform, "win32_ver", lambda: _ver("11", "unknown")):
    chk("build 非数字 → False",
        backdrop.is_win11_22000_plus() is False)


def _boom_ver():
    raise RuntimeError("win32_ver boom")


with patched(sys, "platform", "win32"), patched(platform, "win32_ver", _boom_ver):
    chk("win32_ver 抛异常 → False 不抛",
        backdrop.is_win11_22000_plus() is False)


# ---- Seam 2：apply_mica 非 Win11 / 非 Windows 静默降级 --------------------
print("== 2. apply_mica 静默降级分支 ==")
win = FakeWin()
spy = CountingDwmapi()
with patched(backdrop, "is_win11_22000_plus", lambda: False), patched(backdrop, "_dwmapi", lambda: spy):
    try:
        r = backdrop.apply_mica(win, "dark")
        chk("非 Win11 apply_mica 返回 False", r is False, repr(r))
    except Exception as exc:  # noqa: BLE001
        chk("非 Win11 apply_mica 不抛异常", False, repr(exc))
    chk("非 Win11 完全不调 DWM", spy.calls == 0, f"calls={spy.calls}")

spy = CountingDwmapi()
with patched(sys, "platform", "linux"), patched(backdrop, "is_win11_22000_plus", lambda: True), patched(backdrop, "_dwmapi", lambda: spy):
    try:
        r = backdrop.apply_mica(win)
        chk("非 Windows apply_mica 返回 False", r is False, repr(r))
    except Exception as exc:  # noqa: BLE001
        chk("非 Windows apply_mica 不抛异常", False, repr(exc))
    chk("非 Windows 完全不调 DWM", spy.calls == 0, f"calls={spy.calls}")


# ---- Seam 3：apply_mica Win11 真 Mica -------------------------------------
print("== 3. apply_mica Win11 调用 DWM ==")
fake = FakeDwmapi(set_hr=0)
with patched(sys, "platform", "win32"), patched(backdrop, "is_win11_22000_plus", lambda: True), patched(backdrop, "_dwmapi", lambda: fake):
    try:
        r = backdrop.apply_mica(win, "dark")
        chk("Win11 apply_mica 返回 True", r is True, repr(r))
    except Exception as exc:  # noqa: BLE001
        chk("Win11 apply_mica 不抛异常", False, repr(exc))
    chk("DwmSetWindowAttribute 设了 38/2（Mica）",
        any(a == 38 and v == 2 for a, v, s in fake.set_calls), repr(fake.set_calls))
    chk("所有写入宽度 4 字节（BOOL/DWORD）",
        bool(fake.set_calls) and all(s == 4 for a, v, s in fake.set_calls),
        repr(fake.set_calls))
    chk("best-effort 设了 17/1（宿主背景画刷）",
        any(a == 17 and v == 1 for a, v, s in fake.set_calls), repr(fake.set_calls))

# Mica 主调用失败 → False
fake = FakeDwmapi(set_hr=0, fail_attrs=(38,))
with patched(sys, "platform", "win32"), patched(backdrop, "is_win11_22000_plus", lambda: True), patched(backdrop, "_dwmapi", lambda: fake):
    chk("38 号设置失败 → False", backdrop.apply_mica(win) is False)

# 17 号 best-effort 失败但 38 成功 → 仍 True
fake = FakeDwmapi(set_hr=0, fail_attrs=(17,))
with patched(sys, "platform", "win32"), patched(backdrop, "is_win11_22000_plus", lambda: True), patched(backdrop, "_dwmapi", lambda: fake):
    chk("17 号 best-effort 失败不影响主结果 → True",
        backdrop.apply_mica(win) is True)

# dwmapi 抛异常 → False
fake = FakeDwmapi(raise_set=True)
with patched(sys, "platform", "win32"), patched(backdrop, "is_win11_22000_plus", lambda: True), patched(backdrop, "_dwmapi", lambda: fake):
    try:
        chk("dwmapi 抛异常 → False 不抛",
            backdrop.apply_mica(win) is False)
    except Exception as exc:  # noqa: BLE001
        chk("dwmapi 抛异常 → False 不抛", False, repr(exc))

# 无效句柄 → False 且不调 DWM
spy = CountingDwmapi()
with patched(sys, "platform", "win32"), patched(backdrop, "is_win11_22000_plus", lambda: True), patched(backdrop, "_dwmapi", lambda: spy):
    try:
        chk("winId()==0 → False", backdrop.apply_mica(FakeWin(0)) is False)
    except Exception as exc:  # noqa: BLE001
        chk("winId()==0 → False", False, repr(exc))
    chk("winId()==0 不调 DWM", spy.calls == 0, f"calls={spy.calls}")

# winId 抛异常 → False
with patched(sys, "platform", "win32"), patched(backdrop, "is_win11_22000_plus", lambda: True), patched(backdrop, "_dwmapi", lambda: CountingDwmapi()):
    try:
        chk("winId() 抛异常 → False 不抛",
            backdrop.apply_mica(BoomWin()) is False)
    except Exception as exc:  # noqa: BLE001
        chk("winId() 抛异常 → False 不抛", False, repr(exc))


# ---- Seam 4：on_theme_changed 主题联动 ------------------------------------
print("== 4. on_theme_changed 主题联动 ==")


def _theme_probe(mode: str, tb_impl, is_win11=True):
    fake = FakeDwmapi()
    with patched(sys, "platform", "win32"), \
         patched(backdrop, "is_win11_22000_plus", lambda: is_win11), \
         patched(backdrop, "_dwmapi", lambda: fake), \
         patched(titlebar_mod, "apply_native_titlebar", tb_impl):
        try:
            result = backdrop.on_theme_changed(win, mode)
            err = None
        except Exception as exc:  # noqa: BLE001
            result, err = None, exc
    return result, err, fake.set_calls


for mode in ("dark", "light"):
    seen = []

    def _tb(w, m, seen=seen):
        seen.append(m)
        return True

    result, err, set_calls = _theme_probe(mode, _tb)
    chk(f"on_theme_changed({mode}) 不抛", err is None, repr(err))
    chk(f"on_theme_changed({mode}) 同步标题栏 mode={mode}",
        seen == [mode], repr(seen))
    chk(f"on_theme_changed({mode}) 重设 Mica 38/2",
        any(a == 38 and v == 2 for a, v, s in set_calls), repr(set_calls))


def _boom_tb(w, m):
    raise RuntimeError("titlebar boom")


result, err, _ = _theme_probe("dark", _boom_tb)
chk("标题栏调用抛异常时 on_theme_changed 仍不抛", err is None, repr(err))
result, err, _ = _theme_probe("dark", lambda w, m: False, is_win11=False)
chk("非 Win11 下 on_theme_changed 不抛（Win10 降级）", err is None, repr(err))


# ---- Seam 5：read_backdrop 读回自检 ---------------------------------------
print("== 5. read_backdrop 读回自检 ==")
fake = FakeDwmapi(get_value=2, get_hr=0)
with patched(sys, "platform", "win32"), patched(backdrop, "_dwmapi", lambda: fake):
    chk("read_backdrop 透传假值 2", backdrop.read_backdrop(win) == 2,
        repr(backdrop.read_backdrop(win)))
    chk("read_backdrop 用属性 38 读回",
        bool(fake.get_calls) and fake.get_calls[0][0] == 38, repr(fake.get_calls))

fake = FakeDwmapi(get_value=2, get_hr=1)
with patched(sys, "platform", "win32"), patched(backdrop, "_dwmapi", lambda: fake):
    chk("DwmGet 返回失败码 → None", backdrop.read_backdrop(win) is None)

fake = FakeDwmapi(get_value=2, raise_get=True)
with patched(sys, "platform", "win32"), patched(backdrop, "_dwmapi", lambda: fake):
    try:
        chk("DwmGet 抛异常 → None 不抛", backdrop.read_backdrop(win) is None)
    except Exception as exc:  # noqa: BLE001
        chk("DwmGet 抛异常 → None 不抛", False, repr(exc))

with patched(sys, "platform", "darwin"), patched(backdrop, "_dwmapi", lambda: CountingDwmapi()):
    chk("非 Windows read_backdrop → None", backdrop.read_backdrop(win) is None)
with patched(sys, "platform", "win32"), patched(backdrop, "_dwmapi", lambda: CountingDwmapi()):
    chk("winId()==0 read_backdrop → None",
        backdrop.read_backdrop(FakeWin(0)) is None)
    chk("winId() 抛异常 read_backdrop → None",
        backdrop.read_backdrop(BoomWin()) is None)


print()
print(f"结果: {len(PASS)} 通过 / {len(FAIL)} 失败")
if FAIL:
    print("失败项:")
    for f in FAIL:
        print("  " + f)
    sys.exit(1)
