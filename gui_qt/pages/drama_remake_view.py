"""短剧成片 · 爆款视频复刻（提示词工厂）。

本页只做「把参考素材整理成一段可复制的复刻提示词」，不提交任何生成任务：
视频生成在第三方工具里完成。所以这里没有假进度、也没有假「提交生成」按钮。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from ._base import append_log, connect_guarded, vertical_card

_IMAGE_SLOTS = (
    ("person", "人物图", "保持人脸、发型、体型与参考图一致"),
    ("outfit", "服装图", "服装款式 / 颜色 / 材质与参考图一致"),
    ("scene", "场景图", "地点、光线、主色调与参考图一致"),
    ("product", "产品图", "产品外观、logo、包装与参考图一致"),
)
_VIDEO_EXT = "视频 (*.mp4 *.mov *.mkv *.avi *.webm *.flv)"
_AUDIO_EXT = "音频 (*.mp3 *.wav *.m4a *.aac *.flac *.ogg)"
_IMAGE_EXT = "图片 (*.png *.jpg *.jpeg *.webp)"

_MODELS = ("即梦 Seedance 1.0", "可灵 2.1", "Vidu Q1", "海螺 02", "Runway Gen-4")
_RESOLUTIONS = ("1080p", "720p", "4K")
_DURATIONS = ("5 秒", "10 秒", "15 秒")
_ASPECTS = ("9:16 竖屏", "16:9 横屏", "1:1 方形")
_AUDIO_MODES = ("生成音频（环境音 + 口播）", "静音（后期配音）")
_MAX_REF = 3


class DramaRemakeView(QWidget):
    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.page = page
        self._images: dict[str, str] = {}
        self._image_edits: dict[str, QLineEdit] = {}
        self._build_ui()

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

        # ① 参考图
        img_card, img_l = vertical_card("参考图", self)
        tip = QLabel("四类素材都可以只选一部分；选了哪类，提示词里就写哪类的约束。")
        tip.setObjectName("Caption")
        tip.setWordWrap(True)
        img_l.addWidget(tip)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        for row, (key, label, _hint) in enumerate(_IMAGE_SLOTS):
            cap = QLabel(label)
            grid.addWidget(cap, row, 0)
            edit = QLineEdit()
            edit.setReadOnly(True)
            edit.setPlaceholderText("未选择")
            self._image_edits[key] = edit
            grid.addWidget(edit, row, 1)
            btn = QPushButton("选择")
            btn.setObjectName("Ghost")
            connect_guarded(btn.clicked,
                            lambda *_, k=key: self._pick_image(k),
                            label="选择参考图")
            grid.addWidget(btn, row, 2)
        grid.setColumnStretch(1, 1)
        img_l.addLayout(grid)
        self.remake_reuse_person = QCheckBox("服装 / 场景 / 产品沿用人物图")
        self.remake_reuse_person.setToolTip(
            "勾上后，没单独选图的类别会写成「沿用人物参考图的设定」，"
            "避免模型自己换装换景")
        img_l.addWidget(self.remake_reuse_person)
        lv.addWidget(img_card)

        # ② 参考视频
        vid_card, vid_l = vertical_card("参考视频", self)
        vid_tip = QLabel(f"最多 {_MAX_REF} 段，优先选镜头语言清晰、无字幕遮挡的片段。")
        vid_tip.setObjectName("Caption")
        vid_tip.setWordWrap(True)
        vid_l.addWidget(vid_tip)
        self.remake_videos = QListWidget()
        self.remake_videos.setMaximumHeight(96)
        vid_l.addWidget(self.remake_videos)
        vrow = QHBoxLayout()
        add_v = QPushButton("添加视频")
        add_v.setObjectName("Ghost")
        connect_guarded(add_v.clicked, lambda *_: self._add_ref(self.remake_videos,
                                                              _VIDEO_EXT, "视频"),
                        label="添加参考视频")
        vrow.addWidget(add_v)
        clr_v = QPushButton("清空")
        connect_guarded(clr_v.clicked, lambda *_: self.remake_videos.clear(),
                        label="清空参考视频")
        vrow.addWidget(clr_v)
        vrow.addStretch()
        vid_l.addLayout(vrow)
        lv.addWidget(vid_card)

        # ③ 参考音频
        aud_card, aud_l = vertical_card("参考音频", self)
        aud_tip = QLabel("用来约束节奏、情绪与口播语气；最多 3 条。")
        aud_tip.setObjectName("Caption")
        aud_tip.setWordWrap(True)
        aud_l.addWidget(aud_tip)
        self.remake_audios = QListWidget()
        self.remake_audios.setMaximumHeight(96)
        aud_l.addWidget(self.remake_audios)
        arow = QHBoxLayout()
        add_a = QPushButton("添加音频")
        add_a.setObjectName("Ghost")
        connect_guarded(add_a.clicked, lambda *_: self._add_ref(self.remake_audios,
                                                              _AUDIO_EXT, "音频"),
                        label="添加参考音频")
        arow.addWidget(add_a)
        clr_a = QPushButton("清空")
        connect_guarded(clr_a.clicked, lambda *_: self.remake_audios.clear(),
                        label="清空参考音频")
        arow.addWidget(clr_a)
        arow.addStretch()
        aud_l.addLayout(arow)
        lv.addWidget(aud_card)

        # ④ 生成参数（只写进提示词，不在这里调用模型）
        par_card, par_l = vertical_card("生成参数", self)
        par_tip = QLabel("这些参数只会写进提示词，实际生成时按第三方工具的选项来。")
        par_tip.setObjectName("Caption")
        par_tip.setWordWrap(True)
        par_l.addWidget(par_tip)
        pgrid = QGridLayout()
        pgrid.setHorizontalSpacing(10)
        pgrid.setVerticalSpacing(8)
        self.remake_model = QComboBox()
        self.remake_model.addItems(_MODELS)
        self.remake_resolution = QComboBox()
        self.remake_resolution.addItems(_RESOLUTIONS)
        self.remake_duration = QComboBox()
        self.remake_duration.addItems(_DURATIONS)
        self.remake_aspect = QComboBox()
        self.remake_aspect.addItems(_ASPECTS)
        self.remake_audio = QComboBox()
        self.remake_audio.addItems(_AUDIO_MODES)
        for row, (label, box) in enumerate((
                ("模型", self.remake_model),
                ("分辨率", self.remake_resolution),
                ("时长", self.remake_duration),
                ("画幅", self.remake_aspect),
                ("声音", self.remake_audio))):
            pgrid.addWidget(QLabel(label), row, 0)
            pgrid.addWidget(box, row, 1)
        pgrid.setColumnStretch(1, 1)
        par_l.addLayout(pgrid)
        lv.addWidget(par_card)
        lv.addStretch(1)
        root.addWidget(left_scroll)

        # 右栏：提示词
        out_card, out_l = vertical_card("复刻提示词", self)
        note = QLabel("本页只产出复刻提示词，视频生成在第三方工具完成。"
                      "复制右边这段文字，粘贴到即梦 / 可灵等工具即可。")
        note.setObjectName("Caption")
        note.setWordWrap(True)
        out_l.addWidget(note)

        self.remake_prompt = QPlainTextEdit()
        self.remake_prompt.setPlaceholderText(
            "点左下「一键生成提示词」，这里会出现一段可直接复制的复刻提示词。")
        self.remake_prompt.setMinimumHeight(360)
        out_l.addWidget(self.remake_prompt, 1)

        orow = QHBoxLayout()
        self.remake_gen_btn = QPushButton("一键生成提示词")
        self.remake_gen_btn.setObjectName("Primary")
        self.remake_gen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        connect_guarded(self.remake_gen_btn.clicked,
                        lambda *_: self._compose(), label="生成复刻提示词")
        orow.addWidget(self.remake_gen_btn)
        self.remake_copy_btn = QPushButton("复制提示词")
        connect_guarded(self.remake_copy_btn.clicked,
                        lambda *_: self._copy(), label="复制复刻提示词")
        orow.addWidget(self.remake_copy_btn)
        clr_p = QPushButton("清空提示词")
        self.remake_clear_btn = clr_p
        connect_guarded(clr_p.clicked,
                        lambda *_: self.remake_prompt.clear(),
                        label="清空复刻提示词")
        orow.addWidget(clr_p)
        orow.addStretch()
        out_l.addLayout(orow)
        root.addWidget(out_card, 1)

    # ── 素材选择 ──────────────────────────────────────────────
    def _pick_image(self, key: str):
        label = next((x[1] for x in _IMAGE_SLOTS if x[0] == key), "图片")
        path, _ = QFileDialog.getOpenFileName(self, f"选择{label}", "", _IMAGE_EXT)
        if not path:
            return
        self._images[key] = path
        edit = self._image_edits.get(key)
        if edit is not None:
            edit.setText(Path(path).name)
            edit.setToolTip(path)
        self.page.status.setText(f"{label}已选择：{Path(path).name}")

    def _add_ref(self, widget: QListWidget, filt: str, what: str):
        if widget.count() >= _MAX_REF:
            QMessageBox.information(self, f"最多 {_MAX_REF} 条",
                                    f"{what}最多选 {_MAX_REF} 条，先清空或删掉一条再加。")
            return
        paths, _ = QFileDialog.getOpenFileNames(self, f"选择参考{what}", "", filt)
        for path in paths:
            if widget.count() >= _MAX_REF:
                break
            item_text = Path(path).name
            widget.addItem(item_text)
            widget.item(widget.count() - 1).setToolTip(path)
            widget.item(widget.count() - 1).setData(
                Qt.ItemDataRole.UserRole, path)
        if paths:
            self.page.status.setText(
                f"参考{what}：{widget.count()}/{_MAX_REF} 条")

    @staticmethod
    def _ref_paths(widget: QListWidget) -> list[str]:
        out = []
        for i in range(widget.count()):
            item = widget.item(i)
            p = item.data(Qt.ItemDataRole.UserRole)
            out.append(str(p or item.text()))
        return out

    # ── 生成 / 复制 ───────────────────────────────────────────
    def _compose(self):
        pics = {k: v for k, v in self._images.items() if v}
        videos = self._ref_paths(self.remake_videos)
        audios = self._ref_paths(self.remake_audios)
        if not (pics or videos):
            QMessageBox.information(
                self, "还没有参考素材",
                "至少选一张参考图或一段参考视频，提示词里才有复刻依据。")
            return

        lines = [
            "请严格复刻下面参考素材的镜头语言、节奏与画面质感，"
            "生成一条新的竖屏短剧视频。",
            "",
            "【参考素材】",
        ]
        if pics:
            for key, label, hint in _IMAGE_SLOTS:
                path = pics.get(key)
                if not path:
                    continue
                lines.append(f"- {label}：{Path(path).name}（{hint}）")
        if self.remake_reuse_person.isChecked():
            missing = [label for key, label, _h in _IMAGE_SLOTS
                       if key != "person" and not pics.get(key)]
            if missing:
                lines.append(
                    "- 沿用人物图：" + "、".join(missing)
                    + "都沿用人物参考图中的人物设定、服装与色调，不要自行换装换景。")
        if not pics:
            lines.append("- 没有参考图：人物与场景按参考视频里的形象保持一致。")
        lines.append("")

        if videos:
            lines.append("【参考视频】")
            for i, path in enumerate(videos, 1):
                lines.append(f"{i}. {Path(path).name}（复刻它的镜头顺序、景别、"
                             f"运镜与转场）")
            lines.append("")
        if audios:
            lines.append("【参考音频】")
            for i, path in enumerate(audios, 1):
                lines.append(f"{i}. {Path(path).name}（沿用它的节奏、情绪与口播语气）")
            lines.append("")

        lines += [
            "【生成参数】",
            f"- 模型：{self.remake_model.currentText()}",
            f"- 分辨率：{self.remake_resolution.currentText()}",
            f"- 时长：{self.remake_duration.currentText()}",
            f"- 画幅：{self.remake_aspect.currentText()}",
            f"- 声音：{self.remake_audio.currentText()}",
            "",
            "【复刻要求】",
            "1. 主体长相、发型、服装与参考图一致，不要换脸、不要改人物年龄。",
            "2. 镜头顺序按参考视频复刻：开场 3 秒内给出钩子，冲突前置。",
            "3. 景别与运镜跟着参考视频走（特写 → 中景 → 全景），转场干脆。",
            "4. 台词节奏与参考音频对齐，口型自然，字幕不遮挡主体。",
            "5. 产品出现时给 1 个特写，logo 清晰，不额外加平台水印。",
            "6. 画面色调与参考素材统一，不要突然变成另一种风格。",
        ]
        text = "\n".join(lines).strip()
        self.remake_prompt.setPlainText(text)
        self.page.status.mark("ok")
        self.page.status.setText("复刻提示词已生成：确认无误后点「复制提示词」。")
        append_log(self.page.log, "[复刻] 已生成提示词（本页不调用生成模型）")

    def _copy(self):
        text = self.remake_prompt.toPlainText().strip()
        if not text:
            self.page.status.setText("提示词还是空的，先点「一键生成提示词」。")
            return
        QGuiApplication.clipboard().setText(text)
        self.page.status.mark("ok")
        self.page.status.setText("已复制到剪贴板，粘贴到第三方视频工具即可。")
