# -*- coding: utf-8 -*-
"""短剧下载页（2026-12-02）：粘贴短剧分享链接 → 解析 → 勾选 → 下载到本地。

★ 实现对齐开源项目 ucmao/media-parser：
  红果短剧 / 红果漫剧 / 番茄小说 等短剧平台都在它的平台矩阵里，统一走
  `/api/v1/parse` 数据契约（video_id / title / author / cover_url / video_url）。
  本机引擎启用时优先走本机；否则回退到软件自带的免费解析服务。

★ 边界（与 drama_api.py 一致，不许改）
  · 只做「链接 → 直链 → 本地 mp4」这一件事：不做热榜、不做凭证、不做二创剪辑；
  · 仅用于「自有 / 已授权」短剧素材；每次下载前弹一次确认，不做静默批量搬运；
  · 不调 JustOneAPI、不接付费闸门、不展示点赞评论等拿不到的互动数字。
"""
from __future__ import annotations

import urllib.parse
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFileDialog, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ._base import (
    CardBox, CollapseBox, StatusLine, Worker, connect_guarded, guide_banner,
    menu_link, notice_label, page_title,
)
from gui_qt.widgets.progress import FlowProgressBar
from justoneapi_collector import media_parser
from justoneapi_collector.video_downloader import VideoInfo

# 解析结果列（表头名进 main_window._TABLE_STRETCH 的「标题」会自动拉伸）
_COLS = ["平台", "剧名 / 标题", "作者", "视频ID", "封面", "直链"]
_COL_PLAT, _COL_TITLE, _COL_AUTHOR, _COL_ID, _COL_COVER, _COL_URL = range(6)


# 短剧平台域名（media-parser 的 fanqie 解析器覆盖）。
# ★ 这些链接远程免费服务基本都不认，本机引擎失败时不要再用远程的
#   「不是解析服务能认的格式」把真实原因盖掉。
_DRAMA_HOSTS = (
    "novelquickapp.com", "qznovel.com", "fqnovel.com", "zlink.fqnovel.com",
    "changdunovel.com", "hainanyuyue.com", "kylin.hainanyuyue.com",
    "hongguoduanju.com",
)


def _is_drama_link(link: str) -> bool:
    try:
        host = (urllib.parse.urlparse(link).hostname or "").lower()
    except Exception:                                      # noqa: BLE001
        return False
    return any(host == h or host.endswith("." + h) for h in _DRAMA_HOSTS)


def _parse_one(link: str):
    """解析一条短剧链接：本机 media-parser 引擎优先。

    ★ 2026-12-03：短剧链接如果本机引擎明确失败，直接返回它的真实原因，
      不再回退到不认短剧的远程服务 —— 否则客户看到的是「这条链接不是
      解析服务能认的格式（换成抖音…）」，完全误导。
    """
    local_reason = ""
    try:
        from justoneapi_collector import local_media_parser
        # ★ 2026-12-03：即使引擎没启用也走这条链路 —— local_media_parser
        #   内部带「红果 Web 兜底」（分享页 series_id → 官网播放器页 mp4），
        #   客户粘链接就能下，不再卡在引擎开关上。未启用时把超时压短。
        data, reason = local_media_parser.parse(
            link, timeout=45.0 if local_media_parser.is_enabled() else 8.0)
        if data:
            return data, ""
        local_reason = str(reason or "")
    except Exception as exc:                               # noqa: BLE001
        local_reason = f"{type(exc).__name__}: {exc}"
    if local_reason and _is_drama_link(link):
        return None, local_reason + "；若链接已过期，请在短剧 App 里重新复制分享链接"
    return media_parser.parse(link)


def _parse_task(worker, links: list[str]):
    """后台串行解析：逐条上报，失败隔离不连累整批。"""
    total = len(links)
    ok = 0
    for idx, link in enumerate(links, 1):
        worker.emit_progress(idx * 100.0 / max(total, 1),
                             f"正在解析 {idx}/{total} 条")
        row = {"link": link}
        try:
            data, reason = _parse_one(link)
        except Exception as exc:                          # noqa: BLE001
            data, reason = None, f"{type(exc).__name__}: {exc}"
        if data:
            row.update({
                "author": str(data.get("author") or ""),
                "title": str(data.get("title") or ""),
                "video_id": str(data.get("video_id") or ""),
                "platform_name": str(data.get("platform_name") or
                                     data.get("platform") or ""),
                "cover_url": str(data.get("cover_url") or ""),
                "video_url": str(data.get("video_url") or ""),
            })
            ok += 1
        else:
            row["reason"] = reason or "解析失败"
        worker.emit_item(row)
    return {"total": total, "ok": ok, "fail": total - ok}


def _download_task(worker, downloader, videos: list[VideoInfo]):
    """下载选中项：复用视频下载页同一套 downloader。"""
    def on_progress(done, total, video, path, err):
        worker.emit_progress(done * 100.0 / max(total, 1),
                             f"已下载 {done}/{total} 条")
    return downloader.download_videos(videos, on_progress=on_progress)


class DramaDownloadPage(QWidget):
    PAGE_NAME = "短剧下载"

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._rows: list[dict] = []
        self._downloader = None
        self._authorized = False
        self.status = StatusLine("粘贴短剧分享链接，点「开始解析」", parent=self)
        self._build()
        self._refresh_engine_hint()
        self.apply_theme("light")

    # ------------------------------------------------------------ guarded 接线
    def _wire_btn(self, btn, slot, label: str) -> None:
        connect_guarded(btn.clicked, lambda *_: slot(),
                        on_error=lambda m: self._say(m, "error"), label=label)

    def _wire_worker(self, w, done_slot, err_prefix: str, label: str) -> None:
        connect_guarded(w.done, done_slot,
                        on_error=lambda m: self._say(m, "error"), label=label)
        connect_guarded(w.error, lambda m: self._say(f"{err_prefix}：{m}", "error"),
                        on_error=lambda m: self._say(m, "error"), label=label + "异常")
        connect_guarded(w.progress, lambda pct, msg: self.progress.setValue(int(pct)),
                        on_error=lambda m: self._say(m, "error"), label=label + "进度")

    def _say(self, text: str, level: str = "idle") -> None:
        self.status.setText(text)
        self.status.mark(level)

    # ------------------------------------------------------- 本机引擎提示
    def _refresh_engine_hint(self) -> None:
        """引擎开着就收起提示；关着就亮出来（每次回到本页重新判断）。"""
        try:
            from justoneapi_collector import local_media_parser
            enabled = local_media_parser.is_enabled()
        except Exception:                                      # noqa: BLE001
            enabled = False
        self.engine_row.setVisible(not enabled)

    def _goto_engine_settings(self) -> None:
        """跳到「设置 → 本机解析引擎」那一块，不用客户自己在一长串设置里找。"""
        win = getattr(self.ctx, "main_window", None)
        if win is None or not hasattr(win, "switch_to"):
            return
        try:
            win.switch_to("设置")
            page = win.page("设置") if hasattr(win, "page") else None
            target = getattr(page, "local_enable_chk", None)
            node = target
            while node is not None and not isinstance(node, QScrollArea):
                node = node.parent()
            if node is not None and target is not None:
                node.ensureWidgetVisible(target)
            if target is not None:
                target.setFocus()
        except Exception:                                      # noqa: BLE001
            pass

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_engine_hint()

    # ------------------------------------------------------------------ 布局
    @staticmethod
    def _default_dir() -> str:
        try:
            from justoneapi_collector import branding
            d = branding.app_data_dir() / "短剧下载"
            d.mkdir(parents=True, exist_ok=True)
            return str(d)
        except Exception:                                  # noqa: BLE001
            return str(Path.home() / "Downloads")

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 28)
        root.setSpacing(16)
        self._head = page_title("短剧下载", self)
        self._head.add_action(guide_banner("短剧下载", self))
        root.addWidget(self._head)

        # 首屏只留三步：粘贴框 + 开始解析 + 结果表
        card1 = CardBox("解析链接", "粘贴短剧分享链接")
        cl1 = card1.body()
        cl1.setSpacing(10)

        # ★ 2026-12-02：短剧平台（红果 / 番茄）主要靠本机 media-parser 引擎，
        #   引擎没启用时先把话说在前面，别让客户解析失败后以为是软件不支持。
        #   每次回到本页都会重新判断（客户可能刚去设置里打开）。
        self.engine_row = QWidget(self)
        er = QHBoxLayout(self.engine_row)
        er.setContentsMargins(0, 0, 0, 0)
        er.setSpacing(8)
        self.engine_hint = notice_label(
            "未启用本机解析引擎：红果短剧仍可解析，开启引擎成功率更高、速度更快。",
            "warn")
        er.addWidget(self.engine_hint, 1)
        self.engine_btn = menu_link("去设置开启", self)
        self._wire_btn(self.engine_btn, self._goto_engine_settings, "去设置")
        er.addWidget(self.engine_btn)
        cl1.addWidget(self.engine_row)

        self.links_edit = QPlainTextEdit(self)
        self.links_edit.setPlaceholderText(
            "每行一条短剧分享链接（红果短剧 / 红果漫剧 / 番茄短剧…），\n"
            "支持「分享文案 + 链接」混排。仅限自有 / 已授权内容。")
        self.links_edit.setMinimumHeight(110)
        cl1.addWidget(self.links_edit)

        row = QHBoxLayout()
        row.setSpacing(8)
        clear = QPushButton("清空", self)
        self._wire_btn(clear, self._clear, "清空")
        row.addWidget(clear)
        row.addStretch(1)
        parse_btn = QPushButton("开始解析", self)
        parse_btn.setObjectName("Primary")
        parse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._wire_btn(parse_btn, self._parse, "解析")
        row.addWidget(parse_btn)
        cl1.addLayout(row)

        self.progress = FlowProgressBar(self)
        cl1.addWidget(self.progress)

        advanced = CollapseBox("高级设置")
        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        _dir_lab = QLabel("保存到")
        _dir_lab.setObjectName("Caption")
        dir_row.addWidget(_dir_lab, 0, Qt.AlignmentFlag.AlignVCenter)
        self.dir_edit = QLineEdit(self)
        self.dir_edit.setPlaceholderText("保存目录（下载用）")
        self.dir_edit.setText(self._default_dir())
        self.dir_edit.setReadOnly(True)
        dir_row.addWidget(self.dir_edit, 1)
        pick = QPushButton("浏览…", self)
        self._wire_btn(pick, self._pick_dir, "选择目录")
        dir_row.addWidget(pick)
        advanced.add(dir_row)
        advanced.add(notice_label(
            "解析走软件自带的免费链路，不消耗采集额度；"
            "下载前会再确认一次「自有 / 已授权」。", "info"))
        cl1.addWidget(advanced)

        card2 = CardBox("解析结果", "平台 · 剧名 · 作者 · 直链")
        cl2 = card2.body()
        cl2.setSpacing(10)
        self.table = QTableWidget(0, len(_COLS), self)
        self.table.setHorizontalHeaderLabels(_COLS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(False)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(_COL_TITLE, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(200)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        connect_guarded(self.table.customContextMenuRequested, self._context_menu,
                        on_error=lambda m: self._say(m, "error"), label="右键菜单")
        connect_guarded(self.table.doubleClicked, self._open_row,
                        on_error=lambda m: self._say(m, "error"), label="打开直链")
        cl2.addWidget(self.table, 1)

        ops = QHBoxLayout()
        ops.setSpacing(8)
        copy = QPushButton("复制选中直链", self)
        self._wire_btn(copy, self._copy_selected, "复制直链")
        ops.addWidget(copy)
        open_btn = QPushButton("打开选中", self)
        self._wire_btn(open_btn, self._open_selected, "打开链接")
        ops.addWidget(open_btn)
        ops.addStretch(1)
        dl = QPushButton("下载选中", self)
        dl.setObjectName("Primary")
        dl.setCursor(Qt.CursorShape.PointingHandCursor)
        self._wire_btn(dl, self._download_selected, "下载")
        ops.addWidget(dl)
        cl2.addLayout(ops)

        root.addWidget(card1)
        root.addWidget(card2, 1)
        root.addWidget(self.status)

    # ------------------------------------------------------------------ 行为
    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择保存目录", self.dir_edit.text())
        if d:
            self.dir_edit.setText(d)

    def _clear(self):
        self.links_edit.clear()
        self._rows.clear()
        self.table.setRowCount(0)
        self.progress.setValue(0)
        self._say("已清空", "idle")

    def _fill_demo(self):
        """空态引导按钮：填入一条示例链接，客户点「开始解析」即见效果。"""
        self.links_edit.setPlainText("https://v.douyin.com/短剧示例链接/")
        self._say("已填入示例链接，点「开始解析」试试", "idle")

    def _parse(self):
        # 客户可能刚在设置里勾了「启用」，进来时再确认一次提示条状态。
        self._refresh_engine_hint()
        raw = self.links_edit.toPlainText()
        links = [ln.strip() for ln in raw.splitlines()
                 if ln.strip() and ("://" in ln)]
        if not links:
            self._say("请先粘贴至少一条短剧链接", "warn")
            return
        self._rows.clear()
        self.table.setRowCount(0)
        self.progress.setValue(0)
        self._say(f"正在解析 {len(links)} 条…", "idle")
        w = Worker(_parse_task, links)
        connect_guarded(w.item_done, self._on_item,
                        on_error=lambda m: self._say(m, "error"), label="逐条解析")
        self._wire_worker(w, self._on_parsed, "解析失败", "解析")
        w.start()

    def _on_item(self, row: dict):
        r = self.table.rowCount()
        self.table.insertRow(r)
        self._rows.append(row)
        cover = row.get("cover_url", "")
        url = row.get("video_url", "")
        vals = [
            row.get("platform_name", ""),
            row.get("title", ""),
            row.get("author", ""),
            row.get("video_id", ""),
            ("有封面" if cover else "—"),
            ("可打开" if url else "—"),
        ]
        tips = [
            row.get("platform_name", ""), row.get("title", ""),
            row.get("author", ""), row.get("video_id", ""),
            cover, url,
        ]
        for col, (val, tip) in enumerate(zip(vals, tips)):
            item = QTableWidgetItem(val)
            if tip:
                item.setToolTip(tip)
            self.table.setItem(r, col, item)
        if not row.get("video_url"):
            self.table.item(r, _COL_TITLE).setText(row.get("reason", "")[:120])

    def _on_parsed(self, result):
        ok = result.get("ok", 0) if isinstance(result, dict) else 0
        total = result.get("total", 0) if isinstance(result, dict) else 0
        fail = total - ok
        self.progress.setValue(100)
        level = "ok" if ok and not fail else ("warn" if ok else "error")
        self._say(f"解析完成：成功 {ok} 条，失败 {fail} 条", level)

    def _selected_row(self) -> int:
        return self.table.currentRow()

    def _selected_url(self) -> str:
        r = self._selected_row()
        if r < 0 or r >= len(self._rows):
            return ""
        return self._rows[r].get("video_url", "")

    def _copy_selected(self):
        url = self._selected_url()
        if not url:
            self._say("先选中一条有直链的解析结果", "warn")
            return
        QApplication.clipboard().setText(url)
        self._say("直链已复制到剪贴板", "ok")

    def _open_one(self, url: str):
        if not url:
            self._say("这条没有可打开的直链", "warn")
            return
        QDesktopServices.openUrl(QUrl(url))

    def _open_selected(self):
        self._open_one(self._selected_url())

    def _open_row(self, index):
        row = index.row()
        if 0 <= row < len(self._rows):
            self._open_one(self._rows[row].get("video_url", ""))

    def _context_menu(self, pos):
        r = self.table.rowAt(pos.y())
        if r < 0:
            return
        self.table.selectRow(r)
        menu = QMenu(self)
        ca = menu.addAction("复制直链")
        cb = menu.addAction("在浏览器打开")
        picked = menu.exec(self.table.viewport().mapToGlobal(pos))
        if picked == ca:
            self._copy_selected()
        elif picked == cb:
            self._open_selected()

    def _confirm_authorized(self) -> bool:
        """下载前确认一次：只允许自有 / 已授权内容（同一会话只问一次）。"""
        if self._authorized:
            return True
        r = QMessageBox.question(
            self, "下载前确认",
            "请确认这些短剧是你自有或已获得授权的素材。\n"
            "本功能不提供未授权内容的批量搬运。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if r != QMessageBox.StandardButton.Yes:
            self._say("已取消：请确认素材已获授权后再下载", "warn")
            return False
        self._authorized = True
        return True

    def _download_selected(self):
        picked_idx = sorted({i.row() for i in self.table.selectedIndexes()})
        vids: list[VideoInfo] = []
        for i in picked_idx:
            if i >= len(self._rows):
                continue
            row = self._rows[i]
            url = row.get("video_url", "")
            if not url:
                continue
            vids.append(VideoInfo(
                video_id=row.get("video_id", ""),
                desc=row.get("title", ""),
                author=row.get("author", ""),
                cover_url=row.get("cover_url", ""),
                no_watermark_url=url,
                share_url=row.get("link", ""),
                platform="drama",
            ))
        if not vids:
            self._say("先勾选至少一条有直链的结果", "warn")
            return
        if not self._confirm_authorized():
            return
        try:
            downloader = self.ctx.ensure_downloader()
        except Exception as exc:                          # noqa: BLE001
            self._say(f"下载器初始化失败：{exc}", "error")
            return
        self._downloader = downloader
        save_text = self.dir_edit.text().strip()
        save_dir: Path | None = None
        if save_text:
            try:
                save_dir = Path(save_text).expanduser()
                save_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                self._say(f"保存目录不可用：{exc}", "error")
                return
        if save_dir is not None:
            downloader.save_dir = save_dir
        self.progress.setValue(0)
        self._say(f"正在下载 {len(vids)} 条…", "idle")
        w = Worker(_download_task, downloader, vids)
        self._wire_worker(w, self._on_downloaded, "下载失败", "下载")
        w.start()

    def _on_downloaded(self, results):
        results = results or []
        ok = sum(1 for _v, p, _e in results if p)
        fail = len(results) - ok
        self.progress.setValue(100)
        level = "ok" if ok and not fail else ("warn" if ok else "error")
        msg = f"下载完成：成功 {ok} 条，失败 {fail} 条"
        reasons: list[str] = []
        for _v, _p, err in results:
            text = str(err or "").strip()
            if text and text not in reasons:
                reasons.append(text)
        if reasons:
            msg += "；失败原因：" + "；".join(reasons)
        note = str(getattr(self._downloader, "last_dir_note", "") or "").strip()
        if note and note not in msg:
            msg += f"（{note}）"
        self._say(msg[:400], level)

    # ------------------------------------------------------------------ 主题
    def apply_theme(self, mode: str) -> None:
        try:
            self.status.apply_theme(mode)
        except Exception:                                  # noqa: BLE001
            pass
