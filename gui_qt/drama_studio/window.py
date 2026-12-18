"""短剧独立工作台窗口：晨星式信息架构 + 工程既有业务控制器。

对标晨星 AIGC 工作台主界面 index.html 的**壳与骨**：
  · 顶栏 HUD 38px：返回剧集库 / 剧名 / 集 tab 条（左右翻 + 每集一 tab + ✕）
    / 「+ 新建一集」/「⚙ 提示词」；
  · 主体 360 / 18 / 1fr 三栏，中间 18px 可折叠条；
  · 右栏 9 个 out-tab，内容只读回填 DramaPage 的真实结果；
  · 12 个 settings-nav 的设置弹窗（settings_dialog.py）；
  · 底部 status-dot（绿 active / 蓝 working + 呼吸）、绿渐变进度条、
    队列计数、日志区、绿色胶囊 toast。

业务一律不重写：`DramaPage(ctx)` 构造后**不 show**，作为 headless 控制器；
本窗口控件与它同名同类型，经 bridge.bridge_engine() 覆盖到引擎上，
于是原方法的反馈直接写进新窗口，配置也只有一份（见 bridge.py 说明）。

构造期零联网、零进程、零写盘；耗时操作全部沿用 DramaPage 既有的
_base.Worker；业务控件一律 connect_guarded；不装全局事件过滤器，
定时器一律以 self 为 parent，随窗口销毁。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox,
                               QComboBox, QDialog, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QPlainTextEdit, QPushButton,
                               QScrollArea, QSizePolicy, QSpinBox, QSplitter,
                               QStackedWidget, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from gui_qt.pages._base import (StatusLine, connect_guarded, log_panel,
                                row_widget)
from gui_qt.pages.drama_page import (DramaPage, _IMAGE_MODELS, _IMAGE_RATIOS,
                                     _VIDEO_MODELS)
from gui_qt.widgets.kit import DisclosurePanel, Segmented
from gui_qt.widgets.progress import FlowProgressBar
from justoneapi_collector import (drama_flow, drama_image as dimg,
                                  drama_script as dsc, drama_video as dvid,
                                  drama_voice as dvoc, geo_monitor as gm)

from . import tokens
from .bridge import bridge_engine, connect_action, connect_studio
from .settings_dialog import StudioSettingsDialog

_HUD_TITLE = "短剧工作台"
_OUT_STACK_KEYS = tuple(k for k, _n, _h in tokens.OUT_TABS)


def _field(label: str, widget, width: int = 110) -> QHBoxLayout:
    """紧凑表单行：左标签 + 右控件（晨星 settings 表单密度）。"""
    h = QHBoxLayout()
    h.setSpacing(8)
    lab = QLabel(label)
    lab.setMinimumWidth(width)
    lab.setObjectName("Caption")
    h.addWidget(lab)
    h.addWidget(widget, 1)
    return h


class DramaStudioWindow(QDialog):
    """独立短剧工作台（非模态 QDialog，parent 挂主窗口）。"""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("SubWindow")
        self.setWindowTitle("短剧工作台 · 独立窗口")
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.resize(1440, 900)
        self.setMinimumSize(1080, 700)

        self._mode = self._theme_mode()
        self.hud_widgets: list = []
        self.workspace_columns: list = []
        self.out_tab_buttons: list = []
        self.settings_nav_items: list = list(tokens.SETTINGS_NAV)
        self.action_buttons: list = []
        self._action_by_label: dict[str, QPushButton] = {}
        self._studio_action_by_label: dict[str, QPushButton] = {}
        self._ep_tab_buttons: list = []
        self._ep_closed: set[str] = set()
        self._settings_dialog = None
        self.out_panes: dict[str, QWidget] = {}
        self.out_tables: dict[str, QTableWidget] = {}
        self.out_empty: dict[str, QLabel] = {}
        self.out_details: dict[str, QPlainTextEdit] = {}

        # 业务控制器：构造后不 show，挂成子对象由窗口管理生命周期。
        # ★ setParent 后必须显式 hide：Qt 在父窗口 show() 时会把所有「未被
        #   显式隐藏」的子控件一并显示，旧页 640×480 的 754 个控件会留在
        #   新窗口 z-order 底层；StudioCard(0.92 半透明) / StudioToggleBar
        #   (transparent) raise_ 后 childAt 会命中旧页。hide() 只作用于
        #   engine 及其子树，之后 reparent 到窗口的 assets_view 不受影响。
        self.engine = DramaPage(ctx)
        self.engine.setParent(self)
        self.engine.hide()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._build_hud(root)
        self._build_workspace(root)
        self._build_footer(root)
        self._apply_styles()

        # 桥接 → 把本机设置灌进新窗口控件 → 接线 → 集 tab / 输出区空态
        # ★ 反馈四件套在引擎里叫 status/log/script_progress/work_status，
        #   窗口对外叫 studio_*；这里挂同名别名，bridge_engine 才能按同名覆盖，
        #   让引擎方法的反馈直接落到新窗口可见控件（冒烟实证同一实例）。
        self.status = self.studio_status
        self.log = self.studio_log
        self.script_progress = self.studio_progress
        self.work_status = self.studio_work_status
        self.bridged_count = bridge_engine(self, self.engine)
        self._load_settings_into_controls()
        self._wire_actions()
        self._refresh_episode_tabs()
        self.refresh_outputs()

    # ── 主题与样式（只写颜色/圆角，字号走工程 QSS 语义类）────────
    @staticmethod
    def _theme_mode() -> str:
        try:
            app = QApplication.instance()
            return "dark" if (app and app.property("theme_mode") == "dark") else "light"
        except Exception:                                      # noqa: BLE001
            return "light"

    def _studio_qss(self, mode: str) -> str:
        c = tokens.COLORS["dark" if mode == "dark" else "light"]
        s, m, l = tokens.RADIUS
        return (
            f"QDialog#SubWindow{{background:{c['bg']};color:{c['text']};}}"
            f"QFrame#StudioHud{{background:{c['card']};"
            f"border-bottom:1px solid {c['border']};}}"
            f"QFrame#StudioCard,QFrame#StudioGroup{{background:{c['card']};"
            f"border:1px solid {c['border']};border-radius:{m}px;}}"
            f"QFrame#StudioOutTabs{{background:{c['tab']};"
            f"border:1px solid {c['border']};border-radius:{m}px;}}"
            f"QFrame#StudioToggleBar{{background:transparent;}}"
            f"QFrame#StudioFooter{{background:{c['card']};"
            f"border-top:1px solid {c['border']};}}"
            f"QLabel#StudioMeta{{color:{c['meta']};}}"
            f"QLabel#StudioDot{{border-radius:5px;background:{c['ok']};}}"
            f"QLabel#StudioDotWorking{{border-radius:5px;"
            f"background:{c['accent']};}}"
            f"QLabel#StudioToast{{background:{c['ok']};color:#FFFFFF;"
            f"border-radius:{l}px;padding:8px 24px;}}"
            f"QPushButton#StudioTab{{background:{c['tab']};color:{c['meta']};"
            f"border:1px solid transparent;border-radius:{s}px;padding:6px 8px;}}"
            f"QPushButton#StudioTab:checked{{background:{c['accent']};"
            f"color:#FFFFFF;border-color:{c['accent']};}}"
            f"QPushButton#StudioEpTab{{background:{c['tab']};color:{c['meta']};"
            f"border:1px solid {c['border']};border-radius:{s}px;padding:3px 10px;}}"
            f"QPushButton#StudioEpTab:checked{{background:{c['accent']};"
            f"color:#FFFFFF;border-color:{c['accent']};}}"
            f"QTableWidget#StudioTable{{background:{c['input']};"
            f"color:{c['text']};border:1px solid {c['border']};"
            f"border-radius:{s}px;gridline-color:{c['border']};}}"
            f"QPlainTextEdit#StudioDetail{{background:{c['input']};"
            f"color:{c['text']};border:1px solid {c['border']};"
            f"border-radius:{s}px;}}"
        )

    def _apply_styles(self):
        self.setStyleSheet(self._studio_qss(self._mode))

    # ── 顶栏 HUD ────────────────────────────────────────────────
    def _build_hud(self, root: QVBoxLayout):
        bar = QFrame(self)
        bar.setObjectName("StudioHud")
        bar.setFixedHeight(tokens.HUD_HEIGHT)
        h = QHBoxLayout(bar)
        h.setContentsMargins(16, 0, 16, 0)
        h.setSpacing(8)

        self.ep_back_btn = QPushButton("← 返回剧集库")
        self.ep_back_btn.setObjectName("Ghost")
        self.hud_widgets.append(self.ep_back_btn)
        h.addWidget(self.ep_back_btn)

        self.hud_title = QLabel(_HUD_TITLE)
        self.hud_title.setObjectName("H2")
        self.hud_widgets.append(self.hud_title)
        h.addWidget(self.hud_title)

        self.ep_scroll = QScrollArea()
        self.ep_scroll.setObjectName("StudioEpScroll")
        self.ep_scroll.setWidgetResizable(True)
        self.ep_scroll.setFixedHeight(tokens.HUD_HEIGHT - 6)
        self.ep_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.ep_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.ep_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.ep_tabs_host = QWidget()
        self.ep_tabs_host.setStyleSheet("background:transparent;")
        self.ep_tabs_l = QHBoxLayout(self.ep_tabs_host)
        self.ep_tabs_l.setContentsMargins(2, 0, 2, 0)
        self.ep_tabs_l.setSpacing(5)
        self.ep_scroll.setWidget(self.ep_tabs_host)
        self.hud_widgets.append(self.ep_scroll)
        h.addWidget(self.ep_scroll, 1)

        self.ep_prev_btn = QPushButton("‹")
        self.ep_prev_btn.setObjectName("Ghost")
        self.ep_prev_btn.setFixedWidth(24)
        self.ep_next_btn = QPushButton("›")
        self.ep_next_btn.setObjectName("Ghost")
        self.ep_next_btn.setFixedWidth(24)
        self.hud_widgets += [self.ep_prev_btn, self.ep_next_btn]
        h.addWidget(self.ep_prev_btn)
        h.addWidget(self.ep_next_btn)

        self.ep_add_btn = self._make_action_button("+ 新建一集")
        self.ep_settings_btn = QPushButton("⚙ 提示词")
        self.ep_settings_btn.setObjectName("Ghost")
        self._studio_action_by_label["⚙ 提示词"] = self.ep_settings_btn
        self.hud_widgets += [self.ep_add_btn, self.ep_settings_btn]
        h.addWidget(self.ep_add_btn)
        h.addWidget(self.ep_settings_btn)
        root.addWidget(bar)

    # ── 三栏工作区 ──────────────────────────────────────────────
    def _build_workspace(self, root: QVBoxLayout):
        split = QSplitter(Qt.Orientation.Horizontal, self)
        split.setObjectName("StudioWorkspace")
        split.setChildrenCollapsible(False)
        split.setHandleWidth(0)

        left = QWidget(self)
        left.setObjectName("StudioLeft")
        lv = QVBoxLayout(left)
        lv.setContentsMargins(12, 12, 8, 12)
        lv.setSpacing(10)
        self._build_left(lv)

        middle = QFrame(self)
        middle.setObjectName("StudioToggleBar")
        middle.setFixedWidth(tokens.WORKSPACE_SIZES[1])
        mv = QVBoxLayout(middle)
        mv.setContentsMargins(0, 0, 0, 0)
        mv.setSpacing(0)
        mv.addStretch(1)
        self.toggle_btn = QPushButton("‹")
        self.toggle_btn.setObjectName("Ghost")
        self.toggle_btn.setFixedWidth(tokens.WORKSPACE_SIZES[1])
        self.toggle_btn.setFixedHeight(48)
        self.toggle_btn.setToolTip("收起 / 展开左侧剧本区")
        mv.addWidget(self.toggle_btn)
        mv.addStretch(1)

        right = QWidget(self)
        right.setObjectName("StudioRight")
        rv = QVBoxLayout(right)
        rv.setContentsMargins(8, 12, 12, 12)
        rv.setSpacing(10)
        self._build_right(rv)

        split.addWidget(left)
        split.addWidget(middle)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 0)
        split.setStretchFactor(2, 1)
        split.setSizes([tokens.WORKSPACE_SIZES[0], tokens.WORKSPACE_SIZES[1], 900])
        self.workspace_split = split
        self.workspace_columns = [left, middle, right]
        root.addWidget(split, 1)

    # ── 左栏：剧本区 + 参数区 + 分组动作 ────────────────────────
    def _build_left(self, lv: QVBoxLayout):
        card = QFrame(self)
        card.setObjectName("StudioCard")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(14, 12, 14, 12)
        cv.setSpacing(8)
        title = QLabel("剧本区")
        title.setObjectName("H2")
        cv.addWidget(title)
        self.script_edit = QPlainTextEdit()
        self.script_edit.setPlaceholderText(
            "粘贴剧本、小说或转写台词；已是 ### 第N段 结构的分镜稿会被自动识别。")
        self.script_edit.setMinimumHeight(130)
        cv.addWidget(self.script_edit)

        imp = QHBoxLayout()
        self.script_import_txt = self._make_action_button("导入剧本")
        self.script_import_docx = self._make_action_button("导入 Word 剧本")
        self.script_clear_btn = self._make_action_button("清空剧本")
        for b in (self.script_import_txt, self.script_import_docx,
                  self.script_clear_btn):
            imp.addWidget(b)
        imp.addStretch(1)
        self.script_info = QLabel("0 字")
        self.script_info.setObjectName("Caption")
        imp.addWidget(self.script_info)
        cv.addLayout(imp)
        self.import_hint = QLabel(tokens.IMPORT_STORYBOARD_HINT)
        self.import_hint.setObjectName("Caption")
        self.import_hint.setWordWrap(True)
        cv.addWidget(self.import_hint)
        lv.addWidget(card)

        scroll = QScrollArea(self)
        scroll.setObjectName("StudioParamsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        hv = QVBoxLayout(holder)
        hv.setContentsMargins(0, 0, 6, 0)
        hv.setSpacing(10)
        self._build_params(hv)
        self._build_action_groups(hv)
        hv.addStretch(1)
        scroll.setWidget(holder)
        lv.addWidget(scroll, 1)

    def _build_params(self, hv: QVBoxLayout):
        # ① 文本大模型 / API Key（候选取 gm.ENGINE_SPECS）
        p = self._group("模型与 API Key")
        g = p.layout()
        self.ai_engine_box = QComboBox()
        for key, spec in gm.ENGINE_SPECS.items():
            if spec.kind != "api":
                continue
            self.ai_engine_box.addItem(spec.label, key)
        self.ai_engine_box.addItem(gm.custom_engine().label, gm.CUSTOM_KEY)
        g.addLayout(_field("文本大模型", self.ai_engine_box))
        self.ai_custom_box = QWidget()
        cb = QVBoxLayout(self.ai_custom_box)
        cb.setContentsMargins(0, 0, 0, 0)
        self.ai_base_edit = QLineEdit()
        self.ai_base_edit.setPlaceholderText("自定义接口根地址")
        self.ai_model_edit = QLineEdit()
        self.ai_model_edit.setPlaceholderText("接口文档里 model 那一栏")
        cb.addLayout(_field("接口地址", self.ai_base_edit))
        cb.addLayout(_field("模型名", self.ai_model_edit))
        self.ai_custom_box.setVisible(False)
        g.addWidget(self.ai_custom_box)
        self.ai_key_edit = QLineEdit()
        self.ai_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        g.addLayout(_field("接口 Key", self.ai_key_edit))
        row = QHBoxLayout()
        self.ai_save_btn = self._make_action_button("保存 Key")
        self.ai_test_btn = self._make_action_button("测试连接")
        row.addWidget(self.ai_save_btn)
        row.addWidget(self.ai_test_btn)
        self.ai_key_hint = QLabel("")
        self.ai_key_hint.setObjectName("Caption")
        row.addWidget(self.ai_key_hint, 1)
        g.addLayout(row)
        hv.addWidget(p)

        # ② 提示词方案两级下拉（候选取 drama_flow）
        p = self._group("提示词方案")
        g = p.layout()
        self.scheme_box = QComboBox()
        schemes = drama_flow.prompt_schemes_from_flow(self.engine._flow)
        for key, spec in schemes.items():
            self.scheme_box.addItem(str(spec.get("name") or key), key)
        g.addLayout(_field("方案", self.scheme_box))
        self.scheme_step_box = QComboBox()
        specs = drama_flow.prompt_specs_from_flow(self.engine._flow)
        for key, spec in specs.items():
            self.scheme_step_box.addItem(
                f"{spec.get('code') or ''} {spec.get('name') or key}".strip(), key)
        g.addLayout(_field("编辑步骤", self.scheme_step_box))
        self.scheme_hint_label = QLabel("")
        self.scheme_hint_label.setObjectName("Caption")
        self.scheme_hint_label.setWordWrap(True)
        g.addWidget(self.scheme_hint_label)
        hv.addWidget(p)

        # ③ 分镜参数（时长 / 段数 / 重试 / 产品 / 前后缀 / 五个勾选）
        p = self._group("分镜参数")
        g = p.layout()
        self.dur_box = QComboBox()
        for sec in dsc.SEGMENT_SECONDS:
            self.dur_box.addItem(f"{sec} 秒", sec)
        g.addLayout(_field("每段时长", self.dur_box))
        self.count_mode = QComboBox()
        self.count_mode.addItem("AI 自动匹配段数", 0)
        self.count_mode.addItem("指定段数", 1)
        crow = QHBoxLayout()
        crow.addLayout(_field("分段数量", self.count_mode))
        self.count_spin = QSpinBox()
        self.count_spin.setRange(1, 60)
        self.count_spin.setValue(6)
        self.count_spin.setFixedWidth(70)
        self.count_spin.setVisible(False)
        crow.addWidget(self.count_spin)
        g.addLayout(crow)
        self.retry_spin = QSpinBox()
        self.retry_spin.setRange(0, 3)
        self.retry_spin.setValue(1)
        g.addLayout(_field("失败重试", self.retry_spin))
        self.product_edit = QLineEdit()
        self.product_edit.setPlaceholderText("可选：要植入的产品 / 品牌名")
        g.addLayout(_field("产品替换", self.product_edit))
        self.prefix_edit = QLineEdit()
        self.prefix_edit.setPlaceholderText("可选：视频提示词前缀")
        self.suffix_edit = QLineEdit()
        self.suffix_edit.setPlaceholderText("可选：视频提示词后缀")
        g.addLayout(_field("提示词前缀", self.prefix_edit))
        g.addLayout(_field("提示词后缀", self.suffix_edit))
        checks = QGridLayout()
        self.cb_fix = QCheckBox("纠错")
        self.cb_polish = QCheckBox("洗稿")
        self.cb_product = QCheckBox("产品替换")
        self.cb_assets = QCheckBox("角色 / 场景 / 道具卡")
        self.cb_video = QCheckBox("英文视频提示词")
        for box in (self.cb_fix, self.cb_polish, self.cb_product,
                    self.cb_assets, self.cb_video):
            box.setChecked(True)
        checks.addWidget(self.cb_fix, 0, 0)
        checks.addWidget(self.cb_polish, 0, 1)
        checks.addWidget(self.cb_product, 0, 2)
        checks.addWidget(self.cb_assets, 1, 0, 1, 2)
        checks.addWidget(self.cb_video, 1, 2)
        g.addLayout(checks)
        self.script_est = QLabel("")
        self.script_est.setObjectName("Caption")
        self.script_est.setWordWrap(True)
        g.addWidget(self.script_est)
        hv.addWidget(p)

        # ④ 三套中转 base / model / key（与 DramaPage 同名同键）
        self._build_relay_params(hv, "生图中转", (
            ("img_base_edit", "接口地址"), ("img_model_box", "生图模型"),
            ("img_key_edit", "接口 Key"), ("img_size_box", "图片比例"),
            ("img_style_edit", "风格前缀")), "保存生图设置")
        self._build_relay_params(hv, "生视频中转", (
            ("vid_base_edit", "接口地址"), ("vid_model_box", "生视频模型"),
            ("vid_key_edit", "接口 Key"), ("vid_size_box", "视频比例"),
            ("vid_dur_box", "单段时长")), "保存生视频设置")
        self._build_relay_params(hv, "配音中转", (
            ("voice_base_edit", "接口地址"), ("voice_model_box", "配音模型"),
            ("voice_key_edit", "接口 Key"), ("voice_voice_box", "音色"),
            ("voice_speed_box", "语速")), "保存配音设置")

        # 中转页需要的辅助控件（都是 DramaPage 既有同名控件）
        aux = QFrame(self)
        aux.setVisible(False)
        av = QVBoxLayout(aux)
        self.img_force_box = QCheckBox("已出图的段也重跑")
        self.vid_audio_box = QCheckBox("让模型生成音频")
        self.vid_ff_box = QCheckBox("有首帧图时走图生视频")
        self.vid_ff_box.setChecked(True)
        self.vid_force_box = QCheckBox("已有视频的段也重跑")
        self.voice_force_box = QCheckBox("已有配音的段也重跑")
        self.img_hint = QLabel("")
        self.vid_hint = QLabel("")
        self.voice_hint = QLabel("")
        self.voice_cast_hint = QLabel("")
        self.img_ref_label = QLabel("")
        self.img_ref_clear_btn = QPushButton("清空资产参考")
        self.voice_cast_btn = self._make_action_button("角色音色")
        self.img_save_btn = self._action_by_label.get("保存生图设置")
        self.vid_save_btn = self._action_by_label.get("保存生视频设置")
        self.voice_save_btn = self._action_by_label.get("保存配音设置")
        for w in (self.img_force_box, self.vid_audio_box, self.vid_ff_box,
                  self.vid_force_box, self.voice_force_box, self.img_hint,
                  self.vid_hint, self.voice_hint, self.voice_cast_hint,
                  self.img_ref_label, self.img_ref_clear_btn):
            av.addWidget(w)
        hv.addWidget(aux)

    def _build_relay_params(self, hv, title, fields, save_label):
        p = self._group(title)
        g = p.layout()
        for attr, label in fields:
            if "model" in attr or attr in ("img_size_box", "vid_size_box",
                                           "vid_dur_box", "voice_voice_box",
                                           "voice_speed_box"):
                box = QComboBox()
                box.setEditable(attr in ("img_model_box", "vid_model_box",
                                        "voice_model_box", "img_size_box"))
                self._fill_choices(box, attr)
                setattr(self, attr, box)
                g.addLayout(_field(label, box))
            else:
                edit = QLineEdit()
                edit.setPlaceholderText("留空表示不配置")
                setattr(self, attr, edit)
                g.addLayout(_field(label, edit))
        g.addWidget(self._make_action_button(save_label))
        hv.addWidget(p)

    @staticmethod
    def _fill_choices(box: QComboBox, attr: str):
        """候选取工程既有常量，绝不复刻第三方专用模型名。"""
        if attr == "img_model_box":
            box.addItems(_IMAGE_MODELS)
        elif attr == "vid_model_box":
            box.addItems(_VIDEO_MODELS)
        elif attr == "voice_model_box":
            box.addItems(dvoc.MODELS)
        elif attr == "img_size_box":
            for lab, size in _IMAGE_RATIOS:
                box.addItem(f"{lab} · {size}", size)
        elif attr == "vid_size_box":
            for lab, size in dvid.SIZE_PRESETS:
                box.addItem(f"{lab} · {size}", size)
        elif attr == "vid_dur_box":
            for sec in dvid.DURATIONS:
                box.addItem(f"{sec} 秒", sec)
        elif attr == "voice_voice_box":
            for lab, voice in dvoc.VOICES:
                box.addItem(lab, voice)
        elif attr == "voice_speed_box":
            for lab, speed in dvoc.SPEEDS:
                box.addItem(lab, speed)

    def _group(self, title: str) -> QFrame:
        p = QFrame(self)
        p.setObjectName("StudioGroup")
        v = QVBoxLayout(p)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(7)
        lab = QLabel(title)
        lab.setObjectName("H2")
        v.addWidget(lab)
        return p

    def _make_action_button(self, label: str) -> QPushButton:
        b = QPushButton(label)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        if label not in self._action_by_label:
            self._action_by_label[label] = b
        return b

    def _build_action_groups(self, hv: QVBoxLayout):
        action_labels = {l for l, _m, _a, _g in tokens.ACTIONS}
        groups: dict[str, list] = {}
        for label, _m, _a, group in tokens.ACTIONS:
            groups.setdefault(group, []).append(label)
        for label, _m, group, _note in tokens.STUDIO_ACTIONS:
            groups.setdefault(group, []).append(label)
        for group, labels in groups.items():
            p = self._group(group)
            g = QGridLayout()
            g.setHorizontalSpacing(6)
            g.setVerticalSpacing(6)
            for i, label in enumerate(labels):
                if label in self._action_by_label:
                    b = self._action_by_label[label]
                elif label in self._studio_action_by_label:
                    b = self._studio_action_by_label[label]
                else:
                    b = QPushButton(label)
                    b.setCursor(Qt.CursorShape.PointingHandCursor)
                    if label in action_labels:
                        self._action_by_label[label] = b
                    else:
                        self._studio_action_by_label[label] = b
                g.addWidget(b, i // 3, i % 3)
            p.layout().addLayout(g)
            if group == "流程配置":
                self._build_flow_feedback(p.layout())
            hv.addWidget(p)

    def _build_flow_feedback(self, group_layout):
        """窗口「流程配置」分组下的同名可见控件。

        DramaPage 的 _refresh_flow_status / _sync_flow_remote / _reset_flow
        原来只改 headless 引擎里看不见的 flow_* 控件，用户点「刷新流程状态」
        会判为没反应。这里按同名同类型补齐后，bridge_engine 自动把这些属性
        覆盖到引擎上，反馈直接上屏；不复制任何业务方法。
        """
        self.flow_status_label = QLabel("")
        self.flow_status_label.setObjectName("Caption")
        self.flow_status_label.setWordWrap(True)
        group_layout.addWidget(self.flow_status_label)
        self.flow_counts_label = QLabel("")
        self.flow_counts_label.setObjectName("Caption")
        self.flow_counts_label.setWordWrap(True)
        group_layout.addWidget(self.flow_counts_label)
        self.flow_remote_box = QCheckBox("允许从更新源同步流程配置")
        self.flow_remote_box.setToolTip(
            "默认关闭；只有打开后点「立即同步」才会向更新源同源目录发一次 GET")
        group_layout.addWidget(self.flow_remote_box)
        frow = QHBoxLayout()
        self.flow_sync_btn = QPushButton("立即同步")
        self.flow_sync_btn.setObjectName("Ghost")
        self.flow_reset_btn = QPushButton("恢复默认")
        frow.addWidget(self.flow_sync_btn)
        frow.addWidget(self.flow_reset_btn)
        frow.addStretch(1)
        group_layout.addLayout(frow)

    # ── 右栏：9 out-tab ─────────────────────────────────────────
    def _build_right(self, rv: QVBoxLayout):
        bar = QFrame(self)
        bar.setObjectName("StudioOutTabs")
        h = QGridLayout(bar)
        h.setContentsMargins(6, 6, 6, 6)
        h.setSpacing(6)
        for i, (key, name, _hint) in enumerate(tokens.OUT_TABS):
            b = QPushButton(name)
            b.setObjectName("StudioTab")
            b.setCheckable(True)
            b.setChecked(key == "storyboard")
            b.setProperty("studio_tab_key", key)
            h.addWidget(b, i // 5, i % 5)
            self.out_tab_buttons.append(b)
        rv.addWidget(bar)

        self.out_stack = QStackedWidget(self)
        for key, _name, hint in tokens.OUT_TABS:
            pane = QWidget(self.out_stack)
            v = QVBoxLayout(pane)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(8)
            empty = QLabel(hint)
            empty.setObjectName("Caption")
            empty.setWordWrap(True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            v.addWidget(empty)
            table = self._make_table(key)
            v.addWidget(table, 1)
            detail = QPlainTextEdit()
            detail.setObjectName("StudioDetail")
            detail.setReadOnly(True)
            detail.setMinimumHeight(90)
            detail.setPlaceholderText("选中一行，这里显示完整内容。")
            v.addWidget(detail)
            if key == "storyboard":
                # 分镜页用与 DramaPage 同名的表格 / 详情控件，桥接后自动回填。
                v.removeWidget(table)
                table.setParent(None)
                v.removeWidget(detail)
                detail.setParent(None)
                self.seg_table = self._make_table("storyboard", 5,
                                                  ("段落", "视频生成提示词", "角色",
                                                   "场景", "道具"))
                self.seg_table.setMinimumHeight(240)
                self.seg_detail = QPlainTextEdit()
                self.seg_detail.setObjectName("StudioDetail")
                self.seg_detail.setReadOnly(True)
                self.seg_assets_info = QLabel("还没有生成过分镜")
                self.seg_assets_info.setObjectName("Caption")
                self.seg_assets_info.setWordWrap(True)
                v.insertWidget(1, self.seg_table, 1)
                v.insertWidget(2, self.seg_assets_info)
                v.insertWidget(3, self.seg_detail)
                self.out_tables[key] = self.seg_table
                self.out_details[key] = self.seg_detail
                self.out_empty[key] = empty
            elif key == "gallery":
                self.assets_host = QWidget(pane)
                self.assets_host_l = QVBoxLayout(self.assets_host)
                self.assets_host_l.setContentsMargins(0, 0, 0, 0)
                v.insertWidget(2, self.assets_host, 1)
                self.gallery_list = QListWidget()
                self.gallery_list.setObjectName("StudioTable")
                v.insertWidget(3, self.gallery_list)
                self.out_tables[key] = table
                self.out_details[key] = detail
                self.out_empty[key] = empty
            else:
                self.out_tables[key] = table
                self.out_details[key] = detail
                self.out_empty[key] = empty
            self.out_panes[key] = pane
            self.out_stack.addWidget(pane)
        rv.addWidget(self.out_stack, 1)

    @staticmethod
    def _make_table(key: str, cols: int = 3,
                    headers=("项目", "内容", "来源")) -> QTableWidget:
        t = QTableWidget(0, cols)
        t.setObjectName("StudioTable")
        t.setHorizontalHeaderLabels(headers)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents)
        t.horizontalHeader().setStretchLastSection(True)
        t.setSizePolicy(QSizePolicy.Policy.Expanding,
                        QSizePolicy.Policy.Expanding)
        return t

    # ── 底部：状态点 / 进度 / 队列 / 日志 / toast ───────────────
    def _build_footer(self, root: QVBoxLayout):
        foot = QFrame(self)
        foot.setObjectName("StudioFooter")
        fv = QVBoxLayout(foot)
        fv.setContentsMargins(16, 8, 16, 10)
        fv.setSpacing(6)

        top = QHBoxLayout()
        self.status_dot = QLabel("")
        self.status_dot.setObjectName("StudioDot")
        self.status_dot.setFixedSize(10, 10)
        top.addWidget(self.status_dot)
        self.studio_status = StatusLine("在「剧本区」粘贴剧本即可开始。")
        top.addWidget(self.studio_status, 1)
        self.studio_work_status = QLabel("待运行")
        self.studio_work_status.setObjectName("StudioMeta")
        self.studio_work_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self.studio_work_status)
        self.queue_label = QLabel("队列 0 / 0")
        self.queue_label.setObjectName("StudioMeta")
        top.addWidget(self.queue_label)
        fv.addLayout(top)

        self.studio_progress = FlowProgressBar()
        self.studio_progress.setRange(0, 100)
        self.studio_progress.setValue(0)
        self.studio_progress.setTextVisible(True)
        fv.addWidget(self.studio_progress)

        self.studio_log = log_panel()
        self.studio_log.setMinimumHeight(90)
        self.studio_log.setMaximumHeight(150)
        fv.addWidget(self.studio_log)
        root.addWidget(foot)

        self.toast = QLabel("", self)
        self.toast.setObjectName("StudioToast")
        self.toast.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.toast.setVisible(False)
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.setInterval(2600)
        connect_guarded(self._toast_timer.timeout,
                        lambda *_: self.toast.setVisible(False),
                        label="收起提示")
        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(600)
        self._pulse_on = False
        connect_guarded(self._pulse_timer.timeout,
                        lambda *_: self._pulse_tick(), label="状态呼吸")
        self._set_status_state("active")

    def _set_status_state(self, state: str):
        """status-dot：绿 active / 蓝 working + 呼吸（不用图形效果，零 teardown 风险）。"""
        self._status_state = state
        working = state == "working"
        self.status_dot.setObjectName("StudioDotWorking" if working else "StudioDot")
        if working:
            if not self._pulse_timer.isActive():
                self._pulse_timer.start()
        else:
            self._pulse_timer.stop()
        self.status_dot.setStyleSheet("")
        self.status_dot.style().unpolish(self.status_dot)
        self.status_dot.style().polish(self.status_dot)

    def _pulse_tick(self):
        c = tokens.COLORS["dark" if self._mode == "dark" else "light"]
        self._pulse_on = not self._pulse_on
        self.status_dot.setStyleSheet(
            "border-radius:5px;background:%s;" %
            (c["accent"] if self._pulse_on else c["tab"]))

    def _show_toast(self, text: str):
        self.toast.setText(str(text))
        self.toast.adjustSize()
        self.toast.move(max(0, (self.width() - self.toast.width()) // 2), 46)
        self.toast.setVisible(True)
        self.toast.raise_()
        self._toast_timer.start()

    # ── 桥接后的设置回填与接线 ──────────────────────────────────
    def _load_settings_into_controls(self):
        """调引擎既有的只读加载方法，把 ctx.settings 灌进新窗口控件。"""
        # 桥接后 engine.flow_remote_box 就是本窗口控件；与引擎构造期同样的
        # 取值口径先对齐一次，接线在 _wire_actions 之后，不会误触发回调。
        try:
            self.flow_remote_box.setChecked(
                self.ctx.settings.get(drama_flow.REMOTE_ENABLED_KEY) is True)
        except Exception:                                      # noqa: BLE001
            pass
        for name in ("_load_image_settings", "_load_video_settings",
                     "_load_voice_settings", "_load_scheme",
                     "_refresh_ai_key_edit", "_on_count_mode",
                     "_update_script_est", "_refresh_asset_ref_hint",
                     "_refresh_cast_hint", "_refresh_flow_status"):
            try:
                getattr(self.engine, name)()
            except Exception as exc:                           # noqa: BLE001
                append_log_safe(self.studio_log, f"[工作台] 载入 {name} 跳过：{exc}")
        try:
            self.engine._set_work_status("待运行", "idle")
        except Exception:                                      # noqa: BLE001
            pass

    def _wire_actions(self):
        on_err = lambda msg: self.engine._report_error(msg)   # noqa: E731
        panel_slots = {l: name for l, name, _m, _why in tokens.PANEL_WIRING}
        for label, method, arg, _group in tokens.ACTIONS:
            btn = self._action_by_label.get(label)
            if btn is None:
                continue
            if label in panel_slots:
                # 面板 / 反馈由窗口层补齐，槽内部仍调 panel 映射里的引擎真方法。
                connect_studio(btn, self, panel_slots[label], label=label)
            else:
                connect_action(btn, self.engine, method, arg, label=label)
            self.action_buttons.append(btn)
        imp_btn = self._action_by_label.get("导入分镜")
        if imp_btn is not None:
            imp_btn.setToolTip(tokens.IMPORT_STORYBOARD_HINT)

        # 「流程配置」分组补的可见控件：接线一律 connect_guarded，
        # 槽直接调引擎既有方法，不在这里复制业务流程。
        connect_guarded(self.flow_remote_box.toggled,
                        lambda *_a: self.engine._set_flow_remote(
                            self.flow_remote_box.isChecked()),
                        on_error=on_err, label="流程配置同步开关")
        connect_guarded(self.flow_sync_btn.clicked,
                        lambda *_a: self.engine._sync_flow_remote(),
                        on_error=on_err, label="立即同步流程配置")
        connect_guarded(self.flow_reset_btn.clicked,
                        lambda *_a: self.engine._reset_flow(),
                        on_error=on_err, label="恢复默认流程配置")
        self.action_buttons += [self.flow_remote_box, self.flow_sync_btn,
                                self.flow_reset_btn]
        for label, name, _group, _note in tokens.STUDIO_ACTIONS:
            btn = self._studio_action_by_label.get(label)
            if btn is None:
                continue
            connect_studio(btn, self, name, label=label)
            self.action_buttons.append(btn)

        # 顶栏集 tab 与折叠条
        connect_studio(self.ep_back_btn, self, "_studio_episodes", label="返回剧集库")
        self.action_buttons.append(self.ep_back_btn)
        for b, delta in ((self.ep_prev_btn, -1), (self.ep_next_btn, 1)):
            connect_guarded(b.clicked, lambda *_a, d=delta: self._scroll_ep_tabs(d),
                            on_error=on_err, label="翻动集标签")
            self.action_buttons.append(b)
        connect_guarded(self.toggle_btn.clicked,
                        lambda *_: self._toggle_left(), on_error=on_err,
                        label="折叠剧本区")
        self.action_buttons.append(self.toggle_btn)

        # out-tab 与参数联动：一律 connect_guarded
        for b in self.out_tab_buttons:
            connect_guarded(b.clicked,
                            lambda *_a, k=b.property("studio_tab_key"):
                            self._select_out_tab(k),
                            on_error=on_err, label="切换输出视图")
        connect_guarded(self.ai_engine_box.currentIndexChanged,
                        lambda *_: self.engine._refresh_ai_key_edit(),
                        on_error=on_err, label="切换文本引擎")
        connect_guarded(self.scheme_box.currentIndexChanged,
                        self.engine._on_scheme_changed,
                        on_error=on_err, label="切换提示词方案")
        connect_guarded(self.script_edit.textChanged,
                        self.engine._update_script_est,
                        on_error=on_err, label="剧本字数预估")
        connect_guarded(self.dur_box.currentIndexChanged,
                        self.engine._update_script_est,
                        on_error=on_err, label="时长预估")
        connect_guarded(self.count_spin.valueChanged,
                        self.engine._update_script_est,
                        on_error=on_err, label="段数预估")
        connect_guarded(self.count_mode.currentIndexChanged,
                        self.engine._on_count_mode,
                        on_error=on_err, label="分段模式")
        connect_guarded(self.seg_table.itemSelectionChanged,
                        self.engine._show_segment_detail,
                        on_error=on_err, label="查看分镜详情")
        for key, table in self.out_tables.items():
            if key == "storyboard":
                continue
            connect_guarded(table.itemSelectionChanged,
                            lambda *_a, k=key: self._show_out_detail(k),
                            on_error=on_err, label="查看输出行")
        connect_guarded(self.img_ref_clear_btn.clicked,
                        lambda *_: self.engine.apply_asset_refs([]),
                        on_error=on_err, label="清空资产参考")
        self.action_buttons.append(self.img_ref_clear_btn)

    # ── 集 tab（真实项目 / 集列表驱动）──────────────────────────
    def _refresh_episode_tabs(self):
        projects = list(getattr(self.engine, "_projects", []) or [])
        episodes = list(getattr(self.engine, "_episodes", []) or [])
        while self.ep_tabs_l.count():
            item = self.ep_tabs_l.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        self._ep_tab_buttons = []
        title = _HUD_TITLE
        if projects:
            title = str(projects[0].get("name") or _HUD_TITLE)
        self.hud_title.setText(title)

        if not episodes and not projects:
            empty = QLabel(tokens.NO_EPISODES_TEXT)
            empty.setObjectName("StudioMeta")
            hint = QLabel(tokens.NO_EPISODES_HINT)
            hint.setObjectName("Caption")
            self.ep_tabs_l.addWidget(empty)
            self.ep_tabs_l.addWidget(hint)
            refresh = QPushButton("刷新剧集")
            refresh.setObjectName("Ghost")
            connect_action(refresh, self.engine, "_refresh_projects",
                           label="刷新剧集")
            self.ep_tabs_l.addWidget(refresh)
            self.action_buttons.append(refresh)
            self.ep_tabs_l.addStretch(1)
            return

        rows = episodes or [{"name": str(p.get("name") or "未命名"),
                             "episode_number": ""} for p in projects]
        for i, ep in enumerate(rows):
            name = str(ep.get("name") or f"第 {i + 1} 集")
            key = f"{i}:{name}"
            if key in self._ep_closed:
                continue
            b = QPushButton(name + "  ✕")
            b.setObjectName("StudioEpTab")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setToolTip("点标签切换；✕ 只从窗口标签栏移除，不删本机项目")
            connect_guarded(b.clicked,
                            lambda *_a, k=key, btn=b: self._close_ep_tab(k, btn),
                            on_error=lambda msg: self.engine._report_error(msg),
                            label="关闭集标签")
            self.ep_tabs_l.addWidget(b)
            self._ep_tab_buttons.append(b)
            self.action_buttons.append(b)
        self.ep_tabs_l.addStretch(1)

    def _close_ep_tab(self, key: str, btn: QPushButton):
        """✕ 只关标签（本地 UI 状态），不动本机项目 / 集数据。"""
        self._ep_closed.add(key)
        btn.setParent(None)
        if btn in self._ep_tab_buttons:
            self._ep_tab_buttons.remove(btn)
        self._show_toast("已从标签栏移除，本机剧集项目未删除")

    def _scroll_ep_tabs(self, delta: int):
        bar = self.ep_scroll.horizontalScrollBar()
        bar.setValue(bar.value() + delta * 120)

    def _studio_episodes(self):
        self._ep_closed.clear()
        self._refresh_episode_tabs()
        n = len(self._ep_tab_buttons)
        self._show_toast(f"剧集库：{n} 个集标签" if n else tokens.NO_EPISODES_TEXT)

    def _toggle_left(self):
        left = self.workspace_columns[0]
        hidden = left.isVisible()
        left.setVisible(not hidden)
        self.toggle_btn.setText("›" if hidden else "‹")
        self.workspace_split.setSizes(
            [0 if hidden else tokens.WORKSPACE_SIZES[0],
             tokens.WORKSPACE_SIZES[1], 900])

    # ── 9 out-tab 内容回填（全部来自 DramaPage 真实结果）────────
    def _select_out_tab(self, key: str):
        if key not in self.out_panes:
            return
        self.out_stack.setCurrentWidget(self.out_panes[key])
        for b in self.out_tab_buttons:
            b.setChecked(b.property("studio_tab_key") == key)
        self.refresh_outputs()

    def _show_out_detail(self, key: str):
        t = self.out_tables.get(key)
        d = self.out_details.get(key)
        if t is None or d is None or t.currentRow() < 0:
            return
        bits = []
        for c in range(t.columnCount()):
            it = t.item(t.currentRow(), c)
            if it is not None and it.text().strip():
                bits.append(f"{t.horizontalHeaderItem(c).text()}：{it.text()}")
        d.setPlainText("\n\n".join(bits))

    @staticmethod
    def _fill_table(t: QTableWidget, rows, headers=("项目", "内容", "来源")):
        t.setColumnCount(len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.setRowCount(0)
        for row in rows:
            n = t.rowCount()
            t.insertRow(n)
            for c, text in enumerate(row):
                t.setItem(n, c, QTableWidgetItem(str(text or "")))

    def refresh_outputs(self):
        """用 _script_result 的字段 / to_rows() / 资产快照填只读页，无数据显空态。"""
        result = getattr(self.engine, "_script_result", None)
        segs = list(getattr(result, "segments", []) or []) if result else []
        rows = result.to_rows() if (result and segs) else []
        made = [str(dimg.segment_image_path(i + 1))
                for i in range(len(segs))
                if dimg.segment_image_path(i + 1).is_file()]

        data: dict[str, list] = {
            "rewrite": [("S02 洗稿", "有内容" if getattr(result, "polished_text", "")
                         else "", "polished_text")],
            "product": [("S03 植入报告", getattr(result, "product_report", ""),
                         "product_report")],
            "shot_opt": [(f"第{s.index}段", s.video_prompt or s.video_error,
                          "video_prompt") for s in segs],
            "chars": self._asset_rows(result, "角色"),
            "scenes": self._asset_rows(result, "场景"),
            "props": self._asset_rows(result, "道具"),
            "gallery": [("分镜图", p, "本机产物") for p in made],
            "overview": [(r["段落"], r["角色"], r["场景"], r["道具"])
                         for r in rows],
        }
        heads = {
            "overview": ("段落", "角色", "场景", "道具"),
            "shot_opt": ("段落", "最终视频提示词", "来源"),
            "gallery": ("类型", "路径", "来源"),
        }
        for key, _name, hint in tokens.OUT_TABS:
            if key == "storyboard":
                has = bool(segs)
                if has:
                    self.engine._fill_seg_table(result)
                self.out_empty[key].setText("" if has else hint)
                self.out_empty[key].setVisible(not has)
                self.out_tables[key].setVisible(has)
                self.seg_assets_info.setVisible(has)
                continue
            content = [r for r in data.get(key, []) if any(str(x) for x in r)]
            t = self.out_tables[key]
            self._fill_table(t, content, heads.get(key, ("项目", "内容", "来源")))
            has = bool(content)
            self.out_empty[key].setText("" if has else hint)
            self.out_empty[key].setVisible(not has)
            t.setVisible(has)
            if key == "gallery":
                self.gallery_list.clear()
                for p in made:
                    self.gallery_list.addItem(p)
        # 队列计数：完成段 / 总段
        self.queue_label.setText(f"队列 {len(made)} / {len(segs)}")
        self._set_status_state("working" if getattr(self.engine, "_script_busy", False)
                               else "active")

    @staticmethod
    def _asset_rows(result, kind: str) -> list:
        """资产快照优先，退化到每段 segments 的 tag 聚合（都是真实结果字段）。"""
        a = getattr(result, "assets", {}) or {}
        items = a.get(kind) or []
        rows = []
        for x in items:
            if isinstance(x, dict):
                rows.append((str(x.get("名称", "")),
                             str(x.get("特征", "") or x.get("设定", "")),
                             "assets 快照"))
        if not rows:
            attr = {"角色": "characters", "场景": "scenes", "道具": "props"}[kind]
            seen = []
            for s in getattr(result, "segments", []) or []:
                for name in getattr(s, attr, []) or []:
                    if name not in seen:
                        seen.append(name)
            rows = [(n, "", "segments") for n in seen]
        return rows

    # ── 窗口层组合动作（内部仍调引擎真实方法 / 既有视图）────────
    def _studio_extract_assets(self):
        """一键提取角色场景道具：勾上 cb_assets 后走 _run_script(do_assets) 同路径。"""
        self.cb_assets.setChecked(True)
        self.engine._run_script()

    def _studio_overview(self):
        result = getattr(self.engine, "_script_result", None)
        if result is None or not getattr(result, "segments", None):
            self._show_toast("请先生成一版分镜，再生成剧本总览")
            return
        self.engine._fill_seg_table(result)
        self.refresh_outputs()
        self._select_out_tab("overview")
        self._show_toast(f"剧本总览：{len(result.segments)} 段")

    def _studio_assets(self):
        view = getattr(self.engine, "assets_view", None)
        if view is not None and view.parent() is not self.assets_host:
            self.assets_host_l.addWidget(view)
            view.setVisible(True)
        self._select_out_tab("gallery")
        self._show_toast("资产库已展开（既有资产视图）")

    def _studio_settings(self):
        focus = self.scheme_step_box.currentData() or "fix"
        if self._settings_dialog is None:
            self._settings_dialog = StudioSettingsDialog(
                self, self.ctx, flow=getattr(self.engine, "_flow", None),
                focus=focus, on_saved=self._on_settings_saved)
        else:
            self._settings_dialog.deleteLater()
            self._settings_dialog = StudioSettingsDialog(
                self, self.ctx, flow=getattr(self.engine, "_flow", None),
                focus=focus, on_saved=self._on_settings_saved)
        self._settings_dialog.show()

    def _on_settings_saved(self):
        self._load_settings_into_controls()
        self._show_toast("配置已保存，参数区已同步")

    # ── 流程配置反馈 / 一键全流程双栏面板 ────────────────────────
    def _studio_refresh_flow_status(self):
        """「刷新流程状态」：引擎真方法 + 三处可见反馈，杜绝「点了没反应」。"""
        self.engine._refresh_flow_status()
        head = (self.flow_status_label.text().strip().splitlines() or [""])[0]
        text = f"流程状态已刷新：{head[:60]}"
        self.studio_status.setText(text)
        append_log_safe(self.studio_log, f"[流程配置] {text}")
        self._show_toast("流程状态已刷新")

    def _studio_auto_flow(self):
        """「一键全流程」→ 晨星双栏面板 → 引擎既有 _run_auto_flow 真实路径。"""
        dlg = StudioAutoFlowDialog(self)
        try:
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            extras = dlg.extras()
        finally:
            dlg.deleteLater()
        # _run_auto_flow 内部只认模块级 _AutoFlowDialog 工厂；在**本次同步调用**
        # 的作用域内换成已确认面板的结果对象，finally 立即还原。不重写流程编排、
        # 不复制第三方模型名 / 接口地址、不引入新配置键。
        from gui_qt.pages import drama_page as dp
        original = dp._AutoFlowDialog
        dp._AutoFlowDialog = lambda *_a: _AutoFlowPanelResult(extras)
        try:
            self.engine._run_auto_flow()
        finally:
            dp._AutoFlowDialog = original

    # ── 关闭：不做全局事件过滤器 / 不留跨生命周期回调 ──────────
    def closeEvent(self, e):                                  # noqa: N802
        self._pulse_timer.stop()
        self._toast_timer.stop()
        super().closeEvent(e)


class StudioAutoFlowDialog(QDialog):
    """一键全流程的晨星式双栏配置面板（窗口层，只做配置，不新写业务逻辑）。

    对标 index.html:509 `.cx-pipe-body grid 1fr 1fr`：
      · 左 .cx-pipe-row：基础步骤固定，3 个可选步骤取
        `_AutoFlowDialog.extras` 的既有语义（video / voice / clip）；
      · 右 .cx-pipe-field：镜像工作台既有控件（dur_box / retry_spin /
        prefix_edit / suffix_edit），不引入任何新配置键。
    点「开始」把右栏写回工作台控件后 accept()，`extras()` 交给引擎既有的
    `_run_auto_flow()` 消费，参数联动与流程编排全走工程原有回调。
    """

    def __init__(self, studio):
        super().__init__(studio)
        self.studio = studio
        self.setObjectName("SubWindow")
        self.setWindowTitle("一键全流程 · 步骤与参数")
        self.resize(760, 460)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(10)
        tip = QLabel("基础步骤总会跑：分镜 → 出图 → 宫格 → 导出。"
                     "左栏勾选继续往下跑的步骤，右栏参数直接改工作台的既有控件。")
        tip.setObjectName("Caption")
        tip.setWordWrap(True)
        root.addWidget(tip)

        body = QGridLayout()
        body.setHorizontalSpacing(14)
        body.setColumnStretch(0, 1)
        body.setColumnStretch(1, 1)
        self.step_column = QFrame(self)
        self.step_column.setObjectName("StudioGroup")
        self.field_column = QFrame(self)
        self.field_column.setObjectName("StudioGroup")
        sl = QVBoxLayout(self.step_column)
        fl = QVBoxLayout(self.field_column)
        sl.setSpacing(7)
        fl.setSpacing(7)
        head_l = QLabel("步骤（左栏）")
        head_l.setObjectName("H2")
        head_r = QLabel("参数（右栏）")
        head_r.setObjectName("H2")
        sl.addWidget(head_l)
        fl.addWidget(head_r)
        body.addWidget(self.step_column, 0, 0)
        body.addWidget(self.field_column, 0, 1)
        root.addLayout(body, 1)

        for name in tokens.AUTO_FLOW_BASE_STEPS:
            fixed = QCheckBox(name + "（基础步骤）")
            fixed.setChecked(True)
            fixed.setEnabled(False)
            sl.addWidget(fixed)
        self.step_boxes: dict[str, QCheckBox] = {}
        for key, text in tokens.AUTO_FLOW_EXTRAS:
            box = QCheckBox(text)
            box.setToolTip("与「一键全流程」既有可选步骤同语义")
            self.step_boxes[key] = box
            sl.addWidget(box)
        sl.addStretch(1)
        connect_guarded(self.step_boxes["clip"].toggled,
                        lambda *_a: self.step_boxes["video"].setChecked(True)
                        if self.step_boxes["clip"].isChecked() else None,
                        label="合成步骤联动")

        self.sec_box = QComboBox()
        for i in range(studio.dur_box.count()):
            self.sec_box.addItem(studio.dur_box.itemText(i),
                                 studio.dur_box.itemData(i))
        idx = self.sec_box.findData(studio.dur_box.currentData())
        self.sec_box.setCurrentIndex(idx if idx >= 0 else 0)
        fl.addLayout(_field("每段时长", self.sec_box))
        self.retry_spin = QSpinBox()
        self.retry_spin.setRange(0, 3)
        self.retry_spin.setValue(studio.retry_spin.value())
        fl.addLayout(_field("失败重试", self.retry_spin))
        self.field_prefix_edit = QLineEdit(studio.prefix_edit.text())
        self.field_prefix_edit.setPlaceholderText("可选：视频提示词前缀")
        self.field_suffix_edit = QLineEdit(studio.suffix_edit.text())
        self.field_suffix_edit.setPlaceholderText("可选：视频提示词后缀")
        fl.addLayout(_field("提示词前缀", self.field_prefix_edit))
        fl.addLayout(_field("提示词后缀", self.field_suffix_edit))
        note = QLabel("右侧改动随「开始」写回工作台参数区，"
                      "由工作台既有的参数联动回调生效；不另存配置。")
        note.setObjectName("Caption")
        note.setWordWrap(True)
        fl.addWidget(note)
        fl.addStretch(1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("Ghost")
        connect_guarded(cancel.clicked, lambda *_a: self.reject(),
                        label="取消一键全流程")
        btns.addWidget(cancel)
        ok = QPushButton("开始")
        ok.setObjectName("Primary")
        ok.setDefault(True)
        connect_guarded(ok.clicked, lambda *_a: self._on_start(),
                        label="开始一键全流程")
        btns.addWidget(ok)
        root.addLayout(btns)

    def _on_start(self):
        self.apply_params()
        self.accept()

    def apply_params(self):
        """把右栏镜像值写回工作台既有控件（触发原有参数联动回调）。"""
        idx = self.studio.dur_box.findData(self.sec_box.currentData())
        if idx >= 0:
            self.studio.dur_box.setCurrentIndex(idx)
        self.studio.retry_spin.setValue(self.retry_spin.value())
        self.studio.prefix_edit.setText(self.field_prefix_edit.text())
        self.studio.suffix_edit.setText(self.field_suffix_edit.text())

    def extras(self) -> dict:
        """与 _AutoFlowDialog.extras() 完全同形，供引擎真实流程消费。"""
        return {key: box.isChecked() for key, box in self.step_boxes.items()}


class _AutoFlowPanelResult:
    """把已确认双栏面板的 extras 喂给 engine 既有 _run_auto_flow 的最小适配。"""

    def __init__(self, extras):
        self._extras = dict(extras)

    def exec(self):
        return QDialog.DialogCode.Accepted

    def extras(self) -> dict:
        return dict(self._extras)


def append_log_safe(te, text: str) -> None:
    """载入设置失败时给一行说明；不抛异常、不打断构造。"""
    if te is not None:
        te.appendPlainText(str(text))
