# -*- coding: utf-8 -*-
"""预览 A 的四个自绘 view：短视频解析 / 短剧工作台 / 直播录制监控 / 本地转文本。

这里的每个控件都是本模块新建的 Qt 控件，不复用、不嵌入 gui_qt/pages 下任何
旧页面的 QWidget；点击时由 ConsoleShell 的 ConsoleBackend 触发真实业务入口。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QRect, QTimer
from PySide6.QtGui import (
    QColor, QFont, QLinearGradient, QPainter, QPen, QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from gui_qt.pages._base import connect_guarded
from gui_qt.console import console_style as cs

# 当前主题色板：_lab / _btn / _card 用它生成内联样式；切主题时由
# ConsoleShell.apply_theme 调 set_palette + restyle 统一刷新。
_PALETTE = cs.DARK


def set_palette(p: dict) -> None:
    global _PALETTE
    _PALETTE = p


def _frame_ss(w: QWidget, decl: str) -> str:
    """把「裸声明」包成对象名选择器。

    Qt 的坑：widget.setStyleSheet("background:X;border:Y") 的裸声明会**级联到
    所有后代控件**，于是卡片里的每个 QLabel 都被套上同一块边框 —— 看起来像
    满屏旧表单。用 ``类名#objectName`` 限定后只作用于容器自身。
    """
    name = w.objectName() or w.metaObject().className()
    return f"{w.metaObject().className()}#{name} {{ {decl} }}"


def _lab(text: str = "", name: str | None = None, size: int = 13,
         color: str = "text", bold: bool = False, parent=None,
         wrap: bool = False) -> QLabel:
    # 兼容两种调用：_lab(text, name, size, color, bold, parent)
    #              _lab(text, size, color, bold, parent)
    if isinstance(name, int):
        intent_size, intent_color, intent_bold, intent_parent = name, size, color, bold
        name = None
        size = intent_size
        color = intent_color if isinstance(intent_color, str) else "text"
        bold = bool(intent_bold)
        if parent is None and isinstance(intent_parent, QWidget):
            parent = intent_parent
    w = QLabel(text, parent)
    if name:
        w.setObjectName(name)
    w.setWordWrap(wrap)
    w.setProperty("fs", size)
    w.setProperty("tone", color)
    w.setProperty("bold", bold)
    w.setStyleSheet(cs.text(_PALETTE, size, color, bold))
    return w


def _btn(text: str, name: str | None = None, kind: str = "ghost",
         parent=None, checkable: bool = False) -> QPushButton:
    w = QPushButton(text, parent)
    if name:
        w.setObjectName(name)
    w.setCheckable(checkable)
    w.setCursor(Qt.CursorShape.PointingHandCursor)
    w.setProperty("kind", kind)
    w.setStyleSheet(cs.button(_PALETTE, kind)
                    if kind in ("tab", "nav", "mode", "plat", "ep")
                    else _plain_button(_PALETTE, kind))
    return w


def _plain_button(p: dict, kind: str) -> str:
    base = cs.button(p, kind)
    if base.startswith("QPushButton"):
        return base
    return f"QPushButton {{ {base} }}"


def _ep_style(p: dict, public: bool = False) -> str:
    """公开可播集数用绿色描边（预览 A 的 .ep.pub），签名接口保持灰边。"""
    base = cs.button(p, "ep")
    if public:
        base += f" QPushButton {{ border-color: rgba(90,209,154,0.55); }}"
    return base


def _card(name: str, parent=None, pad: int = 16) -> QFrame:
    w = QFrame(parent)
    w.setObjectName(name)
    w.setProperty("pad", pad)
    w.setStyleSheet(_frame_ss(w, cs.card(_PALETTE, pad=pad)))
    return w


def restyle(root: QWidget, p: dict) -> None:
    """按控件上登记的属性重刷内联样式（不重建控件，不丢交互状态）。"""
    for lab in root.findChildren(QLabel):
        if lab.property("tone") is None:
            continue
        tone = str(lab.property("tone"))
        if lab.property("pill"):
            lab.setStyleSheet(cs.pill(p, str(lab.property("pill"))))
        else:
            lab.setStyleSheet(cs.text(p, int(lab.property("fs") or 13),
                                      tone, bool(lab.property("bold"))))
    for btn in root.findChildren(QPushButton):
        # 只刷由 _btn 工厂创建、登记了 kind 的按钮；rail / 四标签的选中态样式
        # 由 ConsoleShell 自己的 apply_rail_style / apply_tab_style 管理，
        # 在这里重刷会把它们的下划线 / 淡底覆盖成普通灰底按钮。
        if btn.property("kind") is None:
            continue
        kind = str(btn.property("kind"))
        btn.setStyleSheet(cs.button(p, kind)
                          if kind in ("tab", "nav", "mode", "plat", "ep")
                          else _plain_button(p, kind))
    for frame in root.findChildren(QFrame):
        pad = frame.property("pad")
        if pad is not None:
            frame.setStyleSheet(_frame_ss(frame, cs.card(p, pad=int(pad))))
    for edit in root.findChildren(QLineEdit):
        if edit.objectName() in ("ConsoleVideoInput", "ConsoleDramaInput"):
            edit.setStyleSheet(cs.input_box(p))


class ConsoleView(QWidget):
    """所有 view 的公共底座：登记「控件 → 样式工厂」，切主题不重建控件。"""

    def __init__(self, shell, name: str):
        super().__init__(shell)
        self.setObjectName(name)
        self.setStyleSheet(f"QWidget#{name} {{ background:transparent; }}")
        self.shell = shell
        self._styled: list[tuple[QWidget, object]] = []
        # 延迟任务由 self 持有（父对象=self），view 销毁时 QTimer 一并销毁，
        # 不会把回调打到已销毁的 QWidget（Standards §5 P1）。
        self._timers: list[QTimer] = []
        self.setVisible(False)

    def _defer(self, ms: int, fn, label: str = "延迟任务") -> None:
        t = QTimer(self)
        t.setSingleShot(True)
        self._timers.append(t)

        def run():
            try:
                self._timers.remove(t)
            except ValueError:
                pass
            fn()

        connect_guarded(t.timeout, lambda *_: run(), label=label,
                        on_error=lambda m: self.shell.say(m, "error"))
        t.start(ms)

    def cancel_timers(self) -> None:
        for t in list(self._timers):
            t.stop()
        self._timers.clear()

    def _style(self, w: QWidget, fn) -> QWidget:
        self._styled.append((w, fn))
        fn(w, self.shell.p)
        return w

    def apply_theme(self, p: dict, mode: str) -> None:
        for w, fn in self._styled:
            try:
                fn(w, p)
            except Exception:                                # noqa: BLE001
                pass

    def _wire(self, btn: QPushButton, slot, label: str,
              on_error=None) -> None:
        connect_guarded(
            btn.clicked, lambda *_: slot(),
            on_error=on_error or (lambda m: self.shell.say(m, "error")),
            label=label)
        # 供「无空壳按钮」门禁读取：PySide6 的 receivers() 不统计 Python 槽，
        # 因此用显式标记记录该按钮已接真实槽。
        btn.setProperty("wired", True)

    def _toggle(self, a: QWidget, b: QWidget, show_data: bool) -> None:
        a.setVisible(show_data)
        b.setVisible(not show_data)


# ---------------------------------------------------------------- 短视频解析
class VideoView(ConsoleView):
    PLATFORMS = ("抖音", "小红书", "快手", "哔哩哔哩", "西瓜视频", "今日头条",
                 "好看视频", "皮皮虾", "微博", "知乎", "微信视频号", "TikTok")

    def __init__(self, shell):
        super().__init__(shell, "ConsoleViewVideo")
        self.mode = "single"
        # 首次打开没有任何示例 / 假数据：只有真实解析完成后才从
        # VideoDownloadPage.table 回填任务行。
        self.tasks: list[dict] = []
        self._task_rows: list[tuple[QWidget, dict]] = []
        self._build()

    def _build(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)

        # ── 页头（无「有数据/空状态」演示切换：真实软件默认空状态）────
        head = QHBoxLayout()
        left = QVBoxLayout()
        left.setSpacing(2)
        t = _lab("短视频解析", "ConsoleVideoTitle", 20, "text", True, self)
        sub = _lab("粘贴链接 → 识别平台 → 提取无水印直链，单条即贴即解、批量 txt 节流",
                   "ConsoleVideoSub", 12, "meta", False, self)
        left.addWidget(t)
        left.addWidget(sub)
        head.addLayout(left, 1)

        self.data_box = QWidget(self)
        self.empty_box = QWidget(self)
        v.addLayout(head)
        v.addWidget(self.data_box, 1)
        v.addWidget(self.empty_box, 1)
        self._build_data()
        self._build_empty()

    def _build_data(self) -> None:
        v = QVBoxLayout(self.data_box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)

        guard = QFrame(self.data_box)
        guard.setObjectName("ConsoleGuardInfo")
        guard.setMaximumHeight(70)
        gl = QHBoxLayout(guard)
        gl.setContentsMargins(12, 8, 12, 8)
        gl.addWidget(_lab("ⓘ", size=13, color="info", bold=True, parent=guard))
        gl.addWidget(_lab(
            "默认走本机引擎，数据留本机。多数平台 免配置；视频号需 Cookie；TikTok 短视频走软件自身链路。",
            size=12, color="info", parent=guard, wrap=True), 1)
        self._style(guard, lambda w, p: (
            w.setStyleSheet(_frame_ss(w, cs.guard(p, "info"))),
            [c.setStyleSheet(cs.text(p, 12, "info", c.property("bold")))
             for c in w.findChildren(QLabel)]))
        v.addWidget(guard)

        modes = QHBoxLayout()
        modes.setSpacing(6)
        self.mode_single = _btn("▸ 单视频链接", "ConsoleModeButton", "mode",
                                self.data_box, True)
        self.mode_account = _btn("▦ 主页 / 账号链接", "ConsoleModeButton", "mode",
                                 self.data_box, True)
        self.mode_single.setChecked(True)
        self.mode_hint = _lab("解析一条分享链接，提取无水印直链",
                              "ConsoleModeHint", 12, "meta", False, self.data_box)
        self._wire(self.mode_single, lambda: self.set_mode("single"), "切单视频模式")
        self._wire(self.mode_account, lambda: self.set_mode("account"), "切主页模式")
        modes.addWidget(self.mode_single)
        modes.addWidget(self.mode_account)
        modes.addWidget(self.mode_hint)
        modes.addStretch(1)
        v.addLayout(modes)

        plats = QHBoxLayout()
        plats.setSpacing(6)
        self._plat_btns: list[QPushButton] = []
        for name in self.PLATFORMS:
            b = _btn(("● " if name == "微信视频号" else "") + name,
                     "ConsolePlatform", "plat", self.data_box, True)
            b.setProperty("need", name == "微信视频号")
            self._plat_btns.append(b)
            self._wire(b, lambda *_, _n=name: self._filter_platform(_n),
                       f"平台[{name}]")
            plats.addWidget(b)
        plats.addWidget(_lab("等 50+ 平台", size=12, color="meta", parent=self.data_box))
        plats.addStretch(1)
        v.addLayout(plats)

        search = QHBoxLayout()
        search.setSpacing(8)
        self.input = QLineEdit(self.data_box)
        self.input.setObjectName("ConsoleVideoInput")
        self.input.setPlaceholderText("粘贴短视频分享链接，或用 .txt 批量导入…")
        self.input.setStyleSheet(cs.input_box(self.shell.p))
        self.import_btn = _btn("批量导入", "ConsoleVideoImport", "ghost", self.data_box)
        self.resolve_btn = _btn("解析", "ConsoleVideoResolve", "primary", self.data_box)
        self._wire(self.import_btn, lambda: self._on_import(), "批量导入")
        self._wire(self.resolve_btn, lambda: self._on_resolve(), "解析短视频")
        connect_guarded(
            self.input.returnPressed, lambda *_: self._on_resolve(),
            on_error=lambda m: self.shell.say(m, "error"), label="短视频回车解析")
        search.addWidget(self.input, 1)
        search.addWidget(self.import_btn)
        search.addWidget(self.resolve_btn)
        v.addLayout(search)

        grid = QHBoxLayout()
        grid.setSpacing(18)
        grid.addWidget(self._cover_card(), 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self._task_card(), 1)
        # 真实结果区默认不渲染；只有用户粘贴/导入后才有解析结果。
        self.results_host = QWidget(self.data_box)
        self.results_host.setObjectName("ConsoleVideoResults")
        rh = QVBoxLayout(self.results_host)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.addLayout(grid)
        self.results_host.setVisible(False)
        v.addWidget(self.results_host, 1)

    def _show_data(self) -> None:
        self.results_host.setVisible(True)
        self.empty_box.setVisible(False)

    def _show_empty(self) -> None:
        self.results_host.setVisible(False)
        self.empty_box.setVisible(True)

    def _cover_card(self) -> QFrame:
        card = _card("ConsoleVideoCover", self.data_box, pad=16)
        card.setFixedWidth(290)
        out = QVBoxLayout(card)
        out.setSpacing(8)
        art = QFrame(card)
        art.setObjectName("ConsoleVCoverArt")
        art.setFixedHeight(170)
        art.setStyleSheet(_frame_ss(art, 
            f"border-radius:7px;background:qradialgradient(cx:0.68,cy:0.22,radius:0.6,"
            f"stop:0 rgba(200,247,81,50),stop:1 transparent),"
            f"qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {self.shell.p['art1']},"
            f"stop:1 {self.shell.p['art2']});"))
        al = QVBoxLayout(art)
        al.setAlignment(Qt.AlignmentFlag.AlignCenter)
        play = _lab("▶", size=26, color="text", bold=True, parent=art)
        play.setAlignment(Qt.AlignmentFlag.AlignCenter)
        play.setStyleSheet(
            "background:#FFFFFF;color:#121722;border-radius:21px;"
            "min-width:42px;max-width:42px;min-height:42px;max-height:42px;"
            "font-size:26px;")
        al.addWidget(play, 0, Qt.AlignmentFlag.AlignCenter)
        dur = _lab("—", "ConsoleVideoDuration", 12, "text", parent=art)
        dur.setStyleSheet("background:rgba(0,0,0,0.65);color:#FFFFFF;"
                          "border-radius:5px;padding:2px 6px;font-size:12px;")
        al.addWidget(dur, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        out.addWidget(art)
        out.addWidget(_lab("等待解析", "ConsoleVideoName", 13,
                           "text", True, card, wrap=True))
        meta = QHBoxLayout()
        tag = _lab("—", "ConsoleVideoTag", 12, "acid", True, card)
        tag.setProperty("pill", "acid")
        tag.setStyleSheet(cs.pill(self.shell.p, "acid"))
        meta.addWidget(tag)
        meta.addWidget(_lab("—", "ConsoleVideoMeta", 12,
                            "meta", False, card), 1)
        out.addLayout(meta)
        ops = QGridLayout()
        ops.setSpacing(7)
        self.cover_dl = _btn("下载", "ConsoleVideoDownload", "primary", card)
        self.cover_text = _btn("转文本", "ConsoleVideoToText", "ghost", card)
        self.cover_dir = _btn("打开目录", "ConsoleVideoOpenDir", "ghost", card)
        self._wire(self.cover_dl, lambda: self.shell.backend.video_download_all(),
                   "封面下载")
        self._wire(self.cover_text, lambda: self.shell.backend.video_to_text(),
                   "短视频转文本")
        self._wire(self.cover_dir, lambda: self.shell.backend.video_open_dir(),
                   "打开下载目录")
        ops.addWidget(self.cover_dl, 0, 0)
        ops.addWidget(self.cover_text, 0, 1)
        ops.addWidget(self.cover_dir, 1, 0, 1, 2)
        out.addLayout(ops)
        return card

    def _task_card(self) -> QFrame:
        card = _card("ConsoleVideoTasks", self.data_box, pad=14)
        out = QVBoxLayout(card)
        out.setSpacing(0)
        hd = QHBoxLayout()
        hd.addWidget(_lab("本批解析（0）", "ConsoleVideoTaskTitle", 13,
                          "text", True, card))
        hd.addStretch(1)
        hd.addWidget(_lab("暂无解析结果", "ConsoleVideoLegend", 12,
                          "meta", False, card))
        out.addLayout(hd)
        out.addSpacing(8)
        self.task_host = QWidget(card)
        tl = QVBoxLayout(self.task_host)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(0)
        self._render_tasks(self.tasks)
        out.addWidget(self.task_host, 1)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        dlall = _btn("全部下载", "ConsoleVideoDownloadAll", "plain", card)
        clear = _btn("清空列表", "ConsoleVideoClear", "plain", card)
        self._wire(dlall, lambda: self.shell.backend.video_download_all(), "全部下载")
        self._wire(clear, lambda: self.clear_tasks(), "清空列表")
        bar.addWidget(dlall)
        bar.addWidget(clear)
        bar.addWidget(_lab("批量按 0.6s 节流 · 失败给真实原因", 12, "meta", False, card), 1)
        bar.addStretch(1)
        out.addSpacing(8)
        out.addLayout(bar)
        return card

    def _render_tasks(self, rows: list[dict]) -> None:
        self.tasks = list(rows)
        lay = self.task_host.layout()
        while lay.count():
            item = lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        self._task_rows.clear()
        for task in rows:
            row = self._task_row(task)
            self._task_rows.append((row, task))
            lay.addWidget(row)
        title = self.findChild(QLabel, "ConsoleVideoTaskTitle")
        if title is not None:
            title.setText(f"本批解析（{len(rows)}）")
        legend = self.findChild(QLabel, "ConsoleVideoLegend")
        if legend is not None:
            ok = sum(1 for t in rows if "完成" in t.get("status", ""))
            legend.setText(f"{ok} 成功 · {len(rows) - ok} 处理中" if rows else "暂无解析结果")
        if rows:
            first = rows[0]
            name = self.findChild(QLabel, "ConsoleVideoName")
            tag = self.findChild(QLabel, "ConsoleVideoTag")
            meta = self.findChild(QLabel, "ConsoleVideoMeta")
            if name is not None:
                name.setText(first.get("name") or "（无标题）")
            if tag is not None:
                tag.setText(first.get("plat") or "—")
            if meta is not None:
                meta.setText(first.get("quality") or "—")

    def _sync_tasks_from_page(self, tries: int = 0) -> None:
        """真实解析完成后从 VideoDownloadPage.table 回填自绘任务表。"""
        page = self.shell.backend.pages.get("视频下载")
        table = getattr(page, "table", None)
        if table is None:
            return
        rows = []
        for r in range(table.rowCount()):
            cells = [table.item(r, c) for c in (1, 2, 3, 4)]
            if not any(cells):
                continue
            plat = cells[0].text() if cells[0] else "—"
            title = cells[1].text() if cells[1] else "—"
            quality = cells[2].text() if cells[2] else "—"
            status = cells[3].text() if cells[3] else "—"
            rows.append({"name": title, "plat": plat, "quality": quality,
                         "status": status,
                         "tone": "acid" if ("完成" in status or "成功" in status
                                            or "已下载" in status) else "gray"})
        if rows:
            self._render_tasks(rows)
            return
        if tries < 10:
            self._defer(500, lambda *_: self._sync_tasks_from_page(tries + 1),
                        "短视频任务表回填")

    def _task_row(self, task: dict) -> QWidget:
        row = QFrame(self.task_host)
        row.setObjectName("ConsoleVideoTaskRow")
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 8, 0, 8)
        h.setSpacing(10)
        h.addWidget(_lab(task["name"], size=12, color="text", parent=row), 6)
        h.addWidget(_lab(task["plat"], size=12, color="meta", parent=row), 3)
        h.addWidget(_lab(task["quality"], size=12, color="meta", parent=row), 3)
        tag = _lab(task["status"], size=12, color="acid", bold=True, parent=row)
        tag.setProperty("pill", task["tone"])
        tag.setStyleSheet(cs.pill(self.shell.p, task["tone"]))
        h.addWidget(tag, 3, Qt.AlignmentFlag.AlignRight)
        row.setStyleSheet(
            "QFrame#ConsoleVideoTaskRow {border-bottom:1px solid "
            + self.shell.p["line"] + ";background:transparent;}")
        return row

    def _build_empty(self) -> None:
        v = QVBoxLayout(self.empty_box)
        v.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.setSpacing(8)
        big = _lab("▶", "ConsoleVideoEmptyIcon", 26, "dim", False, self.empty_box)
        big.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h = _lab("粘贴第一条链接开始", "ConsoleVideoEmptyTitle", 20,
                 "text", True, self.empty_box)
        h.setAlignment(Qt.AlignmentFlag.AlignCenter)
        desc = _lab("支持抖音、小红书、快手、B站等 50+ 平台，自动提取无水印直链；"
                    "可拖入 .txt 批量导入。", "ConsoleVideoEmptyDesc", 13,
                    "meta", False, self.empty_box, wrap=True)
        desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        act = _btn("粘贴链接", "ConsoleVideoEmptyAction", "primary", self.empty_box)
        self._wire(act, self._focus_input, "空状态粘贴链接")
        for w in (big, h, desc):
            v.addWidget(w)
        v.addWidget(act, 0, Qt.AlignmentFlag.AlignCenter)

    def _on_resolve(self) -> None:
        self._show_data()
        self.shell.backend.video_resolve(self.input.text(), self.mode)
        self._defer(500, lambda *_: self._sync_tasks_from_page(),
                    "短视频任务表回填")

    def _on_import(self) -> None:
        self._show_data()
        self.shell.backend.video_import_txt()
        self._defer(500, lambda *_: self._sync_tasks_from_page(),
                    "短视频任务表回填")

    def _focus_input(self) -> None:
        self.input.setFocus()

    def set_mode(self, mode: str) -> None:
        self.mode = "account" if mode == "account" else "single"
        self.mode_single.setChecked(self.mode == "single")
        self.mode_account.setChecked(self.mode == "account")
        if self.mode == "account":
            self.input.setPlaceholderText("粘贴博主主页 / 账号链接，拉取公开作品列表…")
            self.mode_hint.setText("拉取主页公开作品 → 勾选 → 批量下载 / 转文本")
        else:
            self.input.setPlaceholderText("粘贴短视频分享链接，或用 .txt 批量导入…")
            self.mode_hint.setText("解析一条分享链接，提取无水印直链")

    def _filter_platform(self, name: str) -> None:
        b = next((x for x in self._plat_btns if name in x.text()), None)
        if b is not None:
            b.setChecked(not b.isChecked())
        active = {x.text().lstrip("● ") for x in self._plat_btns if x.isChecked()}
        for row, task in self._task_rows:
            row.setVisible(not active or task["plat"] in active)
        self.shell.say("平台筛选：" + ("、".join(sorted(active)) if active else "全部"))

    def clear_tasks(self) -> None:
        self.shell.backend.video_clear()
        self.tasks.clear()
        for row, _task in self._task_rows:
            row.setParent(None)
        self._task_rows.clear()
        title = self.findChild(QLabel, "ConsoleVideoTaskTitle")
        if title is not None:
            title.setText("本批解析（0）")
        self._show_empty()

    def apply_theme(self, p: dict, mode: str) -> None:
        super().apply_theme(p, mode)
        self.input.setStyleSheet(cs.input_box(p))
        for row, task in self._task_rows:
            row.setStyleSheet("QFrame#ConsoleVideoTaskRow {border-bottom:1px solid "
                              + p["line"] + ";background:transparent;}")
            for lab in row.findChildren(QLabel):
                if lab.property("tone") is not None:
                    lab.setStyleSheet(cs.text(p, 12, lab.property("tone")))
            tag = row.findChildren(QLabel)[-1]
            tag.setStyleSheet(cs.pill(p, task["tone"]))
        art = self.findChild(QFrame, "ConsoleVCoverArt")
        if art is not None:
            art.setStyleSheet(_frame_ss(art,
                f"border-radius:7px;background:qradialgradient(cx:0.68,cy:0.22,radius:0.6,"
                f"stop:0 rgba(200,247,81,50),stop:1 transparent),"
                f"qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {p['art1']},"
                f"stop:1 {p['art2']});"))


# ---------------------------------------------------------------- 短剧工作台
class PosterArt(QWidget):
    """真实封面优先：拿到 cover 就异步加载远程图；没有 / 失败回落自绘占位。

    占位只画渐变 + 光晕 + 竖排剧名（不依赖图片资源，也不会拿剧名首字母
    冒充真实封面）。首次未解析时不显示任何假剧名。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ConsoleDramaArt")
        self.setFixedHeight(250)
        self._title = ""
        self._pix = None
        self.setProperty("cover_url", "")

    def set_title(self, text: str) -> None:
        self._title = str(text or "")[:24]
        self.update()

    def set_cover(self, url: str) -> None:
        """记录真实 cover 并异步加载；无网 / 失败保持占位，绝不卡 UI。"""
        url = str(url or "")
        self.setProperty("cover_url", url)
        self._pix = None
        self.update()
        shell = self.parent()
        while shell is not None and not hasattr(shell, "backend"):
            shell = shell.parent()
        if url and shell is not None:
            shell.backend.load_cover(url, self.apply_pixmap)

    def apply_pixmap(self, pix) -> None:
        self._pix = pix
        self.update()

    def clear(self) -> None:
        """解析失败 / 超时：封面、剧名一起回到空态。"""
        self.setProperty("cover_url", "")
        self._pix = None
        self._title = ""
        self.update()

    def paintEvent(self, event):                               # noqa: N802
        painter = QPainter(self)
        if self._pix is not None and not self._pix.isNull():
            painter.drawPixmap(
                self.rect(),
                self._pix.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                 Qt.TransformationMode.SmoothTransformation))
            return
        p = self.shell_p if hasattr(self, "shell_p") else cs.DARK
        grad = QLinearGradient(self.rect().topLeft(), self.rect().bottomRight())
        grad.setColorAt(0.0, QColor(p["art1"]))
        grad.setColorAt(1.0, QColor(p["art2"]))
        painter.fillRect(self.rect(), grad)
        sun = QRect(self.width() - 96, 28, 64, 64)
        rg = QRadialGradient(sun.center(), 34)
        rg.setColorAt(0.0, QColor("#f6e7b0"))
        rg.setColorAt(0.6, QColor("#e8c96a"))
        rg.setColorAt(1.0, QColor(232, 201, 106, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(rg)
        painter.drawEllipse(sun)
        painter.setPen(QPen(QColor("#f3f1e8")))
        f = QFont("SimSun", 16)
        f.setBold(False)
        painter.setFont(f)
        x = self.width() - 46
        for i, ch in enumerate(self._title):
            painter.drawText(x, 24 + i * 19, ch)


class DramaView(ConsoleView):
    def __init__(self, shell):
        super().__init__(shell, "ConsoleViewDrama")
        self.series: dict | None = None
        self.eps: list[dict] = []
        self._ep_btns: list[QPushButton] = []
        self._build()

    def _build(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        head = QHBoxLayout()
        l = QVBoxLayout()
        l.setSpacing(2)
        l.addWidget(_lab("短剧工作台", "ConsoleDramaTitle", 20, "text", True, self))
        l.addWidget(_lab("识别剧集 → 看清封面与集数 → 全选或挑集下载 / 转文本",
                         12, "meta", False, self))
        head.addLayout(l, 1)
        self.data_box = QWidget(self)
        self.empty_box = QWidget(self)
        v.addLayout(head)
        v.addWidget(self.data_box, 1)
        v.addWidget(self.empty_box, 1)
        self._build_data()
        self._build_empty()

    def _build_data(self) -> None:
        v = QVBoxLayout(self.data_box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        sr = QHBoxLayout()
        sr.setSpacing(8)
        self.input = QLineEdit(self.data_box)
        self.input.setObjectName("ConsoleDramaInput")
        self.input.setPlaceholderText("粘贴红果 / 抖音短剧分享链接…")
        self.input.setStyleSheet(cs.input_box(self.shell.p))
        parse = _btn("解析", "ConsoleDramaParse", "primary", self.data_box)
        self._wire(parse, lambda: self._on_parse(), "解析短剧")
        connect_guarded(
            self.input.returnPressed, lambda *_: self._on_parse(),
            on_error=lambda m: self.shell.say(m, "error"), label="短剧回车解析")
        sr.addWidget(self.input, 1)
        sr.addWidget(parse)
        v.addLayout(sr)

        guard = QFrame(self.data_box)
        guard.setObjectName("ConsoleGuardWarn")
        guard.setMaximumHeight(70)
        gl = QHBoxLayout(guard)
        gl.setContentsMargins(12, 8, 12, 8)
        gl.addWidget(_lab("⚠", size=13, color="warn", bold=True, parent=guard))
        gl.addWidget(_lab(
            "上游可能返回 30 秒试看或他剧片段。核对封面与剧名后再下载；本页只放行公开可播的前 3 集。",
            size=12, color="warn", parent=guard, wrap=True), 1)
        self._style(guard, lambda w, p: (
            w.setStyleSheet(_frame_ss(w, cs.guard(p, "warn"))),
            [c.setStyleSheet(cs.text(p, 12, "warn", c.property("bold")))
             for c in w.findChildren(QLabel)]))
        v.addWidget(guard)

        grid = QHBoxLayout()
        grid.setSpacing(18)
        grid.addWidget(self._poster_card(), 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self._episode_card(), 1)
        self.results_host = QWidget(self.data_box)
        self.results_host.setObjectName("ConsoleDramaResults")
        rh = QVBoxLayout(self.results_host)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.addLayout(grid)
        self.results_host.setVisible(False)
        v.addWidget(self.results_host, 1)

    def _show_data(self) -> None:
        self.results_host.setVisible(True)
        self.empty_box.setVisible(False)

    def _show_empty(self) -> None:
        self.results_host.setVisible(False)
        self.empty_box.setVisible(True)

    def _on_parse(self) -> None:
        self._show_data()
        self.shell.backend.drama_parse(self.input.text(), self.show_series,
                                      self.show_failed)

    def _poster_card(self) -> QFrame:
        card = _card("ConsoleDramaPoster", self.data_box, pad=16)
        card.setFixedWidth(290)
        out = QVBoxLayout(card)
        out.setSpacing(8)
        self.art = PosterArt(card)
        self.art.shell_p = self.shell.p
        out.addWidget(self.art)
        self.name_lab = _lab("等待解析", "ConsoleDramaName", 13,
                             "text", True, card, wrap=True)
        out.addWidget(self.name_lab)
        out.addWidget(_lab("红果 / 抖音短剧 · 以真实解析结果为准", "ConsoleDramaSource",
                           12, "meta", False, card))
        kv = QHBoxLayout()
        kv.setSpacing(8)
        total = QFrame(card)
        total.setObjectName("ConsoleKvCell")
        total.setProperty("pad", 10)
        total.setStyleSheet(_frame_ss(total, cs.card(self.shell.p, pad=10)))
        tv = QVBoxLayout(total)
        tv.addWidget(_lab("总集数", 12, "meta", False, total))
        # 未拿到真实 eps 前不显示任何集数（旧的写死 67 是数据造假）
        self.total_lab = _lab("—", "ConsoleDramaTotal", 16, "acid", True, total)
        tv.addWidget(self.total_lab)
        pub = QFrame(card)
        pub.setObjectName("ConsoleKvCell")
        pub.setProperty("pad", 10)
        pub.setStyleSheet(_frame_ss(pub, cs.card(self.shell.p, pad=10)))
        pv = QVBoxLayout(pub)
        pv.addWidget(_lab("公开可播", 12, "meta", False, pub))
        self.pub_lab = _lab("—", "ConsoleDramaPublic", 16, "acid", True, pub)
        pv.addWidget(self.pub_lab)
        kv.addWidget(total, 1)
        kv.addWidget(pub, 1)
        out.addLayout(kv)
        ops = QGridLayout()
        ops.setSpacing(7)
        dl = _btn("下载选中集", "ConsoleDramaDownload", "primary", card)
        txt = _btn("转文本", "ConsoleDramaToText", "ghost", card)
        dr = _btn("打开输出目录", "ConsoleDramaOpenDir", "ghost", card)
        self._wire(dl, lambda: self.shell.backend.drama_download(self.selected_public()),
                   "下载选中集")
        self._wire(txt, lambda: self.shell.backend.drama_to_text(), "短剧转文本")
        self._wire(dr, lambda: self.shell.backend.drama_open_dir(), "短剧输出目录")
        ops.addWidget(dl, 0, 0)
        ops.addWidget(txt, 0, 1)
        ops.addWidget(dr, 1, 0, 1, 2)
        out.addLayout(ops)
        return card

    def _episode_card(self) -> QFrame:
        card = _card("ConsoleDramaEpisodes", self.data_box, pad=16)
        out = QVBoxLayout(card)
        out.setSpacing(8)
        hd = QHBoxLayout()
        hd.addWidget(_lab("分集列表", "ConsoleDramaEpTitle", 13, "text", True, card))
        hd.addStretch(1)
        for label, color in (("公开可播", "ok"), ("已选", "acid"), ("签名接口", "dim")):
            dot = _lab("■", size=12, color=color, bold=True, parent=card)
            hd.addWidget(dot)
            hd.addWidget(_lab(label, 12, "meta", False, card))
            hd.addSpacing(8)
        out.addLayout(hd)
        # 不预生成任何固定格子：只有 show_eps 拿到真实 eps 才按 len(eps) 建按钮
        self.ep_host = QWidget(card)
        self.ep_host.setObjectName("ConsoleEpisodeHost")
        self.ep_grid = QGridLayout(self.ep_host)
        self.ep_grid.setSpacing(7)
        out.addWidget(self.ep_host, 1)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.all_btn = _btn("全选全集", "ConsoleEpSelectAll", "plain", card)
        self.all_btn.setEnabled(False)
        clear = _btn("清空", "ConsoleEpClear", "plain", card)
        self._wire(self.all_btn, lambda: self._select_all(True), "全选全集")
        self._wire(clear, lambda: self._select_all(False), "清空已选")
        bar.addWidget(self.all_btn)
        bar.addWidget(clear)
        self.cnt_lab = _lab("已选 0 集 · 全选不等于全部可下", "ConsoleEpSelected",
                            12, "meta", False, card)
        bar.addWidget(self.cnt_lab, 1)
        bar.addStretch(1)
        out.addLayout(bar)
        return card

    def _build_empty(self) -> None:
        v = QVBoxLayout(self.empty_box)
        v.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.setSpacing(8)
        big = _lab("▤", "ConsoleDramaEmptyIcon", 26, "dim", False, self.empty_box)
        big.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h = _lab("还没有解析任何短剧", "ConsoleDramaEmptyTitle", 20,
                 "text", True, self.empty_box)
        h.setAlignment(Qt.AlignmentFlag.AlignCenter)
        d = _lab("粘贴分享链接，这里显示封面、总集数、公开可播集数，"
                 "支持一键全选全集或挑集下载与转文本。", 13, "meta", False,
                 self.empty_box, wrap=True)
        d.setAlignment(Qt.AlignmentFlag.AlignCenter)
        act = _btn("粘贴第一条链接", "ConsoleDramaEmptyAction", "primary", self.empty_box)
        self._wire(act, self._focus_input, "短剧空状态粘贴")
        for w in (big, h, d):
            v.addWidget(w)
        v.addWidget(act, 0, Qt.AlignmentFlag.AlignCenter)

    def _focus_input(self) -> None:
        self.input.setFocus()

    def _on_ep(self, ep: int) -> None:
        self._sync_count()

    def _select_all(self, on: bool) -> None:
        for b in self._ep_btns:
            b.setChecked(on)
        self._sync_count()
        self.shell.say("全选已更新：仅前 3 集公开可播可下载" if on else "已清空选集")

    def _sync_count(self) -> None:
        n = sum(1 for b in self._ep_btns if b.isChecked())
        self.cnt_lab.setText(f"已选 {n} 集 · 全选不等于全部可下")

    def selected_public(self) -> list[int]:
        return [b.property("ep") for b in self._ep_btns
                if b.isChecked() and b.property("public") is True]

    def show_series(self, series: list[dict]) -> None:
        """只回填真实搜索结果里的封面 / 剧名；集数必须等真实 eps。"""
        if not series:
            return
        s = series[0]
        self.series = s
        name = str(s.get("name") or s.get("title") or "短剧")
        self.name_lab.setText(name)
        self.art.set_title(name)
        self.art.set_cover(str(s.get("cover") or ""))
        # normalize_series 没有 episode_count / total —— 不再写死 67 兜底
        self.total_lab.setText("—")
        self.pub_lab.setText("—")
        self._show_data()
        self.shell.say(f"已解析：{name}，正在读取真实集数…", "ok")
        self.shell.backend.drama_load_eps(s, self.show_eps)

    def show_eps(self, eps: list[dict]) -> None:
        """按真实 len(eps) 生成 / 复用格子，回填总集数与公开可播数。"""
        self.eps = list(eps or [])
        n = len(self.eps)
        # 清掉上一次的格子，避免换剧后残留旧集数按钮
        while self.ep_grid.count():
            item = self.ep_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        self._ep_btns.clear()
        for i in range(1, n + 1):
            b = _btn(str(i), "ConsoleEpisode", "ep", self.ep_host, True)
            public = i <= 3                    # 试看防线：只放行公开可播前 3 集
            b.setProperty("public", public)
            b.setProperty("ep", i)
            b.setStyleSheet(_ep_style(self.shell.p, public))
            self._wire(b, lambda *_, _e=i: self._on_ep(_e), f"第{i}集")
            self._ep_btns.append(b)
            self.ep_grid.addWidget(b, (i - 1) // 9, (i - 1) % 9)
        self.total_lab.setText(str(n))
        self.pub_lab.setText(str(min(3, n)))
        self.all_btn.setText(f"全选全集（{n}）")
        self.all_btn.setEnabled(n > 0)
        self._sync_count()
        self.shell.say(f"已加载真实 {n} 集；公开可播前 3 集可下载", "ok")

    def show_failed(self, reason: str) -> None:
        """解析失败 / 超时：封面、剧名、集数一起回到空态，不留假占位。"""
        self.series = None
        self.eps = []
        self.name_lab.setText("等待解析")
        self.art.clear()
        self.art.set_title("")
        self.total_lab.setText("—")
        self.pub_lab.setText("—")
        while self.ep_grid.count():
            item = self.ep_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        self._ep_btns.clear()
        self.all_btn.setText("全选全集")
        self.all_btn.setEnabled(False)
        self._sync_count()
        self.shell.say(str(reason), "error")

    def apply_theme(self, p: dict, mode: str) -> None:
        super().apply_theme(p, mode)
        self.input.setStyleSheet(cs.input_box(p))
        self.art.shell_p = p
        self.art.update()
        for b in self._ep_btns:
            b.setStyleSheet(_ep_style(p, bool(b.property("public"))))


# -------------------------------------------------------------- 直播录制监控
class LiveView(ConsoleView):
    """首次打开没有任何示例 / 假数据：房间与录制队列都由真实 LivePage 回填。"""

    def __init__(self, shell):
        super().__init__(shell, "ConsoleViewLive")
        self.rooms: list[dict] = []
        self._build()

    def _build(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        head = QHBoxLayout()
        l = QVBoxLayout()
        l.setSpacing(2)
        l.addWidget(_lab("直播录制监控", "ConsoleLiveTitle", 20, "text", True, self))
        l.addWidget(_lab("监控开播状态，一键录制 / 停止", 12, "meta", False, self))
        head.addLayout(l, 1)
        self.data_box = QWidget(self)
        self.empty_box = QWidget(self)
        v.addLayout(head)
        v.addWidget(self.data_box, 1)
        v.addWidget(self.empty_box, 1)
        self._build_data()
        self._build_empty()

    def _build_data(self) -> None:
        v = QVBoxLayout(self.data_box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        guard = QFrame(self.data_box)
        guard.setObjectName("ConsoleGuardInfo")
        guard.setMaximumHeight(70)
        gl = QHBoxLayout(guard)
        gl.setContentsMargins(12, 8, 12, 8)
        gl.addWidget(_lab("ⓘ", 13, "info", True, parent=guard))
        gl.addWidget(_lab("直播录制走本机 ffmpeg。TikTok 需配置可用代理；开播状态以接口为准。",
                          12, "info", False, parent=guard, wrap=True), 1)
        self._style(guard, lambda w, p: (
            w.setStyleSheet(_frame_ss(w, cs.guard(p, "info"))),
            [c.setStyleSheet(cs.text(p, 12, "info", c.property("bold")))
             for c in w.findChildren(QLabel)]))
        v.addWidget(guard)

        # KPI / 房间网格（含「＋添加直播间」入口）常驻可见；空态时数字全为
        # 真实的 0、网格里只有添加卡，绝不再靠隐藏整块来伪造空状态。
        self.results_host = QWidget(self.data_box)
        self.results_host.setObjectName("ConsoleLiveResults")
        rv = QVBoxLayout(self.results_host)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(14)

        kpis = QHBoxLayout()
        kpis.setSpacing(12)
        self.kpi_values: dict[str, QLabel] = {}
        for key, value, label, tone in (("watch", "0", "监控中", "text"),
                                        ("live", "0", "直播中", "danger"),
                                        ("today", "0", "今日录制", "text"),
                                        ("total", "0h", "累计时长", "text")):
            k = _card("ConsoleKpi", self.data_box, pad=14)
            kv = QVBoxLayout(k)
            kv.setSpacing(4)
            num = _lab(value, "ConsoleKpiValue", 20, tone, True, k)
            num.setObjectName("ConsoleKpi" + key)
            self.kpi_values[key] = num
            kv.addWidget(num)
            kv.addWidget(_lab(label, 12, "meta", False, k))
            kpis.addWidget(k, 1)
        rv.addLayout(kpis)

        # 房间网格：空态下 0 间，只有「＋添加直播间」虚线卡
        self.room_host = QWidget(self.data_box)
        self.room_host.setObjectName("ConsoleRoomHost")
        self.room_grid = QGridLayout(self.room_host)
        self.room_grid.setSpacing(12)
        add = QFrame(self.room_host)
        add.setObjectName("ConsoleRoomAdd")
        add.setStyleSheet(_frame_ss(add, f"border:1px dashed {self.shell.p['line']};"
                          "border-radius:10px;background:transparent;"))
        al = QVBoxLayout(add)
        al.setAlignment(Qt.AlignmentFlag.AlignCenter)
        b = _btn("＋ 添加直播间", "ConsoleRoomAddBtn", "plain", add)
        self._wire(b, self._add_room, "添加直播间")
        al.addWidget(b, 0, Qt.AlignmentFlag.AlignCenter)
        self.room_add = add
        self.room_grid.addWidget(add, 0, 0)
        rv.addWidget(self.room_host)

        queue = _card("ConsoleLiveQueue", self.data_box, pad=0)
        ql = QVBoxLayout(queue)
        ql.setContentsMargins(0, 0, 0, 0)
        h = _lab("录制任务", "ConsoleLiveQueueTitle", 13, "text", True, queue)
        h.setStyleSheet(f"padding:12px 16px;border-bottom:1px solid {self.shell.p['line']};"
                        + cs.text(self.shell.p, 13, "text", True))
        ql.addWidget(h)
        self.queue_host = QWidget(queue)
        self.queue_host.setObjectName("ConsoleLiveQueueHost")
        self.queue_layout = QVBoxLayout(self.queue_host)
        self.queue_layout.setContentsMargins(0, 0, 0, 0)
        self.queue_layout.setSpacing(0)
        self.queue_hint = _lab("暂无录制任务 · 添加直播间并开始录制后显示真实进度",
                               12, "meta", False, self.queue_host)
        self.queue_hint.setStyleSheet(cs.text(self.shell.p, 12, "meta"))
        self.queue_layout.addWidget(self.queue_hint)
        ql.addWidget(self.queue_host, 1)
        self._style(queue, lambda w, p: w.setStyleSheet(_frame_ss(w, cs.card(p, pad=0))))
        rv.addWidget(queue)
        rv.addStretch(1)
        # KPI 全 0 + 网格只有「＋添加直播间」+ 队列 0 行，本身就是真实空态；
        # 常驻可见才有可用入口，不再叠一块空态引导把整页撑出大片空白。
        v.addWidget(self.results_host, 1)
        self.empty_box.setVisible(False)

    def _show_data(self) -> None:
        self.results_host.setVisible(True)
        self.empty_box.setVisible(False)

    def _show_empty(self) -> None:
        self.results_host.setVisible(True)
        self.empty_box.setVisible(False)

    def show_rooms(self, rooms: list[dict]) -> None:
        """由真实 LivePage 数据重建房间卡网格 + KPI（0 间即空态）。"""
        self.rooms = list(rooms or [])
        while self.room_grid.count():
            item = self.room_grid.takeAt(0)
            w = item.widget()
            if w is not None and w is not self.room_add:
                w.setParent(None)
        for i, room in enumerate(self.rooms):
            self.room_grid.addWidget(self._room_card(room), i // 3, i % 3)
        self.room_grid.addWidget(self.room_add,
                                 (len(self.rooms)) // 3, (len(self.rooms)) % 3)
        n = len(self.rooms)
        self.kpi_values["watch"].setText(str(n))
        self.kpi_values["live"].setText(str(sum(1 for r in self.rooms if r.get("live"))))
        self.kpi_values["today"].setText(str(sum(1 for r in self.rooms
                                                 if r.get("recording"))))
        self.kpi_values["total"].setText("0h")
        if n:
            self._show_data()
        else:
            self._show_empty()

    def show_record_queue(self, rows: list[dict]) -> None:
        """真实录制任务队列；空态 0 行（只留一行真实提示）。"""
        while self.queue_layout.count():
            item = self.queue_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        rows = list(rows or [])
        self.queue_layout.addWidget(self.queue_hint)
        self.queue_hint.setVisible(not rows)
        for row_data in rows:
            row = QWidget(self.queue_host)
            row.setObjectName("ConsoleLiveQueueRow")
            row.setStyleSheet("QWidget#ConsoleLiveQueueRow { background:transparent; }")
            rh = QHBoxLayout(row)
            rh.setContentsMargins(16, 9, 16, 9)
            rh.addWidget(_lab(row_data.get("name", "—"), 12, "text", False, row), 5)
            rh.addWidget(_lab(row_data.get("size", "—"), 12, "meta", False, row), 2)
            rh.addWidget(_lab(row_data.get("dur", "—"), 12, "meta", False, row), 2)
            rh.addWidget(_lab(row_data.get("quality", "—"), 12, "meta", False, row), 2)
            tag = _lab(row_data.get("status", "—"), 12, "acid", True, row)
            tag.setProperty("pill", "acid")
            tag.setStyleSheet(cs.pill(self.shell.p, "acid"))
            rh.addWidget(tag, 2)
            self.queue_layout.addWidget(row)

    def _room_card(self, room: dict) -> QFrame:
        card = _card("ConsoleRoom", self.data_box, pad=13)
        out = QVBoxLayout(card)
        out.setSpacing(8)
        top = QHBoxLayout()
        av = _lab(room["av"], 16, "acid", True, card)
        av.setStyleSheet(f"background:{self.shell.p['panel2']};border-radius:9px;"
                         f"min-width:38px;max-width:38px;min-height:38px;"
                         f"max-height:38px;{cs.text(self.shell.p, 16, 'acid', True)}"
                         "text-align:center;")
        top.addWidget(av)
        nm = QVBoxLayout()
        nm.setSpacing(0)
        nm.addWidget(_lab(room["name"], 13, "text", True, card))
        nm.addWidget(_lab(f"{room['plat']} · {room['uid']}", 12, "meta", False, card))
        top.addLayout(nm, 1)
        badge = _lab("直播中" if room["live"] else "离线", 12,
                     "danger" if room["live"] else "meta", True, card)
        badge.setProperty("pill", "danger" if room["live"] else "off")
        badge.setStyleSheet(cs.pill(self.shell.p, "danger" if room["live"] else "off"))
        top.addWidget(badge)
        out.addLayout(top)
        info = QHBoxLayout()
        info.addWidget(_lab(f"清晰度  {room['quality']}", 12, "meta", False, card))
        info.addWidget(_lab(f"已播  {room['dur']}", 12, "meta", False, card))
        out.addLayout(info)
        b = _btn("■ 停止录制" if room["live"] else "开播自动录",
                 "ConsoleRoomBtn", "danger" if room["live"] else "plain", card)
        if room["live"]:
            self._wire(b, lambda *_, _r=room: self.shell.backend.live_stop(_r),
                       f"停止录制[{room['name']}]")
        else:
            self._wire(b, lambda *_, _r=room: self.shell.backend.live_record(_r),
                       f"开播自动录[{room['name']}]")
        out.addWidget(b)
        return card

    def _build_empty(self) -> None:
        v = QVBoxLayout(self.empty_box)
        v.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.setSpacing(8)
        big = _lab("◉", "ConsoleLiveEmptyIcon", 26, "dim", False, self.empty_box)
        big.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h = _lab("没有监控的直播间", "ConsoleLiveEmptyTitle", 20,
                 "text", True, self.empty_box)
        h.setAlignment(Qt.AlignmentFlag.AlignCenter)
        d = _lab("添加后显示开播状态、清晰度、已播时长，支持手动或开播自动录制。",
                 13, "meta", False, self.empty_box, wrap=True)
        d.setAlignment(Qt.AlignmentFlag.AlignCenter)
        act = _btn("添加直播间", "ConsoleLiveEmptyAction", "primary", self.empty_box)
        self._wire(act, self._add_room, "空状态添加直播间")
        for w in (big, h, d):
            v.addWidget(w)
        v.addWidget(act, 0, Qt.AlignmentFlag.AlignCenter)

    def _add_room(self) -> None:
        text, ok = QInputDialog.getText(self, "添加直播间", "粘贴直播间链接或 sec_uid：")
        if ok and text.strip():
            self.shell.backend.live_add(text.strip())
            self.shell.backend.poll_live(self)   # 真实表格回填后刷新为真实行

    def apply_theme(self, p: dict, mode: str) -> None:
        super().apply_theme(p, mode)
        add = self.findChild(QFrame, "ConsoleRoomAdd")
        if add is not None:
            add.setStyleSheet(_frame_ss(add, f"border:1px dashed {p['line']};border-radius:10px;"
                              "background:transparent;"))
        for av in self.findChildren(QLabel):
            if av.property("fs") == 16 and av.property("tone") == "acid":
                av.setStyleSheet(f"background:{p['panel2']};border-radius:9px;"
                                 f"min-width:38px;max-width:38px;min-height:38px;"
                                 f"max-height:38px;{cs.text(p, 16, 'acid', True)}"
                                 "text-align:center;")
        # 状态胶囊由 ConsoleShell.restyle 按 "pill" 属性统一刷新；这里不再
        # 按 tone 全量刷，否则红色 KPI 数字也会被套成胶囊。


# ---------------------------------------------------------------- 本地转文本
class Bar(QWidget):
    """自绘进度条：圆角底 + 柠檬填充。"""

    def __init__(self, value: int = 0, parent=None):
        super().__init__(parent)
        self.setObjectName("ConsoleProgressBar")
        self.setFixedHeight(4)
        self.value = max(0, min(100, int(value)))

    def paintEvent(self, event):                               # noqa: N802
        p = self.shell_p if hasattr(self, "shell_p") else cs.DARK
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p["panel2"]))
        painter.drawRoundedRect(self.rect(), 3, 3)
        if self.value > 0:
            w = int(self.width() * self.value / 100)
            painter.setBrush(QColor(p["acid"]))
            painter.drawRoundedRect(QRect(0, 0, w, self.height()), 3, 3)


class TextView(ConsoleView):
    def __init__(self, shell):
        super().__init__(shell, "ConsoleViewText")
        self._build()

    def _build(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        head = QHBoxLayout()
        l = QVBoxLayout()
        l.setSpacing(2)
        l.addWidget(_lab("本地转文本", "ConsoleTextTitle", 20, "text", True, self))
        l.addWidget(_lab("本机显卡转写，模型与文件不上传", 12, "meta", False, self))
        head.addLayout(l, 1)
        self.data_box = QWidget(self)
        self.empty_box = QWidget(self)
        v.addLayout(head)
        v.addWidget(self.data_box, 1)
        v.addWidget(self.empty_box, 1)
        self._build_data()
        self._build_empty()

    def _build_data(self) -> None:
        v = QVBoxLayout(self.data_box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        self.detect = _card("ConsoleDetect", self.data_box, pad=14)
        dl = QVBoxLayout(self.detect)
        dl.setSpacing(10)
        dh = QHBoxLayout()
        dh.addWidget(_lab("⚙ 环境检测 · CUDA 优先", "ConsoleDetectTitle", 13,
                          "text", True, self.detect))
        dh.addStretch(1)
        recheck = _btn("↻ 重新检测", "ConsoleRecheck", "plain", self.detect)
        self._wire(recheck, lambda: self.shell.backend.text_recheck(self.apply_env),
                   "重新检测环境")
        dh.addWidget(recheck)
        dl.addLayout(dh)
        checks = QHBoxLayout()
        checks.setSpacing(8)
        self.env_labels: dict[str, QLabel] = {}
        # 四格内容由 backend.text_env() 真实探测填充，不硬编码任何显卡型号
        for key, title in (
            ("gpu", "显卡 / CUDA"),
            ("cpu", "CPU 转写引擎"),
            ("ffmpeg", "ffmpeg"),
            ("model", "语音模型"),
        ):
            value, tone = "检测中…", "meta"
            cell = QFrame(self.detect)
            cell.setObjectName("ConsoleEnvCell")
            cell.setStyleSheet(_frame_ss(cell, cs.card(self.shell.p, radius=7, pad=10)
                               .replace(f"padding:{10}px;", "padding:10px 11px;")))
            cl = QVBoxLayout(cell)
            cl.setSpacing(5)
            pip = _lab("●", 12, tone, True, cell)
            lab = QHBoxLayout()
            lab.addWidget(pip)
            lab.addWidget(_lab(title, 12, "meta", False, cell))
            cl.addLayout(lab)
            val = _lab(value, "ConsoleEnv" + key, 12, tone, True, cell, wrap=True)
            self.env_labels[key] = val
            cl.addWidget(val)
            checks.addWidget(cell, 1)
        dl.addLayout(checks)
        install = QFrame(self.detect)
        install.setObjectName("ConsoleInstallBar")
        il = QHBoxLayout(install)
        il.setSpacing(10)
        self.install_lead = _lab("⬇ 首次使用自动安装到本机", "ConsoleInstallLead",
                                 12, "acid", True, install)
        il.addWidget(self.install_lead)
        il.addWidget(_lab("CUDA 引擎走 gh-proxy · 模型走 hf-mirror/modelscope · "
                          "ffmpeg 已随包 · 不要求客户装 Python", 12, "meta",
                          False, install, wrap=True), 1)
        self.install_btn = _btn("一键安装缺失项", "ConsoleInstallBtn",
                                "primary", install)
        self._wire(self.install_btn, lambda: self.shell.backend.text_install(),
                   "一键安装缺失项")
        il.addWidget(self.install_btn)
        self._style(install, lambda w, p: w.setStyleSheet(_frame_ss(w,
            f"background:{p['acid_dim']};border:1px solid {p['acid']};"
            "border-radius:7px;padding:10px 12px;")))
        dl.addWidget(install)
        v.addWidget(self.detect)

        guard = QFrame(self.data_box)
        guard.setObjectName("ConsoleGuardInfo")
        guard.setMaximumHeight(70)
        gl = QHBoxLayout(guard)
        gl.setContentsMargins(12, 8, 12, 8)
        gl.addWidget(_lab("ⓘ", 13, "info", True, parent=guard))
        gl.addWidget(_lab("有 NVIDIA 显卡自动走 CUDA 加速；没有则回落 CPU，功能照用只是慢些。"
                          "首次安装连接国内镜像源，全程可看到进度与真实失败原因。",
                          12, "info", False, parent=guard, wrap=True), 1)
        self._style(guard, lambda w, p: (
            w.setStyleSheet(_frame_ss(w, cs.guard(p, "info"))),
            [c.setStyleSheet(cs.text(p, 12, "info", c.property("bold")))
             for c in w.findChildren(QLabel)]))
        v.addWidget(guard)

        duo = QHBoxLayout()
        duo.setSpacing(16)
        duo.addWidget(self._queue_card(), 1)
        duo.addWidget(self._settings_card(), 0, Qt.AlignmentFlag.AlignTop)
        self.results_host = QWidget(self.data_box)
        self.results_host.setObjectName("ConsoleTextResults")
        rh = QVBoxLayout(self.results_host)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.addLayout(duo)
        self.results_host.setVisible(False)
        v.addWidget(self.results_host, 1)
        # 四格检测卡常驻可见，但内容必须是真实本机探测结果（不硬编码显卡型号）
        self.apply_env(self.shell.backend.text_env(), announce=False)

    def _show_data(self) -> None:
        self.results_host.setVisible(True)
        self.empty_box.setVisible(False)

    def _show_empty(self) -> None:
        self.results_host.setVisible(False)
        self.empty_box.setVisible(True)

    def on_first_shown(self) -> None:
        """首次展示转文本标签：本地重检一次（同步探测，不联网 / 不起线程）。"""
        self.apply_env(self.shell.backend.text_env(), announce=False)

    def _on_add_files(self) -> None:
        self._show_data()
        self.shell.backend.text_add_files()
        self.shell.backend.poll_text(self)   # 真实队列回填后刷新为真实行

    def _queue_card(self) -> QFrame:
        card = _card("ConsoleTextQueue", self.data_box, pad=14)
        out = QVBoxLayout(card)
        out.setSpacing(0)
        hd = QHBoxLayout()
        hd.addWidget(_lab("转录队列", 13, "text", True, card))
        hd.addStretch(1)
        add = _btn("＋ 添加文件", "ConsoleAddFile", "ghost", card)
        self._wire(add, lambda: self._on_add_files(), "添加转录文件")
        hd.addWidget(add)
        out.addLayout(hd)
        out.addSpacing(8)
        # 首次打开 0 行：只有真实 TranscribePage._rows 才回填
        self.queue_host = QWidget(card)
        self.queue_host.setObjectName("ConsoleTextQueueHost")
        self.queue_layout = QVBoxLayout(self.queue_host)
        self.queue_layout.setContentsMargins(0, 0, 0, 0)
        self.queue_layout.setSpacing(0)
        out.addWidget(self.queue_host, 1)
        return card

    def show_queue(self, rows: list[dict]) -> None:
        """真实转录队列回填（0 行 = 空态）。"""
        while self.queue_layout.count():
            item = self.queue_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        rows = list(rows or [])
        for item in rows:
            name = item.get("name", "—")
            meta = item.get("meta", "—")
            pct = int(item.get("pct", 0) or 0)
            state = item.get("state", "排队")
            row = QWidget(self.queue_host)
            row.setObjectName("ConsoleTextQueueRow")
            row.setStyleSheet("QWidget#ConsoleTextQueueRow { background:transparent; }")
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 10, 0, 10)
            h.setSpacing(10)
            icon = _lab("♪" if name.lower().endswith((".m4a", ".mp3", ".wav"))
                        else "▶", 13, "meta", False, row)
            icon.setStyleSheet(f"background:{self.shell.p['panel2']};border-radius:7px;"
                               "min-width:30px;max-width:30px;min-height:30px;"
                               "max-height:30px;text-align:center;font-size:13px;")
            h.addWidget(icon)
            txt = QVBoxLayout()
            txt.setSpacing(0)
            txt.addWidget(_lab(name, 13, "text", True, row))
            txt.addWidget(_lab(meta, 12, "meta", False, row))
            h.addLayout(txt, 3)
            bar = Bar(pct, row)
            bar.shell_p = self.shell.p
            h.addWidget(bar, 2)
            h.addWidget(_lab(state, 12, "meta", False, row), 2,
                        Qt.AlignmentFlag.AlignRight)
            self.queue_layout.addWidget(row)
        if rows:
            self._show_data()
        else:
            self._show_empty()

    def _settings_card(self) -> QFrame:
        card = _card("ConsoleTextSettings", self.data_box, pad=14)
        card.setFixedWidth(280)
        out = QVBoxLayout(card)
        out.setSpacing(0)
        self.set_values: dict[str, QPushButton] = {}
        # 模型行读真实当前模型键，不再硬编码 turbo
        for key, title, value in (
            ("model", "模型", self.shell.backend.text_current_model() + " ▾"),
            ("device", "设备", "CUDA ▾（可切 CPU）"),
            ("format", "输出格式", "TXT / SRT"),
            ("resume", "断点续跑", "开启"),
            ("dir", "输出目录", "…/转录结果"),
        ):
            row = QHBoxLayout()
            row.setContentsMargins(0, 9, 0, 9)
            row.addWidget(_lab(title, 12, "meta", False, card))
            row.addStretch(1)
            b = _btn(value, "ConsoleSettingRow", "plain", card)
            b.setObjectName("ConsoleSettingRow")
            self._wire(b, lambda *_, _k=key: self._on_setting(_k),
                       f"设置[{title}]")
            self.set_values[key] = b
            row.addWidget(b)
            line = QFrame(card)
            line.setFixedHeight(1)
            line.setStyleSheet(f"background:{self.shell.p['line']};")
            out.addLayout(row)
            out.addWidget(line)
        start = _btn("开始转录", "ConsoleStartTranscribe", "primary", card)
        self._wire(start, lambda: self.shell.backend.text_start(), "开始转录")
        out.addSpacing(14)
        out.addWidget(start)
        opendir = _btn("打开输出目录", "ConsoleTextOpenDir", "ghost", card)
        self._wire(opendir, lambda: self.shell.backend.text_open_dir(), "打开转录目录")
        out.addSpacing(7)
        out.addWidget(opendir)
        return card

    def _build_empty(self) -> None:
        v = QVBoxLayout(self.empty_box)
        v.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.setSpacing(8)
        big = _lab("≡", "ConsoleTextEmptyIcon", 26, "dim", False, self.empty_box)
        big.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h = _lab("拖入文件开始转文字", "ConsoleTextEmptyTitle", 20,
                 "text", True, self.empty_box)
        h.setAlignment(Qt.AlignmentFlag.AlignCenter)
        d = _lab("支持视频与音频，转录在本机完成，不离开你的电脑；无 CUDA 时自动用 CPU。",
                 13, "meta", False, self.empty_box, wrap=True)
        d.setAlignment(Qt.AlignmentFlag.AlignCenter)
        act = _btn("添加文件", "ConsoleTextEmptyAction", "primary", self.empty_box)
        self._wire(act, lambda: self._on_add_files(), "空状态添加文件")
        for w in (big, h, d):
            v.addWidget(w)
        v.addWidget(act, 0, Qt.AlignmentFlag.AlignCenter)

    def _on_setting(self, key: str) -> None:
        b = self.set_values.get(key)
        if b is None:
            return
        if key == "model":
            b.setText(self.shell.backend.text_set_model() + " ▾")
        elif key == "device":
            val = self.shell.backend.text_set_device()
            b.setText(f"{val} ▾（可切 CPU）")
        elif key == "format":
            b.setText(self.shell.backend.text_set_format())
        elif key == "resume":
            b.setText(self.shell.backend.text_set_resume())
        else:
            self.shell.backend.text_choose_dir()
            b.setText("…/转录结果")

    def apply_env(self, env: dict, announce: bool = True) -> None:
        for key, lab in self.env_labels.items():
            if key not in env:
                continue
            tone = "ok" if env[key] else "warn"
            lab.setText(env.get(key + "_text", ""))
            lab.setProperty("tone", tone)
            lab.setStyleSheet(cs.text(self.shell.p, 12, tone, True))
        pip = self.findChild(QLabel, "ConsoleEnv" + "gpu")
        if pip is not None:
            pip.setStyleSheet(cs.text(self.shell.p, 12,
                                      "ok" if env.get("gpu") else "warn", True))
        if env.get("cpu") and env.get("model"):
            self.install_lead.setText("✓ 环境齐全，可以使用")
            self.install_btn.setText("已就绪")
        else:
            self.install_lead.setText("⬇ 首次使用自动安装到本机")
            self.install_btn.setText("一键安装缺失项")
        if announce:
            self.shell.say("环境检测完成", "ok")

    def apply_theme(self, p: dict, mode: str) -> None:
        super().apply_theme(p, mode)
        for w in self.findChildren(QWidget):
            if w.objectName() == "ConsoleProgressBar":
                w.shell_p = p
                w.update()
        for cell in self.findChildren(QFrame, "ConsoleEnvCell"):
            cell.setStyleSheet(_frame_ss(cell, cs.card(p, radius=7, pad=10)
                               .replace("padding:10px;", "padding:10px 11px;")))
        for key, lab in self.env_labels.items():
            lab.setStyleSheet(cs.text(p, 12, lab.property("tone") or "meta", True))
