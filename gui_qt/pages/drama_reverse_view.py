"""短剧成片 · 视频反推剧本。

链路：本地视频 → whisper 转写逐字稿 → 走一遍分镜流水线（纠错 / 拉片 /
资产卡 / 视频提示词）→ 结果直接落到「剧本 → 分镜」工作区。

转写要花钱（模型推理），所以历史记录只保存逐字稿：点一条记录是「载入」，
不是重新转写，不会再扣一次。
"""
from __future__ import annotations

import dataclasses
import json
import re
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPlainTextEdit, QPushButton,
                               QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from ._base import (Worker, append_log, connect_guarded, vertical_card)
from gui_qt.widgets.progress import FlowProgressBar

from justoneapi_collector import drama_script as dsc
from justoneapi_collector import transcribe as trs

_VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".flv", ".avi", ".webm", ".ts", ".wmv"}
_VIDEO_FILTER = "视频 (*.mp4 *.mov *.mkv *.flv *.avi *.webm *.ts *.wmv)"


def _records_dir() -> Path:
    d = dsc.output_dir() / "反推记录"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_stem(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", str(name or "")).strip("_")[:40] or "视频"


# 反推记录里除了逐字稿，还存整份分镜：点历史就能恢复，不用重新跑流水线。
_RESULT_FIELDS = ("source", "fixed_text", "polished_text", "working_text",
                  "assets", "product_report", "prefix", "suffix", "errors",
                  "logs", "engine", "engine_label", "segment_seconds",
                  "started_at")


def _pick_fields(cls, raw: dict) -> dict:
    names = {f.name for f in dataclasses.fields(cls)}
    return {k: v for k, v in (raw or {}).items() if k in names}


def _result_to_payload(result: dsc.DramaScriptResult) -> dict:
    data = {key: getattr(result, key) for key in _RESULT_FIELDS}
    data["segments"] = [dataclasses.asdict(s) for s in result.segments]
    return data


def _result_from_payload(raw: dict) -> dsc.DramaScriptResult | None:
    if not isinstance(raw, dict):
        return None
    segments = []
    for item in raw.get("segments") or []:
        if not isinstance(item, dict):
            continue
        shots = [dsc.ShotLine(**_pick_fields(dsc.ShotLine, x))
                 for x in item.get("shots") or [] if isinstance(x, dict)]
        dialogue = [dsc.DialogueLine(**_pick_fields(dsc.DialogueLine, x))
                    for x in item.get("dialogue") or [] if isinstance(x, dict)]
        kwargs = _pick_fields(dsc.SegmentCard, item)
        kwargs.pop("shots", None)
        kwargs.pop("dialogue", None)
        try:
            segments.append(dsc.SegmentCard(shots=shots, dialogue=dialogue,
                                            **kwargs))
        except TypeError:
            continue
    if not segments:
        return None
    kwargs = _pick_fields(dsc.DramaScriptResult, raw)
    kwargs.pop("segments", None)
    if not isinstance(kwargs.get("assets"), dict):
        kwargs["assets"] = {}
    for key in ("errors", "logs"):
        if not isinstance(kwargs.get(key), list):
            kwargs[key] = []
    return dsc.DramaScriptResult(segments=segments, **kwargs)


class DramaReverseView(QWidget):
    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.page = page
        self._video: str = ""
        self._busy = False
        self._stop = False
        self._transcriber = None
        self._records: list[dict] = []
        self._loading_history = False
        self._build_ui()
        self.setAcceptDrops(True)
        self.reload_history(announce=False)
        self.refresh_engine_hint()

    # ── 界面 ──────────────────────────────────────────────────
    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        left_scroll = QScrollArea(self)
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.Shape.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_scroll.setMinimumWidth(380)
        left_scroll.setMaximumWidth(440)
        left_scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(14)
        left_scroll.setWidget(left)

        # ① 视频源
        src_card, src_l = vertical_card("视频源", self)
        tip = QLabel("选择本地视频，或把视频文件直接拖进本页。"
                     "只有第一次转写会跑模型；之后从下面历史里点开不会重复扣费。")
        tip.setObjectName("Caption")
        tip.setWordWrap(True)
        src_l.addWidget(tip)
        row = QHBoxLayout()
        self.rev_path = QLineEdit()
        self.rev_path.setReadOnly(True)
        self.rev_path.setPlaceholderText("还没有选择视频")
        row.addWidget(self.rev_path, 1)
        pick = QPushButton("选择视频")
        pick.setObjectName("Ghost")
        connect_guarded(pick.clicked, lambda *_: self._pick_video(),
                        label="选择反推视频")
        row.addWidget(pick)
        src_l.addLayout(row)
        self.rev_video_info = QLabel("支持 mp4 / mov / mkv / flv / avi / webm。")
        self.rev_video_info.setObjectName("Caption")
        self.rev_video_info.setWordWrap(True)
        src_l.addWidget(self.rev_video_info)
        lv.addWidget(src_card)

        # ② 动作（放在视频源下面，主按钮不藏在滚动区底部）
        act_card, act_l = vertical_card("开始", self)
        arow = QHBoxLayout()
        self.rev_start_btn = QPushButton("开始反推")
        self.rev_start_btn.setObjectName("Primary")
        self.rev_start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        connect_guarded(self.rev_start_btn.clicked,
                        lambda *_: self._start(), label="开始视频反推")
        arow.addWidget(self.rev_start_btn)
        self.rev_stop_btn = QPushButton("停止")
        self.rev_stop_btn.setEnabled(False)
        connect_guarded(self.rev_stop_btn.clicked,
                        lambda *_: self._stop_run(), label="停止视频反推")
        arow.addWidget(self.rev_stop_btn)
        arow.addStretch()
        act_l.addLayout(arow)
        self.rev_phase = QLabel("转写占前 30%，出分镜占后 70%。")
        self.rev_phase.setObjectName("Caption")
        self.rev_phase.setWordWrap(True)
        act_l.addWidget(self.rev_phase)
        lv.addWidget(act_card)

        # ③ 转写设置
        cfg_card, cfg_l = vertical_card("转写与分镜", self)
        self.rev_model = QComboBox()
        for key, spec in trs.MODELS.items():
            self.rev_model.addItem(
                f"{key}（{spec.get('size_mb', 0)} MB）", key)
            self.rev_model.setItemData(
                self.rev_model.count() - 1, spec.get("desc") or "",
                Qt.ItemDataRole.ToolTipRole)
        connect_guarded(self.rev_model.currentIndexChanged,
                        lambda *_: self._on_model_changed(),
                        label="切换转写模型")
        saved = str(self.page.ctx.get_setting("transcribe_model", "") or "")
        idx = self.rev_model.findData(saved)
        if idx < 0:
            idx = self.rev_model.findData(trs.DEFAULT_MODEL)
        if idx >= 0:
            self.rev_model.blockSignals(True)
            self.rev_model.setCurrentIndex(idx)
            self.rev_model.blockSignals(False)
        cfg_l.addLayout(self._form("识别模型", self.rev_model))

        self.rev_engine_hint = QLabel("正在检查转写引擎…")
        self.rev_engine_hint.setObjectName("Caption")
        self.rev_engine_hint.setWordWrap(True)
        cfg_l.addWidget(self.rev_engine_hint)

        self.rev_seconds = QComboBox()
        for sec in dsc.SEGMENT_SECONDS:
            self.rev_seconds.addItem(f"{sec} 秒", sec)
        idx = self.rev_seconds.findData(10)
        self.rev_seconds.setCurrentIndex(idx if idx >= 0 else 0)
        cfg_l.addLayout(self._form("每段时长", self.rev_seconds))

        self.rev_count_mode = QComboBox()
        self.rev_count_mode.addItem("自动匹配段数", 0)
        self.rev_count_mode.addItem("指定段数", 1)
        self.rev_count = QSpinBox()
        self.rev_count.setRange(1, 200)
        self.rev_count.setValue(10)
        self.rev_count.setEnabled(False)
        connect_guarded(self.rev_count_mode.currentIndexChanged,
                        lambda *_: self.rev_count.setEnabled(
                            int(self.rev_count_mode.currentData() or 0) == 1),
                        label="切换段数模式")
        cfg_l.addLayout(self._form("分镜数量", self.rev_count_mode))
        cfg_l.addLayout(self._form("指定段数", self.rev_count))

        self.rev_scheme_hint = QLabel("")
        self.rev_scheme_hint.setObjectName("Caption")
        self.rev_scheme_hint.setWordWrap(True)
        cfg_l.addWidget(self.rev_scheme_hint)
        self._refresh_scheme_hint()
        lv.addWidget(cfg_card)

        # ④ 历史
        hist_card, hist_l = vertical_card("反推记录", self)
        hist_tip = QLabel("点一条会恢复逐字稿和分镜结果，不会重新转写、不再扣费；"
                          "旧记录只有逐字稿时就只载入文本。")
        hist_tip.setObjectName("Caption")
        hist_tip.setWordWrap(True)
        hist_l.addWidget(hist_tip)
        self.rev_history = QListWidget()
        self.rev_history.setMinimumHeight(150)
        connect_guarded(self.rev_history.itemClicked,
                        self._on_history_clicked, label="载入反推记录")
        hist_l.addWidget(self.rev_history)
        hrow = QHBoxLayout()
        refresh = QPushButton("刷新记录")
        connect_guarded(refresh.clicked, lambda *_: self.reload_history(),
                        label="刷新反推记录")
        hrow.addWidget(refresh)
        hrow.addStretch()
        hist_l.addLayout(hrow)
        lv.addWidget(hist_card)
        lv.addStretch(1)
        root.addWidget(left_scroll)

        # 右栏：进度 + 逐字稿
        right_card, right = vertical_card("逐字稿", self)
        rtip = QLabel("转写完成后，逐字稿会同时写进「剧本 → 分镜」的剧本输入框，"
                      "并自动切到那一档，接着就能出图 / 导表。")
        rtip.setObjectName("Caption")
        rtip.setWordWrap(True)
        right.addWidget(rtip)
        self.rev_progress = FlowProgressBar()
        self.rev_progress.setRange(0, 100)
        self.rev_progress.setValue(0)
        right.addWidget(self.rev_progress)
        self.rev_preview = QPlainTextEdit()
        self.rev_preview.setReadOnly(True)
        self.rev_preview.setPlaceholderText(
            "反推完成后，这里显示转写出的逐字稿；分镜结果在「剧本 → 分镜」里。")
        self.rev_preview.setMinimumHeight(360)
        right.addWidget(self.rev_preview, 1)
        root.addWidget(right_card, 1)

    @staticmethod
    def _form(label: str, field) -> QHBoxLayout:
        h = QHBoxLayout()
        h.setSpacing(10)
        cap = QLabel(label)
        cap.setObjectName("Caption")
        cap.setMinimumWidth(90)
        h.addWidget(cap)
        h.addWidget(field, 1)
        return h

    # ── 状态提示 ──────────────────────────────────────────────
    def _device(self) -> str:
        return "cuda" if trs.engine_ready("cuda") else "cpu"

    def _on_model_changed(self):
        """识别模型与「音视频转文本」页共用一份设置，切一次记一次。"""
        key = self.rev_model.currentData()
        if key:
            self.page.ctx.settings["transcribe_model"] = key
            try:
                self.page.ctx.save_settings()
            except Exception:                                # noqa: BLE001
                pass
        self.refresh_engine_hint()

    def refresh_engine_hint(self):
        model = self.rev_model.currentData() or trs.DEFAULT_MODEL
        device = self._device()
        try:
            text = trs.status_text(device, model)
        except Exception:                                    # noqa: BLE001
            text = f"识别模型：{model}"
        self.rev_engine_hint.setText(
            text + "。未就绪时点「开始反推」会给出准备入口，按钮不会变灰。")

    def _refresh_scheme_hint(self):
        key = self.page._current_scheme()
        name = next((s["name"] for s in dsc.PROMPT_SCHEMES
                     if s["key"] == key), key)
        self.rev_scheme_hint.setText(
            f"创作方案：{name}（沿用「剧本 → 分镜」左栏选的方案，"
            f"要换方案去那边切）")

    def showEvent(self, e):                                    # noqa: N802
        super().showEvent(e)
        self.refresh_engine_hint()
        self._refresh_scheme_hint()

    # ── 选择视频 / 拖拽 ───────────────────────────────────────
    def _pick_video(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择要反推的视频", "",
                                              _VIDEO_FILTER)
        if path:
            self._set_video(path)

    def _set_video(self, path: str):
        p = Path(path)
        if not p.is_file():
            return
        if p.suffix.lower() not in _VIDEO_SUFFIXES:
            QMessageBox.information(
                self, "这个文件不能反推",
                "请选择视频文件（mp4 / mov / mkv / flv / avi / webm / ts / wmv）。")
            return
        self._video = str(p)
        self.rev_path.setText(str(p))
        self.rev_path.setToolTip(str(p))
        try:
            mb = p.stat().st_size / 1024 / 1024
            self.rev_video_info.setText(f"{p.name}　·　{mb:.1f} MB　·　"
                                        f"转写时长取决于视频长度与识别模型")
        except OSError:
            self.rev_video_info.setText(p.name)
        self.page.status.setText(f"已选择视频：{p.name}")

    def dragEnterEvent(self, e):                               # noqa: N802
        urls = e.mimeData().urls() if e.mimeData().hasUrls() else []
        if any(Path(u.toLocalFile()).suffix.lower() in _VIDEO_SUFFIXES
               for u in urls):
            e.acceptProposedAction()

    def dropEvent(self, e):                                    # noqa: N802
        for u in e.mimeData().urls():
            path = u.toLocalFile()
            if Path(path).suffix.lower() in _VIDEO_SUFFIXES:
                self._set_video(path)
                e.acceptProposedAction()
                return

    # ── 开始 / 停止 ───────────────────────────────────────────
    def _start(self):
        if self._busy:
            self.page.status.setText("正在反推，不用重复点。要中断就点「停止」。")
            return
        if getattr(self.page, "_img_busy", False):
            self.page.status.setText("还在出图，等它结束再反推。")
            return
        if not self._video:
            QMessageBox.information(self, "还没有视频",
                                    "先点「选择视频」，或把视频文件拖进本页。")
            return
        model = self.rev_model.currentData() or trs.DEFAULT_MODEL
        device = self._device()
        engine_ok = trs.engine_ready("cpu") or trs.engine_ready("cuda")
        model_ok = trs.model_ready(model)
        if not (engine_ok and model_ok):
            missing = []
            if not engine_ok:
                missing.append("转写引擎未安装 / 不完整")
            if not model_ok:
                missing.append(f"识别模型 {model} 还没下载")
            QMessageBox.warning(
                self, "转写引擎或模型还没就绪",
                "、".join(missing) + "。\n\n"
                "去「音视频转文本」页：\n"
                "①「检测显卡并一键安装」装引擎；\n"
                "②「下载模型」下模型（网速差可用「导入本地模型」）。\n"
                "准备完再回来点「开始反推」，按钮一直是可点的。")
            self.page.status.setText("转写引擎/模型未就绪，先去「音视频转文本」页准备")
            return

        engine = self.page.ai_engine_box.currentData() or "deepseek"
        keys = self.page._ai_api_keys()
        run_settings = self.page._ai_run_settings()
        problem = dsc.engine_problem(engine, run_settings, keys)
        if problem:
            QMessageBox.warning(self, "分镜引擎还差一步", problem)
            return

        if not self.page._script_lock.acquire(blocking=False):
            self.page.status.setText("已有任务在跑，等它结束或点「停止」。")
            return
        src = Path(self._video)
        sec = int(self.rev_seconds.currentData() or 10)
        target = int(self.rev_count.value()) \
            if int(self.rev_count_mode.currentData() or 0) == 1 else 0
        prompts = self.page._run_prompts()
        models = dict(self.page.ctx.get_setting("geo_models", {}) or {})
        retries = 2

        self._busy = True
        self._stop = False
        self.page._script_busy = True
        self.page.script_run_btn.setEnabled(False)
        self.page.script_auto_btn.setEnabled(False)
        self.rev_start_btn.setEnabled(False)
        self.rev_stop_btn.setEnabled(True)
        self.rev_progress.setValue(1)
        self.rev_phase.setText("正在抽取音频并转写…")
        self.page._set_work_status("反推中", "run")
        self.page.status.mark("idle")
        self.page.status.setText(f"开始反推：{src.name}")
        append_log(self.page.log, f"[反推] 开始：{src.name} / 模型 {model} / 每段 {sec} 秒")

        def job(worker):
            from justoneapi_collector._ffmpeg import find_ffmpeg
            tr = trs.Transcriber(ffmpeg=find_ffmpeg())
            self._transcriber = tr
            task = trs.TranscribeTask(
                src=src, model=model, device=device, lang="zh",
                out_dir=_records_dir() / "转写")
            res = tr.run(
                task,
                progress=lambda pc: worker.emit_progress(
                    1 + pc * 0.29, f"转写中 {pc}%"),
                log=lambda m: worker.emit_log(m))
            if not (res.ok and res.txt):
                raise RuntimeError(res.msg or "转写没有产出文本")
            text = Path(res.txt).read_text(encoding="utf-8", errors="replace").strip()
            if not text:
                raise RuntimeError("转写结果是空的，换一个识别模型或检查音频")
            worker.emit_progress(32, f"转写完成 {len(text)} 字，开始出分镜…")

            def on_prog(done, total, msg):
                pct = 32 + (done / total * 68 if total else 0)
                worker.emit_progress(min(99.0, pct), msg)

            result = dsc.run_pipeline(
                text, engine=engine, api_keys=keys, models=models,
                settings=run_settings, segment_seconds=sec,
                target_count=target, product="",
                do_fix=True, do_polish=False, do_product=False,
                do_assets=True, do_video=True, prompts=prompts,
                progress=on_prog, should_stop=lambda: self._stop,
                retries=retries)
            return {"video": str(src), "transcript": text, "result": result}

        w = Worker(job)
        connect_guarded(w.progress, self._on_progress, label="反推进度")
        connect_guarded(w.log, lambda m: append_log(self.page.log, f"[反推] {m}"),
                        label="反推日志")
        connect_guarded(w.done, self._on_done, label="反推完成")
        connect_guarded(w.error, self._on_error, label="反推失败")
        connect_guarded(w.finished, self._on_finished, label="反推收尾")
        w.start()

    def _stop_run(self):
        self._stop = True
        self.rev_stop_btn.setEnabled(False)
        self.rev_phase.setText("正在停止…已经发出去的请求会跑完")
        self.page.status.setText("正在停止反推…")
        tr = self._transcriber
        if tr is not None:
            try:
                tr.cancel()
            except Exception:                                # noqa: BLE001
                pass

    def _on_progress(self, pct, msg):
        self.rev_progress.setValue(int(pct))
        if msg:
            self.rev_phase.setText(f"{msg}（{int(pct)}%）")
            self.page.status.setText(msg)

    def _on_done(self, payload):
        data = payload if isinstance(payload, dict) else {}
        result = data.get("result")
        transcript = str(data.get("transcript") or "")
        video = str(data.get("video") or self._video)
        self.rev_progress.setValue(100)
        self.rev_preview.setPlainText(transcript)
        if transcript:
            self.page.script_edit.setPlainText(transcript)
        if isinstance(result, dsc.DramaScriptResult):
            self.page._script_mode = "full"
            self.page._on_script_done(result)
            ok = bool(result.segments)
            note = (f"反推完成：{len(result.segments)} 段"
                    if ok else
                    f"转写完成，但分镜没出来："
                    f"{result.errors[0] if result.errors else '未知原因'}")
            self._save_record(video, transcript, result, note)
            self._refresh_scheme_hint()
            self.page.step_seg.set_value("script")
            tone = "ok" if ok else "error"
            self.page.status.mark(tone)
            self.page.status.setText(note)
            self.rev_phase.setText(note)
            if ok:
                self.page._set_work_status("反推完成", "ok")
        else:
            self.page.status.mark("warn")
            self.page.status.setText("转写完成，但分镜结果为空。")

    def _on_error(self, msg: str):
        self.rev_progress.setValue(0)
        self.rev_phase.setText(f"反推失败：{msg}")
        self.page.status.mark("error")
        self.page.status.setText(f"反推失败：{msg}")
        self.page._set_work_status("反推失败", "error")
        append_log(self.page.log, f"[反推] 失败：{msg}")

    def _on_finished(self):
        self._busy = False
        self._transcriber = None
        self.page._script_busy = False
        if self.page._script_lock.locked():
            try:
                self.page._script_lock.release()
            except RuntimeError:
                pass
        self.rev_start_btn.setEnabled(True)
        self.rev_stop_btn.setEnabled(False)
        self.page.script_run_btn.setEnabled(True)
        self.page.script_auto_btn.setEnabled(True)
        self.page.script_img_btn.setEnabled(bool(
            self.page._script_result and self.page._script_result.segments))
        self.page.script_video_btn.setEnabled(bool(
            self.page._script_result and self.page._script_result.segments))
        self.page._refresh_step_enabled()

    # ── 历史记录 ──────────────────────────────────────────────
    def _save_record(self, video: str, transcript: str,
                     result: dsc.DramaScriptResult, note: str):
        if not transcript:
            return
        try:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            name = f"{stamp}-{_safe_stem(Path(video).stem)}.json"
            data = {
                "time": time.strftime("%Y-%m-%d %H:%M"),
                "video": video,
                "transcript": transcript,
                "segments": len(result.segments),
                "note": note,
                "result": _result_to_payload(result),
            }
            (_records_dir() / name).write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            self.reload_history(announce=False)
        except OSError as exc:
            append_log(self.page.log, f"[反推] 记录保存失败：{exc}")

    def reload_history(self, announce: bool = True):
        self._records = []
        self._loading_history = True
        self.rev_history.clear()
        for path in sorted(_records_dir().glob("*.json"), reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            data["_path"] = str(path)
            self._records.append(data)
            item = QListWidgetItem(
                f"{Path(str(data.get('video') or '')).name or '视频'}　·　"
                f"{data.get('time') or ''}　·　{int(data.get('segments') or 0)} 段")
            item.setToolTip(
                (str(data.get("note") or "") + "\n"
                 "点击恢复逐字稿与分镜（不重新生成、不扣费）").strip())
            item.setData(Qt.ItemDataRole.UserRole, len(self._records) - 1)
            self.rev_history.addItem(item)
        self._loading_history = False
        if announce:
            self.page.status.setText(f"反推记录：{len(self._records)} 条")

    def _on_history_clicked(self, item):
        if self._loading_history or item is None:
            return
        idx = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(idx, int) or not (0 <= idx < len(self._records)):
            return
        data = self._records[idx]
        text = str(data.get("transcript") or "")
        if not text:
            self.page.status.setText("这条记录没有逐字稿，换一条试试。")
            return
        self.page.script_edit.setPlainText(text)
        self.page._script_mode = "full"
        self.rev_preview.setPlainText(text)
        restored = _result_from_payload(data.get("result") or {})
        if restored is not None:
            self.page._script_result = restored
            self.page._on_script_done(restored)
            self.page.step_seg.set_value("script")
            self.page.status.mark("ok")
            self.page.status.setText(
                f"已恢复 {len(restored.segments)} 段分镜与逐字稿"
                f"（未重新生成、不扣费）："
                f"{Path(str(data.get('video') or '')).name}")
            append_log(self.page.log,
                       f"[反推] 从历史恢复 {len(restored.segments)} 段分镜"
                       f"（未调用转写与流水线）")
            return
        self.page.step_seg.set_value("script")
        self.page.status.mark("ok")
        self.page.status.setText(
            f"已载入逐字稿（{len(text)} 字，未重新转写、不扣费）："
            f"{Path(str(data.get('video') or '')).name}")
        append_log(self.page.log, "[反推] 从历史载入逐字稿（未调用转写）")
