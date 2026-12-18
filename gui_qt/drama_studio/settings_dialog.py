"""12 个 settings-nav 的设置弹窗（对标晨星 .settings-container 200px 二级分栏）。

左栏 200px 导航，右栏一个 QStackedWidget 承载 12 个页：
  · prompt 页：编辑系统提示词 / 用户模板，写 `ctx.settings["drama_prompts"]`；
  · params 页：写三套中转 KEY_* 设置，或镜像回窗口的既有参数控件；
    保存后回调窗口重跑 `engine._load_*_settings()`，与原页共用一份配置。

边界：只保留工程真实能力对应的页，不新增任何第三方专有能力页；
不写死任何第三方域名 / 模型名；候选一律取工程既有常量。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPlainTextEdit,
                               QPushButton, QSpinBox, QStackedWidget,
                               QVBoxLayout, QWidget)

from gui_qt.pages._base import connect_guarded
from justoneapi_collector import (drama_flow, drama_image as dimg,
                                  drama_script as dsc, drama_video as dvid,
                                  drama_voice as dvoc)

from . import tokens

# 三套中转的设置键：全部沿用工程既有 KEY_* 常量，不另立一套。
RELAY_FIELDS = (
    ("生图中转 · 接口地址", dimg.KEY_BASE),
    ("生图中转 · 模型", dimg.KEY_MODEL),
    ("生图中转 · Key", dimg.KEY_KEY),
    ("生图中转 · 图片比例", dimg.KEY_SIZE),
    ("生图中转 · 风格前缀", dimg.KEY_STYLE),
    ("生视频中转 · 接口地址", dvid.KEY_BASE),
    ("生视频中转 · 模型", dvid.KEY_MODEL),
    ("生视频中转 · Key", dvid.KEY_KEY),
    ("生视频中转 · 视频比例", dvid.KEY_SIZE),
    ("生视频中转 · 单段时长", dvid.KEY_DURATION),
    ("配音中转 · 接口地址", dvoc.KEY_BASE),
    ("配音中转 · 模型", dvoc.KEY_MODEL),
    ("配音中转 · Key", dvoc.KEY_KEY),
    ("配音中转 · 音色", dvoc.KEY_VOICE),
    ("配音中转 · 语速", dvoc.KEY_SPEED),
)
IMAGE_KEYS = (dimg.KEY_BASE, dimg.KEY_MODEL, dimg.KEY_KEY,
              dimg.KEY_SIZE, dimg.KEY_STYLE)

# 提示词页占位符说明（与 DramaPage._PromptSettingsDialog.HINTS 同源语义）
PROMPT_HINTS = {
    "fix": "$text = 剧本正文",
    "polish": "$text = 待洗稿文本",
    "product": "$product = 产品名；$text = 剧本正文",
    "storyboard": "$seg_text = 已经分段好的段落",
    "assets": "$tags = 段尾资产标注；$storyboard = 分镜稿",
    "video": "$style_hint = 风格前缀；$asset_bits = 资产 tag；$seg_lines = 分镜段",
}


def prompt_baseline(flow=None) -> dict:
    """提示词基底：优先流程配置，坏数据回退 drama_script 内置默认。"""
    try:
        specs = drama_flow.prompt_specs_from_flow(flow or drama_flow.load_flow({}))
    except Exception:                                          # noqa: BLE001
        specs = {}
    base = {}
    for key, spec in (specs or {}).items():
        if isinstance(spec, dict):
            base[key] = {"system": str(spec.get("system") or ""),
                         "user": str(spec.get("user") or "")}
    for spec in dsc.PROMPT_SPECS:
        base.setdefault(spec["key"], {"system": spec["system"],
                                      "user": spec["user"]})
    return base


class _PromptPane(QWidget):
    """一个提示词编辑器：系统提示词 + 用户模板 + 占位符说明。"""

    def __init__(self, key: str, title: str, note: str, ctx, baseline: dict,
                 parent=None):
        super().__init__(parent)
        self.key = key
        self.ctx = ctx
        self.baseline = baseline.get(key, {"system": "", "user": ""})
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        head = QLabel(title)
        head.setObjectName("H2")
        lay.addWidget(head)
        hint = QLabel("占位符：" + PROMPT_HINTS.get(key, "见模板正文"))
        hint.setObjectName("Caption")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        if note:
            n = QLabel(note)
            n.setObjectName("Caption")
            n.setWordWrap(True)
            lay.addWidget(n)
        lay.addWidget(QLabel("系统提示词"))
        self.sys_edit = QPlainTextEdit()
        self.sys_edit.setMinimumHeight(100)
        lay.addWidget(self.sys_edit)
        lay.addWidget(QLabel("用户提示词模板"))
        self.user_edit = QPlainTextEdit()
        lay.addWidget(self.user_edit, 1)
        row = QHBoxLayout()
        self.restore_btn = QPushButton("恢复本步默认")
        self.restore_btn.setObjectName("Ghost")
        connect_guarded(self.restore_btn.clicked,
                        lambda *_: self.restore(), label="恢复默认模板")
        row.addWidget(self.restore_btn)
        row.addStretch(1)
        lay.addLayout(row)
        self.load()

    def load(self):
        overrides = self.ctx.get_setting("drama_prompts", {}) or {}
        ov = overrides.get(self.key) if isinstance(overrides, dict) else None
        self.sys_edit.setPlainText(str((ov or {}).get("system")
                                      or self.baseline["system"]))
        self.user_edit.setPlainText(str((ov or {}).get("user")
                                       or self.baseline["user"]))

    def restore(self):
        self.sys_edit.setPlainText(self.baseline["system"])
        self.user_edit.setPlainText(self.baseline["user"])

    def stash(self) -> dict:
        return {"system": self.sys_edit.toPlainText(),
                "user": self.user_edit.toPlainText()}


class _ParamsPane(QWidget):
    """参数页：一组 (标签, 设置键) 字段，直接读写 ctx.settings。"""

    def __init__(self, title: str, note: str, fields, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.fields = tuple(fields)
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        head = QLabel(title)
        head.setObjectName("H2")
        lay.addWidget(head)
        n = QLabel(note)
        n.setObjectName("Caption")
        n.setWordWrap(True)
        lay.addWidget(n)
        self.edits: dict[str, QLineEdit] = {}
        for label, key in self.fields:
            row = QHBoxLayout()
            lab = QLabel(label)
            lab.setMinimumWidth(180)
            row.addWidget(lab)
            edit = QLineEdit()
            edit.setPlaceholderText("留空表示不配置")
            row.addWidget(edit, 1)
            lay.addLayout(row)
            self.edits[key] = edit
        lay.addStretch(1)
        self.load()

    def load(self):
        for key, edit in self.edits.items():
            edit.setText(str(self.ctx.settings.get(key) or ""))

    def stash(self) -> dict:
        return {key: edit.text().strip() for key, edit in self.edits.items()}


class _MirrorPane(QWidget):
    """镜像页：直接读写工作台已有的参数控件，不另立配置键（避免漂移）。"""

    def __init__(self, title: str, note: str, getters, setters, parent=None):
        super().__init__(parent)
        self._getters = getters
        self._setters = setters
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        head = QLabel(title)
        head.setObjectName("H2")
        lay.addWidget(head)
        n = QLabel(note)
        n.setObjectName("Caption")
        n.setWordWrap(True)
        lay.addWidget(n)
        self.edits: dict[str, QLineEdit] = {}
        for key, label in getters["labels"].items():
            row = QHBoxLayout()
            lab = QLabel(label)
            lab.setMinimumWidth(180)
            row.addWidget(lab)
            edit = QLineEdit()
            row.addWidget(edit, 1)
            lay.addLayout(row)
            self.edits[key] = edit
        lay.addStretch(1)
        self.load()

    def load(self):
        for key, edit in self.edits.items():
            edit.setText(str(self._getters["read"](key)))

    def stash(self) -> dict:
        out = {}
        for key, edit in self.edits.items():
            value = edit.text().strip()
            self._setters[key](value)
            out[key] = value
        return out


class StudioSettingsDialog(QDialog):
    """12 nav 设置弹窗。focus 可指定初始 nav 的 target 值。"""

    def __init__(self, parent, ctx, *, flow=None, focus=None, on_saved=None):
        super().__init__(parent)
        self.ctx = ctx
        self._on_saved = on_saved
        self.setObjectName("SubWindow")
        self.setWindowTitle("提示词与参数配置")
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.resize(1100, 700)
        self.setMinimumSize(820, 560)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.nav = QListWidget(self)
        self.nav.setFixedWidth(200)
        self.nav.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        root.addWidget(self.nav)

        right = QWidget(self)
        rv = QVBoxLayout(right)
        rv.setContentsMargins(24, 20, 24, 18)
        rv.setSpacing(10)
        self.stack = QStackedWidget(right)
        rv.addWidget(self.stack, 1)
        foot = QHBoxLayout()
        self.hint = QLabel("改动会直接影响模型输出；占位符必须保留。")
        self.hint.setObjectName("Caption")
        foot.addWidget(self.hint, 1)
        cancel = QPushButton("取消")
        cancel.setObjectName("Ghost")
        connect_guarded(cancel.clicked, lambda *_: self.reject(),
                        label="取消设置")
        foot.addWidget(cancel)
        self.save_btn = QPushButton("保存全部")
        self.save_btn.setObjectName("Primary")
        self.save_btn.setDefault(True)
        connect_guarded(self.save_btn.clicked, lambda *_: self.save_all(),
                        on_error=lambda msg: self.hint.setText(msg),
                        label="保存设置")
        foot.addWidget(self.save_btn)
        rv.addLayout(foot)
        root.addWidget(right, 1)

        baseline = prompt_baseline(flow)
        self.panes: list = []
        self._build_panes(baseline)
        for key, label, _kind, _target in tokens.SETTINGS_NAV:
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.nav.addItem(item)
        connect_guarded(self.nav.currentRowChanged,
                        lambda row, *_: self._select(row), label="切换设置页")
        idx = 0
        if focus:
            for i, (_k, _l, _kind, target) in enumerate(tokens.SETTINGS_NAV):
                if target == focus or _k == focus:
                    idx = i
                    break
        self.nav.setCurrentRow(idx)

    def _build_panes(self, baseline: dict):
        studio = self.parent()
        mirror = None
        if studio is not None and hasattr(studio, "prefix_edit"):
            mirror = {
                "labels": {"prefix": "视频提示词前缀", "suffix": "视频提示词后缀"},
                "read": lambda k: (studio.prefix_edit if k == "prefix"
                                   else studio.suffix_edit).text(),
            }
            setters = {"prefix": studio.prefix_edit.setText,
                       "suffix": studio.suffix_edit.setText}
        else:
            mirror = {"labels": {"prefix": "视频提示词前缀",
                                 "suffix": "视频提示词后缀"},
                      "read": lambda k: str(self.ctx.settings.get(k) or "")}
            setters = {"prefix": lambda v: self.ctx.settings.__setitem__("prefix", v),
                       "suffix": lambda v: self.ctx.settings.__setitem__("suffix", v)}

        counts = None
        if studio is not None and hasattr(studio, "count_mode"):
            counts = {
                "labels": {"segment_seconds": "每段分镜时长（秒）",
                           "target_count": "指定段数（0 = AI 匹配）",
                           "retries": "失败重试（0–3）"},
                "read": self._read_count_field,
            }
        else:
            counts = {"labels": {"segment_seconds": "每段分镜时长（秒）",
                                 "target_count": "指定段数（0 = AI 匹配）",
                                 "retries": "失败重试（0–3）"},
                      "read": lambda k: str(self.ctx.settings.get(k) or "")}

        for key, label, kind, target in tokens.SETTINGS_NAV:
            if kind == "prompt":
                pane = _PromptPane(target, label,
                                   tokens.NAV_NOTES.get(key, ""),
                                   self.ctx, baseline, self.stack)
            elif target == "image":
                pane = _ParamsPane(
                    label, "S08 按段出图用的中转设置；与工作台「生图」参数区同源。",
                    [(l, k) for l, k in RELAY_FIELDS if k in IMAGE_KEYS],
                    self.ctx, self.stack)
            elif target == "net":
                pane = _ParamsPane(
                    label, "📡 三套中转（生图 / 生视频 / 配音）的地址、模型与 Key；"
                           "文本引擎 Key 在工作台「API Key」区保存。",
                    RELAY_FIELDS, self.ctx, self.stack)
            elif target == "affix":
                pane = _MirrorPane(
                    label, "S11 提示词拼接的前后缀；保存后直接写回工作台参数控件，"
                           "不另立配置键。", mirror, setters, self.stack)
            else:
                pane = _MirrorPane(
                    label, "分段复制按工作台当前分镜参数执行；保存后写回工作台控件。",
                    counts, self._count_setters(), self.stack)
            self.stack.addWidget(pane)
            self.panes.append(pane)

    def _read_count_field(self, key: str) -> str:
        studio = self.parent()
        if studio is None:
            return str(self.ctx.settings.get(key) or "")
        table = {"segment_seconds": lambda: studio.dur_box.currentData(),
                 "target_count": lambda: (studio.count_spin.value()
                                          if int(studio.count_mode.currentData() or 0) == 1
                                          else 0),
                 "retries": lambda: studio.retry_spin.value()}
        try:
            return str(table[key]())
        except Exception:                                      # noqa: BLE001
            return ""

    def _count_setters(self) -> dict:
        studio = self.parent()
        if studio is None:
            return {k: (lambda v, k=k: self.ctx.settings.__setitem__(k, v))
                    for k in ("segment_seconds", "target_count", "retries")}

        def _sec(v):
            try:
                sec = int(v)
            except (TypeError, ValueError):
                return
            idx = studio.dur_box.findData(sec)
            if idx >= 0:
                studio.dur_box.setCurrentIndex(idx)

        def _count(v):
            try:
                n = int(v)
            except (TypeError, ValueError):
                return
            studio.count_mode.setCurrentIndex(1 if n > 0 else 0)
            if n > 0:
                studio.count_spin.setValue(min(60, n))

        def _retry(v):
            try:
                n = int(v)
            except (TypeError, ValueError):
                return
            studio.retry_spin.setValue(max(0, min(3, n)))

        return {"segment_seconds": _sec, "target_count": _count, "retries": _retry}

    def _select(self, row: int):
        if 0 <= row < self.stack.count():
            self.stack.setCurrentIndex(row)

    def save_all(self):
        """把 12 个页的编辑结果落盘；提示词写 drama_prompts，中转写 KEY_*。"""
        overrides = dict(self.ctx.get_setting("drama_prompts", {}) or {})
        for pane in self.panes:
            data = pane.stash()
            if isinstance(pane, _PromptPane):
                overrides[pane.key] = data
            elif isinstance(pane, _ParamsPane):
                for key, value in data.items():
                    if key == dvoc.KEY_SPEED:
                        try:
                            value = float(value or dvoc.DEFAULT_SPEED)
                        except (TypeError, ValueError):
                            value = dvoc.DEFAULT_SPEED
                    elif key == dvid.KEY_DURATION:
                        try:
                            value = int(value or 5)
                        except (TypeError, ValueError):
                            value = 5
                    self.ctx.settings[key] = value
        self.ctx.settings["drama_prompts"] = overrides
        ok = self.ctx.save_settings()
        if self._on_saved is not None:
            self._on_saved()
        self.hint.setText("已保存到本机配置" if ok else "保存失败（配置写入被拒绝）")
        if ok:
            self.accept()
