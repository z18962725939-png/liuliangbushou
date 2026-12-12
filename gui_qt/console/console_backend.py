# -*- coding: utf-8 -*-
"""效率控制台的业务 Adapter（深模块）。

对外只有一个 ``ConsoleBackend``：小接口、深实现。它把预览 A 自绘控件上的
点击翻译成工程里**已存在且真实可用**的业务入口；控制台自己不复制解析 /
下载 / 录制 / 转写的实现，也绝不把旧页面的 QWidget 塞进界面。

接线原则：
  · 优先复用 main_window 已经构造好的 page 实例（传入 pages）；
  · 控制台单独构造时才惰性建 page，界面上看到的仍是 ConsoleShell 自绘控件；
  · 所有按钮槽由视图用 connect_guarded 包住；这里只负责触发真实能力；
  · 后台任务一律 Worker(...).start()，离屏 / 无头环境不发网络请求。
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices

from gui_qt.pages._base import Worker, connect_guarded


def headless() -> bool:
    """与 transcribe_page._auto_install_headless() 同口径（离屏禁止联网）。"""
    return (os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen"
            or (os.environ.get("TRAFFIC_NO_ANIM") or "").strip() == "1")


class ConsoleBackend:
    def __init__(self, ctx, pages: dict | None = None, window=None):
        self.ctx = ctx
        self.pages = dict(pages or {})
        self.window = window
        self.status = lambda msg, tone="idle": None
        self.progress = lambda pct, msg="": None
        # QTimer 由本对象持有（不再用无主的 QTimer.singleShot）；窗口关闭时
        # cancel_timers() 统一停掉，避免回调打到已销毁的 QWidget（Standards P1）。
        self._timers: list[QTimer] = []

    # ------------------------------------------------------- 延迟任务（可取消）
    def _defer(self, ms: int, fn, label: str = "延迟任务") -> None:
        t = QTimer()
        t.setSingleShot(True)
        self._timers.append(t)

        def run():
            try:
                self._timers.remove(t)
            except ValueError:
                pass
            # 窗口已销毁 → 不再触碰任何 QWidget / sink
            try:
                import shiboken6
                w = self.window
                if w is not None and not shiboken6.isValid(w):
                    return
            except Exception:                                   # noqa: BLE001
                pass
            fn()

        connect_guarded(t.timeout, lambda *_: run(), label=label,
                        on_error=lambda m: self._say(m, "error"))
        t.start(ms)

    def cancel_timers(self) -> None:
        for t in list(self._timers):
            t.stop()
        self._timers.clear()

    # ------------------------------------------------------------- page 获取
    def page(self, name: str):
        """取真实业务页实例；没有则惰性构造（构造异常交给调用方 guarded 槽）。"""
        p = self.pages.get(name)
        if p is not None:
            return p
        if name == "视频下载":
            from gui_qt.pages.video_download_page import VideoDownloadPage
            p = VideoDownloadPage(self.ctx)
        elif name == "短剧解析":
            from gui_qt.pages.drama_parse_page import DramaParsePage
            p = DramaParsePage(self.ctx)
        elif name == "直播监控":
            from gui_qt.pages.live_page import LivePage
            p = LivePage(self.ctx)
        elif name == "音视频转文本":
            from gui_qt.pages.transcribe_page import TranscribePage
            p = TranscribePage(self.ctx)
        else:
            raise KeyError(name)
        self.pages[name] = p
        return p

    def _say(self, msg: str, tone: str = "idle") -> None:
        self.status(msg, tone)

    def _navigate(self, name: str) -> None:
        if self.window is not None and hasattr(self.window, "switch_to"):
            self.window.switch_to(name)
            self._say(f"已切到「{name}」")
        else:
            self._say(f"「{name}」需在主窗口打开（当前为独立控制台）", "warn")

    @staticmethod
    def _open_path(path) -> None:
        p = Path(str(path or "."))
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.resolve())))

    # ------------------------------------------------------------ 短视频解析
    def video_resolve(self, text: str, mode: str) -> None:
        text = (text or "").strip()
        if not text:
            self._say("请先粘贴分享链接", "warn")
            return
        from gui_qt.pages.video_download_page import MODE_ACCOUNT, MODE_SINGLE
        p = self.page("视频下载")
        if mode == MODE_ACCOUNT:
            p.set_mode(MODE_ACCOUNT)
            p.list_url_edit.setText(text)
            p._fetch_list()          # 真实主页 / 账号作品拉取（Worker 内部 start）
            self._say("正在拉取主页公开作品列表…")
        else:
            p.set_mode(MODE_SINGLE)
            p.url_edit.setText(text)
            p._resolve()             # 真实解析（页面内 Worker.start()）
            self._say("正在解析链接…")

    def video_import_txt(self) -> None:
        self.page("视频下载")._import_txt()   # 真实 txt 读取 + 批量解析
        self._say("已发起批量导入")

    def video_download_all(self) -> None:
        p = self.page("视频下载")
        p._toggle_all(True)
        p._on_download_button()               # 真实下载链路
        self._say("已把本批任务加入下载队列")

    def video_clear(self) -> None:
        self.page("视频下载")._clear_list()
        self._say("已清空本批解析列表")

    def video_open_dir(self) -> None:
        p = self.page("视频下载")
        self._open_path(p._save_dir_for_status())
        self._say("已打开下载目录")

    def video_to_text(self) -> None:
        self._navigate("本地转文本")

    # -------------------------------------------------------------- 短剧工作台
    @staticmethod
    def _failure_sink(sink, on_fail):
        """解析失败时回空态：优先显式 on_fail，其次 sink 所属 view 的 show_failed。"""
        if on_fail is not None:
            return on_fail
        owner = getattr(sink, "__self__", None)
        fn = getattr(owner, "show_failed", None)
        return fn if callable(fn) else (lambda reason: None)

    def drama_parse(self, text: str, sink, on_fail=None) -> None:
        """用真实短剧通道搜索；结果回到控制台自绘封面 / 集数网格。"""
        kw = (text or "").strip()
        if not kw:
            self._say("请先粘贴红果 / 抖音短剧链接或剧名", "warn")
            return
        p = self.page("短剧解析")
        p._q.setText(kw)
        p._do_search()                # 真实搜索（内部 Worker.start()）
        self._say("正在解析短剧…", "ok")
        self._poll_series(p, sink, on_fail=self._failure_sink(sink, on_fail))

    def _poll_series(self, page, sink, tries: int = 0, on_fail=None) -> None:
        """等真实通道把剧集填进 page 后，喂给自绘控件（最多 12 次，约 6 秒）。"""
        try:
            series = list(getattr(page, "_series", []) or [])
        except Exception:                                    # noqa: BLE001
            series = []
        if series:
            sink(series)
            return
        if tries >= 12:
            reason = "解析超时或未配置凭证：未拿到真实剧集信息，请查看「全部功能 → 短剧解析」状态栏"
            self._say(reason, "warn")
            if on_fail is not None:
                on_fail(reason)
            return
        self._defer(500, lambda *_: self._poll_series(page, sink, tries + 1, on_fail),
                    "短剧搜索轮询")

    def drama_load_eps(self, series: dict, sink) -> None:
        """点剧集卡 → 走真实 detail 通道取集数，再回填自绘网格。"""
        sid = str(series.get("series_id") or "")
        if not sid:
            self._say("这部剧缺少 series_id，无法加载集数", "warn")
            return
        p = self.page("短剧解析")
        # detail 必须经页面自己的 Worker（线程安全），复用它的点击入口：
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QListWidgetItem
        item = QListWidgetItem(str(series.get("name") or sid))
        item.setData(Qt.ItemDataRole.UserRole, sid)
        p._on_series_clicked(item)   # 内部 Worker.start()
        self._say("正在加载剧集列表…")
        self._poll_eps(p, sink, on_fail=self._failure_sink(sink, None))

    def _poll_eps(self, page, sink, tries: int = 0, on_fail=None) -> None:
        try:
            eps = list(getattr(page, "_eps", []) or [])
        except Exception:                                    # noqa: BLE001
            eps = []
        if eps:
            sink(eps)
            return
        if tries >= 12:
            reason = "取集超时：该渠道可能未配置凭证，详见短剧解析页状态栏"
            self._say(reason, "warn")
            if on_fail is not None:
                on_fail(reason)
            return
        self._defer(500, lambda *_: self._poll_eps(page, sink, tries + 1, on_fail),
                    "短剧集数轮询")

    def drama_download(self, eps: list[int]) -> None:
        """试看防线：只放行公开可播前 3 集，逐集走页面真实下载。"""
        allowed = [int(e) for e in eps if 1 <= int(e) <= 3]
        if not allowed:
            self._say("公开可播仅前 3 集；其余为签名接口，不能下载", "warn")
            return
        p = self.page("短剧解析")
        self._say(f"正在下载公开可播第 {', '.join(str(e) for e in allowed)} 集…")
        self._dl_next(p, allowed)

    def _dl_next(self, page, queue: list[int]) -> None:
        if not queue:
            return
        ep = queue.pop(0)
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QListWidgetItem
        found = None
        for i in range(page._eps_list.count()):
            it = page._eps_list.item(i)
            if it is not None and it.data(Qt.ItemDataRole.UserRole) == ep:
                found = it
                break
        if found is None:
            it = QListWidgetItem(f"第 {ep} 集")
            it.setData(Qt.ItemDataRole.UserRole, ep)
            page._eps_list.addItem(it)
            found = it
        page._eps_list.setCurrentItem(found)
        page._on_dl_clicked()        # 真实下载（内部 Worker.start()）
        if queue:
            self._defer(600, lambda *_: self._dl_next(page, queue), "短剧逐集下载")

    def drama_to_text(self) -> None:
        self._navigate("本地转文本")

    def drama_open_dir(self) -> None:
        p = self.page("短剧解析")
        self._open_path(getattr(p, "_save_dir", "."))
        self._say("已打开短剧输出目录")

    # -------------------------------------------------------------- 直播录制
    def live_add(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            self._say("请输入直播间链接或 sec_uid", "warn")
            return
        p = self.page("直播监控")
        p.input.setText(text)
        p._add()                       # 真实添加目标（内部 Worker.start()）
        self._say("正在添加直播间…")

    def _select_room(self, room: dict) -> object:
        p = self.page("直播监控")
        uid = str(room.get("sec_uid") or room.get("name") or "")
        row = -1
        try:
            row = int(p._row_for(uid))
        except Exception:                                    # noqa: BLE001
            for r in range(p.table.rowCount()):
                it = p.table.item(r, 0)
                if it is not None and uid and uid in it.text():
                    row = r
                    break
        if row >= 0:
            p.table.selectRow(row)
        return p

    def live_record(self, room: dict) -> None:
        p = self._select_room(room)
        p._record_selected()           # 真实开播自动录（ffmpeg 本机录制）
        self._say(f"已发起录制：{room.get('name', '')}")

    def live_stop(self, room: dict) -> None:
        p = self._select_room(room)
        p._stop_selected()             # 真实停止录制
        self._say(f"已停止录制：{room.get('name', '')}")

    def live_rooms(self) -> list[dict]:
        """从真实 LivePage.table 读监控目标（列序见 live_page.py:303）。"""
        p = self.pages.get("直播监控")
        table = getattr(p, "table", None) if p is not None else None
        if table is None:
            return []
        from PySide6.QtCore import Qt
        out: list[dict] = []
        for r in range(table.rowCount()):
            cell = [table.item(r, c) for c in range(7)]
            if not any(cell):
                continue
            nick = cell[0].text() if cell[0] else "—"
            uid = str(cell[0].data(Qt.ItemDataRole.UserRole) or "") if cell[0] else ""
            src = cell[1].text() if cell[1] else "—"
            st = cell[2].text() if cell[2] else "—"
            rid = cell[3].text() if cell[3] else "—"
            rec = cell[4].text() if cell[4] else "—"
            dur = cell[5].text() if cell[5] else "—"
            out.append({
                "name": nick, "plat": src or "—", "uid": rid or uid or "—",
                "sec_uid": uid or rid, "live": "直播中" in st,
                "quality": "—", "dur": dur or "—", "av": (nick or "?")[:1],
                "status": st, "recording": "录制中" in rec, "rec": rec,
            })
        return out

    def live_record_queue(self) -> list[dict]:
        """真实录制队列：只取 LivePage 里正在录制 / 已有时长的行。"""
        rows = []
        for room in self.live_rooms():
            if room["recording"] or (room["dur"] not in ("—", "", "-")):
                rows.append({"name": room["name"], "size": "—", "dur": room["dur"],
                             "quality": room["quality"], "status":
                             "录制中" if room["recording"] else room["status"]})
        return rows

    def refresh_live(self, view) -> None:
        view.show_rooms(self.live_rooms())
        view.show_record_queue(self.live_record_queue())

    def poll_live(self, view, tries: int = 0) -> None:
        """添加直播间后等真实表格回填（最多约 4 秒），每次幂等刷新。"""
        self.refresh_live(view)
        if tries < 8:
            self._defer(500, lambda *_: self.poll_live(view, tries + 1),
                        "直播间真实数据刷新")

    def live_open_dir(self) -> None:
        p = self.page("直播监控")
        self._open_path(getattr(p, "_save_dir", "."))
        self._say("已打开录制目录")

    # -------------------------------------------------------------- 本地转文本
    def text_env(self) -> dict:
        """同步读一次本机环境（不联网）；供视图填充 4 格检测卡。"""
        from justoneapi_collector import transcribe as T
        from justoneapi_collector import live_monitor
        gpu = T.detect_gpu()
        try:
            ffmpeg = live_monitor.find_ffmpeg() or ""
        except Exception:                                    # noqa: BLE001
            ffmpeg = ""
        model = self._cur_model()
        return {
            "gpu": bool(gpu.found),
            "gpu_text": (gpu.summary() if gpu.found
                         else (gpu.reason or "未检测到 NVIDIA 显卡")),
            "cpu": T.engine_ready("cpu"),
            "cpu_text": "CPU 引擎已就绪" if T.engine_ready("cpu") else "未就绪 · 首次镜像装",
            "ffmpeg": bool(ffmpeg),
            "ffmpeg_text": "已随包 · 无需下载" if ffmpeg else "未检测到 ffmpeg",
            "model": T.model_ready(model),
            "model_text": f"{model} 已缓存" if T.model_ready(model)
                          else f"{model} 未下载 · 首次 hf-mirror 装",
        }

    def _cur_model(self) -> str:
        try:
            return str(self.ctx.get_setting("transcribe_model", "small") or "small")
        except Exception:                                    # noqa: BLE001
            return "small"

    def text_recheck(self, sink) -> None:
        """后台重检（Worker.start()），结果回主线程；离屏也只做本地探测。"""
        def probe(worker):
            return self.text_env()

        w = Worker(probe)
        connect_guarded(w.done, lambda env: sink(env), label="环境重检结果")
        connect_guarded(w.error, lambda m: self._say(f"环境检测失败：{m}", "error"),
                        label="环境重检异常")
        w.start()                      # Worker 建了必须 start
        self._say("正在重新检测本机环境…")

    def text_install(self) -> None:
        """首次安装：复用 first_run_plan + 页面真实安装入口，带真实进度与失败原因。"""
        from gui_qt.pages.transcribe_page import first_run_plan
        from justoneapi_collector import transcribe as T
        env = self.text_env()
        plan = first_run_plan(env["cpu"], env["model"], env["gpu"],
                              bool(self.ctx.get_setting("transcribe_first_run_done", False)),
                              headless=headless())
        if headless():
            self._say("离屏/无头环境：按规约跳过首次自动安装（不发网络请求）", "warn")
            self.progress(100, "已跳过（离屏）")
            return
        p = self.page("音视频转文本")
        if plan["auto_install_engine"]:
            self.ctx.set_setting("transcribe_first_run_done", True)
            self.ctx.save_settings()
            self.progress(5, "首次使用：准备从国内镜像安装 CPU 引擎")
            p._install_engine_async("cpu", silent=True)
            self._say("首次使用：正在从国内镜像安装 CPU 引擎（约 2 MB）…")
        elif env["cpu"]:
            self.progress(100, "CPU 引擎已就绪")
            self._say("CPU 引擎已就绪")
        else:
            self._say("首次安装已尝试过，不再重复；可到「音视频转文本」页手动安装", "warn")
        if plan["prompt_model"]:
            self.progress(40, "CPU 引擎处理中；随后从 hf-mirror 拉取语音模型")
            self._defer(400, lambda *_: p._install_model(), "首次模型安装")
            self._say("CPU 引擎处理中；随后从 hf-mirror 拉取语音模型")

    def text_add_files(self) -> None:
        self.page("音视频转文本")._add_files()   # 真实 QFileDialog + 入队
        self._say("已添加待转写文件")

    def text_start(self) -> None:
        self.page("音视频转文本")._start()       # 真实转写链路
        self._say("已发起转录任务")

    def text_current_model(self) -> str:
        """真实当前模型键（不再把设置行写死成 turbo）。"""
        return self._cur_model()

    def text_queue(self) -> list[dict]:
        """从真实 TranscribePage._rows（tstate.classify 结果）读转录队列。"""
        p = self.pages.get("音视频转文本")
        rows = getattr(p, "_rows", None) if p is not None else None
        if not rows:
            return []
        out: list[dict] = []
        for row in rows:
            state = str(row.get("state") or "")
            label = str(row.get("name") or row.get("label") or "—")
            pct = 100 if state in ("done", "完成", "已转录") else 0
            out.append({
                "name": label,
                "meta": (str(row.get("size_text") or "—") + " · "
                         + str(row.get("dir") or "—")),
                "pct": pct, "state": state or "排队",
            })
        return out

    def refresh_text(self, view) -> None:
        view.show_queue(self.text_queue())

    def poll_text(self, view, tries: int = 0) -> None:
        """添加文件 / 开始转录后等真实队列回填，每次幂等刷新。"""
        self.refresh_text(view)
        if tries < 8:
            self._defer(500, lambda *_: self.poll_text(view, tries + 1),
                        "转录真实队列刷新")

    def load_cover(self, url: str, sink) -> None:
        """异步拉取真实封面；离屏不联网、失败/超时一律回落自绘占位。

        sink(QPixmap) 只在成功时调用；网络对象由 self 持有，避免析构后回调。
        """
        if not url or headless():
            return
        try:
            from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
            nam = QNetworkAccessManager(self.window) if self.window is not None \
                else QNetworkAccessManager()
            self._cover_nams: list[object] = getattr(self, "_cover_nams", [])
            self._cover_nams.append(nam)
            req = QNetworkRequest(QUrl(url))
            req.setTransferTimeout(4000)
            reply = nam.get(req)

            def done():
                try:
                    from PySide6.QtGui import QPixmap
                    data = reply.readAll()
                    pix = QPixmap()
                    if data and pix.loadFromData(bytes(data)) and not pix.isNull():
                        sink(pix)
                except Exception as exc:                       # noqa: BLE001
                    self._say(f"封面加载失败：{exc}", "warn")
                finally:
                    try:
                        self._cover_nams.remove(nam)
                    except (ValueError, AttributeError):
                        pass

            connect_guarded(reply.finished, lambda *_: done(),
                            on_error=lambda m: self._say(m, "warn"),
                            label="封面加载")
        except Exception as exc:                                # noqa: BLE001
            self._say(f"封面加载失败：{exc}", "warn")

    def text_open_dir(self) -> None:
        self.page("音视频转文本")._open_out_dir()
        self._say("已打开转录输出目录")

    def text_set_model(self) -> str:
        p = self.page("音视频转文本")
        keys = list(getattr(p, "model_keys", ["tiny", "base", "small", "medium", "large-v3"]))
        i = (keys.index(self._cur_model()) + 1) % len(keys) if self._cur_model() in keys else 0
        p.model.setCurrentIndex(i)
        p._on_change()
        key = keys[i]
        self._say(f"模型已切换为 {key}")
        return key

    def text_set_device(self) -> str:
        p = self.page("音视频转文本")
        target = 0 if p.device.currentIndex() == 1 else 1
        p.device.setCurrentIndex(target)
        p._on_change()
        self._say("设备已切换为 " + ("CUDA" if target else "CPU"))
        return "CUDA" if target else "CPU"

    def text_set_format(self) -> str:
        p = self.page("音视频转文本")
        p.srt.setChecked(not p.srt.isChecked())
        p._on_change()
        fmt = "TXT / SRT" if p.srt.isChecked() else "TXT"
        self._say(f"输出格式已切换为 {fmt}")
        return fmt

    def text_set_resume(self) -> str:
        key = "transcribe_resume"
        val = not bool(self.ctx.get_setting(key, True))
        self.ctx.set_setting(key, val)
        self.ctx.save_settings()
        self._say("断点续跑已" + ("开启" if val else "关闭"))
        return "开启" if val else "关闭"

    def text_choose_dir(self) -> None:
        self.page("音视频转文本")._choose_out()
        self._say("已更新转录输出目录")
