"""短剧成片 · 资产库。

每次生成分镜时，把资产卡（角色 / 场景 / 道具）和对应段落的图留一份快照。
分镜图目录是全剧共享、每次覆盖的，所以必须复制到资产库自己的目录里，
否则重跑一次就把历史缩略图全换了。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from ._base import append_log, connect_guarded, vertical_card
from justoneapi_collector import drama_script as dsc

_KINDS = ("角色", "场景", "道具")
_DETAIL_FIELDS = {
    "角色": ("定位", "固定特征"),
    "场景": ("类型", "固定特征"),
    "道具": ("出现段落", "说明"),
}


def _clear_layout(lay):
    while lay.count():
        item = lay.takeAt(0)
        w = item.widget()
        if w is not None:
            w.deleteLater()


class DramaAssetsView(QWidget):
    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.page = page
        self._entries: list[dict] = []
        self._ref_data: dict[tuple[str, str, str], dict] = {}
        self._checks: dict[tuple[str, str, str], QCheckBox] = {}
        self._build_ui()
        self.reload(announce=False)
        self.refresh_ref_state()

    # ── 界面 ──────────────────────────────────────────────────
    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        left_card, left = vertical_card("资产库", self)
        left_card.setMinimumWidth(300)
        left_card.setMaximumWidth(360)
        tip = QLabel("每次生成分镜会自动留档。这里可以按名字查角色、场景、道具，"
                     "缩略图是保存当时的快照，不会被后来的出图覆盖。")
        tip.setObjectName("Caption")
        tip.setWordWrap(True)
        left.addWidget(tip)

        self.assets_filter = QLineEdit()
        self.assets_filter.setPlaceholderText("按名称筛选…")
        self.assets_filter.setClearButtonEnabled(True)
        connect_guarded(self.assets_filter.textChanged,
                        self._apply_filter, label="筛选资产")
        left.addWidget(self.assets_filter)

        self.assets_list = QListWidget()
        self.assets_list.setMinimumHeight(280)
        connect_guarded(self.assets_list.currentItemChanged,
                        self._on_pick, label="查看资产记录")
        left.addWidget(self.assets_list, 1)

        row = QHBoxLayout()
        self.assets_refresh_btn = QPushButton("刷新")
        connect_guarded(self.assets_refresh_btn.clicked,
                        lambda *_: self.reload(), label="刷新资产库")
        row.addWidget(self.assets_refresh_btn)
        self.assets_open_btn = QPushButton("打开目录")
        connect_guarded(self.assets_open_btn.clicked,
                        lambda *_: self._open_dir(), label="打开资产目录")
        row.addWidget(self.assets_open_btn)
        row.addStretch()
        left.addLayout(row)
        root.addWidget(left_card)

        right_card, right = vertical_card("资产卡", self)
        self.assets_hint = QLabel("左侧选一条记录，这里按角色 / 场景 / 道具分组显示。")
        self.assets_hint.setObjectName("Caption")
        self.assets_hint.setWordWrap(True)
        right.addWidget(self.assets_hint)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        self._body_host = QWidget()
        self._body = QVBoxLayout(self._body_host)
        self._body.setContentsMargins(0, 0, 0, 0)
        self._body.setSpacing(10)
        self._scroll.setWidget(self._body_host)
        right.addWidget(self._scroll, 1)

        ref_row = QHBoxLayout()
        self.assets_apply_btn = QPushButton("应用为生成参考")
        self.assets_apply_btn.setObjectName("Primary")
        self.assets_apply_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.assets_apply_btn.setToolTip(
            "勾选的资产会存成本机参考；S08 出图时按段匹配，把英文形象设定注入提示词")
        connect_guarded(self.assets_apply_btn.clicked,
                        lambda *_: self._apply_refs(), label="应用资产参考")
        ref_row.addWidget(self.assets_apply_btn)
        self.assets_clear_ref_btn = QPushButton("清空参考")
        connect_guarded(self.assets_clear_ref_btn.clicked,
                        lambda *_: self._clear_refs(), label="清空资产参考")
        ref_row.addWidget(self.assets_clear_ref_btn)
        self.assets_ref_label = QLabel("")
        self.assets_ref_label.setObjectName("Caption")
        self.assets_ref_label.setWordWrap(True)
        ref_row.addWidget(self.assets_ref_label, 1)
        right.addLayout(ref_row)
        ref_note = QLabel(
            "参考图仍是快照，不会直接喂给生图接口；S08 目前注入的是英文形象设定，"
            "需要真·图生图可点卡片上的「打开缩略图」交给第三方工具。")
        ref_note.setObjectName("Caption")
        ref_note.setWordWrap(True)
        right.addWidget(ref_note)
        root.addWidget(right_card, 1)

    # ── 数据 ──────────────────────────────────────────────────
    def reload(self, announce: bool = True):
        try:
            self._entries = dsc.load_asset_entries()
        except Exception as exc:                             # noqa: BLE001
            self._entries = []
            append_log(self.page.log, f"[资产库] 读取失败：{exc}")
        self.assets_list.clear()
        for i, entry in enumerate(self._entries):
            text = (f"{entry.get('title') or '未命名剧本'}  ·  "
                    f"{entry.get('created') or ''}  ·  "
                    f"{int(entry.get('segments') or 0)} 段")
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, i)
            item.setToolTip(self._names_hint(entry))
            self.assets_list.addItem(item)
        self._apply_filter()
        if self.assets_list.count():
            self.assets_list.setCurrentRow(0)
        else:
            self._show_empty("还没有资产记录",
                             "去「剧本 → 分镜」生成一次分镜；只要勾选了资产卡，"
                             "完成时就会自动存进这里。")
        if announce:
            self.page.status.setText(f"资产库已刷新：{len(self._entries)} 条记录")
        self.refresh_ref_state()

    @staticmethod
    def _names_hint(entry: dict) -> str:
        bits = []
        assets = entry.get("assets") or {}
        for kind in _KINDS:
            names = [str(x.get("名称") or "") for x in (assets.get(kind) or [])
                     if isinstance(x, dict)]
            names = [n for n in names if n]
            if names:
                bits.append(f"{kind}：{'、'.join(names)}")
        return "\n".join(bits) or "这条路没有提取到资产卡"

    def _apply_filter(self, *_args):
        key = self.assets_filter.text().strip().lower()
        shown = 0
        for row in range(self.assets_list.count()):
            item = self.assets_list.item(row)
            idx = item.data(Qt.ItemDataRole.UserRole)
            entry = self._entries[idx] if isinstance(idx, int) and idx < len(self._entries) else {}
            text = (str(item.text()) + " " + self._names_hint(entry)).lower()
            hit = not key or key in text
            item.setHidden(not hit)
            if hit:
                shown += 1
        if key:
            self.page.status.setText(f"筛选「{key}」：{shown} 条记录")

    def _on_pick(self, current, _previous=None):
        if current is None:
            return
        idx = current.data(Qt.ItemDataRole.UserRole)
        if not isinstance(idx, int) or not (0 <= idx < len(self._entries)):
            return
        self._render(self._entries[idx])

    def _open_dir(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(dsc.asset_library_dir())))

    # ── 生成参考（回填 S08） ──────────────────────────────────
    def refresh_ref_state(self):
        """跟随页面里的已应用参考，同步勾选与按钮文案。"""
        refs = getattr(self.page, "_asset_refs", []) or []
        self._ref_data = {}
        for ref in refs:
            if not isinstance(ref, dict):
                continue
            key = (str(ref.get("entry") or ""),
                   str(ref.get("kind") or ""), str(ref.get("name") or ""))
            if key[1] and key[2]:
                self._ref_data[key] = dict(ref)
        for key, box in self._checks.items():
            box.blockSignals(True)
            box.setChecked(key in self._ref_data)
            box.blockSignals(False)
        self._update_ref_ui()

    def _update_ref_ui(self):
        pending = len(self._ref_data)
        visible = sum(1 for box in self._checks.values() if box.isChecked())
        applied = len(getattr(self.page, "_asset_refs", []) or [])
        self.assets_apply_btn.setText(
            f"应用为生成参考（{pending}）" if pending else "应用为生成参考")
        if applied or pending:
            self.assets_ref_label.setText(
                f"本页勾选 {visible} 个 · 合计 {pending} 个 · 已应用 {applied} 个")
        else:
            self.assets_ref_label.setText(
                "还没勾选资产；勾选后可锁定角色 / 场景形象")
        self.assets_clear_ref_btn.setEnabled(bool(applied or pending))

    @staticmethod
    def _ref_for(kind: str, item: dict, entry_id: str) -> dict:
        name = str(item.get("名称") or "").strip()
        tag_key = {"角色": "英文形象tag", "场景": "英文场景tag",
                   "道具": "英文道具tag"}.get(kind, "")
        tag = str(item.get(tag_key) or "").strip()
        if not tag:
            tag = str(item.get("固定特征") or item.get("说明") or "").strip()
        feature = str(item.get("固定特征") or item.get("说明") or "").strip()
        return {"entry": entry_id, "kind": kind, "name": name,
                "tag": tag, "feature": feature}

    def _on_ref_toggle(self, key, ref: dict, checked: bool):
        if checked:
            self._ref_data[key] = dict(ref)
        else:
            self._ref_data.pop(key, None)
        self._update_ref_ui()

    def _apply_refs(self):
        if not self._ref_data:
            QMessageBox.information(
                self, "还没有勾选",
                "先在资产卡上勾选「设为参考」，再点「应用为生成参考」。")
            return
        self.page.apply_asset_refs(list(self._ref_data.values()))
        self.refresh_ref_state()

    def _clear_refs(self):
        self._ref_data.clear()
        self.page.apply_asset_refs([])
        self.refresh_ref_state()

    # ── 渲染 ──────────────────────────────────────────────────
    def _show_empty(self, title: str, text: str):
        _clear_layout(self._body)
        self._checks = {}
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(4, 18, 4, 18)
        lay.setSpacing(6)
        head = QLabel(title)
        head.setObjectName("H2")
        lay.addWidget(head)
        body = QLabel(text)
        body.setObjectName("Caption")
        body.setWordWrap(True)
        lay.addWidget(body)
        self._body.addWidget(box)
        self._body.addStretch(1)

    def _render(self, entry: dict):
        _clear_layout(self._body)
        self._checks = {}
        assets = entry.get("assets") or {}
        appear = entry.get("appear") or {}
        thumbs = entry.get("thumbs") or {}
        entry_id = str(entry.get("id") or "")
        total = sum(len(assets.get(k) or []) for k in _KINDS)
        self.assets_hint.setText(
            f"{entry.get('title') or '未命名剧本'}　·　{entry.get('created') or ''}　·　"
            f"{int(entry.get('segments') or 0)} 段　·　资产 {total} 个")
        if not total:
            self._show_empty(
                "这条路没有资产卡",
                "生成时可能没勾选「资产卡」，或模型没按 JSON 格式返回。"
                "在「剧本 → 分镜」勾上资产卡后重跑 S05–S07 即可。")
            return

        root = Path(str(entry.get("dir") or ""))
        for kind in _KINDS:
            items = [x for x in (assets.get(kind) or []) if isinstance(x, dict)]
            if not items:
                continue
            head = QLabel(f"{kind}　{len(items)} 个")
            head.setObjectName("H2")
            self._body.addWidget(head)
            for item in items:
                self._body.addWidget(self._asset_card(
                    kind, item, appear, thumbs, root, entry_id))
        self._body.addStretch(1)
        self._update_ref_ui()

    def _asset_card(self, kind: str, item: dict, appear: dict,
                    thumbs: dict, root: Path, entry_id: str = "") -> QFrame:
        name = str(item.get("名称") or "未命名")
        card = QFrame(self)
        card.setObjectName("Card")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(12)

        thumb_name = (thumbs.get(kind) or {}).get(name)
        if thumb_name:
            path = root / str(thumb_name)
            pix = QPixmap(str(path))
            holder = QLabel()
            holder.setFixedSize(120, 160)
            holder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            holder.setToolTip(str(path))
            if not pix.isNull():
                holder.setPixmap(pix.scaled(
                    120, 160, Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation))
            lay.addWidget(holder)
        else:
            holder = QLabel("暂无\n缩略图")
            holder.setObjectName("Caption")
            holder.setFixedSize(120, 160)
            holder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lay.addWidget(holder)

        info = QVBoxLayout()
        info.setSpacing(4)
        title = QLabel(name)
        title.setObjectName("H2")
        title.setWordWrap(True)
        info.addWidget(title)

        fields = _DETAIL_FIELDS.get(kind, ())
        for key in fields:
            raw = item.get(key)
            if isinstance(raw, list):
                val = "、".join(str(x) for x in raw)
            else:
                val = str(raw or "").strip()
            if not val:
                continue
            line = QLabel(f"{key}：{val}")
            line.setObjectName("Caption")
            line.setWordWrap(True)
            info.addWidget(line)

        segs = (appear.get(kind) or {}).get(name) or []
        seg_text = ("出现：" + "、".join(f"第{i}段" for i in segs)) if segs \
            else "出现段落：未在分镜正文里匹配到（名称可能有改动）"
        seg_label = QLabel(seg_text)
        seg_label.setObjectName("Caption")
        seg_label.setWordWrap(True)
        info.addWidget(seg_label)
        info.addStretch(1)

        if thumb_name:
            btn = QPushButton("打开缩略图")
            btn.setObjectName("Ghost")
            connect_guarded(
                btn.clicked,
                lambda *_: QDesktopServices.openUrl(
                    QUrl.fromLocalFile(str(root / str(thumb_name)))),
                label="打开资产缩略图")
            info.addWidget(btn, 0, Qt.AlignmentFlag.AlignLeft)

        if name and name != "未命名":
            key = (entry_id, kind, name)
            ref = self._ref_for(kind, item, entry_id)
            box = QCheckBox("设为参考")
            box.setToolTip(
                "勾选后点下方「应用为生成参考」，S08 出图会把英文形象设定"
                "注入出现该资产的分镜提示词")
            box.setChecked(key in self._ref_data)
            connect_guarded(
                box.toggled,
                lambda checked, k=key, r=ref: self._on_ref_toggle(k, r, checked),
                label="勾选资产参考")
            self._checks[key] = box
            info.addWidget(box)
        lay.addLayout(info, 1)
        return card
