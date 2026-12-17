"""流量捕手 PySide6 应用入口。

业务模块（justoneapi_collector.*）完全复用，本文件只负责启动界面层。
用法：
    cd <项目根>
    python -m gui_qt.app            # 真实运行（需显示器）
    QT_QPA_PLATFORM=offscreen python -m gui_qt.app   # 无头构建校验
"""
import os
import sys

# 确保项目根在 sys.path，便于 import justoneapi_collector 与 gui_qt。
# 冻结（PyInstaller）模式下**绝不能**插：此时 __file__ 指向 _MEIPASS/_internal，
# 把它插到 sys.path[0] 会污染模块搜索路径——例如让 `import PySide6` 去解析
# _internal\PySide6\（只有 .pyd/.dll，无包结构）而非冻结归档里的正规模块，
# 导致启动崩溃。冻结时导入由 PyInstaller 自己的 finder 负责，无需干预。
if not getattr(sys, "frozen", False):
    _PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _PROJECT_ROOT not in sys.path:
        sys.path.insert(0, _PROJECT_ROOT)

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_qt.pages._base import AppContext  # noqa: E402
from gui_qt.theme import apply_theme  # noqa: E402
from gui_qt.main_window import MainWindow  # noqa: E402
from gui_qt.update_flow import maybe_check_update  # noqa: E402
from justoneapi_collector.projects import ProjectManager  # noqa: E402


def _write_crash_log(exc: BaseException) -> str:
    """把启动期异常写入用户目录日志文件。

    打包为 console=False 的 exe 后，启动崩溃表现为"双击没反应"、无任何提示，
    没有日志将完全无从排查。故在此落盘一份 traceback。
    """
    import traceback
    from datetime import datetime
    try:
        log_dir = os.path.join(os.path.expanduser("~"), ".TrafficCatcher")
        os.makedirs(log_dir, exist_ok=True)
        path = os.path.join(log_dir, "startup_crash.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write("流量捕手 启动失败\n")
            f.write(f"时间: {datetime.now():%Y-%m-%d %H:%M:%S}\n")
            f.write(f"Python: {sys.version}\n\n")
            f.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
        # P0：启动崩溃是最严重、也最容易静默丢失的故障，记一条脱敏摘要。
        # 只传异常类名，绝不把 traceback / 路径 / 用户信息塞进事件。
        # 函数体内 import 已登记在 spec 的 hiddenimports（gui_qt.diagnostics）。
        try:
            from gui_qt import diagnostics
            diagnostics.record_event(None, "startup_crash", step="boot",
                                     result="fail", code=type(exc).__name__)
        except Exception:
            pass
        return path
    except Exception:
        return ""


def _make_splash(ratio: float = 0.42):
    """用纯代码绘制启动画面，返回 QSplashScreen；失败返回 None 由调用方降级。

    绘制主体刻意内联在本函数：启动门禁按源码字面量确认「闪屏确为 QPainter
    自绘」，抽到别的函数会误判为外部图片。只依赖 PySide6.QtCore / QtGui
    既有类，不读外部图片、不新增 datas 或 hiddenimports，打包零回归。
    字号只用 26/13/12（五档内子集）。底部 24px 留白给
    QSplashScreen.showMessage 的默认底部对齐文字，避免与进度轨道/加载提示
    重叠；WindowStaysOnTopHint 契约保持不变。
    """
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import (
        QBrush, QColor, QFont, QLinearGradient, QPainter, QPen,
        QPixmap, QRadialGradient,
    )
    from PySide6.QtWidgets import QSplashScreen

    try:
        w, h = 460, 270
        pix = QPixmap(w, h)
        pix.fill(QColor("#0A0B0E"))
        p = QPainter(pix)
    except Exception:                           # noqa: BLE001
        return None
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)

        # 顶部能量橙渐变条
        top = QLinearGradient(QPointF(0, 0), QPointF(w, 0))
        top.setColorAt(0.0, QColor("#FF6A3D"))
        top.setColorAt(1.0, QColor("#FF8A5F"))
        p.fillRect(QRectF(0, 0, w, 5), QBrush(top))

        # logo 背后的柔光：深底上让品牌 mark 有"浮起来"的层次
        lx, ly, ls = (w - 62) / 2, 54, 62
        glow = QRadialGradient(QPointF(w / 2, ly + ls / 2), 132)
        glow.setColorAt(0.0, QColor(255, 106, 61, 40))
        glow.setColorAt(1.0, QColor(255, 106, 61, 0))
        p.fillRect(QRectF(0, 0, w, h), QBrush(glow))

        # 品牌 mark：墨底圆角方块 + 三道递窄流线（与 ico / 向导图同源）
        p.setPen(QPen(QColor("#2A2E38"), 1))
        p.setBrush(QColor("#121419"))
        p.drawRoundedRect(QRectF(lx, ly, ls, ls), 14, 14)
        p.setPen(Qt.PenStyle.NoPen)
        bar_h, gap = 9.0, 5.0
        widths = (38.0, 28.0, 18.0)
        total_h = 3 * bar_h + 2 * gap
        by = ly + (ls - total_h) / 2
        bars = QLinearGradient(QPointF(0, by), QPointF(0, by + total_h))
        bars.setColorAt(0.0, QColor("#FF8A5F"))
        bars.setColorAt(1.0, QColor("#FF6A3D"))
        p.setBrush(QBrush(bars))
        for i, bw in enumerate(widths):
            p.drawRoundedRect(
                QRectF((w - bw) / 2, by + i * (bar_h + gap), bw, bar_h),
                bar_h / 2, bar_h / 2)

        # 产品名 26 档
        f = QFont()
        f.setFamily("Microsoft YaHei UI")
        f.setPixelSize(26)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#E9ECF2"))
        p.drawText(QRectF(0, 142, w, 38), Qt.AlignmentFlag.AlignCenter, "流量捕手")

        # 版本 13 档
        try:
            from justoneapi_collector.branding import APP_VERSION
            ver = f"v{APP_VERSION}  ·  TrafficCatcher"
        except Exception:                       # noqa: BLE001
            ver = "TrafficCatcher"
        f2 = QFont()
        f2.setFamily("Microsoft YaHei UI")
        f2.setPixelSize(13)
        p.setFont(f2)
        p.setPen(QColor("#A4ACBC"))
        p.drawText(QRectF(0, 180, w, 24), Qt.AlignmentFlag.AlignCenter, ver)

        # 加载提示 12 档（在轨道上方；底部 24px 留给 QSplashScreen.showMessage）
        f3 = QFont()
        f3.setFamily("Microsoft YaHei UI")
        f3.setPixelSize(12)
        p.setFont(f3)
        p.setPen(QColor("#FF8A5F"))
        p.drawText(QRectF(0, 206, w, 22), Qt.AlignmentFlag.AlignCenter, "正在启动，请稍候…")

        # 细进度轨道：低对比底 + 能量橙填充，绝不侵入底部 message 预留区
        track_x = (w - 180) / 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#242833"))
        p.drawRoundedRect(QRectF(track_x, 238, 180, 3), 1.5, 1.5)
        fill_w = 180 * max(0.0, min(1.0, ratio))
        if fill_w >= 3:
            prog = QLinearGradient(QPointF(track_x, 0), QPointF(track_x + 180, 0))
            prog.setColorAt(0.0, QColor("#FF6A3D"))
            prog.setColorAt(1.0, QColor("#FF8A5F"))
            p.setBrush(QBrush(prog))
            p.drawRoundedRect(QRectF(track_x, 238, fill_w, 3), 1.5, 1.5)
    finally:
        p.end()
    try:
        sp = QSplashScreen(pix)
        sp.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        return sp
    except Exception:                           # noqa: BLE001
        return None


def _splash_pixmap(ratio: float = 0.42):
    """薄封装：复用 _make_splash 的 QPainter 绘制主体取底图（供进度刷新用）。"""
    sp = _make_splash(ratio)
    return sp.pixmap() if sp is not None else None


def _splash_progress(sp, ratio: float, label: str) -> None:
    """可选：刷新启动画面的进度轨道与底部提示（主流程当前不调用）。"""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QApplication
    try:
        sp.setPixmap(_splash_pixmap(ratio))
        sp.showMessage(
            label or "",
            Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter,
            QColor("#A4ACBC"),
        )
        app = QApplication.instance()
        if app is not None:
            app.processEvents()
    except Exception:                           # noqa: BLE001
        pass


def build_context() -> AppContext:
    """构造应用上下文；在此创建 client / downloader 等共享业务资源并注入。

    接入真实采集服务的两条途径（缺一不可）：
      1) 已激活带内嵌 Token 的授权码；
      2) 设置页里填写了 API Token（旧版使用方式）。
    任一满足即构造真实 client，并进一步构造视频下载器；否则保持演示模式
    （client/downloader 均为 None），保证界面在无真实环境时也能构建、不崩溃。
    """
    ctx = AppContext()
    ctx.connect_real_client()
    # 客户端就绪后再构造下载器 / 直播监控引擎
    # （无 client 时 ensure_* 均直接返回 None，页面自动切演示模式）
    ctx.ensure_downloader()
    ctx.ensure_monitor()
    # 复盘监控 / 报告等页要往项目里落盘。仅在真实模式注入：演示模式保持 None，
    # 各页原有的演示分支（示例数据 + 演示提示）一行都不变。
    # ensure_default() 让新安装也有可写的默认项目（GUI 没有创建项目的入口）。
    if not ctx.demo:
        try:
            pm = ProjectManager()
            pm.ensure_default()
            ctx.project_manager = pm
        except Exception:                                       # noqa: BLE001
            ctx.project_manager = None
    return ctx


def _start_local_parser_async() -> None:
    """后台自动拉起本机解析引擎（仅当客户勾了「启用」且已部署）。"""
    import threading

    def bootstrap() -> None:
        try:
            from justoneapi_collector import local_media_parser as lmp
            ok, msg = lmp.autostart_if_enabled()
            if msg:
                try:
                    from justoneapi_collector.logger import get_logger
                    get_logger("local_parser").info(
                        "开机自启本机解析引擎：%s（%s）", "成功" if ok else "未就绪", msg)
                except Exception:                               # noqa: BLE001
                    pass
        except Exception:                                       # noqa: BLE001
            pass

    threading.Thread(target=bootstrap, name="local-parser-autostart", daemon=True).start()


def run() -> None:
    # ★ 先把日志真正打开（2026-10-19）：此前 setup_logging 写了却没有任何地方调用，
    #   只有个别模块懒加载 get_logger 时才顺带初始化 —— 启动早期出故障时
    #   日志文件要么不存在、要么是 0 字节，客户把日志发过来也是空的。
    #   现在进 run() 第一件事就是装日志，之后任何故障都有迹可循。
    try:
        from justoneapi_collector.logger import setup_logging
        setup_logging()
    except Exception:                                           # noqa: BLE001
        pass                                                   # 日志装不上不能拦住启动

    try:
        app = QApplication(sys.argv)
        app.setApplicationName("流量捕手")
        app.setApplicationDisplayName("流量捕手")
        apply_theme(app, "light")

        # ★ 启动画面（2026-11-19）：把「import 页面 + 构造业务资源 + 登录门」
        #   这段 (~1~4 秒) 的等待用一个稳定的品牌画面盖住。修复前客户看到的是
        #   「双击后空等几秒 → 闪一个 136x57 的默认小窗 → 再等几秒 → 主窗口」，
        #   像卡死/闪屏；现在全程是一张静止的启动图直到主窗口就绪。
        #   纯代码绘制（QPainter），不依赖外部图片，打包无需加 datas。
        #   任何异常都吞掉 —— 启动画面绝不能拦住软件启动。
        splash = None
        try:
            splash = _make_splash()
            if splash is not None:
                splash.show()
                app.processEvents()          # 立刻画出来，否则仍是空白等
        except Exception:                    # noqa: BLE001
            splash = None

        # 按钮悬停过渡（2026-10-27）：QSS 没有 transition，这里的接管让
        # 鼠标划过按钮时背景色是 180ms 渐变而不是开关式跳变。
        # ★ 装在 QApplication 上而不是逐个按钮：任何窗口/对话框里的按钮
        #   都自动生效，以后新页面也不用记得来挂一遍。TRAFFIC_NO_ANIM=1
        #   时函数返回 False，等于完全不接管（见 motion.py 的说明）。
        try:
            from gui_qt.widgets.motion import install_button_motion
            install_button_motion(app)
        except Exception:                                       # noqa: BLE001
            pass                        # 动效装不上只能降级为瞬时 hover

        ctx = build_context()
        # 本机解析引擎：客户勾了「启用」就随软件启动自动拉起（后台线程，不拖慢启动）。
        _start_local_parser_async()
        window = MainWindow(ctx)
        window.resize(1180, 760)
        # 默认深色（2026-11-30）：设计稿是深色主题。页面里大量自绘组件
        # 构造时按浅色初始化，只有走一遍主题切换流程才会全部重刷成深色，
        # 所以这里不是"设个标志"，而是真的切一次。
        window.set_theme("dark")

        # 强制登录门（2026-10-11 新增）：要求先登录抖音再使用。
        # 登录态让作品抓取 / 视频解析走账号直连通道，不烧接口额度。
        # 返回 False = 客户在登录窗里点了「退出软件」→ 终止启动。
        # 任何异常（判定失败 / 对话框构造失败）都按「放行」处理，绝不拦人。
        try:
            from gui_qt.login_gate import ensure_login, is_logged_in, require_login_enabled
            gate_on = require_login_enabled(ctx)
        except Exception:                                   # noqa: BLE001
            gate_on = False
        if gate_on:
            # 登录门是模态框：先关掉启动画面再弹，避免两者叠在一起。
            if splash is not None:
                try:
                    splash.hide()
                except Exception:                           # noqa: BLE001
                    pass
            if not ensure_login(None, ctx, window=window):
                return                                      # 用户主动退出，正常收尾
            try:
                if not is_logged_in(ctx.settings):
                    window.show_login_warning(True)         # 跳过了登录 → 常驻提示
            except Exception:                               # noqa: BLE001
                pass

        window.show()
        # 主窗口真正显示后再收启动画面：中间不留空窗闪烁。
        if splash is not None:
            try:
                splash.finish(window)
            except Exception:                               # noqa: BLE001
                try:
                    splash.hide()
                except Exception:                           # noqa: BLE001
                    pass
            splash = None

        # 启动后自动检查新版本（后台线程，无新版则完全静默）。
        # 延迟 1.5 秒：先让主界面画出来，避免联网检查把启动过程拖慢。
        # 未激活授权的用户也会检查 —— 授权过期的客户同样要能收到修复更新。
        QTimer.singleShot(1500, lambda: maybe_check_update(window, ctx))

        sys.exit(app.exec())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 — 启动期兜底，需捕获一切
        path = _write_crash_log(exc)
        # 异常退出也要收掉启动画面，别让它盖在报错框上不肯走。
        try:
            _sp = locals().get("splash")
            if _sp is not None:
                _sp.hide()
        except Exception:                                    # noqa: BLE001
            pass
        # 尽力弹窗告知用户；若 Qt 尚不可用则静默退出（日志已落盘）
        try:
            import traceback as _tb
            from PySide6.QtWidgets import QMessageBox
            _app = QApplication.instance() or QApplication(sys.argv)
            box = QMessageBox()
            box.setIcon(QMessageBox.Icon.Critical)
            box.setWindowTitle("流量捕手 启动失败")
            box.setText(f"程序启动出错：{exc}")
            # ★ 版本号必须出现在弹窗里（2026-10-19 客户报障后补）：
            #   客户截图只拍了这句话，我们无法判断他装的是哪一版，
            #   只能靠反查安装包逐个排除。侧栏底部那一行在启动失败时根本看不到。
            try:
                from justoneapi_collector.branding import APP_VERSION
                _ver = f"v{APP_VERSION}"
            except Exception:                                   # noqa: BLE001
                _ver = "未知版本"
            box.setInformativeText(
                f"版本：{_ver}\n\n"
                "可以试试关掉软件重新打开；如果还是这样，把下面这个日志文件"
                "发给服务方即可定位：\n{path or '（日志写入失败）'}")
            # 完整 traceback 收进「显示详情」：正文只留一句人话，
            # 但排障需要的那部分一键就能复制走。
            box.setDetailedText("".join(
                _tb.format_exception(type(exc), exc, exc.__traceback__)))
            box.exec()
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    run()
