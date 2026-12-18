# -*- coding: utf-8 -*-
"""系统托盘常驻：后台留在右下角 + 四项菜单 + 开机自启（零外部资源）。

设计纪律（见 `流量捕手1.31_编码规约_MattPocockSkills.md` §3 Deep Module）：
  对外只有 5 个成员 —— toggle_window / hide_to_tray / shutdown /
  is_tray_supported / menu，把注册表、菜单装配、气泡提示、快捷操作全部
  藏进实现。主窗口只做「构造 + closeEvent 转发」两处最小接线。

静默降级铁律：
  · 托盘不可用（离屏 / 无桌面环境 / 非 Windows）时，构造不抛，菜单仍在
    （可测），is_tray_supported() = False，主窗口 closeEvent 自然走真退出。
  · 开机自启是纯标准库 winreg；非 Windows 或任何异常一律 False，
    绝不抛、绝不拦启动。

图标走 `icons.logo_icon()` 内嵌 SVG（零打包资源），颜色取主题 accent 令牌。
"""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import QUrl
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from gui_qt.pages._base import connect_guarded
from justoneapi_collector import branding

# Windows HKCU Run 键：规范路径 + 固定值名（不引用 EXE 名，改名也不失效）
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE = "流量捕手"


def _autostart_command() -> str:
    """开机自启命令行：冻结态用 exe 自身，源码态用 -m gui_qt.app。"""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    return f'"{sys.executable}" -m gui_qt.app'


def get_autostart() -> bool:
    """读开机自启状态。非 Windows / 任何异常 → False，绝不抛。"""
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0,
                            winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, _RUN_VALUE)
        cmd = str(value or "")
        # 大致匹配即可：路径里认得出我们的 exe / 模块入口就算开着。
        # 精确比对会在 exe 换目录后误判成「没开」，反而写重复键。
        return bool(cmd) and (
            "gui_qt.app" in cmd
            or os.path.basename(str(sys.executable)).lower() in cmd.lower()
        )
    except Exception:                                        # noqa: BLE001
        return False


def set_autostart(enabled: bool) -> bool:
    """写 / 删开机自启 Run 值。非 Windows / 异常 → False，绝不抛。"""
    if os.name != "nt":
        return False
    try:
        import winreg
        if enabled:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0,
                                winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, _RUN_VALUE, 0, winreg.REG_SZ,
                                  _autostart_command())
        else:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0,
                                    winreg.KEY_SET_VALUE) as key:
                    winreg.DeleteValue(key, _RUN_VALUE)
            except FileNotFoundError:
                pass                          # 本来就没开 → 静默成功
        return True
    except Exception:                                        # noqa: BLE001
        return False


class TrayManager:
    """右下角托盘图标 + 菜单。构造期只建菜单/图标，托盘不可用也不崩。"""

    def __init__(self, win, ctx, on_quit):
        self._win = win
        self._ctx = ctx
        self._on_quit = on_quit
        self._tip_shown = False
        self.menu = QMenu()

        self._act_toggle = QAction("显示/隐藏主窗口", self.menu)
        self.menu.addAction(self._act_toggle)
        connect_guarded(self._act_toggle.triggered,
                        lambda *_: self.toggle_window(), label="托盘显示/隐藏")

        self._act_autostart = QAction("开机自启动", self.menu)
        self.menu.addAction(self._act_autostart)
        self._act_autostart.setCheckable(True)
        self._act_autostart.setChecked(get_autostart())
        connect_guarded(self._act_autostart.triggered,
                        lambda checked=False, *_: self._on_autostart_toggled(checked),
                        label="托盘开机自启")

        quick = QMenu("快捷操作", self.menu)
        self._act_update = QAction("检查更新", quick)
        quick.addAction(self._act_update)
        connect_guarded(self._act_update.triggered,
                        lambda *_: self._check_update(), label="托盘检查更新")
        self._act_downloads = QAction("打开下载目录", quick)
        quick.addAction(self._act_downloads)
        connect_guarded(self._act_downloads.triggered,
                        lambda *_: self._open_download_dir(), label="托盘打开下载目录")
        self._act_feedback = QAction("反馈与日志", quick)
        quick.addAction(self._act_feedback)
        connect_guarded(self._act_feedback.triggered,
                        lambda *_: self._feedback_and_logs(), label="托盘反馈与日志")
        self._act_quick = self.menu.addMenu(quick)

        self._act_quit = QAction("退出", self.menu)
        self.menu.addAction(self._act_quit)
        connect_guarded(self._act_quit.triggered,
                        lambda *_: self._quit(), label="托盘退出")

        self._tray = QSystemTrayIcon()
        try:
            from gui_qt.icons import logo_icon
            from gui_qt.theme import accent_color
            self._tray.setIcon(logo_icon(accent_color("dark"), 22))
        except Exception:                                    # noqa: BLE001
            pass
        self._tray.setToolTip(f"{branding.APP_NAME} v{branding.APP_VERSION}")
        self._tray.setContextMenu(self.menu)
        connect_guarded(self._tray.activated,
                        lambda reason, *_: self._on_activated(reason),
                        label="托盘图标激活")
        if self.is_tray_supported():
            try:
                self._tray.show()
            except Exception:                                # noqa: BLE001
                pass

    # ------------------------------------------------------------------
    #  公共接口
    # ------------------------------------------------------------------
    def is_tray_supported(self) -> bool:
        """有系统托盘才返回 True；离屏 / 无桌面环境静默 False。"""
        try:
            return bool(QSystemTrayIcon.isSystemTrayAvailable())
        except Exception:                                    # noqa: BLE001
            return False

    def toggle_window(self) -> None:
        """可见就真隐藏，隐藏就唤回前台（不是 minimize）。"""
        try:
            if self._win.isVisible():
                self._win.hide()
            else:
                self._win.showNormal()
                self._win.raise_()
                self._win.activateWindow()
        except Exception:                                    # noqa: BLE001
            pass

    def hide_to_tray(self) -> None:
        """× / closeEvent 走这里：首次弹一次气泡，然后真隐藏窗口。"""
        if not self._tip_shown:
            self._tip_shown = True
            try:
                self._tray.showMessage(
                    branding.APP_NAME, "已最小化到托盘，双击图标可唤回",
                    QSystemTrayIcon.Information, 4000)
            except Exception:                                # noqa: BLE001
                pass
        try:
            self._win.hide()
        except Exception:                                    # noqa: BLE001
            pass

    def shutdown(self) -> None:
        """真退出时隐藏图标并释放菜单，避免退出后残留托盘项。"""
        try:
            self._tray.setContextMenu(None)
            self._tray.hide()
        except Exception:                                    # noqa: BLE001
            pass
        try:
            self.menu.clear()
        except Exception:                                    # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    #  菜单槽（异常由 connect_guarded 兜底，这里只管业务）
    # ------------------------------------------------------------------
    def _on_activated(self, reason) -> None:
        try:
            wanted = (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick)
            if reason in wanted:
                self.toggle_window()
        except Exception:                                    # noqa: BLE001
            pass

    def _on_autostart_toggled(self, checked: bool) -> None:
        ok = set_autostart(bool(checked))
        if not ok:                       # 写失败就把勾选状态拨回去，不撒谎
            self._act_autostart.setChecked(not bool(checked))

    def _check_update(self) -> None:
        from gui_qt.update_flow import maybe_check_update
        maybe_check_update(self._win, self._ctx, manual=True)

    def _download_dir(self) -> str:
        d = str((self._ctx.settings or {}).get("dl_save_dir") or "").strip()
        if d:
            return d
        try:
            from justoneapi_collector.video_downloader import fallback_save_dirs
            return str(fallback_save_dirs()[0])
        except Exception:                                    # noqa: BLE001
            return ""

    def _open_download_dir(self) -> None:
        d = self._download_dir()
        if d:
            QDesktopServices.openUrl(QUrl.fromLocalFile(d))

    def _feedback_and_logs(self) -> None:
        # support.py 的真实导出函数是 make_support_bundle；复用现有 GUI 入口
        # export_logs（内部 Worker 调它，避免 nvidia-smi/压日志卡住 UI 线程）。
        # 该入口不可用时按规约退回打开 logger.log_dir()，不造新入口。
        try:
            from gui_qt.widgets.log_export import export_logs
            export_logs(self._win, self._ctx, kind="反馈与日志")
            return
        except Exception:                                    # noqa: BLE001
            pass
        try:
            from justoneapi_collector import logger
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(logger.log_dir())))
        except Exception:                                    # noqa: BLE001
            pass

    def _quit(self) -> None:
        if callable(self._on_quit):
            self._on_quit()
