"""Win11 Mica 云母背景（DWM 系统背景材质），Win10 静默降级（2026-12-17）。

★ 双轨策略（承接用户「重做精装外壳，达到网易云 / Spotify 观感」诉求）
  真 Mica 只在 Windows 11 build 22000+ 生效。客户机是 Win10 build 19045
  （诊断报告事实），真机绝无 Mica。所以本模块是**双轨**：
    - Win11 build >= 22000：DwmSetWindowAttribute 设 38/2（DWMSBT_MAINWINDOW），
      窗口获得 Mica 材质；再 best-effort 设 17/1（宿主背景画刷）。
    - Win10 / 非 Windows / 任何异常：直接 False，不碰 DWM、不抛异常，
      宿主窗口继续用现有深色 QSS 画布 —— 视觉零回退、零崩溃。

★ 为什么选 Mica(2) 而不是 Acrylic(3)
  DWMSBT_TRANSIENTWINDOW=3 是 Acrylic（半透明模糊），给菜单 / 弹窗 / 通知这类
  临时窗口用：它透出背后窗口内容、GPU 模糊开销大、视觉偏「花」。主窗口要的是
  Mica —— 采样桌面壁纸色调、不透明、低开销的沉稳材质，才接近网易云 / Spotify
  那种精致观感。故常量 DWMSBT_TRANSIENTWINDOW 仅作备选记录，业务路径不用。

★ mode="light" 也用 Mica（不写死深色）
  Mica 材质本身跟随 **Windows 系统主题**，不跟随应用传入的 mode；所以
  apply_mica 的 dark / light 都设同一个 DWMSBT_MAINWINDOW=2。mode 参数在本模块
  仅作语义保留：应用深浅由 QSS 主题决定，系统标题栏深浅由 on_theme_changed
  同步的 DWMWA_USE_IMMERSIVE_DARK_MODE=20 决定。Mica 作用于非客户区 / 窗口
  背景层，现有深色 QSS 画布仍在客户区正常绘制，二者不冲突。

★ 兜底纪律（与 gui_qt/titlebar.py 完全一致）
  非 Windows / 老系统 / 无效句柄 / 任何 ctypes 异常一律静默 False，
  绝不让「一层背景装饰」把主窗口拖崩。纯标准库 ctypes + sys + platform，
  不引 pywin32 或任何第三方包，打包零负担。

★ 接线说明（本任务只交付新文件，不改现有源码）
  - 窗口创建并在 show() 之后（句柄已落地）：apply_mica(self, mode) 一次。
  - 主题切换：现有无参 main_window._toggle_theme() 内已有
    apply_native_titlebar(self, self._theme_mode)；日后在此调用链追加一行
    on_theme_changed(self, self._theme_mode) 即可，本模块不主动改调用方。
  - read_backdrop / 版本探测仅测试与门禁用，业务路径不调用。
"""
from __future__ import annotations

import sys

# ---- DWM 命名常量（依据 Microsoft Learn：DWMWINDOW_ATTRIBUTE /
#      DWM_SYSTEMBACKDROP_TYPE 枚举，见模块报告）-----------------------------
DWMWA_SYSTEMBACKDROP_TYPE = 38        # 窗口系统背景材质（Win11 22000+）
DWMSBT_MAINWINDOW = 2                 # Mica：主窗口用，采样壁纸色调
DWMSBT_TRANSIENTWINDOW = 3            # Acrylic：临时窗口备选，本模块不用
DWMWA_USE_HOSTBACKDROPBRUSH = 17      # 宿主背景画刷（best-effort）
DWMWA_USE_IMMERSIVE_DARK_MODE = 20    # 沉浸式深色标题栏（主题联动同步用）

_TRUE = 1                             # BOOL/DWORD 的 TRUE，避免裸魔法数字
_WIN11_MIN_BUILD = 22000             # Win11 首个 build 号


def is_win11_22000_plus() -> bool:
    """是否运行在 Windows 11 build >= 22000。非 Windows / 解析失败一律 False。

    读 ``platform.win32_ver()`` 的 build 字段（索引 1）：真机可能返回
    ``'10.0.19041'``，也可能返回 ``'22000'``，取其中最大的数字段作 build。
    不抛异常——版本探测失败最坏就是走 Win10 降级路径。
    """
    if sys.platform != "win32":
        return False
    try:
        import platform

        build_field = platform.win32_ver()[1]
        segments = [int(part) for part in str(build_field).split(".") if part.isdigit()]
        return bool(segments) and max(segments) >= _WIN11_MIN_BUILD
    except Exception:  # noqa: BLE001
        return False


def _dwmapi():
    """返回 dwmapi 库对象。独立 seam：测试可替换注入假实现，不改真实系统。"""
    import ctypes

    return ctypes.windll.dwmapi


def apply_mica(win, mode: str = "dark") -> bool:
    """在 Win11 上给窗口设真 Mica；Win10 / 非 Windows 静默降级返回 False。

    参数 win 要能给出有效的原生窗口句柄（PySide6 的 ``winId()``），
    必须在 ``show()`` 之后调用（句柄尚未落地时返回 False）。

    ``mode`` 仅作语义保留：Mica 本身跟随 Windows 系统主题，dark/light 都用
    ``DWMSBT_MAINWINDOW=2``；应用深浅由 QSS 决定、标题栏深浅由
    :func:`on_theme_changed` 同步的 20 号属性决定。因此 Mica 与现有深色画布
    不冲突——它作用于非客户区 / 窗口背景层，客户区仍由 QSS 正常绘制。

    17 号 ``DWMWA_USE_HOSTBACKDROPBRUSH=1`` 是 best-effort：失败不影响主 Mica
    结果。任何异常、无效句柄、非 Win11 一律静默 False，绝不外抛。
    """
    if sys.platform != "win32":
        return False
    if not is_win11_22000_plus():
        return False
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = int(win.winId())
        if not hwnd:
            return False

        handle = wintypes.HWND(hwnd)
        dwmapi = _dwmapi()

        value = ctypes.c_int(DWMSBT_MAINWINDOW)
        hr = dwmapi.DwmSetWindowAttribute(
            handle, DWMWA_SYSTEMBACKDROP_TYPE,
            ctypes.byref(value), ctypes.sizeof(value))
        if hr != 0:
            return False

        # best-effort：宿主背景画刷，失败也不撤销已生效的 Mica。
        try:
            host = ctypes.c_int(_TRUE)
            dwmapi.DwmSetWindowAttribute(
                handle, DWMWA_USE_HOSTBACKDROPBRUSH,
                ctypes.byref(host), ctypes.sizeof(host))
        except Exception:  # noqa: BLE001
            pass
        return True
    except Exception:  # noqa: BLE001
        return False


def on_theme_changed(win, mode: str = "dark") -> bool:
    """主题切换挂钩：重设 Mica 并同步系统标题栏深色（20 号属性）。

    供无参 ``main_window._toggle_theme()`` 调用链追加一行
    ``on_theme_changed(self, self._theme_mode)`` 即可；本模块不改调用方。
    深色 / 浅色两条路径都能走，标题栏同步失败也静默吞掉，不让切主题崩溃。

    返回 True 当且仅当 Mica 与标题栏两条都生效；Win10 上 Mica 分支必然 False，
    但函数仍不抛——这正是静默降级要求。
    """
    try:
        mica_ok = apply_mica(win, mode)
    except Exception:  # noqa: BLE001
        mica_ok = False
    try:
        # 只读调用现有标题栏模块，不改它；它内部已处理老系统 19 号回退。
        from gui_qt.titlebar import apply_native_titlebar

        title_ok = apply_native_titlebar(win, mode)
    except Exception:  # noqa: BLE001
        title_ok = False
    return bool(mica_ok and title_ok)


def read_backdrop(win) -> int | None:
    """读回当前系统背景材质值（仅自检 / 门禁用，业务路径不调用）。

    返回 ``DWMSBT_*`` 数值 / None=平台不支持、无效句柄或读取失败。
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = int(win.winId())
        if not hwnd:
            return None
        value = ctypes.c_int(-1)
        dwmapi = _dwmapi()
        hr = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), DWMWA_SYSTEMBACKDROP_TYPE,
            ctypes.byref(value), ctypes.sizeof(value))
        return int(value.value) if hr == 0 else None
    except Exception:  # noqa: BLE001
        return None
