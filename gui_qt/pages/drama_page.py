"""短剧成片页（PySide6）：把一部剧丢进去，出一面墙能直接发的竖屏成片。

★ 为什么剪辑引擎是「按需下载」而不是随包
-------------------------------------------
剪辑组件实测 590MB 量级（ML 服务 252MB + 内置 ffmpeg 194MB + 语音模型 145MB）。主包
44MB，直接塞进去体积变十几倍，而绝大多数客户用不到短剧剪辑。
所以主包不动，客户第一次打开本页才下载（drama_bundle）。

★ 线程模型（这页的长任务特别多，别在主线程干）
-----------------------------------------------
  · 下载/解压/分析/导出 一律走 Worker（QThread）；
  · 剪辑服务进程推来的进度与日志，发生在 IPC 读线程上，
    不能直接碰控件 —— 统一经 _Signals 转成 Qt 信号，由 Qt 排队回主线程。
    PySide6 的 Signal.emit 跨线程是安全的，会自动排队到接收者所在线程。
  · 所有槽一律 connect_guarded 接（项目铁律：槽里抛异常 = 打包后静默卡死）。

★ 长任务节奏（与服务端对齐，别自创）
-------------------------------------
  提交 → 拿 job_id → 轮询 jobs.get 到终态。终态是 done/failed/cancelled。
  中途的进度由服务端主动推 progress.update，不是我们猜的。
"""
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from string import Template

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox,
                               QComboBox, QDialog, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel,
                               QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPlainTextEdit, QPushButton,
                               QScrollArea, QSizePolicy, QSpinBox,
                               QSplitter, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ._base import (StatusLine, Worker, append_log, connect_guarded, form_row,
                    guide_banner, log_panel, page_title, require_feature,
                    row_widget, vertical_card)
from .drama_assets_view import DramaAssetsView
from .drama_remake_view import DramaRemakeView
from .drama_reverse_view import DramaReverseView

# ★ 进度条必须用项目统一的 FlowProgressBar：它自带百分比、走到一半不会变细、
#   进度也绝不倒退。发版自检会扫 gui_qt 下的 QProgressBar 残留，
#   残留一处就中止发版 —— 别图省事 new 一个原生的。
from gui_qt.widgets.kit import DisclosurePanel, Segmented
from gui_qt.widgets.progress import FlowProgressBar

from justoneapi_collector import branding
from justoneapi_collector import drama_batch as dbatch
from justoneapi_collector import drama_bundle, drama_bridge
from justoneapi_collector import drama_finish as dfin
from justoneapi_collector import drama_flow
from justoneapi_collector import drama_image as dimg
from justoneapi_collector import drama_net
from justoneapi_collector import drama_script as dsc
from justoneapi_collector import drama_video as dvid
from justoneapi_collector import drama_voice as dvoc
from justoneapi_collector import geo_monitor as gm
from justoneapi_collector.drama_bridge import DramaBridge, DramaBridgeError

# 组件包下载源（与流量捕手共用 COS 桶）
BUNDLE_URL = ("https://liuliangbushou-1258850027.cos.ap-guangzhou.myqcloud.com"
              "/trafficcatcher/drama_clip.zip")

_EPISODE_HEADERS = ("#", "集名", "时长", "状态")
_PROJECT_HEADERS = ("剧名", "素材目录", "集数", "状态")

# 生图模型 / 图片比例：下拉里是常用值，输入框仍可自己填（中转的模型名很杂）
_IMAGE_MODELS = ("gpt-image-2", "gpt-image-1", "seedream-4.0", "flux-1.1-pro")
_VIDEO_MODELS = ("sora-2", "seedance-1.0", "kling-2.1", "veo-3", "vidu-q1")
_IMAGE_RATIOS = (
    ("9:16 竖屏", "1024x1536"),
    ("1:1 方形", "1024x1024"),
    ("16:9 横屏", "1536x1024"),
)

# 工作区步骤条：S01–S09 已接进链路，S11 是提示词前后缀拼接。
# S10 生视频属于下一阶段，先在侧边栏底部注明，不画成可点的空步骤。
_SCRIPT_STEPS = (
    ("fix", "S01", "纠错"),
    ("polish", "S02", "洗稿"),
    ("product", "S03", "产品替换"),
    ("storyboard", "S04", "分镜提取"),
    ("chars", "S05", "角色"),
    ("scenes", "S06", "场景"),
    ("props", "S07", "道具"),
    ("grid", "S08", "宫格图"),
    ("video", "S09", "视频提示词"),
    ("concat", "S11", "提示词拼接"),
)
_STEP_META = {key: (code, name) for key, code, name in _SCRIPT_STEPS}
_STEP_WORDS = {
    "fix": ("纠错",),
    "polish": ("洗稿",),
    "product": ("产品", "植入"),
    "storyboard": ("分镜", "拉片"),
    "chars": ("角色",),
    "scenes": ("场景",),
    "props": ("道具",),
    "assets": ("资产",),
    "grid": ("宫格", "出图"),
    "video": ("提示词", "英文"),
    "concat": ("拼接", "导出"),
}

# ── 流程配置接线（纯函数层：无 Qt、无 IO、无网络，便于门禁直接测） ──────
# _SCRIPT_STEPS 是 _mark_stage_from_text / _rerun_step / _generate_images
# 的语义真相，永不改字面量；drama_flow 下的 S 编号只映射到这里做「显示」。
_FLOW_CODE_TO_KEY = {
    "S01": "fix", "S02": "polish", "S03": "product", "S04": "storyboard",
    "S05": "chars", "S06": "scenes", "S07": "props", "S08": "grid",
    "S09": "video", "S11": "concat",
}
_FLOW_SOURCES = ("本地默认", "远程下发", "客户模板")
# (显示名, 三个设置键, 与现有端点一致的相对路径)；路径只用于只读候选结论，
# 不写死域名、不改真实生图 / 生视频 / 配音的请求拼接。
_RELAY_SPECS = (
    ("生图中转", (dimg.KEY_BASE, dimg.KEY_MODEL, dimg.KEY_KEY),
     "images/generations"),
    ("生视频中转", (dvid.KEY_BASE, dvid.KEY_MODEL, dvid.KEY_KEY), "videos"),
    ("配音中转", (dvoc.KEY_BASE, dvoc.KEY_MODEL, dvoc.KEY_KEY), "audio/speech"),
)
# refresh_remote 会 in-place 写这三个键，后台任务只带回它们，不回写整个 settings。
_FLOW_STATUS_KEYS = ("drama_flow_version", "drama_flow_updated_at",
                      "drama_flow_last_error")
# 额度/鉴权类错误只给链接式引导，不内置任何收款能力。
_QUOTA_GUIDE = (
    "额度/鉴权类错误不再自动重试：请到所用平台的官网检查 Key 与余额"
    "（例如 platform.deepseek.com / platform.moonshot.cn 的充值页，"
    "由你自己在浏览器完成）；软件不收款、不内置支付、不自动重试。")


def _flow_rows(steps) -> list[dict]:
    """步骤元数据只读归一：缺配置/坏类型一律回退内置默认，绝不抛异常。"""
    rows = steps if isinstance(steps, (list, tuple)) else None
    if not rows or not all(isinstance(r, dict) for r in rows):
        rows = drama_flow.steps_from_flow({})
    return [r for r in rows if isinstance(r, dict)]


def _flow_step_view(steps) -> dict[str, dict]:
    """语义键 → 步骤条显示信息（文案 / 关键词 / tooltip 只影响显示）。"""
    by_code: dict[str, tuple[str, tuple[str, ...]]] = {}
    for row in _flow_rows(steps):
        code = str(row.get("code") or "")
        name = str(row.get("name") or "").strip()
        if not code or not name or row.get("clickable") is not True:
            continue
        raw = row.get("words")
        words = (tuple(str(w).strip() for w in raw if str(w).strip())
                 if isinstance(raw, (list, tuple)) else ())
        by_code[code] = (name, words)
    out: dict[str, dict] = {}
    for key, code, fallback_name in _SCRIPT_STEPS:
        name, words = by_code.get(
            code, (fallback_name, tuple(_STEP_WORDS.get(key, ()))))
        if not words:
            words = tuple(_STEP_WORDS.get(key, ()))
        tip = ("按每段的视频提示词出图；每 9 张拼一张宫格图" if key == "grid"
               else "点击从这一步重跑；下游结果会标回待运行")
        tip += f" · {name}"
        if words:
            tip += f"（关键词：{' / '.join(words)}）"
        out[key] = {"code": code, "name": name, "words": words,
                    "tooltip": tip, "key": _FLOW_CODE_TO_KEY.get(code, key)}
    return out


def _flow_stage_rows(steps, status: str = "待运行") -> list[tuple[str, str]]:
    """clickable=False 的只读阶段行：(code, QLabel 文案)，显示名与当前状态。"""
    text = str(status or "待运行").strip() or "待运行"
    out: list[tuple[str, str]] = []
    for row in _flow_rows(steps):
        if row.get("clickable") is not False:
            continue
        code = str(row.get("code") or row.get("key") or "")
        name = str(row.get("name") or "").strip()
        if not code or not name:
            continue
        out.append((code, f"{code} {name} · {text}（只读）"))
    return out


def flow_status_text(status) -> str:
    """流程配置卡的一行状态；来源只认 drama_flow 的三种固定取值。"""
    s = status if isinstance(status, dict) else {}
    source = str(s.get("source") or "本地默认")
    if source not in _FLOW_SOURCES:
        source = "本地默认"
    version = str(s.get("version") or drama_flow.DEFAULTS_VERSION)
    updated = str(s.get("updated_at") or "未更新")
    remote = "已开启" if s.get("remote_enabled") is True else "默认关闭"
    error = str(s.get("last_error") or "无")
    return (f"流程配置：来源 {source} / 版本 {version} / 更新 {updated} "
            f"/ 同步 {remote} / 最近错误 {error}")


def flow_counts_text(flow) -> str:
    """流程配置卡里的模板 / 方案条数（两个提取器的可见消费）。"""
    specs = drama_flow.prompt_specs_from_flow(flow)
    schemes = drama_flow.prompt_schemes_from_flow(flow)
    return f"模板 {len(specs)} 条 / 方案 {len(schemes)} 套"


def _output_dir_probe(base) -> tuple[str, bool]:
    """只读算输出目录与可写性：不 mkdir、不写文件、不起进程。"""
    try:
        path = Path(base)
        target = path if path.is_dir() else path.parent
        return str(path), bool(target.is_dir() and os.access(str(target), os.W_OK))
    except Exception:                                       # noqa: BLE001
        return str(base or ""), False


def chain_check_lines(settings, probes) -> list[str]:
    """只读链路自检结论（逐行人话）；纯函数，零请求、零写盘、零进程。"""
    s = settings if isinstance(settings, dict) else {}
    p = probes if isinstance(probes, dict) else {}
    keys = s.get("geo_api_keys")
    n_keys = (sum(1 for v in keys.values() if str(v or "").strip())
              if isinstance(keys, dict) else 0)
    lines: list[str] = []
    flags: list[bool] = []
    flags.append(bool(n_keys))
    lines.append("· AI 引擎 Key：" + (f"已填（{n_keys} 个引擎）" if n_keys
                                    else "未填（geo_api_keys 为空）"))
    candidates: list[str] = []
    for label, names, path in _RELAY_SPECS:
        missing = [k for k in names if not str(s.get(k) or "").strip()]
        flags.append(not missing)
        lines.append(f"· {label}："
                     + (f"未填（缺 {', '.join(missing)}）" if missing
                        else "已填（地址 / 模型 / Key）"))
        # 只把客户自己填的单一 base 补成直拼与 /v1 两套候选，纯展示不请求。
        urls = drama_net.candidate_urls(str(s.get(names[0]) or "").strip(), path)
        short = label.replace("中转", "")
        candidates.append(
            f"· {short}候选（只读，{len(urls)} 条）：" +
            (" / ".join(urls) if urls else "未配置接口地址，不会发起请求"))
    ff = str(p.get("ffmpeg") or "").strip()
    flags.append(bool(ff))
    lines.append("· ffmpeg：" + (f"可用（{ff}）" if ff else
                                "找不到 ffmpeg（合成成片需要剪辑组件自带或 PATH 中的 ffmpeg）"))
    bundle = p.get("bundle") is True
    flags.append(bundle)
    lines.append("· 剪辑组件：" + ("已安装" if bundle
                                 else "未安装（需要时到「组件」区按需下载）"))
    outdir = str(p.get("output_dir") or "")
    writable = p.get("output_writable") is True
    flags.append(writable)
    lines.append(f"· 输出目录：{outdir or '未取得'} · "
                 + ("可写" if writable else "不可写"))
    lines.extend(candidates)
    lines.append(f"链路自检：{sum(flags)}/{len(flags)} 项就绪"
                 "（只读检查，未发起任何网络请求）")
    return lines


def _normalize_error_text(exc_or_text) -> str:
    """稳定错误码 + 中文人话；额度/鉴权类追加链接式引导，不重试。"""
    try:
        code, zh = drama_net.normalize_error(exc_or_text)
    except Exception:                                       # noqa: BLE001
        code, zh = "UNKNOWN_ERROR", drama_net.clean_error(str(exc_or_text))
    text = f"[{code}] {zh}"
    if drama_net.is_quota_error(code):
        text += "；" + _QUOTA_GUIDE
    return text


def _read_docx(path: str) -> str:
    """读 docx 正文（不装 python-docx，直接拆 zip 里的 document.xml）。

    只取段落文字。表格里的内容在 w:tbl 里，遍历 .//w:p 一样能覆盖到，
    单元格式的排版会变成一行一段 —— 对剧本来说这正好。
    """
    import zipfile
    from xml.etree import ElementTree as ET

    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(path) as z:
        data = z.read("word/document.xml")
    root = ET.fromstring(data)
    lines: list[str] = []
    for p in root.findall(".//w:p", ns):
        text = "".join(t.text or "" for t in p.findall(".//w:t", ns)).strip()
        if text:
            lines.append(text)
    return "\n".join(lines)


class _Signals(QObject):
    """把 IPC 读线程的回调转成 Qt 信号（跨线程安全）。"""

    progress = Signal(dict)
    logline = Signal(dict)
    dead = Signal()


class DramaPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._bridge: DramaBridge | None = None
        self._sig = _Signals()
        self._projects: list[dict] = []
        self._episodes: list[dict] = []
        self._pid: str | None = None
        self._busy = False
        # ── 剧本 → 分镜（纯文本链路，不依赖剪辑组件） ──
        self._script_result: dsc.DramaScriptResult | None = None
        self._script_busy = False
        self._script_stop = False
        self._script_lock = threading.Lock()
        self._script_mode = "full"
        self._rerun_key = ""
        self._img_busy = False
        self._img_stop = False
        self._video_busy = False
        self._video_stop = False
        self._voice_busy = False
        self._voice_stop = False
        self._batch_open_dir = False
        self._grid_paths: list[Path] = []
        self._auto_flow = False          # 一键全流程跑到哪一步
        self._auto_pending_img = False   # 分镜完成后自动接出图
        self._auto_extra = None          # 一键流程后续阶段（生视频/配音/合成）
        self._auto_extra_bridge = None
        self._img_outcome: tuple[str, str] | None = None
        self._bundle_checked = False
        self._mode = "dark"
        self._active_step: str | None = None
        self._work_status_text = "待运行"
        self._work_status_tone = "idle"
        # 资产库回填：勾选的资产会以英文形象设定注入 S08 的每段提示词
        self._asset_refs: list[dict] = self._load_asset_refs()
        # 流程配置只在构造期读本机缓存（纯数据、不联网、不起进程）；
        # 远程同步必须由客户在「流程配置」卡里显式开启并点「立即同步」。
        self._flow = drama_flow.load_flow(self.ctx.settings)
        self._stage_timers: dict[str, drama_net.StageTimer] = {}
        self._build_ui()
        connect_guarded(self._sig.progress, self._on_progress,
                        label="剪辑进度")
        connect_guarded(self._sig.logline, self._on_logline, label="剪辑日志")
        connect_guarded(self._sig.dead, self._on_dead, label="剪辑服务断开")
        # ★ 构造期不碰网络、不起进程。默认停在「剧本 → 分镜」档，
        #   这一档根本不需要剪辑组件；等客户真点到剪辑两档时再检查组件
        #   （见 _sync_step）。这样装了组件的机器也不会在启动时白起一个进程。

    # ── 界面 ──────────────────────────────────────────────────

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(14)
        root.addWidget(page_title("短剧成片"))
        sub = QLabel("一部剧从剧本到成片：先出分镜稿，再剪辑出竖屏成片。")
        sub.setObjectName("Caption")
        sub.setWordWrap(True)
        root.addWidget(sub)
        root.addWidget(guide_banner("短剧成片", self))

        # ★ 2026-12-07：新增「剧本 → 分镜」档并放在第一位。
        #   它是本页唯一不依赖 420MB 剪辑组件的链路：粘一段剧本就能出分镜稿、
        #   角色 / 场景 / 道具卡和英文视频提示词。剪辑两档保持原样。
        # ★ 同转写页：setVisible 切换，不用 QStackedWidget（高度会被最高子页撑住）。
        seg_row = QHBoxLayout()
        seg_row.setSpacing(8)
        self.step_seg = Segmented(
            [("剧本 → 分镜", "script"),
             ("视频反推", "reverse"), ("爆款复刻", "remake"),
             ("资产库", "assets"),
             ("剧集与分集", "ep"), ("成片与日志", "out")],
            mode="light", parent=self)
        self.step_seg.changed.connect(self._sync_step)
        seg_row.addWidget(self.step_seg)
        seg_row.addStretch()
        root.addLayout(seg_row)

        self._view_script = QWidget(self)
        sv = QVBoxLayout(self._view_script)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(14)
        self._view_ep = QWidget(self)
        ep_v = QVBoxLayout(self._view_ep)
        ep_v.setContentsMargins(0, 0, 0, 0)
        ep_v.setSpacing(14)
        self._view_out = QWidget(self)
        out_v = QVBoxLayout(self._view_out)
        out_v.setContentsMargins(0, 0, 0, 0)
        out_v.setSpacing(14)
        self._view_ep.setVisible(False)
        self._view_out.setVisible(False)
        self._view_script.setMinimumHeight(700)
        root.addWidget(self._view_script, 1)
        root.addWidget(self._view_ep)
        root.addWidget(self._view_out)

        self._build_script_view(sv)

        # 视频反推 / 爆款复刻 / 资产库：同样用 setVisible 切档，不新增导航页。
        #   先摆好容器与布局顺序，视图在状态栏/日志建好后再实例化（视图会用到
        #   page.status / page.log / page.scheme_box）。
        self._view_reverse = QWidget(self)
        rev_l = QVBoxLayout(self._view_reverse)
        rev_l.setContentsMargins(0, 0, 0, 0)
        rev_l.setSpacing(0)
        self._view_remake = QWidget(self)
        rm_l = QVBoxLayout(self._view_remake)
        rm_l.setContentsMargins(0, 0, 0, 0)
        rm_l.setSpacing(0)
        self._view_assets = QWidget(self)
        as_l = QVBoxLayout(self._view_assets)
        as_l.setContentsMargins(0, 0, 0, 0)
        as_l.setSpacing(0)
        self._rev_l, self._rm_l, self._as_l = rev_l, rm_l, as_l

        for w in (self._view_reverse, self._view_remake, self._view_assets):
            w.setVisible(False)
            root.addWidget(w, 1)

        # ① 剪辑引擎（组件状态 + 下载）
        eng, eng_l = vertical_card("", self)
        self.engine_state = QLabel("正在检查…")
        self.engine_state.setStyleSheet("color:#6B7280;font-size:12px;")
        eng_l.addWidget(self.engine_state)

        self.dl_bar = FlowProgressBar()
        self.dl_bar.setRange(0, 100)
        self.dl_bar.setValue(0)
        self.dl_bar.setVisible(False)
        eng_l.addWidget(self.dl_bar)

        btn_row = QHBoxLayout()
        # ★ 按钮上写的是**下载量** 420MB，不是解压后占盘的 590MB。
        #   客户真正等的是下载，把 450 写在按钮上会让人以为要下 450，
        #   结果进度条跑得比预期快 —— 这种"惊喜"是拿信息不准换来的，不要。
        self.dl_btn = QPushButton("下载剪辑组件（约 420MB，只下一次）")
        connect_guarded(self.dl_btn.clicked, lambda *_: self._download_bundle(), on_error=lambda msg: self._report_error(msg), label="download bundle")
        self.dl_btn.setVisible(False)
        btn_row.addWidget(self.dl_btn)
        self.open_dir_btn = QPushButton("打开素材输出目录")
        connect_guarded(self.open_dir_btn.clicked, lambda *_: self._open_outputs(), on_error=lambda msg: self._report_error(msg), label="open outputs")
        btn_row.addWidget(self.open_dir_btn)
        btn_row.addStretch()
        eng_l.addLayout(btn_row)
        ep_v.addWidget(eng)

        # ② 项目
        proj, proj_l = vertical_card("剧集项目", self)
        self.proj_table = QTableWidget(0, len(_PROJECT_HEADERS))
        self.proj_table.setHorizontalHeaderLabels(_PROJECT_HEADERS)
        self.proj_table.verticalHeader().setVisible(False)
        self.proj_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.proj_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.proj_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.proj_table.horizontalHeader().setStretchLastSection(True)
        self.proj_table.setMinimumHeight(150)
        proj_l.addWidget(self.proj_table)
        # 选中哪部剧，下面就跟着显示哪部剧的集（不接这个信号，点行毫无反应）
        connect_guarded(self.proj_table.itemSelectionChanged,
                        self._on_pick_project, label="切换剧集")

        pb = QHBoxLayout()
        self.new_btn = QPushButton("新增剧集（选素材文件夹）")
        connect_guarded(self.new_btn.clicked, lambda *_: self._new_project(), on_error=lambda msg: self._report_error(msg), label="new project")
        self.refresh_btn = QPushButton("刷新")
        connect_guarded(self.refresh_btn.clicked, lambda *_: self._refresh_projects(), on_error=lambda msg: self._report_error(msg), label="refresh projects")
        self.del_btn = QPushButton("删除剧集")
        connect_guarded(self.del_btn.clicked, lambda *_: self._delete_project(), on_error=lambda msg: self._report_error(msg), label="delete project")
        for b in (self.new_btn, self.refresh_btn, self.del_btn):
            pb.addWidget(b)
        pb.addStretch()
        proj_l.addLayout(pb)
        ep_v.addWidget(proj)

        # ③ 集
        ep, ep_l = vertical_card("集（选中剧集后显示）", self)
        self.ep_table = QTableWidget(0, len(_EPISODE_HEADERS))
        self.ep_table.setHorizontalHeaderLabels(_EPISODE_HEADERS)
        self.ep_table.verticalHeader().setVisible(False)
        self.ep_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.ep_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.ep_table.horizontalHeader().setStretchLastSection(True)
        self.ep_table.setMinimumHeight(150)
        ep_l.addWidget(self.ep_table)

        eb = QHBoxLayout()
        self.analyze_btn = QPushButton("分析选中剧集（转写 + 场景 + 字幕）")
        connect_guarded(self.analyze_btn.clicked, lambda *_: self._analyze(), on_error=lambda msg: self._report_error(msg), label="analyze")
        self.scan_btn = QPushButton("重新扫描")
        connect_guarded(self.scan_btn.clicked, lambda *_: self._scan(), on_error=lambda msg: self._report_error(msg), label="scan")
        for b in (self.analyze_btn, self.scan_btn):
            eb.addWidget(b)
        eb.addStretch()
        ep_l.addLayout(eb)
        ep_v.addWidget(ep)

        # ④ 成片
        out, out_l = vertical_card("成片", self)
        self.work_table = QTableWidget(0, 3)
        self.work_table.setHorizontalHeaderLabels(("成片", "模式", "状态"))
        self.work_table.verticalHeader().setVisible(False)
        self.work_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.work_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.work_table.horizontalHeader().setStretchLastSection(True)
        self.work_table.setMinimumHeight(130)
        out_l.addWidget(self.work_table)

        ob = QHBoxLayout()
        self.export_btn = QPushButton("生成成片并导出")
        connect_guarded(self.export_btn.clicked, lambda *_: self._export(), on_error=lambda msg: self._report_error(msg), label="export")
        self.open_out_btn = QPushButton("打开成片目录")
        connect_guarded(self.open_out_btn.clicked, lambda *_: self._open_outputs(), on_error=lambda msg: self._report_error(msg), label="open outputs")
        for b in (self.export_btn, self.open_out_btn):
            ob.addWidget(b)
        ob.addStretch()
        out_l.addLayout(ob)
        out_v.addWidget(out)

        # ⑤ 状态与日志（三档共用，切档不丢）
        self.status = StatusLine()
        self.status.setText("在「剧本 → 分镜」粘贴剧本即可开始，不用下载剪辑组件。")
        root.addWidget(self.status)
        self.log = log_panel()
        self.log.setMinimumHeight(120)
        root.addWidget(self.log)

        # 三档视图放到这里实例化：此时 status / log / scheme_box 都已就绪。
        self.reverse_view = DramaReverseView(self, self._view_reverse)
        self._rev_l.addWidget(self.reverse_view)
        self.remake_view = DramaRemakeView(self, self._view_remake)
        self._rm_l.addWidget(self.remake_view)
        self.assets_view = DramaAssetsView(self, self._view_assets)
        self._as_l.addWidget(self.assets_view)

        self._set_operational(False)

    # ── 剧本 → 分镜（纯文本链路） ─────────────────────────────

    def _build_script_workspace_head(self, rv: QVBoxLayout):
        """右栏头部：标题、总状态、进度条、左步骤条 + 右内容区。"""
        head = QHBoxLayout()
        head.setSpacing(10)
        title = QLabel("分镜工作区")
        title.setObjectName("H2")
        head.addWidget(title)
        self.prompt_btn = QPushButton("提示词")
        self.prompt_btn.setObjectName("Ghost")
        self.prompt_btn.setToolTip("编辑 S01–S09 的系统提示词与用户模板")
        self.prompt_btn.clicked.connect(self._open_prompt_settings)
        head.addWidget(self.prompt_btn)
        self.script_auto_btn = QPushButton("一键全流程")
        self.script_auto_btn.setObjectName("Primary")
        self.script_auto_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.script_auto_btn.setFixedHeight(30)
        self.script_auto_btn.setToolTip(
            "一条龙：分镜 → 出图 → 宫格 → 导出 Excel / Markdown；"
            "中途失败会停下并说明卡在哪一步")
        connect_guarded(self.script_auto_btn.clicked,
                        lambda *_: self._run_auto_flow(),
                        on_error=lambda msg: self._report_error(msg),
                        label="一键全流程")
        head.addWidget(self.script_auto_btn)
        self.batch_btn = QPushButton("批量多集")
        self.batch_btn.setObjectName("Ghost")
        self.batch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.batch_btn.setToolTip(
            "一次排队跑多集：分镜 → 出图 → 生视频 → 配音；"
            "每集一个独立文件夹，单集失败不影响后面的集")
        connect_guarded(self.batch_btn.clicked,
                        lambda *_: self._run_batch_episodes(),
                        on_error=lambda msg: self._report_error(msg),
                        label="批量多集")
        head.addWidget(self.batch_btn)
        self.link_check_btn = QPushButton("链路自检")
        self.link_check_btn.setObjectName("Ghost")
        self.link_check_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.link_check_btn.setToolTip(
            "只读检查本机设置与组件：不发请求、不起停服务、不改端口、不写配置")
        connect_guarded(self.link_check_btn.clicked,
                        lambda *_: self._run_link_check(),
                        on_error=lambda msg: self._report_error(msg),
                        label="链路自检")
        head.addWidget(self.link_check_btn)
        head.addStretch(1)
        self.work_status = QLabel("待运行")
        self.work_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        head.addWidget(self.work_status)
        rv.addLayout(head)

        self.script_progress = FlowProgressBar()
        self.script_progress.setRange(0, 100)
        self.script_progress.setValue(0)
        self.script_progress.setTextVisible(True)
        rv.addWidget(self.script_progress)

        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self._build_step_rail())
        content = QWidget(self)
        self._script_content_l = QVBoxLayout(content)
        self._script_content_l.setContentsMargins(0, 0, 0, 0)
        self._script_content_l.setSpacing(12)
        body.addWidget(content, 1)
        rv.addLayout(body, 1)
        self._set_work_status("待运行", "idle")

    # ── 链路自检 / 错误归一化 / 流程配置 ─────────────────────────

    def _run_link_check(self):
        """只读探测并出结论：不发请求、不起停服务、不改端口、不写系统配置。"""
        # 参考 drama_script.output_dir() 的路径算法，但不调用它（它会创建目录），
        # 自检保持纯只读；branding.app_data_dir() 本身也只算不创建。
        base = branding.app_data_dir() / "drama_script"
        outdir, writable = _output_dir_probe(base)
        probes = {
            "ffmpeg": dfin.ffmpeg_exe(),
            "bundle": bool(drama_bundle.is_installed()),
            "output_dir": outdir,
            "output_writable": writable,
        }
        lines = chain_check_lines(self.ctx.settings, probes)
        for line in lines:
            append_log(self.log, line)
        summary = lines[-1]
        ready = all(not any(w in x for w in ("未填", "找不到", "未安装", "不可写"))
                    for x in lines[:-1])
        self._set_work_status("链路自检：" + ("全部就绪" if ready else "有待补项"),
                              "ok" if ready else "warn")
        self.work_status.setToolTip("\n".join(lines))   # 逐行结论挂在状态上
        self.status.setText(summary)

    def _report_error(self, exc_or_text):
        """统一上屏：稳定错误码 + 中文人话 + 额度类链接式引导。"""
        msg = _normalize_error_text(exc_or_text)
        self.status.mark("error")
        self.status.setText(msg)
        append_log(self.log, msg)

    def _log_stage_timer(self, name: str):
        """阶段耗时只在完成/失败回调里追加一行 log，不改线程模型。"""
        timer = getattr(self, "_stage_timers", {}).pop(name, None)
        if timer is not None and timer.name == name:   # 核对阶段名，杜绝串档
            append_log(self.log, f"[耗时] {timer.report()}")

    def _refresh_stage_labels(self):
        labels = getattr(self, "_stage_labels", {})
        if not labels:
            return
        rows = _flow_stage_rows(drama_flow.steps_from_flow(self._flow),
                                getattr(self, "_work_status_text", "待运行"))
        for code, text in rows:
            lab = labels.get(code)
            if lab is not None:
                lab.setText(text)

    def _refresh_flow_status(self):
        """同步后重读规则缓存、刷新状态行 / 步骤条文案 / 只读阶段行。"""
        if hasattr(self, "flow_status_label"):
            self.flow_status_label.setText(
                flow_status_text(drama_flow.flow_status(self.ctx.settings)))
        self._flow = drama_flow.load_flow(self.ctx.settings)
        if hasattr(self, "flow_counts_label"):
            self.flow_counts_label.setText(flow_counts_text(self._flow))
        self._step_view = _flow_step_view(drama_flow.steps_from_flow(self._flow))
        for key, info in self._step_view.items():
            btn = getattr(self, "_step_labels", {}).get(key)
            if btn is not None:
                btn.setToolTip(info["tooltip"])
        for key in getattr(self, "_step_states", {}):
            self._apply_step_style(key)
        self._refresh_stage_labels()

    def _set_flow_remote(self, on: bool):
        self.ctx.settings[drama_flow.REMOTE_ENABLED_KEY] = bool(on)
        self.ctx.save_settings()
        self._refresh_flow_status()
        text = ("已允许从更新源同步流程配置（仍需点「立即同步」）" if on
                else "已关闭流程配置同步（默认关闭，不会发起网络请求）")
        self.status.setText(text)
        append_log(self.log, f"[流程配置] {text}")

    def _sync_flow_remote(self):
        # 开关未显式打开时绝不调用 refresh_remote，也绝不发任何网络请求。
        if self.ctx.settings.get(drama_flow.REMOTE_ENABLED_KEY) is not True:
            text = "远程下发未开启（默认关闭），未发起任何网络请求"
            self.status.setText(text)
            append_log(self.log, f"[流程配置] {text}")
            self._refresh_flow_status()
            return
        # 单次 GET 可能累计十几秒，绝不留在 GUI 线程；settings 只能传浅拷贝，
        # 因为核心层会 in-place 写状态键，交原 dict 给后台线程有竞态风险。
        self.flow_sync_btn.setEnabled(False)
        self.status.setText("正在后台从更新源同步流程配置…")
        append_log(self.log, "[流程配置] 已在后台发起一次同源规则 JSON 拉取")

        snap = dict(self.ctx.settings)

        def job(_w):
            ok, reason, _data = drama_flow.refresh_remote(snap)
            return ok, reason, {k: snap.get(k) for k in _FLOW_STATUS_KEYS}

        w = Worker(job)
        connect_guarded(w.done, self._on_flow_sync_done,
                        label="流程配置同步完成")
        connect_guarded(w.error, self._on_flow_sync_error,
                        label="流程配置同步失败")
        w.start()

    def _on_flow_sync_done(self, ret):
        """回到主线程：合并三个状态键、落盘、刷新、恢复按钮。"""
        try:
            ok, reason, state = ret
        except Exception:                                   # noqa: BLE001
            self._on_flow_sync_error("同步结果格式不对")
            return
        if isinstance(state, dict):
            for key in _FLOW_STATUS_KEYS:
                value = state.get(key)
                if value is not None:      # 没写过这个键就别往配置里塞 None
                    self.ctx.settings[key] = value
        self.ctx.save_settings()
        self.flow_sync_btn.setEnabled(True)
        self._refresh_flow_status()
        self.status.mark("ok" if ok else "warn")
        self.status.setText(str(reason))
        append_log(self.log, f"[流程配置] {reason}")

    def _on_flow_sync_error(self, msg):
        self.flow_sync_btn.setEnabled(True)
        self._report_error(msg)

    def _reset_flow(self):
        """只删规则缓存单文件 + 三个状态键，客户模板一个都不碰。"""
        cache = branding.app_data_dir() / "drama_flow" / "flow.json"
        try:
            cache.unlink(missing_ok=True)
        except OSError as exc:                              # noqa: BLE001
            self._report_error(exc)
            return
        for key in ("drama_flow_version", "drama_flow_updated_at",
                    "drama_flow_last_error"):
            self.ctx.settings.pop(key, None)
        self.ctx.save_settings()
        self._refresh_flow_status()
        text = "已恢复内置默认流程配置（客户模板未改动）"
        self.status.setText(text)
        append_log(self.log, f"[流程配置] {text}")

    def _build_flow_config_card(self, v: QVBoxLayout):
        """左栏「流程配置」：状态行 + 远程开关 + 立即同步 / 恢复默认。"""
        self.flow_panel = DisclosurePanel(
            "流程配置", meta="本机规则 JSON · 默认关闭", mode="light", parent=self)
        fb = QWidget(self.flow_panel)
        fl = QVBoxLayout(fb)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(10)
        self.flow_panel.add_widget(fb)

        self.flow_status_label = QLabel(
            flow_status_text(drama_flow.flow_status(self.ctx.settings)))
        self.flow_status_label.setObjectName("Caption")
        self.flow_status_label.setWordWrap(True)
        fl.addWidget(self.flow_status_label)
        self.flow_counts_label = QLabel(
            flow_counts_text(self._flow) + "（方案要求仍用内置版本）")
        self.flow_counts_label.setObjectName("Caption")
        self.flow_counts_label.setWordWrap(True)
        fl.addWidget(self.flow_counts_label)

        self.flow_remote_box = QCheckBox("允许从更新源同步流程配置")
        self.flow_remote_box.setToolTip(
            "默认关闭；只有打开后点「立即同步」才会向更新源同源目录发一次 GET")
        self.flow_remote_box.setChecked(
            self.ctx.settings.get(drama_flow.REMOTE_ENABLED_KEY) is True)
        connect_guarded(self.flow_remote_box.toggled,
                        lambda on: self._set_flow_remote(bool(on)),
                        on_error=lambda msg: self._report_error(msg),
                        label="流程配置同步开关")
        fl.addWidget(self.flow_remote_box)

        frow = QHBoxLayout()
        frow.setSpacing(8)
        self.flow_sync_btn = QPushButton("立即同步")
        self.flow_sync_btn.setObjectName("Ghost")
        connect_guarded(self.flow_sync_btn.clicked,
                        lambda *_: self._sync_flow_remote(),
                        on_error=lambda msg: self._report_error(msg),
                        label="立即同步流程配置")
        frow.addWidget(self.flow_sync_btn)
        self.flow_reset_btn = QPushButton("恢复默认")
        connect_guarded(self.flow_reset_btn.clicked,
                        lambda *_: self._reset_flow(),
                        on_error=lambda msg: self._report_error(msg),
                        label="恢复默认流程配置")
        frow.addWidget(self.flow_reset_btn)
        frow.addStretch()
        fl.addLayout(frow)

        hint = QLabel("规则 JSON 仅作数据读取、不执行；恢复默认不会清掉"
                     "客户自己改的提示词模板与资产参考。")
        hint.setObjectName("Caption")
        hint.setWordWrap(True)
        fl.addWidget(hint)
        v.addWidget(self.flow_panel)

    def _build_step_rail(self) -> QFrame:
        rail = QFrame(self)
        rail.setObjectName("DramaStepRail")
        rail.setFixedWidth(156)
        rail.setStyleSheet(
            "QFrame#DramaStepRail{background:transparent;"
            "border-right:1px solid rgba(128,128,128,0.18);}")
        rl = QVBoxLayout(rail)
        rl.setContentsMargins(0, 0, 10, 0)
        rl.setSpacing(6)
        cap = QLabel("流程")
        cap.setObjectName("Caption")
        rl.addWidget(cap)

        # 语义键 / 回调 / 步骤数一律照旧；只有中文名与关键词由规则数据提供。
        self._step_view = _flow_step_view(drama_flow.steps_from_flow(self._flow))
        self._step_labels: dict[str, QPushButton] = {}
        self._step_states: dict[str, str] = {}
        for key, _code, _name in _SCRIPT_STEPS:
            btn = QPushButton(rail)
            btn.setFlat(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(self._step_view[key]["tooltip"])
            if key == "grid":
                btn.clicked.connect(lambda _=False: self._generate_images())
            else:
                action = "assets" if key in ("chars", "scenes", "props") else key
                btn.clicked.connect(lambda _=False, a=action: self._rerun_step(a))
            self._step_labels[key] = btn
            self._step_states[key] = "pending"
            rl.addWidget(btn)
            self._apply_step_style(key)
        self._refresh_step_enabled()
        rl.addStretch(1)
        cap2 = QLabel("后续阶段（只读）")
        cap2.setObjectName("Caption")
        rl.addWidget(cap2)
        # S10/S12/S13/S14 只作阶段元数据，绝不画成可点空步骤。
        self._stage_labels: dict[str, QLabel] = {}
        for code, text in _flow_stage_rows(drama_flow.steps_from_flow(self._flow)):
            lab = QLabel(text)
            lab.setObjectName("Caption")
            lab.setWordWrap(True)
            self._stage_labels[code] = lab
            rl.addWidget(lab)
        hint = QLabel("生视频 / 配音 / 批量多集 / 合成成片\n都在「生成」区按段跑")
        hint.setObjectName("Caption")
        hint.setWordWrap(True)
        rl.addWidget(hint)
        return rail

    def _step_palette(self, state: str):
        if getattr(self, "_mode", "dark") == "dark":
            return {
                "pending": ("#9CA3AF", "transparent", "rgba(156,163,175,0.22)"),
                "running": ("#93C5FD", "rgba(37,99,235,0.20)",
                            "rgba(96,165,250,0.45)"),
                "done": ("#6EE7B7", "rgba(16,185,129,0.15)",
                         "rgba(52,211,153,0.35)"),
                "error": ("#FCA5A5", "rgba(220,38,38,0.18)",
                          "rgba(248,113,113,0.40)"),
                "skip": ("#6B7280", "transparent", "rgba(107,114,128,0.16)"),
            }.get(state, ("#9CA3AF", "transparent", "rgba(156,163,175,0.22)"))
        return {
            "pending": ("#6B7280", "#F9FAFB", "#E5E7EB"),
            "running": ("#1D4ED8", "#EFF6FF", "#BFDBFE"),
            "done": ("#047857", "#ECFDF5", "#A7F3D0"),
            "error": ("#B91C1C", "#FEF2F2", "#FECACA"),
            "skip": ("#9CA3AF", "transparent", "#E5E7EB"),
        }.get(state, ("#6B7280", "#F9FAFB", "#E5E7EB"))

    def _apply_step_style(self, key: str):
        lab = getattr(self, "_step_labels", {}).get(key)
        if lab is None:
            return
        code, name = _STEP_META[key]
        view = getattr(self, "_step_view", {}).get(key)
        if view:
            name = view["name"]          # 只换显示名，语义 key 与回调不变
        fg, bg, bd = self._step_palette(self._step_states.get(key, "pending"))
        lab.setText(f"● {code}  {name}")
        lab.setStyleSheet(
            "QPushButton{color:%s;background:%s;border:1px solid %s;"
            "border-radius:7px;padding:6px 8px;font-size:12px;"
            "text-align:left;}"
            "QPushButton:hover{border-color:%s;}"
            % (fg, bg, bd, fg))
        lab.setEnabled(not self._script_busy)

    def _refresh_step_styles(self):
        for key in getattr(self, "_step_states", {}):
            self._apply_step_style(key)

    def _mark_step(self, key: str, state: str):
        if key not in getattr(self, "_step_states", {}):
            return
        self._step_states[key] = state
        self._apply_step_style(key)

    def _reset_steps(self):
        checks = {
            "fix": self.cb_fix,
            "polish": self.cb_polish,
            "product": self.cb_product,
            "chars": self.cb_assets,
            "scenes": self.cb_assets,
            "props": self.cb_assets,
            "video": self.cb_video,
        }
        for key, _code, _name in _SCRIPT_STEPS:
            if key in checks and not checks[key].isChecked():
                self._mark_step(key, "skip")
            else:
                self._mark_step(key, "pending")
        self._active_step = None

    def _refresh_step_enabled(self):
        busy = (getattr(self, "_script_busy", False)
                or getattr(self, "_img_busy", False)
                or getattr(self, "_video_busy", False)
                or getattr(self, "_voice_busy", False))
        has_segments = bool(self._script_result and self._script_result.segments)
        has_video = bool(self._script_result and any(
            c.video_body or c.video_prompt for c in self._script_result.segments))
        for key, btn in getattr(self, "_step_labels", {}).items():
            if busy:
                btn.setEnabled(False)
            elif key in ("chars", "scenes", "props", "video", "grid"):
                btn.setEnabled(has_segments)
            elif key == "concat":
                btn.setEnabled(has_segments and has_video)
            else:
                btn.setEnabled(True)

    def _prepare_rerun_steps(self, step: str):
        """重跑某步时，把这一步标运行中，下游标回待运行。"""
        order = [k for k, _c, _n in _SCRIPT_STEPS]
        if step == "assets":
            for k in ("chars", "scenes", "props"):
                self._mark_step(k, "running")
            for k in ("grid", "video", "concat"):
                self._mark_step(k, "pending")
            self._active_step = "assets"
            return
        if step not in order:
            return
        start = order.index(step)
        self._mark_step(step, "running")
        for k in order[start + 1:]:
            self._mark_step(k, "pending")
        self._active_step = step

    def _mark_stage_from_text(self, msg: str):
        """进度文案里出现步骤关键词时，把步骤条推到对应位置。"""
        if not msg:
            return
        for key, words in _STEP_WORDS.items():
            if not any(w in msg for w in words):
                continue
            if key == "assets":
                if self._active_step and self._active_step != "assets" \
                        and self._step_states.get(self._active_step) == "running":
                    self._mark_step(self._active_step, "done")
                for k in ("chars", "scenes", "props"):
                    if self._step_states.get(k) != "skip":
                        self._mark_step(k, "running")
                self._active_step = "assets"
                return
            if self._active_step == "assets":
                for k in ("chars", "scenes", "props"):
                    if self._step_states.get(k) == "running":
                        self._mark_step(k, "done")
            elif (self._active_step and self._active_step != key
                  and self._step_states.get(self._active_step) == "running"):
                self._mark_step(self._active_step, "done")
            if self._step_states.get(key) != "skip":
                self._mark_step(key, "running")
                self._active_step = key
            return

    def _set_work_status(self, text: str, tone: str = "idle"):
        self._work_status_text = text
        self._work_status_tone = tone
        if not hasattr(self, "work_status"):
            return
        if getattr(self, "_mode", "dark") == "dark":
            fg, bg = {
                "idle": ("#9CA3AF", "rgba(156,163,175,0.12)"),
                "run": ("#93C5FD", "rgba(37,99,235,0.18)"),
                "ok": ("#6EE7B7", "rgba(16,185,129,0.14)"),
                "warn": ("#FCD34D", "rgba(245,158,11,0.16)"),
                "error": ("#FCA5A5", "rgba(220,38,38,0.16)"),
            }.get(tone, ("#9CA3AF", "rgba(156,163,175,0.12)"))
        else:
            fg, bg = {
                "idle": ("#6B7280", "#F3F4F6"),
                "run": ("#1D4ED8", "#EFF6FF"),
                "ok": ("#047857", "#ECFDF5"),
                "warn": ("#B45309", "#FFFBEB"),
                "error": ("#B91C1C", "#FEF2F2"),
            }.get(tone, ("#6B7280", "#F3F4F6"))
        self.work_status.setText(text)
        self.work_status.setStyleSheet(
            "QLabel{color:%s;background:%s;border-radius:10px;"
            "padding:3px 10px;font-size:12px;}" % (fg, bg))
        self._refresh_stage_labels()

    def _refresh_work_status(self):
        self._set_work_status(self._work_status_text, self._work_status_tone)

    def _build_script_view(self, outer: QVBoxLayout):
        # ★ 2026-12-07：按晨星工作台的骨架重排成三栏。
        #   左栏放「输入 + 参数 + 动作」，中间是 10px 可拖拽分隔条，
        #   右栏是「步骤条 + 进度 + 分镜总览/详情」。窄窗口下左栏固定、
        #   右栏横向滚动，不再把所有卡片竖着堆一列。
        split = QSplitter(Qt.Orientation.Horizontal, self)
        split.setObjectName("DramaWorkspaceSplit")
        split.setChildrenCollapsible(False)
        split.setHandleWidth(10)
        split.setMinimumHeight(660)
        split.setStyleSheet(
            "QSplitter#DramaWorkspaceSplit::handle{background:transparent;}"
            "QSplitter#DramaWorkspaceSplit::handle:hover{"
            "background:rgba(128,128,128,0.18);border-radius:4px;}")

        left_scroll = QScrollArea(self)
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.Shape.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_scroll.setMinimumWidth(380)
        left_scroll.setMaximumWidth(440)
        left_scroll.setStyleSheet(
            "QScrollArea{background:transparent;border:none;}")
        left = QWidget()
        # ★ 不要给这里写不带选择器的内联样式（原先是
        #   setStyleSheet("background:transparent;")）。Qt 会在带内联样式的
        #   子树里丢掉 app 级 `QPushButton#Primary` 的背景解析 —— 实拍就是
        #   「开始生成分镜」变成黑底黑字，一个字都看不见，而旁边的普通按钮
        #   正常。容器默认就是透明的，不用画这一笔。
        v = QVBoxLayout(left)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        left_scroll.setWidget(left)

        right = QWidget(self)
        right.setMinimumWidth(360)
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(12)
        self._build_script_workspace_head(rv)

        split.addWidget(left_scroll)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([380, 800])
        outer.addWidget(split)

        # ① 剧本输入
        card, lay = vertical_card("剧本输入", self)
        tip = QLabel("粘贴剧本、小说或转写台词。已经是 ### 第N段 结构的分镜稿"
                     "会被自动识别，跳过纠错 / 洗稿 / 产品替换 / 拉片，直接补资产与提示词。")
        tip.setObjectName("Caption")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        self.script_edit = QPlainTextEdit()
        self.script_edit.setPlaceholderText(
            "例：\n林晚推开办公室的门，看见陈默坐在她的位置上。\n"
            "“这份合同我不签。”她把文件摔在桌上。\n\n"
            "也可以点下面的按钮读 txt / md / docx。")
        self.script_edit.setMinimumHeight(150)
        lay.addWidget(self.script_edit)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.script_import_txt = QPushButton("导入 txt / md")
        connect_guarded(self.script_import_txt.clicked,
                        lambda *_: self._import_script_text(),
                        on_error=lambda msg: self._report_error(msg),
                        label="导入剧本")
        row.addWidget(self.script_import_txt)
        self.script_import_docx = QPushButton("导入 docx")
        self.script_import_docx.setToolTip("Word 文档直接读正文，不需要装 Office")
        connect_guarded(self.script_import_docx.clicked,
                        lambda *_: self._import_script_docx(),
                        on_error=lambda msg: self._report_error(msg),
                        label="导入 Word 剧本")
        row.addWidget(self.script_import_docx)
        self.script_clear_btn = QPushButton("清空")
        connect_guarded(self.script_clear_btn.clicked,
                        lambda *_: self._clear_script(),
                        on_error=lambda msg: self._report_error(msg),
                        label="清空剧本")
        row.addWidget(self.script_clear_btn)
        row.addStretch()
        self.script_info = QLabel("0 字")
        self.script_info.setObjectName("Caption")
        row.addWidget(self.script_info)
        lay.addLayout(row)
        v.addWidget(card)

        # ② AI 引擎与 Key（与文案仿写共用一份设置）
        self.ai_key_panel = DisclosurePanel("AI 引擎与接口 Key",
                                            meta="存本机，与文案仿写共用",
                                            mode="light", parent=self)
        kb = QWidget(self.ai_key_panel)
        kl = QVBoxLayout(kb)
        kl.setContentsMargins(0, 0, 0, 0)
        kl.setSpacing(10)
        self.ai_key_panel.add_widget(kb)

        kr = QHBoxLayout()
        kr.setSpacing(10)
        self.ai_engine_box = QComboBox(kb)
        for key, spec in gm.ENGINE_SPECS.items():
            if spec.kind != "api":
                continue
            self.ai_engine_box.addItem(spec.label, key)
        self.ai_engine_box.addItem(gm.custom_engine().label, gm.CUSTOM_KEY)
        self.ai_engine_box.setFixedWidth(180)
        self.ai_engine_box.setToolTip("选内置引擎，或选「自定义」填任何 OpenAI 兼容接口")
        self.ai_engine_box.currentIndexChanged.connect(self._refresh_ai_key_edit)
        kr.addLayout(form_row("引擎", self.ai_engine_box))
        kr.addStretch()
        kl.addLayout(kr)

        self.ai_custom_box = QWidget(kb)
        cb = QVBoxLayout(self.ai_custom_box)
        cb.setContentsMargins(0, 0, 0, 0)
        cb.setSpacing(10)
        self.ai_base_edit = QLineEdit()
        self.ai_base_edit.setPlaceholderText(
            "例如 https://api.xxx.com/v1，或本机服务 http://127.0.0.1:11434/v1")
        cb.addLayout(form_row("接口地址", self.ai_base_edit))
        self.ai_model_edit = QLineEdit()
        self.ai_model_edit.setPlaceholderText(
            "接口文档里 model 那一栏的值，例如 gpt-4o-mini / qwen2.5:7b")
        cb.addLayout(form_row("模型名", self.ai_model_edit))
        kl.addWidget(self.ai_custom_box)
        self.ai_custom_box.setVisible(False)

        self.ai_key_edit = QLineEdit()
        self.ai_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_key_edit.setPlaceholderText(
            "在对应平台注册即得，费用从你的 Key 里扣，本软件不加价")
        kl.addLayout(form_row("接口 Key", self.ai_key_edit))

        krb = QHBoxLayout()
        self.ai_save_btn = QPushButton("保存 Key")
        connect_guarded(self.ai_save_btn.clicked, lambda *_: self._save_ai_key(),
                        on_error=lambda msg: self._report_error(msg),
                        label="保存 Key")
        krb.addWidget(self.ai_save_btn)
        self.ai_test_btn = QPushButton("测试连接")
        self.ai_test_btn.setToolTip("真发一条短消息，确认地址 / 模型名 / Key 都对")
        connect_guarded(self.ai_test_btn.clicked,
                        lambda *_: self._test_ai_connection(),
                        on_error=lambda msg: self._report_error(msg),
                        label="测试连接")
        krb.addWidget(self.ai_test_btn)
        self.ai_key_hint = QLabel("Key 与「文案仿写」共用一份，存在本机配置里")
        self.ai_key_hint.setStyleSheet("color:#6B7280;font-size:12px;")
        krb.addWidget(self.ai_key_hint)
        krb.addStretch()
        kl.addLayout(krb)
        self._refresh_ai_key_edit()
        v.addWidget(self.ai_key_panel)

        self._build_flow_config_card(v)

        # ②-2 生图（中转）：S08 用，OpenAI 兼容 /images/generations
        self.img_panel = DisclosurePanel("生图（中转）",
                                         meta="S08 按段出图",
                                         mode="light", parent=self)
        ib = QWidget(self.img_panel)
        il = QVBoxLayout(ib)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(10)
        self.img_panel.add_widget(ib)
        self.img_base_edit = QLineEdit()
        self.img_base_edit.setPlaceholderText(
            "中转给的根地址，例如 https://api.xxx.com/v1")
        il.addLayout(form_row("接口地址", self.img_base_edit))
        self.img_model_box = QComboBox()
        self.img_model_box.setEditable(True)
        for _m in _IMAGE_MODELS:
            self.img_model_box.addItem(_m)
        self.img_model_box.setFixedWidth(180)
        _le = self.img_model_box.lineEdit()
        if _le is not None:
            _le.setPlaceholderText("中转文档里 model 那一栏")
        self.img_model_box.setToolTip(
            "中转文档里 model 那一栏；也可以直接输入别的模型名")
        il.addLayout(form_row("生图模型", self.img_model_box))
        self.img_key_edit = QLineEdit()
        self.img_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.img_key_edit.setPlaceholderText(
            "生图中转的 Key，通常和文本 Key 不是同一条")
        il.addLayout(form_row("接口 Key", self.img_key_edit))
        self.img_size_box = QComboBox()
        self.img_size_box.setEditable(True)
        for _label, _size in _IMAGE_RATIOS:
            self.img_size_box.addItem(f"{_label} · {_size}", _size)
        self.img_size_box.setFixedWidth(210)
        self.img_size_box.setToolTip(
            "竖屏短剧用 9:16；中转要别的尺寸也可以直接输入，例如 1024x1536")
        il.addLayout(form_row("图片比例", self.img_size_box))
        self.img_style_edit = QLineEdit()
        self.img_style_edit.setPlaceholderText(
            "可选：风格前缀，例如 cinematic still, 35mm film")
        il.addLayout(form_row("风格前缀", self.img_style_edit))

        ref_row = QHBoxLayout()
        self.img_ref_label = QLabel("")
        self.img_ref_label.setObjectName("Caption")
        self.img_ref_label.setWordWrap(True)
        ref_row.addWidget(self.img_ref_label, 1)
        self.img_ref_clear_btn = QPushButton("清空")
        self.img_ref_clear_btn.setObjectName("Ghost")
        connect_guarded(self.img_ref_clear_btn.clicked,
                        lambda *_: self.apply_asset_refs([]),
                        label="清空资产参考")
        ref_row.addWidget(self.img_ref_clear_btn)
        il.addLayout(ref_row)

        ib_row = QHBoxLayout()
        self.img_save_btn = QPushButton("保存生图设置")
        connect_guarded(self.img_save_btn.clicked,
                        lambda *_: self._save_image_settings(),
                        on_error=lambda msg: self._report_error(msg),
                        label="保存生图设置")
        ib_row.addWidget(self.img_save_btn)
        self.img_force_box = QCheckBox("已出图的段也重跑")
        self.img_force_box.setToolTip(
            "默认跳过已有图的段；勾上后会重新生成并覆盖，适合换了资产参考或风格前缀后重出")
        ib_row.addWidget(self.img_force_box)
        self.img_hint = QLabel("每段出 1 张，每 9 张自动拼一张宫格图")
        self.img_hint.setStyleSheet("color:#6B7280;font-size:12px;")
        ib_row.addWidget(self.img_hint)
        ib_row.addStretch()
        il.addLayout(ib_row)
        self._load_image_settings()
        self._refresh_asset_ref_hint()
        v.addWidget(self.img_panel)

        # ②-3 生视频（中转）：S10 按段提交，轮询到成片后下载
        self.vid_panel = DisclosurePanel("生视频（中转）",
                                         meta="S10 按段生视频",
                                         mode="light", parent=self)
        vb = QWidget(self.vid_panel)
        vl = QVBoxLayout(vb)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(10)
        self.vid_panel.add_widget(vb)
        self.vid_base_edit = QLineEdit()
        self.vid_base_edit.setPlaceholderText(
            "中转给的根地址，例如 https://api.xxx.com/v1")
        vl.addLayout(form_row("接口地址", self.vid_base_edit))
        self.vid_model_box = QComboBox()
        self.vid_model_box.setEditable(True)
        for _m in _VIDEO_MODELS:
            self.vid_model_box.addItem(_m)
        self.vid_model_box.setFixedWidth(180)
        _vle = self.vid_model_box.lineEdit()
        if _vle is not None:
            _vle.setPlaceholderText("中转文档里 model 那一栏")
        self.vid_model_box.setToolTip(
            "中转文档里 model 那一栏；也可以直接输入别的视频模型名")
        vl.addLayout(form_row("生视频模型", self.vid_model_box))
        self.vid_key_edit = QLineEdit()
        self.vid_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.vid_key_edit.setPlaceholderText(
            "生视频中转的 Key，通常和文本 Key 不是同一条")
        vl.addLayout(form_row("接口 Key", self.vid_key_edit))
        self.vid_size_box = QComboBox()
        for _label, _size in dvid.SIZE_PRESETS:
            self.vid_size_box.addItem(f"{_label} · {_size}", _size)
        self.vid_size_box.setFixedWidth(220)
        vl.addLayout(form_row("视频比例", self.vid_size_box))
        self.vid_dur_box = QComboBox()
        for _sec in dvid.DURATIONS:
            self.vid_dur_box.addItem(f"{_sec} 秒", _sec)
        self.vid_dur_box.setFixedWidth(110)
        vl.addLayout(form_row("单段时长", self.vid_dur_box))
        self.vid_audio_box = QCheckBox("让模型生成音频")
        self.vid_audio_box.setToolTip(
            "勾上会作为 audio=true 提交；中转不认这个参数时会报错，取消勾选即可")
        vl.addWidget(self.vid_audio_box)
        self.vid_ff_box = QCheckBox("有首帧图时走图生视频")
        self.vid_ff_box.setToolTip(
            "把「首帧」目录里对应段落的单张图作为 input_reference 提交；"
            "没有首帧的段自动退回文字生视频")
        self.vid_ff_box.setChecked(True)
        vl.addWidget(self.vid_ff_box)
        self.vid_force_box = QCheckBox("已有视频的段也重跑")
        self.vid_force_box.setToolTip(
            "默认跳过已有视频的段；勾上后会重新提交并覆盖该段")
        vl.addWidget(self.vid_force_box)
        vrow = QHBoxLayout()
        self.vid_save_btn = QPushButton("保存生视频设置")
        connect_guarded(self.vid_save_btn.clicked,
                        lambda *_: self._save_video_settings(),
                        on_error=lambda msg: self._report_error(msg),
                        label="保存生视频设置")
        vrow.addWidget(self.vid_save_btn)
        self.vid_hint = QLabel("每段单独提交；已有视频的段默认跳过")
        self.vid_hint.setStyleSheet("color:#6B7280;font-size:12px;")
        vrow.addWidget(self.vid_hint)
        vrow.addStretch()
        vl.addLayout(vrow)
        self._load_video_settings()
        v.addWidget(self.vid_panel)

        # ②-4 配音（中转）：S12 按段合成 mp3，字幕导出 SRT
        self.voice_panel = DisclosurePanel("配音（中转）",
                                           meta="S12 按段配音 + 字幕",
                                           mode="light", parent=self)
        ab = QWidget(self.voice_panel)
        al = QVBoxLayout(ab)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(10)
        self.voice_panel.add_widget(ab)
        self.voice_base_edit = QLineEdit()
        self.voice_base_edit.setPlaceholderText(
            "中转给的根地址，例如 https://api.xxx.com/v1")
        al.addLayout(form_row("接口地址", self.voice_base_edit))
        self.voice_model_box = QComboBox()
        self.voice_model_box.setEditable(True)
        for _m in dvoc.MODELS:
            self.voice_model_box.addItem(_m)
        self.voice_model_box.setFixedWidth(180)
        _ale = self.voice_model_box.lineEdit()
        if _ale is not None:
            _ale.setPlaceholderText("中转文档里 model 那一栏")
        self.voice_model_box.setToolTip(
            "中转文档里 model 那一栏；也可以直接输入别的语音模型名")
        al.addLayout(form_row("配音模型", self.voice_model_box))
        self.voice_key_edit = QLineEdit()
        self.voice_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.voice_key_edit.setPlaceholderText(
            "配音中转的 Key，通常和文本 Key 不是同一条")
        al.addLayout(form_row("接口 Key", self.voice_key_edit))
        self.voice_voice_box = QComboBox()
        for _label, _voice in dvoc.VOICES:
            self.voice_voice_box.addItem(_label, _voice)
        self.voice_voice_box.setFixedWidth(180)
        self.voice_voice_box.setToolTip(
            "按 OpenAI 兼容规范提交；中转不认这个音色时换一个再试")
        al.addLayout(form_row("音色", self.voice_voice_box))
        self.voice_speed_box = QComboBox()
        for _label, _speed in dvoc.SPEEDS:
            self.voice_speed_box.addItem(_label, _speed)
        self.voice_speed_box.setFixedWidth(110)
        al.addLayout(form_row("语速", self.voice_speed_box))
        cast_row = QHBoxLayout()
        self.voice_cast_btn = QPushButton("分配角色音色…")
        self.voice_cast_btn.setToolTip(
            "给每个说话人单独选音色和语速；没分配的角色用上面的默认音色")
        connect_guarded(self.voice_cast_btn.clicked,
                        lambda *_: self._open_voice_cast(),
                        on_error=lambda msg: self._report_error(msg),
                        label="分配角色音色")
        cast_row.addWidget(self.voice_cast_btn)
        self.voice_cast_hint = QLabel("全部角色用默认音色")
        self.voice_cast_hint.setStyleSheet("color:#6B7280;font-size:12px;")
        cast_row.addWidget(self.voice_cast_hint)
        cast_row.addStretch()
        al.addLayout(form_row("角色音色", cast_row))
        self.voice_force_box = QCheckBox("已有配音的段也重跑")
        self.voice_force_box.setToolTip(
            "默认跳过已有 mp3 的段；勾上后会重新合成并覆盖该段")
        al.addWidget(self.voice_force_box)
        arow = QHBoxLayout()
        self.voice_save_btn = QPushButton("保存配音设置")
        connect_guarded(self.voice_save_btn.clicked,
                        lambda *_: self._save_voice_settings(),
                        on_error=lambda msg: self._report_error(msg),
                        label="保存配音设置")
        arow.addWidget(self.voice_save_btn)
        self.voice_hint = QLabel("每段一条 mp3；字幕导出 SRT，不烧进视频")
        self.voice_hint.setStyleSheet("color:#6B7280;font-size:12px;")
        arow.addWidget(self.voice_hint)
        arow.addStretch()
        al.addLayout(arow)
        self._load_voice_settings()
        v.addWidget(self.voice_panel)

        # ③ 分镜参数
        pcard, pl = vertical_card("分镜参数", self)
        r1 = QVBoxLayout()
        r1.setSpacing(10)
        self.scheme_box = QComboBox()
        # 方案名由流程配置提供，key / apply_scheme 行为不变；hint 仍取内置版本。
        for _key, _s in drama_flow.prompt_schemes_from_flow(self._flow).items():
            self.scheme_box.addItem(str(_s.get("name") or _key), _key)
        self.scheme_box.setFixedWidth(200)
        self.scheme_box.setToolTip(
            "换一套创作要求：与「提示词」里的模板叠加，不覆盖你改过的内容")
        connect_guarded(self.scheme_box.currentIndexChanged,
                        self._on_scheme_changed, label="提示词方案")
        r1.addLayout(form_row("提示词方案", self.scheme_box))
        self.scheme_hint_label = QLabel("")
        self.scheme_hint_label.setObjectName("Caption")
        self.scheme_hint_label.setWordWrap(True)
        r1.addWidget(self.scheme_hint_label)
        self.dur_box = QComboBox()
        for sec in dsc.SEGMENT_SECONDS:
            self.dur_box.addItem(f"{sec} 秒", sec)
        self.dur_box.setFixedWidth(110)
        self.dur_box.setToolTip("每段分镜的目标时长；台词多时模型会压缩动作，不加时长")
        r1.addLayout(form_row("每段时长", self.dur_box))

        self.count_mode = QComboBox()
        self.count_mode.addItem("AI 自动匹配段数", 0)
        self.count_mode.addItem("指定段数", 1)
        self.count_mode.setFixedWidth(150)
        count_row = QHBoxLayout()
        count_row.setSpacing(8)
        count_row.addLayout(form_row("分段数量", self.count_mode))
        self.count_spin = QSpinBox()
        self.count_spin.setRange(1, 60)
        self.count_spin.setValue(6)
        self.count_spin.setFixedWidth(80)
        self.count_spin.setVisible(False)
        count_row.addWidget(self.count_spin)
        count_row.addStretch()
        r1.addLayout(count_row)

        retry_row = QHBoxLayout()
        retry_row.setSpacing(8)
        self.retry_spin = QSpinBox()
        self.retry_spin.setRange(0, 3)
        self.retry_spin.setValue(1)
        self.retry_spin.setFixedWidth(70)
        self.retry_spin.setToolTip("单步失败后重试次数；401/余额不足不重试")
        retry_row.addLayout(form_row("失败重试", self.retry_spin))
        retry_row.addStretch()
        r1.addLayout(retry_row)
        pl.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(10)
        self.product_edit = QLineEdit()
        self.product_edit.setPlaceholderText(
            "可选：要植入的产品 / 品牌名，例如「XX 胶原蛋白肽」")
        self.product_edit.setToolTip(
            "填了才会做产品替换；植入段会自动标 [🛒植入]，并在末尾给植入报告")
        r2.addLayout(form_row("产品替换", self.product_edit))
        pl.addLayout(r2)

        r3 = QGridLayout()
        r3.setHorizontalSpacing(12)
        r3.setVerticalSpacing(6)
        self.cb_fix = QCheckBox("纠错")
        self.cb_fix.setChecked(True)
        self.cb_fix.setToolTip("只改错别字、标点、同音误识别，不改剧情")
        self.cb_polish = QCheckBox("洗稿")
        self.cb_polish.setChecked(True)
        self.cb_polish.setToolTip("保留剧情换表达，避免和原剧撞词")
        self.cb_product = QCheckBox("产品替换")
        self.cb_product.setChecked(True)
        self.cb_assets = QCheckBox("角色 / 场景 / 道具卡")
        self.cb_assets.setChecked(True)
        self.cb_video = QCheckBox("英文视频提示词")
        self.cb_video.setChecked(True)
        self.cb_video.setToolTip("每段一条纯英文 tag，可直接喂给视频生成模型")
        r3.addWidget(self.cb_fix, 0, 0)
        r3.addWidget(self.cb_polish, 0, 1)
        r3.addWidget(self.cb_product, 0, 2)
        r3.addWidget(self.cb_assets, 1, 0, 1, 2)
        r3.addWidget(self.cb_video, 1, 2)
        pl.addLayout(r3)

        r4 = QVBoxLayout()
        r4.setSpacing(10)
        self.prefix_edit = QLineEdit()
        self.prefix_edit.setPlaceholderText("可选：视频提示词前缀，例如 cinematic, 35mm film")
        r4.addLayout(form_row("提示词前缀", self.prefix_edit))
        self.suffix_edit = QLineEdit()
        self.suffix_edit.setPlaceholderText("可选：后缀，例如 film grain, shallow depth of field")
        r4.addLayout(form_row("提示词后缀", self.suffix_edit))
        pl.addLayout(r4)

        self.script_est = QLabel("")
        self.script_est.setObjectName("Caption")
        self.script_est.setWordWrap(True)
        pl.addWidget(self.script_est)
        self._load_scheme()
        v.addWidget(pcard)

        # ④ 生成
        rcard, rl = vertical_card("生成", self)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        self.script_run_btn = QPushButton("开始生成分镜")
        self.script_run_btn.setObjectName("Primary")
        self.script_run_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        connect_guarded(self.script_run_btn.clicked, lambda *_: self._run_script(),
                        on_error=lambda msg: self._report_error(msg),
                        label="生成分镜")
        grid.addWidget(self.script_run_btn, 0, 0)
        self.script_stop_btn = QPushButton("停止")
        self.script_stop_btn.setEnabled(False)
        connect_guarded(self.script_stop_btn.clicked, lambda *_: self._stop_script(),
                        on_error=lambda msg: self._report_error(msg),
                        label="停止生成")
        grid.addWidget(self.script_stop_btn, 0, 1)
        self.script_xlsx_btn = QPushButton("导出 Excel")
        self.script_xlsx_btn.setEnabled(False)
        connect_guarded(self.script_xlsx_btn.clicked,
                        lambda *_: self._export_script("xlsx"),
                        on_error=lambda msg: self._report_error(msg),
                        label="导出 Excel")
        grid.addWidget(self.script_xlsx_btn, 1, 0)
        self.script_md_btn = QPushButton("导出 Markdown")
        self.script_md_btn.setEnabled(False)
        connect_guarded(self.script_md_btn.clicked,
                        lambda *_: self._export_script("md"),
                        on_error=lambda msg: self._report_error(msg),
                        label="导出 Markdown")
        grid.addWidget(self.script_md_btn, 1, 1)
        self.script_dir_btn = QPushButton("打开导出目录")
        connect_guarded(self.script_dir_btn.clicked,
                        lambda *_: self._open_script_dir(),
                        on_error=lambda msg: self._report_error(msg),
                        label="打开导出目录")
        self.script_img_btn = QPushButton("生成分镜图")
        self.script_img_btn.setToolTip("按每段的视频提示词出一张竖屏图；已有的段会跳过")
        self.script_img_btn.setEnabled(False)
        connect_guarded(self.script_img_btn.clicked,
                        lambda *_: self._generate_images(),
                        on_error=lambda msg: self._report_error(msg),
                        label="生成分镜图")
        grid.addWidget(self.script_img_btn, 2, 0)
        self.script_img_stop_btn = QPushButton("停止出图")
        self.script_img_stop_btn.setEnabled(False)
        connect_guarded(self.script_img_stop_btn.clicked,
                        lambda *_: self._stop_images(),
                        on_error=lambda msg: self._report_error(msg),
                        label="停止出图")
        grid.addWidget(self.script_img_stop_btn, 2, 1)
        self.script_imgdir_btn = QPushButton("打开图片目录")
        connect_guarded(self.script_imgdir_btn.clicked,
                        lambda *_: self._open_image_dir(),
                        on_error=lambda msg: self._report_error(msg),
                        label="打开图片目录")
        grid.addWidget(self.script_imgdir_btn, 3, 0)
        grid.addWidget(self.script_dir_btn, 3, 1)
        self.script_video_btn = QPushButton("生成分镜视频")
        self.script_video_btn.setToolTip(
            "按每段的视频提示词提交一条视频任务；已有的段会跳过，单段失败不影响其他段")
        self.script_video_btn.setEnabled(False)
        connect_guarded(self.script_video_btn.clicked,
                        lambda *_: self._generate_videos(),
                        on_error=lambda msg: self._report_error(msg),
                        label="生成分镜视频")
        grid.addWidget(self.script_video_btn, 4, 0)
        self.script_video_stop_btn = QPushButton("停止生视频")
        self.script_video_stop_btn.setEnabled(False)
        connect_guarded(self.script_video_stop_btn.clicked,
                        lambda *_: self._stop_videos(),
                        on_error=lambda msg: self._report_error(msg),
                        label="停止生视频")
        grid.addWidget(self.script_video_stop_btn, 4, 1)
        self.script_videodir_btn = QPushButton("打开视频目录")
        connect_guarded(self.script_videodir_btn.clicked,
                        lambda *_: self._open_video_dir(),
                        on_error=lambda msg: self._report_error(msg),
                        label="打开视频目录")
        grid.addWidget(self.script_videodir_btn, 5, 0)
        self.script_voice_btn = QPushButton("生成配音 + 字幕")
        self.script_voice_btn.setToolTip(
            "按每段台词合成一条 mp3；完成后按段落时长导出字幕.srt，不烧录进视频")
        self.script_voice_btn.setEnabled(False)
        connect_guarded(self.script_voice_btn.clicked,
                        lambda *_: self._generate_voice(),
                        on_error=lambda msg: self._report_error(msg),
                        label="生成配音")
        grid.addWidget(self.script_voice_btn, 6, 0)
        self.script_voice_stop_btn = QPushButton("停止配音")
        self.script_voice_stop_btn.setEnabled(False)
        connect_guarded(self.script_voice_stop_btn.clicked,
                        lambda *_: self._stop_voice(),
                        on_error=lambda msg: self._report_error(msg),
                        label="停止配音")
        grid.addWidget(self.script_voice_stop_btn, 6, 1)
        self.script_srt_btn = QPushButton("只导出字幕")
        self.script_srt_btn.setEnabled(False)
        connect_guarded(self.script_srt_btn.clicked,
                        lambda *_: self._export_srt(),
                        on_error=lambda msg: self._report_error(msg),
                        label="导出字幕")
        grid.addWidget(self.script_srt_btn, 7, 0)
        self.script_voicedir_btn = QPushButton("打开配音目录")
        connect_guarded(self.script_voicedir_btn.clicked,
                        lambda *_: self._open_voice_dir(),
                        on_error=lambda msg: self._report_error(msg),
                        label="打开配音目录")
        grid.addWidget(self.script_voicedir_btn, 7, 1)
        self.script_finish_btn = QPushButton("合成一集 · 送入剪辑")
        self.script_finish_btn.setToolTip(
            "把当前这集的 分镜视频 + 配音 按顺序拼成整集，"
            "登记到「剧集与分集」里，接着就能分析、规划、导出成片")
        self.script_finish_btn.setEnabled(False)
        connect_guarded(self.script_finish_btn.clicked,
                        lambda *_: self._compose_and_import(),
                        on_error=lambda msg: self._report_error(msg),
                        label="合成并送入剪辑")
        grid.addWidget(self.script_finish_btn, 8, 0, 1, 2)
        self.script_firstframe_btn = QPushButton("生成首帧图（视频用）")
        self.script_firstframe_btn.setToolTip(
            "按段生成单张首帧，不拼宫格；生视频勾了「用首帧图」时会把它"
            "作为 input_reference 传给接口，走图生视频")
        self.script_firstframe_btn.setEnabled(False)
        connect_guarded(self.script_firstframe_btn.clicked,
                        lambda *_: self._generate_first_frames(),
                        on_error=lambda msg: self._report_error(msg),
                        label="生成首帧图")
        grid.addWidget(self.script_firstframe_btn, 9, 0, 1, 2)
        self.script_batchlog_btn = QPushButton("批量记录")
        self.script_batchlog_btn.setToolTip(
            "查看以前的批量结果：每集产物、失败原因、打开目录、重跑失败集")
        connect_guarded(self.script_batchlog_btn.clicked,
                        lambda *_: self._open_batch_history(),
                        on_error=lambda msg: self._report_error(msg),
                        label="批量记录")
        grid.addWidget(self.script_batchlog_btn, 10, 0, 1, 2)
        rl.addLayout(grid)

        v.addWidget(rcard)
        v.addStretch(1)

        # ⑤ 分镜总览（放在右栏内容区，不跟参数挤在左栏）
        scard, sl = vertical_card("分镜总览", self)
        self.seg_table = QTableWidget(0, 5)
        self.seg_table.setHorizontalHeaderLabels(
            ("段落", "视频生成提示词", "角色", "场景", "道具"))
        self.seg_table.verticalHeader().setVisible(False)
        self.seg_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.seg_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.seg_table.setSelectionMode(QAbstractItemView.SingleSelection)
        hdr = self.seg_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for c in (2, 3, 4):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.seg_table.setMinimumHeight(280)
        self.seg_table.setSizePolicy(QSizePolicy.Policy.Expanding,
                                     QSizePolicy.Policy.Expanding)
        sl.addWidget(self.seg_table)
        connect_guarded(self.seg_table.itemSelectionChanged,
                        self._show_segment_detail, label="查看分镜")
        connect_guarded(self.seg_table.cellDoubleClicked,
                        lambda *_: self._open_segment_image(),
                        on_error=lambda msg: self._report_error(msg),
                        label="打开分镜图")

        self.seg_assets_info = QLabel("还没有生成过分镜")
        self.seg_assets_info.setObjectName("Caption")
        self.seg_assets_info.setWordWrap(True)
        sl.addWidget(self.seg_assets_info)

        self.seg_detail = QPlainTextEdit()
        self.seg_detail.setReadOnly(True)
        self.seg_detail.setMinimumHeight(130)
        self.seg_detail.setPlaceholderText(
            "选中上面任意一段，这里显示完整的镜头、台词与最终提示词。")
        sl.addWidget(self.seg_detail)
        self._script_content_l.addWidget(scard)

        # 输入与参数变化时，实时给出段数 / 总时长预估
        self.script_edit.textChanged.connect(self._update_script_est)
        self.dur_box.currentIndexChanged.connect(self._update_script_est)
        self.count_spin.valueChanged.connect(self._update_script_est)
        self.count_mode.currentIndexChanged.connect(self._on_count_mode)
        self._update_script_est()

    # ── 分档 ──────────────────────────────────────────────────
    def _sync_step(self, key: str):
        """各档互斥显示。key 取 'script' / 'reverse' / 'remake' / 'assets'
        / 'ep' / 'out'。

        剪辑两档才需要组件：第一次切过去时才检查，避免装着组件的机器
        一启动就白起一个剪辑服务进程。
        """
        self._view_script.setVisible(key == "script")
        self._view_reverse.setVisible(key == "reverse")
        self._view_remake.setVisible(key == "remake")
        self._view_assets.setVisible(key == "assets")
        self._view_ep.setVisible(key == "ep")
        self._view_out.setVisible(key == "out")
        if key == "assets" and hasattr(self, "assets_view"):
            self.assets_view.reload(announce=True)
        if key == "reverse" and hasattr(self, "reverse_view"):
            self.reverse_view.refresh_engine_hint()
            self.reverse_view._refresh_scheme_hint()
        if key in ("ep", "out") and not self._bundle_checked:
            self._bundle_checked = True
            QTimer.singleShot(0, self._check_bundle)

    def showEvent(self, e):                                    # noqa: N802
        super().showEvent(e)
        key = self.step_seg.value()
        if key == "assets" and hasattr(self, "assets_view"):
            self.assets_view.reload(announce=False)
        if key in ("ep", "out") and not self._bundle_checked:
            self._bundle_checked = True
            QTimer.singleShot(0, self._check_bundle)

    def apply_theme(self, mode: str):
        """分段控件与折叠条都是自绘的，切主题必须转交。"""
        self._mode = mode
        for w in (getattr(self, "step_seg", None),
                  getattr(self, "ai_key_panel", None),
                  getattr(self, "eng_fold", None),
                  getattr(self, "log_fold", None)):
            if w is not None:
                w.apply_theme(mode)
        for view in (getattr(self, "reverse_view", None),
                     getattr(self, "remake_view", None),
                     getattr(self, "assets_view", None)):
            if view is not None and hasattr(view, "apply_theme"):
                view.apply_theme(mode)
        if hasattr(self, "_step_labels"):
            self._refresh_step_styles()
        if hasattr(self, "work_status"):
            self._refresh_work_status()

    # ── 组件包 ────────────────────────────────────────────────

    def _check_bundle(self):
        """看组件在不在，在就顺手把服务起起来。

        ★ 演示模式（发版冒烟 / 自检）下既不下组件也不起进程。
          这条是被发版冒烟逼出来的：本机构建 17 个页面时，剪辑组件早就装好了，
          页面一构造就把剪辑服务真的拉起来（子进程 + IPC 读线程），
          冒烟跑完这些没停干净，进程退出码 3221226505（0xC0000409）
          直接把整条发版卡死在"冒烟没过"上 —— 而它其实全部构建通过了。
          自检也不该顺手起别人的服务进程，更不该真去下 420MB。
        """
        if getattr(self.ctx, "demo", False):
            self.dl_btn.setVisible(False)
            self.engine_state.setText("演示模式：不下载组件、不启动剪辑服务")
            self._set_operational(False)
            return
        if drama_bundle.is_installed():
            self.dl_btn.setVisible(False)
            self.dl_bar.setVisible(False)
            self.engine_state.setText("剪辑组件已就绪，正在启动服务…")
            self._start_bridge()
        else:
            self.dl_btn.setVisible(True)
            self.engine_state.setText(
                "首次使用需要下载剪辑组件（下载约 420MB，装完占 590MB 磁盘）。"
                "语音模型已打在包里，装完不用再等它下模型。"
                "不用的话不用下，流量捕手其余功能不受影响。")
            self._set_operational(False)

    def _download_bundle(self):
        # ★ 按钮不禁用，重复点要给话说（家规：禁用按钮=烂门禁，点了没反应像坏了）
        if self._busy:
            self.status.setText("组件正在下载中，不用重复点。")
            return
        self._busy = True
        self.dl_bar.setVisible(True)
        self.dl_bar.setValue(0)

        def job(w):
            dest = drama_bundle.zip_path()
            # 先清半成品：换源/升级后旧的记账本会让新包永远下不完整
            drama_bundle.clear_partials()
            drama_bundle.download(
                BUNDLE_URL, dest,
                on_progress=lambda pct, msg: w.emit_progress(pct, msg))
            w.emit_progress(100.0, "下载完成，正在解压…")
            drama_bundle.install(
                on_progress=lambda pct, msg: w.emit_progress(pct, msg))
            return str(drama_bundle.bundle_dir())

        w = Worker(job)
        connect_guarded(w.progress, self._on_dl_progress, label="组件下载进度")
        connect_guarded(w.done, self._on_dl_done, label="组件下载完成")
        connect_guarded(w.error, self._on_dl_error, label="组件下载失败")
        w.start()

    def _on_dl_progress(self, pct, msg):
        self.dl_bar.setValue(int(pct))
        self.engine_state.setText(f"下载中：{msg}")

    def _on_dl_done(self, _ret):
        self._busy = False
        self.dl_bar.setVisible(False)
        self.dl_btn.setVisible(False)
        self.engine_state.setText("剪辑组件已就绪，正在启动服务…")
        append_log(self.log, "剪辑组件安装完成")
        self._start_bridge()

    def _on_dl_error(self, msg):
        self._busy = False
        self.dl_bar.setVisible(False)
        self.engine_state.setText(f"下载失败：{msg}")
        append_log(self.log, f"组件下载失败：{msg}")
        # 失败要能重试，且半成品清掉（留着会让下次从错误的块继续）
        drama_bundle.clear_partials()

    # ── 服务进程 ──────────────────────────────────────────────

    def _start_bridge(self):
        def job(w):
            data_dir = drama_bundle.data_dir()
            data_dir.mkdir(parents=True, exist_ok=True)
            br = DramaBridge(
                exe=drama_bundle.service_exe(),
                resources_dir=drama_bundle.resources_dir(),
                data_dir=data_dir,
                on_progress=lambda p: self._sig.progress.emit(p),
                on_log=lambda p: self._sig.logline.emit(p),
                on_disconnect=lambda: self._sig.dead.emit(),
            )
            br.start(timeout=40.0)
            # 组件包里带的是 base 档，不钉住的话默认档 small 会让分析一上来就报缺模型
            drama_bridge.apply_defaults(br)
            w.emit_progress(100.0, "服务已就绪")
            return br

        w = Worker(job)
        connect_guarded(w.done, self._on_bridge_up, label="剪辑服务启动完成")
        connect_guarded(w.error, self._on_bridge_fail, label="剪辑服务启动失败")
        w.start()

    def _on_bridge_up(self, br):
        self._bridge = br
        self.engine_state.setText("剪辑服务已就绪")
        append_log(self.log, "剪辑服务已启动，可以开始分析")
        self._set_operational(True)
        self._refresh_projects()

    def _on_bridge_fail(self, msg):
        self.engine_state.setText(f"剪辑服务启动失败：{msg}")
        append_log(self.log, f"服务启动失败：{msg}")
        self._set_operational(False)

    def _on_dead(self):
        self._bridge = None
        self.engine_state.setText("剪辑服务已断开，请重新打开本页")
        append_log(self.log, "剪辑服务连接断开")
        self._set_operational(False)

    def _bridge_or_warn(self):
        """按钮点了才判定，并按缺什么说不同的话（灰着不动是甩锅，不是门禁）。"""
        if self._bridge is not None and self._bridge.running:
            return self._bridge
        if not drama_bundle.is_installed():
            QMessageBox.information(
                self, "先装一下剪辑组件",
                "短剧成片需要一套剪辑组件，第一次用才下：下载约 420MB，"
                "装完占 590MB 磁盘。语音模型已打在包里，\n"
                "装完就能直接转写，不用再等它现下模型。\n\n"
                "点上面那个「下载剪辑组件」按钮，下完就能用了。\n"
                "不用这个功能的话不用下，流量捕手其余功能不受影响。")
        else:
            QMessageBox.information(
                self, "剪辑服务还没就绪",
                "剪辑组件装好了，但服务进程还没起来。\n\n"
                "一般是刚打开软件还在启动，稍等几秒再点一次就行；"
                "一直这样就把软件重开一下。")
        return None

    def _set_operational(self, ok: bool):
        """★ 项目铁律：禁用按钮 = 烂门禁。点了没反应，客户只会以为软件坏了。

        所以这里刻意**不做** setEnabled(False) —— 本页所有按钮永远可点。
        组件没装 / 服务没起来时，点了由 _bridge_or_warn 弹窗说明情况并给下一步，
        那才叫门禁；灰着不动是甩锅。
        """
        # 只记状态给文案用，不动按钮的可点性
        self._engine_ok = bool(ok)
        self.new_btn.setToolTip("选一个装着整部剧的文件夹")
        self.analyze_btn.setToolTip("逐集转写台词、切场景、读画面字幕，并给场景打冲突分")
        self.export_btn.setToolTip("先出几条角度不同的方案，再渲染成 9:16 竖屏成片")
        self.script_run_btn.setToolTip(
            "按勾选的步骤把剧本变成分镜稿、资产卡与英文视频提示词；"
            "不需要剪辑组件，也不会下载任何东西")

    # ── 项目 ──────────────────────────────────────────────────

    def _refresh_projects(self):
        br = self._bridge_or_warn()
        if br is None:
            return

        def job(w):
            return br.call("project.list", {}, timeout=30)

        w = Worker(job)
        connect_guarded(w.done, self._fill_projects, label="刷新剧集列表")
        connect_guarded(w.error, self._rpc_error, label="刷新剧集失败")
        w.start()

    def _fill_projects(self, rows):
        self._projects = list(rows or [])
        t = self.proj_table
        t.setRowCount(0)
        for row in self._projects:
            n = t.rowCount()
            t.insertRow(n)
            t.setItem(n, 0, QTableWidgetItem(str(row.get("name") or "")))
            t.setItem(n, 1, QTableWidgetItem(str(row.get("source_path") or "")))
            t.setItem(n, 2, QTableWidgetItem(str(row.get("episode_count") or 0)))
            t.setItem(n, 3, QTableWidgetItem(str(row.get("status") or "")))
        if not self._projects:
            self.status.setText("还没有剧集项目。点「新增剧集」，"
                            "选一个装着整部剧的文件夹（文件夹名就是剧名）。")
        else:
            self.status.setText(f"共 {len(self._projects)} 部剧")
        # 默认选第一行，集列表跟着亮
        if self._projects:
            t.selectRow(0)
            self._on_pick_project()

    def _on_pick_project(self):
        row = self.proj_table.currentRow()
        if row < 0 or row >= len(self._projects):
            return
        self._pid = self._projects[row].get("id")
        self._load_episodes()

    def _new_project(self):
        if not require_feature(self, "drama", "短剧成片"):
            return
        d = QFileDialog.getExistingDirectory(
            self, "选择装着整部剧的文件夹（文件夹名就是剧名）")
        if not d:
            return
        src = Path(d)

        def job(w):
            br = self._bridge
            # source_path 在库里是 UNIQUE，同一目录不能建两个项目
            for old in br.call("project.list", {}, timeout=30) or []:
                if old.get("source_path") == str(src):
                    return {"dupe": True, "name": old.get("name")}
            proj = br.call("project.create",
                           {"name": src.name, "source_path": str(src)},
                           timeout=60)
            w.emit_progress(50.0, "正在扫描集…")
            br.call("project.scan_episodes",
                    {"project_id": proj.get("id")}, timeout=600)
            return {"dupe": False, "project": proj}

        w = Worker(job)
        connect_guarded(w.done, self._on_new_done, label="新增剧集完成")
        connect_guarded(w.error, self._rpc_error, label="新增剧集失败")
        self.status.setText("正在扫描剧集…")
        w.start()

    def _on_new_done(self, ret):
        if ret.get("dupe"):
            self.status.setText(f"这个文件夹已经建过剧集了（剧名：{ret.get('name')}）")
            append_log(self.log, "重复建项已跳过")
        else:
            self.status.setText("剧集已建好，集也扫完了")
            append_log(self.log, "新增剧集完成")
        self._refresh_projects()

    def _delete_project(self):
        br = self._bridge_or_warn()
        if br is None:
            return
        row = self.proj_table.currentRow()
        if row < 0 or row >= len(self._projects):
            return
        proj = self._projects[row]
        if QMessageBox.question(
                self, "删除剧集",
                f"删除《{proj.get('name')}》？\n"
                "这台机器上扫出来的转写与场景结果会一起删掉，素材文件不受影响。",
                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return

        def job(w):
            br.call("project.delete", {"project_id": proj.get("id")},
                    timeout=60)
            return True

        w = Worker(job)
        connect_guarded(w.done, lambda _r: self._refresh_projects(),
                        label="删除剧集完成")
        connect_guarded(w.error, self._rpc_error, label="删除剧集失败")
        w.start()

    # ── 集 ────────────────────────────────────────────────────

    def _load_episodes(self):
        br = self._bridge_or_warn()
        if br is None or not self._pid:
            return

        def job(w):
            return br.call("project.get", {"project_id": self._pid}, timeout=60)

        w = Worker(job)
        connect_guarded(w.done, self._fill_episodes, label="载入集列表")
        connect_guarded(w.error, self._rpc_error, label="载入集失败")
        w.start()

    def _fill_episodes(self, ret):
        eps = (ret or {}).get("episodes") or []
        self._episodes = eps
        t = self.ep_table
        t.setRowCount(0)
        for e in eps:
            n = t.rowCount()
            t.insertRow(n)
            t.setItem(n, 0, QTableWidgetItem(str(e.get("episode_number") or "")))
            t.setItem(n, 1, QTableWidgetItem(str(e.get("name") or "")))
            dur = e.get("duration") or 0
            t.setItem(n, 2, QTableWidgetItem(f"{dur:.1f}s" if dur else ""))
            t.setItem(n, 3, QTableWidgetItem(str(e.get("status") or "")))

    def _scan(self):
        br = self._bridge_or_warn()
        if br is None or not self._pid:
            return

        def job(w):
            return br.call("project.scan_episodes",
                           {"project_id": self._pid}, timeout=900)

        w = Worker(job)
        connect_guarded(w.done, lambda _r: self._load_episodes(),
                        label="扫描完成")
        connect_guarded(w.error, self._rpc_error, label="扫描失败")
        self.status.setText("正在扫描集…")
        w.start()

    # ── 分析 ──────────────────────────────────────────────────

    def _analyze(self):
        if not require_feature(self, "drama", "短剧成片"):
            return
        br = self._bridge_or_warn()
        if br is None or not self._pid:
            return

        pid = self._pid

        def job(w):
            # ★ 扫描完服务会自动起分析。客户再点一次会撞 -32205「已有进行中的任务」，
            #   把那条报成失败，客户看到的就是「分析失败」，可活儿其实正在跑。
            #   所以先看有没有现成的：有就跟着它，没有才提交。
            job_id = drama_bridge.find_active_job(br, "analysis")
            if job_id:
                w.emit_progress(1.0, "扫描完已自动开始分析，正在接着跑…")
            else:
                job_id = br.submit_job("analysis.start", {"project_id": pid},
                                       timeout=60)
                w.emit_progress(1.0, "分析已开始")
            deadline = time.time() + 7200
            last = -1
            while time.time() < deadline:
                st = br.job_state(job_id, timeout=30)
                state = st.get("status")
                pct = st.get("percent") or 0
                if isinstance(pct, (int, float)) and int(pct) != last:
                    last = int(pct)
                    w.emit_progress(float(pct), str(st.get("message") or ""))
                if drama_bridge.is_terminal(state):
                    return {"state": state, "job": st}
                time.sleep(2.0)
            return {"state": "timeout", "job": {}}

        w = Worker(job)
        connect_guarded(w.progress, self._on_job_progress, label="分析进度")
        connect_guarded(w.done, self._on_analyze_done, label="分析完成")
        connect_guarded(w.error, self._rpc_error, label="分析失败")
        self.status.setText("正在分析…先转写，再找场景和冲突点，几十集会比较久")
        w.start()

    def _on_analyze_done(self, ret):
        state = (ret or {}).get("state")
        # 成功态是 completed（服务端 infra/jobs.py 的字面量），不是 done
        if state == "completed":
            self.status.setText("分析完成，可以生成成片了")
            append_log(self.log, "分析完成")
            self._load_episodes()
            self._load_works()
        elif state == "timeout":
            self.status.setText("分析超时了（超过 2 小时）。可以分几集重跑一次")
            append_log(self.log, "分析超时")
        else:
            job = (ret or {}).get("job") or {}
            self.status.setText(f"分析没跑完：{job.get('message') or state}")
            append_log(self.log, f"分析失败：{job.get('message') or state}")
        self._load_episodes()

    # ── 成片 ──────────────────────────────────────────────────

    def _load_works(self):
        br = self._bridge_or_warn()
        if br is None or not self._pid:
            return

        def job(w):
            return br.call("export.list_works", {"project_id": self._pid},
                           timeout=60)

        w = Worker(job)
        connect_guarded(w.done, self._fill_works, label="载入成片列表")
        connect_guarded(w.error, self._rpc_error, label="载入成片失败")
        w.start()

    def _fill_works(self, rows):
        t = self.work_table
        t.setRowCount(0)
        for wk in (rows or []):
            n = t.rowCount()
            t.insertRow(n)
            t.setItem(n, 0, QTableWidgetItem(str(wk.get("title") or wk.get("id") or "")))
            t.setItem(n, 1, QTableWidgetItem(str(wk.get("mode") or "")))
            t.setItem(n, 2, QTableWidgetItem(str(wk.get("status") or "")))

    def _export(self):
        if not require_feature(self, "drama", "短剧成片"):
            return
        br = self._bridge_or_warn()
        if br is None or not self._pid:
            return
        # 导出要先用 LLM 出方案；没配 LLM 的剧这里会拿到明确原因，不静默
        pid = self._pid

        def job(w):
            w.emit_progress(2.0, "正在出方案…")
            try:
                plan_job = br.submit_job("narration.plan_variants",
                                         {"project_id": pid}, timeout=120)
                deadline = time.time() + 1800
                while time.time() < deadline:
                    st = br.job_state(plan_job, timeout=30)
                    if drama_bridge.is_terminal(st.get("status")):
                        break
                    time.sleep(2.0)
            except DramaBridgeError as exc:
                return {"ok": False, "reason": str(exc)}
            w.emit_progress(30.0, "方案好了，开始渲染成片…")
            try:
                job_id = br.submit_job("export.submit", {"project_id": pid},
                                       timeout=120)
            except DramaBridgeError as exc:
                return {"ok": False, "reason": str(exc)}
            deadline = time.time() + 7200
            last = -1
            while time.time() < deadline:
                st = br.job_state(job_id, timeout=30)
                state = st.get("status")
                pct = st.get("percent") or 0
                if isinstance(pct, (int, float)) and int(pct) != last:
                    last = int(pct)
                    w.emit_progress(30.0 + float(pct) * 0.7,
                                    str(st.get("message") or ""))
                if drama_bridge.is_terminal(state):
                    return {"ok": state == "completed", "state": state, "job": st}
                time.sleep(2.0)
            return {"ok": False, "state": "timeout", "job": {}}

        w = Worker(job)
        connect_guarded(w.progress, self._on_job_progress, label="导出进度")
        connect_guarded(w.done, self._on_export_done, label="导出完成")
        connect_guarded(w.error, self._rpc_error, label="导出失败")
        self.status.setText("正在出成片…")
        w.start()

    def _on_export_done(self, ret):
        ret = ret or {}
        if ret.get("ok"):
            self.status.setText("成片已生成，点「打开成片目录」看成品")
            append_log(self.log, "成片导出完成")
            self._load_works()
        else:
            why = ret.get("reason") or (ret.get("job") or {}).get("message") \
                or ret.get("state")
            self.status.setText(f"成片没出来：{why}")
            append_log(self.log, f"导出失败：{why}")

    # ── 剧本 → 分镜：输入与参数 ────────────────────────────────

    def _update_script_est(self, *_args):
        """实时给出字数 / 段数 / 总时长预估，别让客户点下去才发现要跑很久。"""
        text = self.script_edit.toPlainText() if hasattr(self, "script_edit") else ""
        n = len(re.sub(r"\s+", "", text or ""))
        self.script_info.setText(f"{n} 字")
        if n == 0:
            self.script_est.setText("先粘贴或导入一份剧本，这里会算出预计段数与总时长。")
            return
        sec = int(self.dur_box.currentData() or 10)
        if int(self.count_mode.currentData() or 0) == 1:
            count = int(self.count_spin.value())
            mode = "指定段数"
        else:
            count = max(1, round(n / max(1.0, sec * dsc.WPS)))
            mode = "AI 自动匹配"
        self.script_est.setText(
            f"全文 {n} 字 ≈ 口播 {n / dsc.WPS:.0f} 秒；{mode} → 预计 {count} 段，"
            f"每段 {sec} 秒，总时长 {count * sec} 秒。"
            "台词密集时会压缩动作、保留关键台词，不会自动加时长。")

    def _on_count_mode(self, *_args):
        self.count_spin.setVisible(int(self.count_mode.currentData() or 0) == 1)
        self._update_script_est()

    def _import_script_text(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "导入剧本", "", "文本文件 (*.txt *.md *.srt);;所有文件 (*.*)")
        if not path:
            return
        raw = Path(path).read_bytes()
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = raw.decode("utf-8", errors="replace")
        self.script_edit.setPlainText(text)
        self.status.setText(f"已导入：{Path(path).name}")
        append_log(self.log, f"[分镜] 导入剧本：{path}")

    def _import_script_docx(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "导入 Word 剧本", "", "Word 文档 (*.docx)")
        if not path:
            return
        try:
            text = _read_docx(path)
        except Exception as exc:                           # noqa: BLE001
            QMessageBox.warning(self, "读不了这个文档",
                                f"{exc}\n\n可以先把内容另存为 txt 再导入。")
            return
        if not text.strip():
            QMessageBox.warning(self, "文档里没有正文",
                                "这个 docx 里没读到文字（可能整篇是图片）。"
                                "可以先把内容复制成 txt 再导入。")
            return
        self.script_edit.setPlainText(text)
        self.status.setText(f"已导入：{Path(path).name}")
        append_log(self.log, f"[分镜] 导入 Word：{path}")

    def _clear_script(self):
        if self.script_edit.toPlainText().strip() and QMessageBox.question(
                self, "清空剧本",
                "清空当前剧本？已经生成的分镜结果不会被删。",
                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self.script_edit.clear()
        self.status.setText("剧本已清空")

    # ── 剧本 → 分镜：引擎与 Key ────────────────────────────────

    def _refresh_ai_key_edit(self):
        key = self.ai_engine_box.currentData() or "deepseek"
        saved = str((self.ctx.get_setting("geo_api_keys", {}) or {}).get(key, "") or "")
        self.ai_key_edit.setText(saved)
        spec = gm.ENGINE_SPECS.get(key)
        if spec is not None:
            self.ai_key_edit.setPlaceholderText(f"{spec.label} 的接口 Key（{spec.note}）")
        is_custom = key == gm.CUSTOM_KEY
        self.ai_custom_box.setVisible(is_custom)
        if is_custom:
            self.ai_base_edit.setText(str(self.ctx.get_setting("custom_base_url") or ""))
            self.ai_model_edit.setText(str(self.ctx.get_setting("custom_model") or ""))
            self.ai_key_edit.setPlaceholderText(
                "多数网关要填；Ollama / vLLM 这类本机服务可留空")
            self._set_ai_key_hint("填好地址与模型名后点「保存 Key」，可先点「测试连接」验一下", "")
        else:
            self._set_ai_key_hint("Key 与「文案仿写」共用一份，存在本机配置里", "")

    def _set_ai_key_hint(self, text: str, color: str):
        self.ai_key_hint.setText(text)
        self.ai_key_hint.setStyleSheet(f"color:{color or '#6B7280'};font-size:12px;")

    def _save_ai_key(self):
        keys = dict(self.ctx.get_setting("geo_api_keys", {}) or {})
        key = self.ai_engine_box.currentData() or "deepseek"
        keys[key] = self.ai_key_edit.text().strip()
        self.ctx.settings["geo_api_keys"] = keys
        if key == gm.CUSTOM_KEY:
            self.ctx.settings["custom_base_url"] = self.ai_base_edit.text().strip()
            self.ctx.settings["custom_model"] = self.ai_model_edit.text().strip()
        if self.ctx.save_settings():
            self._set_ai_key_hint("已保存到本机", "#2E7D32")
        else:
            self._set_ai_key_hint("保存失败（配置写入被拒绝）", "#DC2626")

    def _test_ai_connection(self):
        key = self.ai_engine_box.currentData() or "deepseek"
        if key == gm.CUSTOM_KEY:
            if not self.ai_base_edit.text().strip():
                self._set_ai_key_hint("先填「接口地址」，再点测试连接", "#B45309")
                return
            if not self.ai_model_edit.text().strip():
                self._set_ai_key_hint("先填「模型名」，再点测试连接", "#B45309")
                return
        self._save_ai_key()
        spec = gm.get_engine(key, self.ctx.settings)
        if spec is None:
            self._set_ai_key_hint(f"未知引擎：{key}", "#DC2626")
            return
        api_key = self.ai_key_edit.text().strip()
        model = self.ai_model_edit.text().strip() if key == gm.CUSTOM_KEY else ""
        self._set_ai_key_hint("正在测试连接…", "")

        def job(_w):
            return gm.test_connection(spec, api_key=api_key, model=model)

        w = Worker(job)
        connect_guarded(w.done, self._on_ai_test_done, label="测试连接")
        connect_guarded(w.error,
                        lambda m: self._set_ai_key_hint(f"测试出错：{m}", "#DC2626"),
                        label="测试连接失败")
        w.start()

    def _on_ai_test_done(self, ret):
        ok, msg = (ret if isinstance(ret, tuple) else (False, str(ret)))
        self._set_ai_key_hint(msg, "#2E7D32" if ok else "#DC2626")

    def _ai_api_keys(self) -> dict[str, str]:
        keys = dict(self.ctx.get_setting("geo_api_keys", {}) or {})
        v = self.ai_key_edit.text().strip()
        if v:
            keys[self.ai_engine_box.currentData() or "deepseek"] = v
        return keys

    def _ai_run_settings(self) -> dict:
        """按屏幕上的值跑，不要求先点保存。"""
        s = dict(self.ctx.settings)
        if (self.ai_engine_box.currentData() or "") == gm.CUSTOM_KEY:
            s["custom_base_url"] = self.ai_base_edit.text().strip()
            s["custom_model"] = self.ai_model_edit.text().strip()
        return s

    # ── 剧本 → 分镜：生图设置（S08） ─────────────────────────

    def _load_image_settings(self):
        s = self.ctx.settings
        self.img_base_edit.setText(str(s.get(dimg.KEY_BASE) or ""))
        self.img_model_box.setCurrentText(str(s.get(dimg.KEY_MODEL) or ""))
        self.img_key_edit.setText(str(s.get(dimg.KEY_KEY) or ""))
        size = str(s.get(dimg.KEY_SIZE) or dimg.DEFAULT_SIZE)
        idx = self.img_size_box.findData(size)
        if idx >= 0:
            self.img_size_box.setCurrentIndex(idx)
        else:
            self.img_size_box.setCurrentText(size)
        self.img_style_edit.setText(str(s.get(dimg.KEY_STYLE) or ""))

    # ── 资产库回填：勾选的资产注入 S08 提示词 ──────────────────
    def _load_asset_refs(self) -> list[dict]:
        raw = self.ctx.get_setting("drama_asset_refs", [])
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                return []
        if not isinstance(raw, list):
            return []
        out: list[dict] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("kind") or "").strip()
            name = str(item.get("name") or "").strip()
            if kind not in ("角色", "场景", "道具") or not name:
                continue
            out.append({
                "entry": str(item.get("entry") or ""),
                "kind": kind,
                "name": name,
                "tag": str(item.get("tag") or "").strip(),
                "feature": str(item.get("feature") or "").strip(),
            })
        return out

    def apply_asset_refs(self, refs):
        """把资产库勾选的资产存成本机参考；S08 按段匹配后注入英文形象设定。"""
        cleaned: list[dict] = []
        seen: set[tuple[str, str]] = set()
        for item in refs or []:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("kind") or "").strip()
            name = str(item.get("name") or "").strip()
            if kind not in ("角色", "场景", "道具") or not name:
                continue
            key = (kind, name)
            if key in seen:
                continue
            seen.add(key)
            cleaned.append({
                "entry": str(item.get("entry") or ""),
                "kind": kind,
                "name": name,
                "tag": str(item.get("tag") or "").strip(),
                "feature": str(item.get("feature") or "").strip(),
            })
        self._asset_refs = cleaned
        self.ctx.settings["drama_asset_refs"] = cleaned
        saved = self.ctx.save_settings()
        self._refresh_asset_ref_hint()
        if hasattr(self, "assets_view"):
            self.assets_view.refresh_ref_state()
        if cleaned:
            names = "、".join(f"{x['kind']} {x['name']}" for x in cleaned[:6])
            more = "…" if len(cleaned) > 6 else ""
            self.status.mark("ok")
            self.status.setText(
                f"已应用 {len(cleaned)} 个资产参考：{names}{more}；"
                f"S08 出图会按段注入形象设定")
            append_log(self.log, f"[资产库] 已应用生成参考：{names}{more}")
        else:
            self.status.mark("idle")
            self.status.setText("已清空资产参考，S08 回到纯提示词出图")
            append_log(self.log, "[资产库] 已清空生成参考")
        if not saved:
            append_log(self.log, "[资产库] 参考设置写入配置失败，仅本次运行有效")

    def _refresh_asset_ref_hint(self):
        if not hasattr(self, "img_ref_label"):
            return
        if not self._asset_refs:
            self.img_ref_label.setText(
                "资产参考：未启用（去「资产库」勾选角色 / 场景后可锁定形象）")
            self.img_ref_clear_btn.setVisible(False)
            return
        names = "、".join(f"{r['kind']} {r['name']}" for r in self._asset_refs[:6])
        more = "…" if len(self._asset_refs) > 6 else ""
        self.img_ref_label.setText(
            f"资产参考：{names}{more}（只对匹配到的分镜生效）")
        self.img_ref_clear_btn.setVisible(True)

    def _asset_ref_prompt(self, card: dsc.SegmentCard) -> str:
        """按当前分镜里出现的资产，拼一段英文形象约束；没有匹配就返回空。"""
        if not self._asset_refs:
            return ""
        pools = {
            "角色": set(card.characters or []),
            "场景": set(card.scenes or []),
            "道具": set(card.props or []),
        }
        labels = {"角色": "character", "场景": "location", "道具": "prop"}
        parts: list[str] = []
        for ref in self._asset_refs:
            kind = ref.get("kind") or ""
            name = ref.get("name") or ""
            if name not in pools.get(kind, set()):
                continue
            tag = str(ref.get("tag") or ref.get("feature") or "").strip()
            if not tag:
                continue
            parts.append(f"{labels[kind]} '{name}': {tag}")
        if not parts:
            return ""
        return "consistent design reference, " + "; ".join(parts)

    def _current_image_size(self) -> str:
        """下拉里选「9:16」存的是 1024x1536；手输尺寸按原样认。"""
        text = self.img_size_box.currentText().strip()
        m = re.search(r"\d{2,5}\s*[x×*]\s*\d{2,5}", text, flags=re.I)
        if m:
            return m.group(0).replace(" ", "").replace("×", "x").replace("*", "x")
        if not text:
            return dimg.DEFAULT_SIZE
        data = str(self.img_size_box.currentData() or "")
        if re.fullmatch(r"\d{2,5}x\d{2,5}", data):
            return data
        return dimg.DEFAULT_SIZE

    def _image_run_settings(self) -> dict:
        """按屏幕上的值跑，不要求先点保存。"""
        s = dict(self.ctx.settings)
        s[dimg.KEY_BASE] = self.img_base_edit.text().strip()
        s[dimg.KEY_MODEL] = self.img_model_box.currentText().strip()
        s[dimg.KEY_KEY] = self.img_key_edit.text().strip()
        s[dimg.KEY_SIZE] = self._current_image_size()
        s[dimg.KEY_STYLE] = self.img_style_edit.text().strip()
        return s

    def _save_image_settings(self):
        s = self._image_run_settings()
        for key in (dimg.KEY_BASE, dimg.KEY_MODEL, dimg.KEY_KEY,
                    dimg.KEY_SIZE, dimg.KEY_STYLE):
            self.ctx.settings[key] = s[key]
        if self.ctx.save_settings():
            self.img_hint.setText("已保存到本机")
            self.img_hint.setStyleSheet("color:#2E7D32;font-size:12px;")
        else:
            self.img_hint.setText("保存失败（配置写入被拒绝）")
            self.img_hint.setStyleSheet("color:#DC2626;font-size:12px;")

    # ── 剧本 → 分镜：生视频设置（S10） ────────────────────────
    def _load_video_settings(self):
        s = self.ctx.settings
        self.vid_base_edit.setText(str(s.get(dvid.KEY_BASE) or ""))
        model = str(s.get(dvid.KEY_MODEL) or "")
        if model:
            self.vid_model_box.setCurrentText(model)
        self.vid_key_edit.setText(str(s.get(dvid.KEY_KEY) or ""))
        size = str(s.get(dvid.KEY_SIZE) or dvid.DEFAULT_SIZE)
        idx = self.vid_size_box.findData(size)
        if idx >= 0:
            self.vid_size_box.setCurrentIndex(idx)
        try:
            dur = int(s.get(dvid.KEY_DURATION) or 5)
        except (TypeError, ValueError):
            dur = 5
        idx = self.vid_dur_box.findData(dur)
        if idx >= 0:
            self.vid_dur_box.setCurrentIndex(idx)
        self.vid_audio_box.setChecked(bool(s.get(dvid.KEY_AUDIO)))
        self.vid_ff_box.setChecked(bool(s.get(dvid.KEY_FIRST, True)))

    def _video_run_settings(self) -> dict:
        s = dict(self.ctx.settings)
        s[dvid.KEY_BASE] = self.vid_base_edit.text().strip()
        s[dvid.KEY_MODEL] = self.vid_model_box.currentText().strip()
        s[dvid.KEY_KEY] = self.vid_key_edit.text().strip()
        s[dvid.KEY_SIZE] = str(self.vid_size_box.currentData()
                               or dvid.DEFAULT_SIZE)
        s[dvid.KEY_DURATION] = int(self.vid_dur_box.currentData() or 5)
        s[dvid.KEY_AUDIO] = self.vid_audio_box.isChecked()
        s[dvid.KEY_FIRST] = self.vid_ff_box.isChecked()
        return s

    def _save_video_settings(self):
        s = self._video_run_settings()
        for key in (dvid.KEY_BASE, dvid.KEY_MODEL, dvid.KEY_KEY,
                    dvid.KEY_SIZE, dvid.KEY_DURATION, dvid.KEY_AUDIO,
                    dvid.KEY_FIRST):
            self.ctx.settings[key] = s[key]
        if self.ctx.save_settings():
            self.vid_hint.setText("已保存到本机")
            self.vid_hint.setStyleSheet("color:#2E7D32;font-size:12px;")
        else:
            self.vid_hint.setText("保存失败（配置写入被拒绝）")
            self.vid_hint.setStyleSheet("color:#DC2626;font-size:12px;")

    def _open_video_dir(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(dvid.output_dir())))

    # ── 剧本 → 分镜：配音与字幕设置（S12） ────────────────────
    def _load_voice_settings(self):
        s = self.ctx.settings
        self.voice_base_edit.setText(str(s.get(dvoc.KEY_BASE) or ""))
        model = str(s.get(dvoc.KEY_MODEL) or "")
        if model:
            self.voice_model_box.setCurrentText(model)
        self.voice_key_edit.setText(str(s.get(dvoc.KEY_KEY) or ""))
        voice = str(s.get(dvoc.KEY_VOICE) or dvoc.DEFAULT_VOICE)
        idx = self.voice_voice_box.findData(voice)
        if idx >= 0:
            self.voice_voice_box.setCurrentIndex(idx)
        try:
            speed = float(s.get(dvoc.KEY_SPEED) or dvoc.DEFAULT_SPEED)
        except (TypeError, ValueError):
            speed = dvoc.DEFAULT_SPEED
        idx = self.voice_speed_box.findData(speed)
        self.voice_speed_box.setCurrentIndex(idx if idx >= 0 else 2)
        self._refresh_cast_hint()

    def _voice_run_settings(self) -> dict:
        s = dict(self.ctx.settings)
        s[dvoc.KEY_BASE] = self.voice_base_edit.text().strip()
        s[dvoc.KEY_MODEL] = self.voice_model_box.currentText().strip()
        s[dvoc.KEY_KEY] = self.voice_key_edit.text().strip()
        s[dvoc.KEY_VOICE] = str(self.voice_voice_box.currentData()
                                or dvoc.DEFAULT_VOICE)
        s[dvoc.KEY_SPEED] = float(self.voice_speed_box.currentData()
                                  or dvoc.DEFAULT_SPEED)
        return s

    def _save_voice_settings(self):
        s = self._voice_run_settings()
        for key in (dvoc.KEY_BASE, dvoc.KEY_MODEL, dvoc.KEY_KEY,
                    dvoc.KEY_VOICE, dvoc.KEY_SPEED):
            self.ctx.settings[key] = s[key]
        if self.ctx.save_settings():
            self.voice_hint.setText("已保存到本机")
            self.voice_hint.setStyleSheet("color:#2E7D32;font-size:12px;")
        else:
            self.voice_hint.setText("保存失败（配置写入被拒绝）")
            self.voice_hint.setStyleSheet("color:#DC2626;font-size:12px;")

    def _refresh_cast_hint(self):
        n = len(dvoc.cast_from_settings(self.ctx.settings))
        self.voice_cast_hint.setText(
            "全部角色用默认音色" if not n else f"{n} 个角色已单独分配")

    def _open_voice_cast(self):
        result = self._script_result
        speakers = dvoc.result_speakers(result) if result is not None else []
        if not speakers:
            QMessageBox.information(
                self, "还没有角色",
                "先生成一次分镜；有台词和说话人之后才能分配音色。")
            return
        cast = dvoc.cast_from_settings(self.ctx.settings)
        dlg = _CastDialog(
            speakers, cast,
            str(self.voice_voice_box.currentData() or dvoc.DEFAULT_VOICE),
            float(self.voice_speed_box.currentData() or dvoc.DEFAULT_SPEED),
            self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new_cast = dlg.cast()
        self.ctx.settings[dvoc.CAST_KEY] = new_cast
        saved = self.ctx.save_settings()
        self._refresh_cast_hint()
        if saved:
            n = len(new_cast)
            msg = (f"角色音色已保存：{n} 个角色单独分配" if n
                   else "已恢复为全部角色使用默认音色")
            self.status.setText(msg)
            append_log(self.log, f"[配音] {msg}")
        else:
            QMessageBox.warning(self, "保存失败",
                                "配置写入被拒绝，角色音色这次没有保存。")

    def _open_voice_dir(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(dvoc.output_dir())))

    def _open_image_dir(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(dimg.output_dir())))

    def _open_segment_image(self):
        row = self.seg_table.currentRow()
        if row < 0:
            return
        path = dimg.segment_image_path(row + 1)
        if not path.is_file():
            self.status.setText("这一段还没有出图，点「生成分镜图」。")
            return
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _sync_grid_step(self):
        """宫格图步骤的状态跟着磁盘上的图走，不跟文本链路一起标完成。"""
        if getattr(self, "_img_busy", False):
            return
        result = self._script_result
        has_any = bool(result and result.segments) and any(
            dimg.segment_image_path(i + 1).is_file()
            for i in range(len(result.segments)))
        self._mark_step("grid", "done" if has_any else "pending")

    # ── 剧本 → 分镜：生成 ────────────────────────────────────

    def _run_script(self):
        if not require_feature(self, "drama", "剧本生成分镜"):
            return
        if self._script_busy:
            self.status.setText("正在生成中，不用重复点。要中断就点「停止」。")
            return
        source = self.script_edit.toPlainText().strip()
        if not source:
            QMessageBox.information(self, "还没有剧本",
                                    "先把剧本粘贴到上面的输入框，或点「导入 txt / md」"
                                    "选一个文件。")
            return

        engine = self.ai_engine_box.currentData() or "deepseek"
        keys = self._ai_api_keys()
        run_settings = self._ai_run_settings()
        problem = dsc.engine_problem(engine, run_settings, keys)
        if problem:
            QMessageBox.warning(self, "生成前还差一步", problem)
            return

        sec = int(self.dur_box.currentData() or 10)
        target = int(self.count_spin.value()) \
            if int(self.count_mode.currentData() or 0) == 1 else 0
        product = self.product_edit.text().strip()
        prefix = self.prefix_edit.text().strip()
        suffix = self.suffix_edit.text().strip()

        self._script_mode = "full"
        self._rerun_key = ""
        self._reset_steps()
        append_log(self.log, f"[分镜] 开始：{engine} / 每段 {sec} 秒 / "
                             f"{'指定 ' + str(target) + ' 段' if target else '自动匹配段数'}")

        args = dict(
            engine=engine, api_keys=keys,
            models=dict(self.ctx.get_setting("geo_models", {}) or {}),
            settings=run_settings, segment_seconds=sec, target_count=target,
            product=product, do_fix=self.cb_fix.isChecked(),
            do_polish=self.cb_polish.isChecked(),
            do_product=self.cb_product.isChecked(),
            do_assets=self.cb_assets.isChecked(),
            do_video=self.cb_video.isChecked(),
            prefix=prefix, suffix=suffix,
            prompts=self._run_prompts(),
            retries=int(self.retry_spin.value()),
        )
        # 校验全部通过、真正要起任务时才开始计时，早退不留陈旧 timer。
        self._stage_timers["分镜"] = drama_net.StageTimer("分镜")
        if not self._launch_script_task(
                lambda on_prog: dsc.run_pipeline(
                    source, **args, progress=on_prog,
                    should_stop=lambda: self._script_stop),
                "正在生成分镜…先改文本，再拉片，最后出英文提示词。"):
            self._stage_timers.pop("分镜", None)

    def _prompt_overrides(self) -> dict:
        data = self.ctx.get_setting("drama_prompts", {}) or {}
        return dict(data) if isinstance(data, dict) else {}

    def _current_scheme(self) -> str:
        return str(self.scheme_box.currentData() or dsc.PROMPT_SCHEME_DEFAULT)

    def _load_scheme(self):
        key = str(self.ctx.get_setting("drama_prompt_scheme", "") or "")
        idx = self.scheme_box.findData(key)
        self.scheme_box.setCurrentIndex(idx if idx >= 0 else 0)
        self._refresh_scheme_hint()

    def _on_scheme_changed(self, *_args):
        self.ctx.settings["drama_prompt_scheme"] = self._current_scheme()
        try:
            self.ctx.save_settings()
        except Exception:                                   # noqa: BLE001
            pass
        self._refresh_scheme_hint()

    def _refresh_scheme_hint(self):
        hint = dsc.scheme_hint(self._current_scheme())
        self.scheme_box.setToolTip(
            hint or "默认模板；点右上「提示词」可以逐步骤改模板")
        self.scheme_hint_label.setText(hint)
        self.scheme_hint_label.setVisible(bool(hint))

    def _run_prompts(self) -> dict:
        """模板基底来自流程配置，客户 drama_prompts 覆盖优先，再叠当前方案。

        方案 hint 仍由 dsc.apply_scheme 取内置版本，远程缓存里的 hint 不参与
        生成；本页只做「显示层 + 模板基底配置驱动」，不动真实请求链路。
        """
        base = drama_flow.prompt_specs_from_flow(self._flow)
        overrides = self._prompt_overrides()
        prompts: dict[str, dict] = {}
        for key, spec in base.items():
            if not isinstance(spec, dict):
                continue
            item = {"system": str(spec.get("system") or ""),
                    "user": str(spec.get("user") or "")}
            ov = overrides.get(key)
            if isinstance(ov, dict):
                for field in ("system", "user"):
                    value = str(ov.get(field) or "")
                    if value:
                        item[field] = value
            prompts[key] = item
        for key, ov in overrides.items():        # 客户多出来的键也不丢
            if key not in prompts and isinstance(ov, dict):
                prompts[key] = dict(ov)
        return dsc.apply_scheme(prompts, self._current_scheme())

    def _open_prompt_settings(self):
        dlg = _PromptSettingsDialog(self, self.ctx)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.status.mark("ok")
            self.status.setText("提示词已保存，下次生成或重跑会使用新模板。")

    def _launch_script_task(self, task_fn, start_msg: str) -> bool:
        """统一入口：抢锁、置忙、接信号。重复点只会有一次真正执行。"""
        if getattr(self, "_img_busy", False):
            self.status.setText("还在出图，等它结束或点「停止出图」。")
            return False
        if getattr(self, "_video_busy", False):
            self.status.setText("还在生视频，等它结束或点「停止生视频」。")
            return False
        if getattr(self, "_voice_busy", False):
            self.status.setText("还在配音，等它结束或点「停止配音」。")
            return False
        if not self._script_lock.acquire(blocking=False):
            self.status.setText("已有任务在跑，等它结束或点「停止」。")
            return False
        self._script_busy = True
        self._script_stop = False
        self.script_run_btn.setEnabled(False)
        self.script_stop_btn.setEnabled(True)
        self.script_auto_btn.setEnabled(False)
        self.script_img_btn.setEnabled(False)
        self.script_video_btn.setEnabled(False)
        self.script_voice_btn.setEnabled(False)
        self.script_xlsx_btn.setEnabled(False)
        self.script_md_btn.setEnabled(False)
        self.script_srt_btn.setEnabled(False)
        self.script_finish_btn.setEnabled(False)
        self.script_firstframe_btn.setEnabled(False)
        self.script_progress.setValue(1)
        self._refresh_step_enabled()
        self._set_work_status("运行中", "run")
        self.status.mark("idle")
        self.status.setText(start_msg)
        append_log(self.log, f"[分镜] {start_msg}")

        def task(worker):
            def on_prog(done, total, text):
                pct = (done / total * 100.0) if total else 0.0
                worker.emit_progress(max(1.0, pct), text)
            return task_fn(on_prog)

        w = Worker(task)
        connect_guarded(w.progress, self._on_script_progress, label="分镜进度")
        connect_guarded(w.done, self._on_script_done, label="分镜完成")
        connect_guarded(w.error, self._on_script_error, label="分镜失败")
        connect_guarded(w.finished, self._on_script_finished, label="分镜收尾")
        try:
            w.start()
        except Exception as exc:                             # noqa: BLE001
            if self._script_lock.locked():
                self._script_lock.release()
            self._on_script_error(str(exc))
            self._on_script_finished()
            return False
        return True

    def _rerun_step(self, step: str):
        if not require_feature(self, "drama", "剧本生成分镜"):
            return
        if self._script_busy:
            self.status.setText("正在跑，等它结束或点「停止」再重跑。")
            return
        base = self._script_result
        source = self.script_edit.toPlainText().strip()
        if not source and base is None:
            QMessageBox.information(self, "还没有剧本",
                                    "先粘贴或导入一份剧本，再重跑这一步。")
            return
        if step in ("assets", "video", "concat") and not (base and base.segments):
            QMessageBox.information(self, "还没有分镜",
                                    "先完整生成一次分镜，再重跑这一步。")
            return
        if step == "product" and not self.product_edit.text().strip():
            QMessageBox.information(self, "缺少产品名",
                                    "S03 需要产品名，先在上面的「产品替换」里填上。")
            return

        engine = self.ai_engine_box.currentData() or "deepseek"
        keys = self._ai_api_keys()
        run_settings = self._ai_run_settings()
        problem = dsc.engine_problem(engine, run_settings, keys)
        if problem:
            QMessageBox.warning(self, "重跑前还差一步", problem)
            return

        sec = int(self.dur_box.currentData() or 10)
        target = int(self.count_spin.value()) \
            if int(self.count_mode.currentData() or 0) == 1 else 0
        product = self.product_edit.text().strip()
        prefix = self.prefix_edit.text().strip()
        suffix = self.suffix_edit.text().strip()
        retries = int(self.retry_spin.value())
        labels = {"assets": "S05–S07 资产卡"}
        label = labels.get(step, _STEP_META.get(step, ("", step))[1])

        self._script_mode = "step"
        self._rerun_key = step
        self._prepare_rerun_steps(step)
        append_log(self.log, f"[分镜] 单步重跑：{label}")
        if self._launch_script_task(
                lambda on_prog: dsc.rerun_step(
                    base, step, source=source, engine=engine, api_keys=keys,
                    models=dict(self.ctx.get_setting("geo_models", {}) or {}),
                    settings=run_settings, product=product, prefix=prefix,
                    suffix=suffix, prompts=self._run_prompts(),
                    segment_seconds=sec, target_count=target,
                    retries=retries, progress=on_prog,
                    should_stop=lambda: self._script_stop),
                f"正在重跑 {label}…"):
            self._set_work_status(f"重跑 {label}", "run")

    def _stop_script(self):
        self._script_stop = True
        self.script_stop_btn.setEnabled(False)
        self._set_work_status("停止中", "warn")
        self.status.setText("正在停止…（已经发出去的请求会跑完）")

    # ── 剧本 → 分镜：一键全流程（分镜 → 出图 → 导出） ─────────

    def _run_auto_flow(self):
        """一条龙跑完；任一步不成就在那一步停下，并把原因写清楚。"""
        if not require_feature(self, "drama", "剧本生成分镜"):
            return
        if self._script_busy or self._img_busy or self._video_busy or self._voice_busy:
            self.status.setText("还在跑，等它结束或点「停止」再点一键全流程。")
            return
        if not self.script_edit.toPlainText().strip():
            QMessageBox.information(self, "还没有剧本",
                                    "先把剧本粘贴到上面的输入框，"
                                    "或点「导入 txt / md」选一个文件。")
            return
        engine = self.ai_engine_box.currentData() or "deepseek"
        problem = dsc.engine_problem(engine, self._ai_run_settings(),
                                     self._ai_api_keys())
        if problem:
            QMessageBox.warning(self, "一键全流程还差一步", problem)
            return

        dlg = _AutoFlowDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        extras = dlg.extras()
        self._auto_extra_bridge = None
        if extras["clip"]:
            if not extras["video"]:
                QMessageBox.information(
                    self, "合成需要视频",
                    "勾上「继续生视频」后才能合成整集并送入剪辑。")
                return
            br = self._bridge_or_warn()
            if br is None:
                return
            if not dfin.ffmpeg_exe():
                QMessageBox.warning(
                    self, "找不到 ffmpeg",
                    "剪辑组件里应自带 ffmpeg。请重装剪辑组件，"
                    "或把 ffmpeg.exe 放进 PATH 后再试。")
                return
            self._auto_extra_bridge = br
        if extras["video"]:
            problem = dvid.engine_problem(
                dvid.config_from_settings(self._video_run_settings()))
            if problem:
                QMessageBox.warning(self, "生视频设置没填全", problem)
                return
        if extras["voice"]:
            problem = dvoc.engine_problem(
                dvoc.config_from_settings(self._voice_run_settings()))
            if problem:
                QMessageBox.warning(self, "配音设置没填全", problem)
                return
        self._auto_extra = extras if any(extras.values()) else None

        self._auto_flow = True
        self._auto_pending_img = False
        self._img_outcome = None
        extra_text = " / ".join(
            name for key, name in (("video", "生视频"),
                                   ("voice", "配音"),
                                   ("clip", "合成送剪辑"))
            if extras.get(key))
        append_log(self.log, "[分镜] 一键全流程：分镜 → 出图 → 宫格 → 导出"
                             + (f" → {extra_text}" if extra_text else ""))
        self._run_script()
        if not self._script_busy and not self._img_busy:
            self._auto_flow = False           # 被 _run_script 的校验拦下了

    def _end_auto_flow(self, text: str, tone: str, message: str):
        self._auto_flow = False
        self._auto_pending_img = False
        self._auto_extra = None
        self._auto_extra_bridge = None
        self._set_work_status(text, tone)
        self.status.mark(tone if tone in ("ok", "warn", "error") else "idle")
        self.status.setText(message)
        append_log(self.log, f"[分镜] {message}")
        self.script_auto_btn.setEnabled(True)

    def _continue_auto_after_script(self, result: dsc.DramaScriptResult):
        """分镜跑完后决定：接着出图，还是直接导出后收工。"""
        if result.stopped:
            self._end_auto_flow("已停止", "warn",
                                "一键全流程已停止：分镜阶段被手动停止，出图与导出没有跑。")
            return
        if result.failed_count:
            self._end_auto_flow(
                "部分完成", "warn",
                f"一键全流程已停止：有 {result.failed_count} 段没拿到视频提示词；"
                "重跑 S09 后再点一次。")
            return
        cfg = dimg.config_from_settings(self._image_run_settings())
        problem = dimg.engine_problem(cfg)
        if problem:
            paths, err = self._auto_export()
            if paths and not err:
                if self._auto_extra:
                    detail = "分镜与导出已完成（未出图）"
                    QTimer.singleShot(0, lambda: self._start_auto_extra(detail))
                    return
                msg = ("一键全流程完成（未出图）：分镜与导出已完成，生图设置没填全；"
                       "填好左栏「生图（中转）」后可单独点「生成分镜图」。")
                self._end_auto_flow("已完成（未出图）", "warn", msg)
            else:
                self._end_auto_flow("导出失败", "error",
                                    f"一键全流程导出失败：{err or '没有可导出的分镜'}")
            return
        self._auto_pending_img = True
        self._set_work_status("出图中", "run")
        self.status.setText("分镜完成，接着按段出图…")

    def _auto_export(self) -> tuple[list[str], str]:
        """一键流程用：不弹保存框，直接写进导出目录。"""
        result = self._script_result
        if result is None or not result.segments:
            return [], "没有可导出的分镜"
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        paths: list[str] = []
        try:
            xlsx = dsc.output_dir() / f"分镜稿_{stamp}.xlsx"
            dsc.export_excel(result, xlsx)
            paths.append(str(xlsx))
            md = dsc.output_dir() / f"分镜稿_{stamp}.md"
            dsc.export_markdown(result, md)
            paths.append(str(md))
        except Exception as exc:                            # noqa: BLE001
            return paths, f"导出失败：{exc}"
        append_log(self.log, "[分镜] 已自动导出：" + " / ".join(paths))
        return paths, ""

    def _finish_auto_after_images(self):
        """出图收尾后：成功就自动导出，失败/停止就说明停在哪。"""
        outcome = self._img_outcome or ("failed", "没有拿到出图结果")
        self._img_outcome = None
        state, detail = outcome
        if state == "stopped":
            self._end_auto_flow("已停止", "warn",
                                "一键全流程已停止：出图被手动停止，导出没有跑。")
            return
        if state == "failed":
            self._end_auto_flow("出图失败", "error",
                                f"一键全流程停在出图：{detail}")
            return
        paths, err = self._auto_export()
        if err:
            self._end_auto_flow("导出失败", "error",
                                f"一键全流程导出失败：{err}")
            return
        if self._auto_extra:
            self._start_auto_extra(f"{detail}，已导出 {len(paths)} 个文件")
            return
        self._end_auto_flow("一键完成", "ok",
                            f"一键全流程完成：{detail}；"
                            f"已导出 {len(paths)} 个文件到导出目录")

    # ── 一键全流程：后续阶段（生视频 / 配音 / 合成送剪辑） ──────────

    def _start_auto_extra(self, base_detail: str):
        extras = dict(self._auto_extra or {})
        self._auto_extra = None
        result = self._script_result
        if not (result and result.segments):
            self._end_auto_flow("已停止", "warn",
                                base_detail + "；没有分镜，后续步骤没跑。")
            return
        if not self._script_lock.acquire(blocking=False):
            self._end_auto_flow("已停止", "warn",
                                base_detail + "；还有任务在跑，后续步骤没开始。")
            return
        self._auto_flow = False
        self._auto_pending_img = False
        self._script_busy = True
        self._script_stop = False
        self.script_run_btn.setEnabled(False)
        self.script_auto_btn.setEnabled(False)
        self.batch_btn.setEnabled(False)
        self.script_img_btn.setEnabled(False)
        self.script_video_btn.setEnabled(False)
        self.script_voice_btn.setEnabled(False)
        self.script_srt_btn.setEnabled(False)
        self.script_finish_btn.setEnabled(False)
        self.script_firstframe_btn.setEnabled(False)
        self.script_stop_btn.setEnabled(True)
        self.script_progress.setValue(1)
        self._set_work_status("全流程中", "run")
        self.status.mark("idle")
        self.status.setText(base_detail + "；继续生视频 / 配音 / 合成…")
        append_log(self.log, f"[全流程] 继续：{base_detail}")

        def job(worker):
            segments = list(result.segments)
            out = {"video_ok": 0, "video_skip": 0, "video_fail": 0,
                   "voice_ok": 0, "voice_skip": 0, "voice_fail": 0,
                   "errors": [], "stopped": False, "clip": None, "srt": ""}
            stages = []
            if extras.get("video"):
                stages.append(("video", 55.0))
            if extras.get("voice"):
                stages.append(("voice", 25.0))
            if extras.get("clip"):
                stages.append(("clip", 20.0))
            total_w = sum(w for _n, w in stages) or 1.0
            bounds: dict[str, tuple[float, float]] = {}
            cur = 0.0
            for name, w in stages:
                span = w * 100.0 / total_w
                bounds[name] = (cur, cur + span)
                cur += span

            if extras.get("video"):
                lo, hi = bounds["video"]
                cfg = dvid.config_from_settings(self._video_run_settings())
                force = self.vid_force_box.isChecked()
                n = max(1, len(segments))
                for i, card in enumerate(segments):
                    if self._script_stop:
                        out["stopped"] = True
                        break
                    path = dvid.segment_video_path(i + 1)
                    if path.is_file() and not force:
                        out["video_skip"] += 1
                        worker.emit_progress(
                            lo + (hi - lo) * (i + 1) / n,
                            f"第{i + 1}段已有视频，跳过")
                        continue
                    prompt = card.video_prompt or card.video_body
                    worker.emit_progress(
                        lo + (hi - lo) * i / n,
                        f"正在生视频 第{i + 1}/{len(segments)} 段…")
                    ok, msg, data = dvid.run(
                        prompt, cfg,
                        should_stop=lambda: self._script_stop,
                        on_stage=lambda m, _s: worker.emit_log(f"[视频] {m}"),
                        image_path=self._video_first_frame(i + 1))
                    if ok:
                        ok, msg = dvid.save_video(data, path)
                    if ok:
                        out["video_ok"] += 1
                    else:
                        out["video_fail"] += 1
                        out["errors"].append(f"第{i + 1}段视频：{msg}")
                        worker.emit_log(f"[视频] 第{i + 1}段失败：{msg}")

            if extras.get("voice") and not out["stopped"]:
                lo, hi = bounds["voice"]
                cfg = dvoc.config_from_settings(self._voice_run_settings())
                cast = dvoc.cast_from_settings(self.ctx.settings)
                force = self.voice_force_box.isChecked()
                n = max(1, len(segments))
                for i, card in enumerate(segments):
                    if self._script_stop:
                        out["stopped"] = True
                        break
                    lines = dvoc.dialogue_lines(card)
                    text = "\n".join(t for _s, t in lines)
                    worker.emit_progress(
                        lo + (hi - lo) * i / n,
                        f"正在配音 第{i + 1}/{len(segments)} 段…")
                    if not text:
                        dvoc.clear_voice_meta(i + 1)
                        continue
                    path = dvoc.segment_audio_path(i + 1)
                    if path.is_file() and not force:
                        out["voice_skip"] += 1
                        continue
                    if cast:
                        ok, msg, data, meta = dvoc.synthesize_segment(
                            lines, cfg, cast)
                    else:
                        ok, msg, data = dvoc.synthesize(text, cfg)
                        meta = {}
                    if ok:
                        ok, msg = dvoc.write_audio(data, path)
                    if ok:
                        if meta:
                            dvoc.write_voice_meta(i + 1, meta)
                        else:
                            dvoc.clear_voice_meta(i + 1)
                        out["voice_ok"] += 1
                    else:
                        out["voice_fail"] += 1
                        out["errors"].append(f"第{i + 1}段配音：{msg}")
                ok, srt_path, _count = dvoc.write_srt(result)
                if ok:
                    out["srt"] = str(srt_path)
                else:
                    out["errors"].append(f"字幕：{srt_path}")

            if extras.get("clip") and not out["stopped"]:
                lo, hi = bounds["clip"]
                worker.emit_progress(lo, "正在合成整集…")
                videos = dfin.segment_videos()
                if len(videos) < len(segments):
                    out["errors"].append(
                        f"合成：还有 {len(segments) - len(videos)} 段没有视频，已跳过")
                else:
                    name = "AI剧集_" + datetime.now().strftime("%m%d_%H%M")
                    staging = dfin.new_staging_dir(name)
                    mp4 = staging / "第01集.mp4"
                    ok, msg, info = dfin.build_episode(
                        dsc.output_dir(), mp4,
                        on_log=lambda line: worker.emit_log(f"[成片] {line}"))
                    if not ok:
                        out["errors"].append(f"合成：{msg}")
                    else:
                        worker.emit_progress(hi - 3, "正在登记到剪辑工程…")
                        imported = dfin.import_to_dramaclip(
                            self._auto_extra_bridge, staging, name, [(1, mp4)])
                        out["clip"] = {
                            "name": name,
                            "project_id": imported.get("project_id"),
                            "episodes": len(imported.get("episodes") or []),
                            "path": str(mp4),
                            "staging": str(staging),
                            "duration": info.get("duration"),
                        }
            return out

        w = Worker(job)
        connect_guarded(w.progress, self._on_auto_extra_progress,
                        label="全流程进度")
        connect_guarded(w.log, lambda line: append_log(self.log, line),
                        label="全流程日志")
        connect_guarded(w.done, self._on_auto_extra_done, label="全流程完成")
        connect_guarded(w.error, self._on_auto_extra_error, label="全流程失败")
        connect_guarded(w.finished, self._on_auto_extra_finished,
                        label="全流程收尾")
        try:
            w.start()
        except Exception as exc:                           # noqa: BLE001
            if self._script_lock.locked():
                try:
                    self._script_lock.release()
                except RuntimeError:
                    pass
            self._on_auto_extra_error(str(exc))
            self._on_auto_extra_finished()

    def _on_auto_extra_progress(self, pct, msg):
        self.script_progress.setValue(int(pct))
        if msg:
            self.status.setText(f"{msg}（{int(pct)}%）")

    def _on_auto_extra_done(self, payload):
        data = payload if isinstance(payload, dict) else {}
        parts: list[str] = []
        if data.get("video_ok") or data.get("video_skip") or data.get("video_fail"):
            parts.append(f"视频 新增{int(data.get('video_ok') or 0)} / "
                         f"跳过{int(data.get('video_skip') or 0)} / "
                         f"失败{int(data.get('video_fail') or 0)}")
        if data.get("voice_ok") or data.get("voice_skip") or data.get("voice_fail"):
            parts.append(f"配音 新增{int(data.get('voice_ok') or 0)} / "
                         f"跳过{int(data.get('voice_skip') or 0)} / "
                         f"失败{int(data.get('voice_fail') or 0)}")
        if data.get("srt"):
            parts.append("字幕已导出")
        clip = data.get("clip") or {}
        if clip:
            parts.append(f"已送入剪辑 {int(clip.get('episodes') or 0)} 集")
        errs = data.get("errors") or []
        stopped = bool(data.get("stopped"))
        tone = "warn" if (stopped or errs) else "ok"
        text = "已停止" if stopped else ("部分完成" if errs else "全流程完成")
        summary = "；".join(parts) or "没有执行后续步骤"
        self._set_work_status(text, tone)
        self.status.mark(tone)
        self.status.setText(f"{text}：{summary}")
        append_log(self.log, f"[全流程] {summary}")
        for line in errs:
            append_log(self.log, f"[全流程] {line}")
        if clip:
            self.step_seg.set_value("ep")
            self._refresh_projects()

    def _on_auto_extra_error(self, msg):
        self._set_work_status("全流程失败", "error")
        self.status.mark("error")
        self.status.setText(f"一键全流程失败：{msg}")
        append_log(self.log, f"[全流程] 失败：{msg}")

    def _on_auto_extra_finished(self):
        self._script_busy = False
        if self._script_lock.locked():
            try:
                self._script_lock.release()
            except RuntimeError:
                pass
        has_segments = bool(self._script_result and self._script_result.segments)
        self.script_run_btn.setEnabled(True)
        self.script_stop_btn.setEnabled(False)
        self.script_auto_btn.setEnabled(True)
        self.batch_btn.setEnabled(True)
        self.script_img_btn.setEnabled(has_segments)
        self.script_video_btn.setEnabled(has_segments)
        self.script_voice_btn.setEnabled(has_segments)
        self.script_srt_btn.setEnabled(has_segments)
        self.script_finish_btn.setEnabled(has_segments)
        self.script_firstframe_btn.setEnabled(has_segments)
        self.script_xlsx_btn.setEnabled(has_segments)
        self.script_md_btn.setEnabled(has_segments)
        self._auto_extra_bridge = None
        self._refresh_step_enabled()

    # ── 剧本 → 分镜：S08 出图执行 ──────────────────────────────

    def _generate_first_frames(self):
        """按段生成单张首帧，供生视频走图生视频。"""
        if not require_feature(self, "drama", "剧本生成分镜"):
            return
        if self._img_busy:
            self.status.setText("正在出图，等它结束再生成首帧。")
            return
        if self._script_busy or self._video_busy or self._voice_busy:
            self.status.setText("还有任务在跑，等它结束再生成首帧。")
            return
        result = self._script_result
        if not (result and result.segments):
            QMessageBox.information(self, "还没有分镜",
                                    "先生成一次分镜，再生成首帧图。")
            return
        cfg = dimg.config_from_settings(self._image_run_settings())
        problem = dimg.engine_problem(cfg)
        if problem:
            QMessageBox.warning(self, "生成首帧前还差一步", problem)
            return

        segments = list(result.segments)
        force = self.img_force_box.isChecked()
        self._img_busy = True
        self._img_stop = False
        self.script_firstframe_btn.setEnabled(False)
        self.script_img_btn.setEnabled(False)
        self.script_video_btn.setEnabled(False)
        self.script_voice_btn.setEnabled(False)
        self.script_auto_btn.setEnabled(False)
        self.script_img_stop_btn.setEnabled(True)
        self.script_progress.setValue(1)
        self._set_work_status("首帧生成中", "run")
        self.status.mark("idle")
        self.status.setText("正在按段生成视频首帧…已有首帧的段会自动跳过。")
        append_log(self.log, f"[首帧] 开始：{len(segments)} 段 / "
                             f"{cfg.model} / {cfg.size} / "
                             f"{'覆盖已有图' if force else '跳过已有图'}")

        def job(worker):
            made, skipped, failed = 0, 0, []
            todo = max(1, len(segments))
            for i, card in enumerate(segments):
                if self._img_stop:
                    break
                index = i + 1
                base = dimg.build_prompt(card.video_prompt or card.video_body,
                                         cfg.style)
                prompt = f"{base}, {dimg.FIRST_FRAME_SUFFIX}" if base else ""
                ref = self._asset_ref_prompt(card)
                if ref:
                    prompt = f"{prompt}, {ref}" if prompt else ref
                if not prompt:
                    failed.append(index)
                    worker.emit_log(f"[首帧] 第{index}段没有提示词，跳过")
                    continue
                path = dimg.first_frame_path(index)
                if path.is_file() and not force:
                    skipped += 1
                    worker.emit_progress((i + 1) * 100.0 / todo,
                                         f"第{index}段已有首帧，跳过")
                    continue
                worker.emit_progress(
                    (i + 1) * 100.0 / todo,
                    f"正在生成首帧 第{index}/{len(segments)} 段…")
                ok, msg, data = dimg.generate(prompt, cfg)
                if ok:
                    ok, msg = dimg.save_png(data, path)
                if ok:
                    made += 1
                    worker.emit_log(f"[首帧] 第{index}段 → {path.name}")
                else:
                    failed.append(index)
                    worker.emit_log(f"[首帧] 第{index}段失败：{msg}")
            return {"made": made, "skipped": skipped, "failed": failed,
                    "total": len(segments), "stopped": self._img_stop}

        w = Worker(job)
        connect_guarded(w.progress, self._on_ff_progress, label="首帧进度")
        connect_guarded(w.log, lambda line: append_log(self.log, line),
                        label="首帧日志")
        connect_guarded(w.done, self._on_ff_done, label="首帧完成")
        connect_guarded(w.error, self._on_ff_error, label="首帧失败")
        connect_guarded(w.finished, self._on_ff_finished, label="首帧收尾")
        try:
            w.start()
        except Exception as exc:                           # noqa: BLE001
            self._img_busy = False
            self._on_ff_error(str(exc))
            self._on_ff_finished()

    def _on_ff_progress(self, pct, msg):
        self.script_progress.setValue(int(pct))
        if msg:
            self.status.setText(f"{msg}（{int(pct)}%）")

    def _on_ff_done(self, payload):
        data = payload if isinstance(payload, dict) else {}
        made = int(data.get("made") or 0)
        skipped = int(data.get("skipped") or 0)
        failed = data.get("failed") or []
        stopped = bool(data.get("stopped"))
        if stopped:
            tone, text = "warn", "已停止"
        elif failed:
            tone, text = "warn", "部分完成"
        else:
            tone, text = "ok", "首帧完成"
        self._set_work_status(text, tone)
        self.status.mark(tone)
        self.status.setText(f"{text}：新增 {made} 张 / 跳过 {skipped} 张"
                            + (f" / 失败 {len(failed)} 段" if failed else ""))
        append_log(self.log, f"[首帧] 新增 {made} / 跳过 {skipped}"
                             + (f" / 失败段 {failed}" if failed else ""))

    def _on_ff_error(self, msg):
        self._set_work_status("首帧失败", "error")
        self.status.mark("error")
        self.status.setText(f"首帧生成失败：{msg}")
        append_log(self.log, f"[首帧] 失败：{msg}")

    def _on_ff_finished(self):
        self._img_busy = False
        self.script_img_stop_btn.setEnabled(False)
        has_segments = bool(self._script_result and self._script_result.segments)
        self.script_run_btn.setEnabled(True)
        self.script_auto_btn.setEnabled(True)
        self.batch_btn.setEnabled(True)
        self.script_img_btn.setEnabled(has_segments)
        self.script_firstframe_btn.setEnabled(has_segments)
        self.script_video_btn.setEnabled(has_segments)
        self.script_voice_btn.setEnabled(has_segments)
        self.script_srt_btn.setEnabled(has_segments)
        self.script_finish_btn.setEnabled(has_segments)
        self.script_xlsx_btn.setEnabled(has_segments)
        self.script_md_btn.setEnabled(has_segments)
        self._refresh_step_enabled()

    def _generate_images(self):
        if not require_feature(self, "drama", "剧本生成分镜"):
            return
        if self._img_busy:
            self.status.setText("正在出图，不用重复点。要中断就点「停止出图」。")
            return
        if self._script_busy:
            self.status.setText("分镜还在生成，等它结束再出图。")
            return
        if self._video_busy:
            self.status.setText("还在生视频，等它结束再出图。")
            return
        if getattr(self, "_voice_busy", False):
            self.status.setText("还在配音，等它结束再出图。")
            return
        result = self._script_result
        if not (result and result.segments):
            QMessageBox.information(self, "还没有分镜",
                                    "先生成一次分镜，再按段出图。")
            return
        cfg = dimg.config_from_settings(self._image_run_settings())
        problem = dimg.engine_problem(cfg)
        if problem:
            QMessageBox.warning(self, "出图前还差一步", problem)
            return

        segments = list(result.segments)
        force = self.img_force_box.isChecked()
        ref_count = len(self._asset_refs)
        self._img_busy = True
        self._img_stop = False
        self._img_outcome = None
        self._grid_paths = []
        self.script_img_btn.setEnabled(False)
        self.script_video_btn.setEnabled(False)
        self.script_voice_btn.setEnabled(False)
        self.script_auto_btn.setEnabled(False)
        self.script_img_stop_btn.setEnabled(True)
        self.script_progress.setValue(1)
        self._mark_step("grid", "running")
        self._set_work_status("出图中", "run")
        self.status.mark("idle")
        self.status.setText("正在按段出图…已有图的段会自动跳过。")
        append_log(self.log, f"[分镜图] 开始：{len(segments)} 段 / "
                             f"模型 {cfg.model} / {cfg.size} / "
                             f"资产参考 {ref_count} 个 / "
                             f"{'覆盖已有图' if force else '跳过已有图'}")

        def job(worker):
            # images 含「本次新生成」与「磁盘上已有」两类：宫格图按全部图拼，
            # 但只有 new_count 才算这一轮真的花了钱。
            images: list[tuple[int, Path]] = []
            errors: list[str] = []
            failed: list[int] = []
            new_count = 0
            skipped = 0
            todo = max(1, len(segments))
            for i, card in enumerate(segments):
                if self._img_stop:
                    break
                index = i + 1
                prompt = dimg.build_prompt(
                    card.video_prompt or card.video_body, cfg.style)
                ref = self._asset_ref_prompt(card)
                if ref:
                    prompt = f"{prompt}, {ref}" if prompt else ref
                if not prompt:
                    errors.append(f"第{index}段：没有视频提示词，跳过")
                    failed.append(index)
                    worker.emit_progress((i + 1) * 100.0 / todo,
                                         f"第{index}段没有提示词")
                    continue
                path = dimg.segment_image_path(index)
                if path.is_file() and not force:
                    images.append((index, path))
                    skipped += 1
                    worker.item_done.emit((index, True))
                    worker.emit_progress((i + 1) * 100.0 / todo,
                                         f"第{index}段已有图，跳过")
                    continue
                worker.emit_progress((i + 1) * 100.0 / todo,
                                     f"正在生成第{index}段…")
                ok, msg, data = dimg.generate(prompt, cfg)
                if ok:
                    ok, msg = dimg.save_png(data, path)
                if ok:
                    images.append((index, path))
                    new_count += 1
                    worker.item_done.emit((index, True))
                else:
                    errors.append(f"第{index}段：{msg}")
                    failed.append(index)
                    worker.item_done.emit((index, False))

            grids: list[Path] = []
            if not self._img_stop and images:
                for start in range(0, len(images), dimg.GRID_COLS * dimg.GRID_ROWS):
                    chunk = images[start:start + dimg.GRID_COLS * dimg.GRID_ROWS]
                    gp = dimg.grid_image_path(chunk[0][0], chunk[-1][0])
                    ok, msg = dimg.compose_grid(chunk, gp)
                    if ok:
                        grids.append(gp)
                    else:
                        errors.append(f"拼宫格图失败：{msg}")
            return {
                "made": [str(p) for _i, p in images],
                "new": new_count,
                "skipped": skipped,
                "grids": [str(g) for g in grids],
                "errors": errors,
                "failed": failed,
                "stopped": self._img_stop,
            }

        # 校验全部通过、真正要起任务时才开始计时，早退不留陈旧 timer。
        self._stage_timers["出图"] = drama_net.StageTimer("出图")
        w = Worker(job)
        connect_guarded(w.progress, self._on_image_progress, label="出图进度")
        connect_guarded(w.item_done, self._on_image_item, label="出图分段")
        connect_guarded(w.done, self._on_images_done, label="出图完成")
        connect_guarded(w.error, self._on_images_error, label="出图失败")
        connect_guarded(w.finished, self._on_images_finished, label="出图收尾")
        w.start()

    def _stop_images(self):
        self._img_stop = True
        self.script_img_stop_btn.setEnabled(False)
        self._set_work_status("停止中", "warn")
        self.status.setText("正在停止出图…（已经发出去的请求会跑完）")

    def _on_image_progress(self, pct, msg):
        self.script_progress.setValue(int(pct))
        if msg:
            self.status.setText(f"{msg}（{int(pct)}%）")

    def _on_image_item(self, payload):
        try:
            index, ok = payload
        except Exception:                                  # noqa: BLE001
            return
        row = int(index) - 1
        if row < 0 or row >= self.seg_table.rowCount():
            return
        self._set_row_image(row, bool(ok))

    def _on_images_done(self, payload):
        self._log_stage_timer("出图")
        data = payload if isinstance(payload, dict) else {}
        self._grid_paths = [Path(p) for p in (data.get("grids") or [])]
        errors = data.get("errors") or []
        made = data.get("made") or []
        new_count = int(data.get("new") or 0)
        skipped = int(data.get("skipped") or 0)
        failed = {int(i) for i in (data.get("failed") or [])
                  if str(i).isdigit()}
        stopped = bool(data.get("stopped"))
        for line in errors:
            append_log(self.log, f"[分镜图] {line}")
        if self._script_result:
            for i in range(len(self._script_result.segments)):
                index = i + 1
                if index in failed:
                    self._set_row_image(i, False)
                elif dimg.segment_image_path(index).is_file():
                    self._set_row_image(i, True)
                else:
                    self._set_row_image(i, None)
            self._fill_asset_info(self._script_result)
            self._save_asset_snapshot(self._script_result)
        if stopped:
            self._mark_step("grid", "pending")
            self._set_work_status("已停止", "warn")
            self.status.mark("warn")
            self.status.setText(f"出图已停止：本次新生成 {new_count} 段")
            self._img_outcome = ("stopped", f"新生成 {new_count} 段")
            return
        if self._grid_paths or made:
            self._mark_step("grid", "done")
            tone = "warn" if errors else "ok"
            self._set_work_status("出图完成", tone)
            self.status.mark(tone)
            if new_count:
                head = (f"出图完成：新生成 {new_count} 段"
                        + (f"，跳过 {skipped} 段已有图" if skipped else "")
                        + f"，宫格图 {len(self._grid_paths)} 张")
            else:
                head = (f"这次没有新请求：{skipped} 段都已有图，"
                        f"宫格图 {len(self._grid_paths)} 张")
            self.status.setText(
                head + (f"；{len(errors)} 段失败（详见日志）" if errors else ""))
            append_log(self.log, f"[分镜图] 完成：新生成 {new_count} 段 / "
                                 f"跳过 {skipped} / {len(self._grid_paths)} 张宫格图")
            self._img_outcome = ("done", head)
            return
        self._mark_step("grid", "error")
        self._set_work_status("出图失败", "error")
        self.status.mark("error")
        why = errors[0] if errors else "没有生成任何图"
        self.status.setText(f"出图失败：{why}")
        self._img_outcome = ("failed", why)

    def _on_images_error(self, msg):
        self._log_stage_timer("出图")
        self._mark_step("grid", "error")
        self._set_work_status("出图失败", "error")
        self.status.mark("error")
        self.status.setText(f"出图失败：{msg}")
        append_log(self.log, f"[分镜图] 失败：{msg}")
        self._img_outcome = ("failed", str(msg))

    def _on_images_finished(self):
        self._img_busy = False
        self._grid_paths = list(getattr(self, "_grid_paths", []) or [])
        has_segments = bool(self._script_result and self._script_result.segments)
        self.script_img_btn.setEnabled(has_segments)
        self.script_video_btn.setEnabled(has_segments)
        self.script_voice_btn.setEnabled(has_segments)
        self.script_srt_btn.setEnabled(has_segments)
        self.script_finish_btn.setEnabled(has_segments)
        self.script_firstframe_btn.setEnabled(has_segments)
        self.script_img_stop_btn.setEnabled(False)
        self.script_auto_btn.setEnabled(True)
        self._refresh_step_enabled()
        if self._auto_flow:
            self._finish_auto_after_images()

    # ── 剧本 → 分镜：S10 按段生视频 ──────────────────────────
    def _video_first_frame(self, index: int):
        """这一段的视频首帧；没勾、没图就返回 None（退回文字生视频）。"""
        if not getattr(self, "vid_ff_box", None) or not self.vid_ff_box.isChecked():
            return None
        path = dimg.first_frame_path(index)
        return path if path.is_file() else None

    def _generate_videos(self):
        if not require_feature(self, "drama", "分镜生视频"):
            return
        if self._video_busy:
            self.status.setText("正在生视频，不用重复点。要中断就点「停止生视频」。")
            return
        if self._script_busy or self._img_busy:
            self.status.setText("分镜或出图还在跑，等它结束再生视频。")
            return
        if getattr(self, "_voice_busy", False):
            self.status.setText("还在配音，等它结束再生视频。")
            return
        result = self._script_result
        if not (result and result.segments):
            QMessageBox.information(self, "还没有分镜",
                                    "先生成一次分镜，再按段生视频。")
            return
        cfg = dvid.config_from_settings(self._video_run_settings())
        problem = dvid.engine_problem(cfg)
        if problem:
            QMessageBox.warning(self, "生视频前还差一步", problem)
            return

        segments = list(result.segments)
        force = self.vid_force_box.isChecked()
        self._video_busy = True
        self._video_stop = False
        self.script_video_btn.setEnabled(False)
        self.script_video_stop_btn.setEnabled(True)
        self.script_img_btn.setEnabled(False)
        self.script_voice_btn.setEnabled(False)
        self.script_auto_btn.setEnabled(False)
        self.script_progress.setValue(1)
        self._set_work_status("生视频中", "run")
        self.status.mark("idle")
        self.status.setText("正在按段提交视频任务…已有的段会自动跳过。")
        append_log(self.log, f"[分镜视频] 开始：{len(segments)} 段 / "
                             f"模型 {cfg.model} / {cfg.size} / {cfg.duration} 秒"
                             + (f" / 首帧 {sum(1 for i in range(1, len(segments) + 1) if self._video_first_frame(i))} 段"
                                if self.vid_ff_box.isChecked() else ""))

        def job(worker):
            made: list[str] = []
            errors: list[str] = []
            failed: list[int] = []
            new_count = 0
            skipped = 0
            todo = max(1, len(segments))
            for i, card in enumerate(segments):
                if self._video_stop:
                    break
                index = i + 1
                prompt = card.video_prompt or card.video_body
                if not prompt:
                    errors.append(f"第{index}段：没有视频提示词，跳过")
                    failed.append(index)
                    continue
                path = dvid.segment_video_path(index)
                if path.is_file() and not force:
                    made.append(str(path))
                    skipped += 1
                    worker.emit_progress((i + 1) * 100.0 / todo,
                                         f"第{index}段已有视频，跳过")
                    continue
                base = i * 100.0 / todo
                share = 100.0 / todo

                def stage(msg, elapsed=0.0, _base=base, _share=share,
                          _index=index):
                    frac = min(0.9, float(elapsed or 0) / 300.0)
                    worker.emit_progress(
                        min(99.0, _base + _share * frac),
                        f"第{_index}段：{msg}")

                first = self._video_first_frame(index)
                if first is not None:
                    worker.emit_log(f"[分镜视频] 第{index}段用首帧 {first.name}")
                worker.emit_progress(min(99.0, base + 1),
                                     f"正在提交第{index}段…")
                ok, msg, data = dvid.run(
                    prompt, cfg, should_stop=lambda: self._video_stop,
                    on_stage=stage, image_path=first)
                if ok:
                    ok, msg = dvid.save_video(data, path)
                if ok:
                    made.append(str(path))
                    new_count += 1
                else:
                    errors.append(f"第{index}段：{msg}")
                    failed.append(index)
                worker.emit_progress((i + 1) * 100.0 / todo,
                                     f"第{index}段完成")
            return {
                "made": made,
                "new": new_count,
                "skipped": skipped,
                "errors": errors,
                "failed": failed,
                "stopped": self._video_stop,
            }

        # 校验全部通过、真正要起任务时才开始计时，早退不留陈旧 timer。
        self._stage_timers["生视频"] = drama_net.StageTimer("生视频")
        w = Worker(job)
        connect_guarded(w.progress, self._on_video_progress, label="生视频进度")
        connect_guarded(w.done, self._on_video_done, label="生视频完成")
        connect_guarded(w.error, self._on_video_error, label="生视频失败")
        connect_guarded(w.finished, self._on_video_finished, label="生视频收尾")
        w.start()

    def _stop_videos(self):
        self._video_stop = True
        self.script_video_stop_btn.setEnabled(False)
        self._set_work_status("停止中", "warn")
        self.status.setText("正在停止生视频…（已提交的远端任务可能还在跑）")

    def _on_video_progress(self, pct, msg):
        self.script_progress.setValue(int(pct))
        if msg:
            self.status.setText(f"{msg}（{int(pct)}%）")

    def _on_video_done(self, payload):
        self._log_stage_timer("生视频")
        data = payload if isinstance(payload, dict) else {}
        errors = data.get("errors") or []
        new_count = int(data.get("new") or 0)
        skipped = int(data.get("skipped") or 0)
        stopped = bool(data.get("stopped"))
        for line in errors:
            append_log(self.log, f"[分镜视频] {line}")
        if stopped:
            self._set_work_status("已停止", "warn")
            self.status.mark("warn")
            self.status.setText(f"生视频已停止：本次新生成 {new_count} 段")
            return
        if data.get("made"):
            tone = "warn" if errors else "ok"
            self._set_work_status("生视频完成", tone)
            self.status.mark(tone)
            head = (f"分镜视频完成：新生成 {new_count} 段"
                    + (f"，跳过 {skipped} 段已有视频" if skipped else ""))
            self.status.setText(
                head + (f"；{len(errors)} 段失败（详见日志）" if errors else ""))
            append_log(self.log, f"[分镜视频] 完成：新生成 {new_count} 段 / "
                                 f"跳过 {skipped}")
            return
        self._set_work_status("生视频失败", "error")
        self.status.mark("error")
        why = errors[0] if errors else "没有生成任何视频"
        self.status.setText(f"生视频失败：{why}")

    def _on_video_error(self, msg):
        self._log_stage_timer("生视频")
        self._set_work_status("生视频失败", "error")
        self.status.mark("error")
        self.status.setText(f"生视频失败：{msg}")
        append_log(self.log, f"[分镜视频] 失败：{msg}")

    def _on_video_finished(self):
        self._video_busy = False
        has_segments = bool(self._script_result and self._script_result.segments)
        self.script_video_btn.setEnabled(has_segments)
        self.script_video_stop_btn.setEnabled(False)
        self.script_img_btn.setEnabled(has_segments)
        self.script_voice_btn.setEnabled(has_segments)
        self.script_srt_btn.setEnabled(has_segments)
        self.script_finish_btn.setEnabled(has_segments)
        self.script_firstframe_btn.setEnabled(has_segments)
        self.script_auto_btn.setEnabled(True)
        self._refresh_step_enabled()

    # ── 剧本 → 分镜：S12 按段配音 + 字幕 ──────────────────────
    def _generate_voice(self):
        if not require_feature(self, "drama", "分镜配音"):
            return
        if self._voice_busy:
            self.status.setText("正在配音，不用重复点。要中断就点「停止配音」。")
            return
        if self._script_busy or self._img_busy or self._video_busy:
            self.status.setText("分镜 / 出图 / 生视频还在跑，等它结束再配音。")
            return
        result = self._script_result
        if not (result and result.segments):
            QMessageBox.information(self, "还没有分镜",
                                    "先生成一次分镜，再按段配音。")
            return
        cfg = dvoc.config_from_settings(self._voice_run_settings())
        problem = dvoc.engine_problem(cfg)
        if problem:
            QMessageBox.warning(self, "配音前还差一步", problem)
            return

        segments = list(result.segments)
        if not any(dvoc.segment_text(c) for c in segments):
            QMessageBox.information(
                self, "没有台词",
                "这份分镜里没有台词，配音和字幕都没有可处理的内容。")
            return
        force = self.voice_force_box.isChecked()
        cast = dvoc.cast_from_settings(self.ctx.settings)
        self._voice_busy = True
        self._voice_stop = False
        self.script_voice_btn.setEnabled(False)
        self.script_voice_stop_btn.setEnabled(True)
        self.script_img_btn.setEnabled(False)
        self.script_video_btn.setEnabled(False)
        self.script_auto_btn.setEnabled(False)
        self.script_progress.setValue(1)
        self._set_work_status("配音中", "run")
        self.status.mark("idle")
        self.status.setText("正在按段配音…没有台词的段会跳过。")
        append_log(self.log, f"[配音] 开始：{len(segments)} 段 / "
                             f"模型 {cfg.model} / 音色 {cfg.voice} / "
                             f"语速 {cfg.speed:g}"
                             + (f" / 角色音色 {len(cast)} 个" if cast else ""))

        def job(worker):
            made: list[str] = []
            errors: list[str] = []
            failed: list[int] = []
            no_text: list[int] = []
            new_count = 0
            skipped = 0
            todo = max(1, len(segments))
            for i, card in enumerate(segments):
                if self._voice_stop:
                    break
                index = i + 1
                lines = dvoc.dialogue_lines(card)
                text = "\n".join(t for _s, t in lines)
                if not text:
                    dvoc.clear_voice_meta(index)
                    no_text.append(index)
                    worker.emit_progress((i + 1) * 100.0 / todo,
                                         f"第{index}段没有台词，跳过")
                    continue
                path = dvoc.segment_audio_path(index)
                if path.is_file() and not force:
                    made.append(str(path))
                    skipped += 1
                    worker.emit_progress((i + 1) * 100.0 / todo,
                                         f"第{index}段已有配音，跳过")
                    continue
                who = "/".join(dict.fromkeys(
                    s for s, _t in lines if s))
                worker.emit_progress(
                    (i + 1) * 100.0 / todo,
                    f"正在合成第{index}段"
                    + (f"（{who}）" if cast and who else "") + "…")
                if cast:
                    ok, msg, data, meta = dvoc.synthesize_segment(
                        lines, cfg, cast)
                else:
                    ok, msg, data = dvoc.synthesize(text, cfg)
                    meta = {}
                if ok:
                    ok, msg = dvoc.write_audio(data, path)
                if ok:
                    if meta:
                        dvoc.write_voice_meta(index, meta)
                    else:
                        dvoc.clear_voice_meta(index)
                    made.append(str(path))
                    new_count += 1
                else:
                    errors.append(f"第{index}段：{msg}")
                    failed.append(index)
            srt = ""
            srt_count = 0
            if not self._voice_stop:
                ok, msg, srt_count = dvoc.write_srt(result)
                if ok:
                    srt = msg
                else:
                    errors.append(f"字幕：{msg}")
            return {
                "made": made,
                "new": new_count,
                "skipped": skipped,
                "no_text": no_text,
                "srt": srt,
                "srt_count": srt_count,
                "errors": errors,
                "failed": failed,
                "stopped": self._voice_stop,
            }

        # 校验全部通过、真正要起任务时才开始计时，早退不留陈旧 timer。
        self._stage_timers["配音"] = drama_net.StageTimer("配音")
        w = Worker(job)
        connect_guarded(w.progress, self._on_voice_progress, label="配音进度")
        connect_guarded(w.done, self._on_voice_done, label="配音完成")
        connect_guarded(w.error, self._on_voice_error, label="配音失败")
        connect_guarded(w.finished, self._on_voice_finished, label="配音收尾")
        w.start()

    def _stop_voice(self):
        self._voice_stop = True
        self.script_voice_stop_btn.setEnabled(False)
        self._set_work_status("停止中", "warn")
        self.status.setText("正在停止配音…（已经发出去的请求会跑完）")

    def _on_voice_progress(self, pct, msg):
        self.script_progress.setValue(int(pct))
        if msg:
            self.status.setText(f"{msg}（{int(pct)}%）")

    def _on_voice_done(self, payload):
        self._log_stage_timer("配音")
        data = payload if isinstance(payload, dict) else {}
        errors = data.get("errors") or []
        new_count = int(data.get("new") or 0)
        skipped = int(data.get("skipped") or 0)
        stopped = bool(data.get("stopped"))
        no_text = data.get("no_text") or []
        srt = str(data.get("srt") or "")
        srt_count = int(data.get("srt_count") or 0)
        for line in errors:
            append_log(self.log, f"[配音] {line}")
        if stopped:
            self._set_work_status("已停止", "warn")
            self.status.mark("warn")
            self.status.setText(f"配音已停止：本次新合成 {new_count} 段，字幕没有导出")
            return
        if data.get("made") or srt:
            tone = "warn" if errors else "ok"
            self._set_work_status("配音完成", tone)
            self.status.mark(tone)
            head = (f"配音完成：新合成 {new_count} 段"
                    + (f"，跳过 {skipped} 段已有配音" if skipped else ""))
            if no_text:
                head += f"；{len(no_text)} 段没有台词未合成"
            if srt:
                head += f"；字幕 {srt_count} 条已导出"
            self.status.setText(
                head + (f"；{len(errors)} 段失败（详见日志）" if errors else ""))
            append_log(self.log, f"[配音] 完成：新合成 {new_count} 段 / "
                                 f"跳过 {skipped}"
                                 + (f" / 字幕 {srt}" if srt else ""))
            return
        self._set_work_status("配音失败", "error")
        self.status.mark("error")
        why = errors[0] if errors else "没有合成任何配音"
        self.status.setText(f"配音失败：{why}")

    def _on_voice_error(self, msg):
        self._log_stage_timer("配音")
        self._set_work_status("配音失败", "error")
        self.status.mark("error")
        self.status.setText(f"配音失败：{msg}")
        append_log(self.log, f"[配音] 失败：{msg}")

    def _on_voice_finished(self):
        self._voice_busy = False
        has_segments = bool(self._script_result and self._script_result.segments)
        self.script_voice_btn.setEnabled(has_segments)
        self.script_voice_stop_btn.setEnabled(False)
        self.script_img_btn.setEnabled(has_segments)
        self.script_video_btn.setEnabled(has_segments)
        self.script_srt_btn.setEnabled(has_segments)
        self.script_finish_btn.setEnabled(has_segments)
        self.script_firstframe_btn.setEnabled(has_segments)
        self.script_auto_btn.setEnabled(True)
        self._refresh_step_enabled()

    def _compose_and_import(self):
        """把当前这集的分镜视频 + 配音拼成整集，登记进剪辑工程。"""
        if not require_feature(self, "drama", "短剧成片"):
            return
        if self._script_busy or self._img_busy or self._video_busy or self._voice_busy:
            self.status.setText("还有任务在跑，等它结束再合成。")
            return
        result = self._script_result
        if not (result and result.segments):
            QMessageBox.information(self, "还没有分镜",
                                    "先生成一次分镜，再合成整集。")
            return
        videos = dfin.segment_videos()
        if not videos:
            QMessageBox.information(
                self, "还没有视频",
                "先把「生成分镜视频」跑完，有视频才能合成整集。")
            return
        if len(videos) < len(result.segments):
            QMessageBox.information(
                self, "还差视频",
                f"分镜有 {len(result.segments)} 段，视频只有 {len(videos)} 段。\n"
                "先把剩下的视频生成完，再合成整集。")
            return
        br = self._bridge_or_warn()
        if br is None:
            return
        if not dfin.ffmpeg_exe():
            QMessageBox.warning(
                self, "找不到 ffmpeg",
                "剪辑组件里应自带 ffmpeg。请重装剪辑组件，"
                "或把 ffmpeg.exe 放进 PATH 后再试。")
            return
        default = "AI短剧_" + datetime.now().strftime("%m%d_%H%M")
        name, ok = QInputDialog.getText(
            self, "合成一集 · 送入剪辑",
            "剧名（会显示在「剧集与分集」里）：", text=default)
        if not ok or not name.strip():
            return
        name = name.strip()[:40]
        if not self._script_lock.acquire(blocking=False):
            self.status.setText("还有任务在跑，等它结束再合成。")
            return

        self._script_busy = True
        self.script_finish_btn.setEnabled(False)
        self.script_firstframe_btn.setEnabled(False)
        self.script_img_btn.setEnabled(False)
        self.script_video_btn.setEnabled(False)
        self.script_voice_btn.setEnabled(False)
        self.script_srt_btn.setEnabled(False)
        self.script_run_btn.setEnabled(False)
        self.script_auto_btn.setEnabled(False)
        self.batch_btn.setEnabled(False)
        self.script_progress.setValue(1)
        self._set_work_status("合成中", "run")
        self.status.mark("idle")
        self.status.setText("正在把分镜视频和配音拼成整集…")
        append_log(self.log, f"[合成] 开始：{name} / {len(videos)} 段视频")

        def job(worker):
            worker.emit_progress(3, "正在创建成片目录…")
            staging = dfin.new_staging_dir(name)
            out = staging / "第01集.mp4"
            ok2, msg, info = dfin.build_episode(
                dsc.output_dir(), out,
                on_log=lambda line: worker.emit_log(f"[合成] {line}"))
            if not ok2:
                raise RuntimeError(msg)
            worker.emit_progress(72, "正在登记到剪辑工程…")
            ret = dfin.import_to_dramaclip(br, staging, name, [(1, out)])
            worker.emit_progress(100, "已送入剪辑")
            return {
                "name": name, "out": str(out), "staging": str(staging),
                "info": info, "project_id": ret.get("project_id"),
                "episodes": len(ret.get("episodes") or []),
            }

        w = Worker(job)
        connect_guarded(w.progress, self._on_compose_progress, label="合成进度")
        connect_guarded(w.log, lambda line: append_log(self.log, line),
                        label="合成日志")
        connect_guarded(w.done, self._on_compose_done, label="合成完成")
        connect_guarded(w.error, self._on_compose_error, label="合成失败")
        connect_guarded(w.finished, self._on_compose_finished, label="合成收尾")
        try:
            w.start()
        except Exception as exc:                           # noqa: BLE001
            if self._script_lock.locked():
                try:
                    self._script_lock.release()
                except RuntimeError:
                    pass
            self._on_compose_error(str(exc))
            self._on_compose_finished()

    def _on_compose_progress(self, pct, msg):
        self.script_progress.setValue(int(pct))
        if msg:
            self.status.setText(f"{msg}（{int(pct)}%）")

    def _on_compose_done(self, payload):
        data = payload if isinstance(payload, dict) else {}
        info = data.get("info") or {}
        name = str(data.get("name") or "")
        episodes = int(data.get("episodes") or 0)
        self._set_work_status("已送入剪辑", "ok")
        self.status.mark("ok")
        self.status.setText(
            f"已送入剪辑：{name}（{int(info.get('parts') or 0)} 段 / "
            f"{float(info.get('duration') or 0):.1f} 秒 / {episodes} 集）")
        append_log(self.log, f"[合成] 整集：{data.get('out')}")
        append_log(self.log, f"[合成] 工程 #{data.get('project_id')}，"
                             f"素材目录 {data.get('staging')}")
        self.step_seg.set_value("ep")
        self._refresh_projects()

    def _on_compose_error(self, msg):
        self._set_work_status("合成失败", "error")
        self.status.mark("error")
        self.status.setText(f"合成失败：{msg}")
        append_log(self.log, f"[合成] 失败：{msg}")

    def _on_compose_finished(self):
        self._script_busy = False
        if self._script_lock.locked():
            try:
                self._script_lock.release()
            except RuntimeError:
                pass
        has_segments = bool(self._script_result and self._script_result.segments)
        self.script_run_btn.setEnabled(True)
        self.script_stop_btn.setEnabled(False)
        self.script_auto_btn.setEnabled(True)
        self.batch_btn.setEnabled(True)
        self.script_img_btn.setEnabled(has_segments)
        self.script_video_btn.setEnabled(has_segments)
        self.script_voice_btn.setEnabled(has_segments)
        self.script_srt_btn.setEnabled(has_segments)
        self.script_finish_btn.setEnabled(has_segments)
        self.script_firstframe_btn.setEnabled(has_segments)
        self.script_xlsx_btn.setEnabled(has_segments)
        self.script_md_btn.setEnabled(has_segments)
        self._refresh_step_enabled()

    def _export_srt(self):
        result = self._script_result
        if result is None or not result.segments:
            self.status.setText("还没有可导出的分镜，先生成一版。")
            return
        path = dvoc.subtitle_path()
        ok, msg, count = dvoc.write_srt(result, path)
        if not ok:
            QMessageBox.warning(self, "导出字幕失败", msg)
            return
        self.status.mark("ok")
        self.status.setText(f"字幕已导出：{msg}（{count} 条）")
        append_log(self.log, f"[字幕] 已导出：{msg} / {count} 条")

    # ── 剧本 → 分镜：S13 批量多集 ──────────────────────────────
    def _open_batch_history(self):
        if self._script_busy or self._img_busy or self._video_busy or self._voice_busy:
            self.status.setText("还在跑，等它结束再看批量记录。")
            return
        dlg = _BatchHistoryDialog(dbatch.list_batches(), self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if dlg.rerun_files:
            self._run_batch_episodes(preset_files=dlg.rerun_files)

    def _run_batch_episodes(self, preset_files=None):
        if not require_feature(self, "drama", "批量多集"):
            return
        if (self._script_busy or self._img_busy
                or self._video_busy or self._voice_busy):
            self.status.setText("还在跑任务，等它结束或点「停止」再开批量。")
            return
        dlg = _BatchEpisodesDialog(self, preset_files=preset_files)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        episodes = dbatch.load_episodes(dlg.files())
        if not episodes:
            QMessageBox.information(self, "没有可跑的剧本",
                                    "选中的文件里没有读到剧本正文。")
            return
        do_images, do_videos, do_voice = dlg.steps()
        do_first = dlg.first_frames()
        if do_first and not do_videos:
            QMessageBox.information(
                self, "首帧需要生视频",
                "勾上「生视频」后，首帧图才有用。")
            return
        do_import = dlg.import_clip()
        if do_import and not do_videos:
            QMessageBox.information(
                self, "送入剪辑需要视频",
                "先勾上「生视频」，再勾「跑完后合成整集并送入剪辑」。\n"
                "没有分镜视频就没有东西可拼。")
            return
        clip_bridge = None
        if do_import:
            clip_bridge = self._bridge_or_warn()
            if clip_bridge is None:
                return
            if not dfin.ffmpeg_exe():
                QMessageBox.warning(
                    self, "找不到 ffmpeg",
                    "剪辑组件里应自带 ffmpeg。请重装剪辑组件，"
                    "或把 ffmpeg.exe 放进 PATH 后再试。")
                return

        engine = self.ai_engine_box.currentData() or "deepseek"
        problem = dsc.engine_problem(engine, self._ai_run_settings(),
                                     self._ai_api_keys())
        if problem:
            QMessageBox.warning(self, "批量多集还差一步", problem)
            return

        cfg_img = dimg.config_from_settings(self._image_run_settings())
        cfg_vid = dvid.config_from_settings(self._video_run_settings())
        cfg_voc = dvoc.config_from_settings(self._voice_run_settings())
        for on, why, name in ((do_images, dimg.engine_problem(cfg_img), "出图"),
                              (do_first, dimg.engine_problem(cfg_img), "首帧"),
                              (do_videos, dvid.engine_problem(cfg_vid), "生视频"),
                              (do_voice, dvoc.engine_problem(cfg_voc), "配音")):
            if on and why:
                QMessageBox.warning(self, f"批量{name}还差一步", why)
                return

        sec = int(self.dur_box.currentData() or 10)
        target = int(self.count_spin.value()) \
            if int(self.count_mode.currentData() or 0) == 1 else 0
        args = dict(
            engine=engine, api_keys=self._ai_api_keys(),
            models=dict(self.ctx.get_setting("geo_models", {}) or {}),
            settings=self._ai_run_settings(), segment_seconds=sec,
            target_count=target,
            product=self.product_edit.text().strip(),
            do_fix=self.cb_fix.isChecked(),
            do_polish=self.cb_polish.isChecked(),
            do_product=self.cb_product.isChecked(),
            do_assets=self.cb_assets.isChecked(),
            do_video=self.cb_video.isChecked(),
            prefix=self.prefix_edit.text().strip(),
            suffix=self.suffix_edit.text().strip(),
            prompts=self._run_prompts(),
            retries=int(self.retry_spin.value()),
        )

        if not self._script_lock.acquire(blocking=False):
            self.status.setText("已有任务在跑，等它结束再开批量。")
            return
        self._script_busy = True
        self._script_stop = False
        self._batch_open_dir = bool(dlg.open_dir())
        self.script_run_btn.setEnabled(False)
        self.script_stop_btn.setEnabled(True)
        self.script_auto_btn.setEnabled(False)
        self.batch_btn.setEnabled(False)
        self.script_img_btn.setEnabled(False)
        self.script_video_btn.setEnabled(False)
        self.script_voice_btn.setEnabled(False)
        self.script_xlsx_btn.setEnabled(False)
        self.script_md_btn.setEnabled(False)
        self.script_srt_btn.setEnabled(False)
        self.script_finish_btn.setEnabled(False)
        self.script_firstframe_btn.setEnabled(False)
        self.script_progress.setValue(1)
        self._refresh_step_enabled()
        self._set_work_status(f"批量 {len(episodes)} 集", "run")
        self.status.mark("idle")
        self.status.setText(f"批量多集开始：{len(episodes)} 集，按顺序跑…")
        append_log(self.log, f"[批量] 开始：{len(episodes)} 集 / "
                             f"出图 {'开' if do_images else '关'} / "
                             f"首帧 {'开' if do_first else '关'} / "
                             f"生视频 {'开' if do_videos else '关'} / "
                             f"配音 {'开' if do_voice else '关'}"
                             + (" / 送入剪辑 开" if do_import else ""))

        def pipeline(source, on_prog):
            return dsc.run_pipeline(source, **args, progress=on_prog,
                                    should_stop=lambda: self._script_stop)

        clip_name = "AI剧集_" + datetime.now().strftime("%m%d_%H%M")

        def job(worker):
            scale = 70.0 if do_import else 100.0
            ret = dbatch.run_batch(
                episodes, pipeline=pipeline,
                cfg_image=cfg_img if (do_images or do_first) else None,
                cfg_video=cfg_vid if do_videos else None,
                cfg_voice=cfg_voc if do_voice else None,
                do_images=do_images, do_videos=do_videos, do_voice=do_voice,
                do_first=do_first,
                asset_ref=self._asset_ref_prompt,
                should_stop=lambda: self._script_stop,
                on_progress=lambda pct, msg: worker.emit_progress(
                    pct * scale / 100.0, msg),
                on_log=lambda line: worker.emit_log(line),
                voice_cast=dvoc.cast_from_settings(self.ctx.settings))
            if not do_import:
                return ret
            try:
                good = [it for it in ret.get("items") or []
                        if it.get("ok") and int(it.get("videos") or 0) > 0]
                if not good:
                    ret["clip"] = {"name": clip_name, "built": 0,
                                   "errors": ["没有生成视频的集，未送入剪辑"]}
                    return ret
                staging = dfin.new_staging_dir(clip_name)
                files: list[tuple[int, Path]] = []
                errs: list[str] = []
                total = len(good)
                for n, it in enumerate(good, 1):
                    if self._script_stop:
                        break
                    out = staging / f"第{n:02d}集.mp4"
                    worker.emit_progress(
                        scale + (96.0 - scale) * (n - 1) / total,
                        f"正在合成第{n}集（{n}/{total}）…")
                    ok2, msg, _info = dfin.build_episode(
                        it.get("dir") or "", out,
                        on_log=lambda line: worker.emit_log(f"[成片] {line}"))
                    if ok2:
                        files.append((n, out))
                    else:
                        errs.append(f"第{n}集：{msg}")
                if not files:
                    ret["clip"] = {"name": clip_name, "staging": str(staging),
                                   "built": 0, "errors": errs or ["没有可合集的视频"]}
                    return ret
                worker.emit_progress(97.0, "正在登记到剪辑工程…")
                imported = dfin.import_to_dramaclip(
                    clip_bridge, staging, clip_name, files)
                ret["clip"] = {
                    "name": clip_name, "staging": str(staging),
                    "project_id": imported.get("project_id"),
                    "episodes": len(imported.get("episodes") or []),
                    "built": len(files), "errors": errs,
                }
                worker.emit_progress(100.0, "已送入剪辑")
            except Exception as exc:                       # noqa: BLE001
                ret["clip_error"] = f"{type(exc).__name__}: {exc}"
            return ret

        w = Worker(job)
        connect_guarded(w.progress, self._on_batch_progress, label="批量进度")
        connect_guarded(w.log, lambda line: append_log(self.log, line),
                        label="批量日志")
        connect_guarded(w.done, self._on_batch_done, label="批量完成")
        connect_guarded(w.error, self._on_batch_error, label="批量失败")
        connect_guarded(w.finished, self._on_batch_finished, label="批量收尾")
        try:
            w.start()
        except Exception as exc:                           # noqa: BLE001
            if self._script_lock.locked():
                self._script_lock.release()
            self._on_batch_error(str(exc))
            self._on_batch_finished()

    def _on_batch_progress(self, pct, msg):
        self.script_progress.setValue(int(pct))
        if msg:
            self.status.setText(f"{msg}（{int(pct)}%）")
        if not self._script_stop:
            self._set_work_status("批量中", "run")

    def _on_batch_done(self, payload):
        data = payload if isinstance(payload, dict) else {}
        ok = int(data.get("ok") or 0)
        failed = int(data.get("failed") or 0)
        stopped = bool(data.get("stopped"))
        root = str(data.get("root") or "")
        for item in data.get("items") or []:
            for line in item.get("errors") or []:
                append_log(self.log, f"[批量] 第{item.get('index')}集：{line}")
        if stopped:
            tone, head = "warn", f"批量已停止：完成 {ok} 集，失败 {failed} 集"
        elif failed:
            tone, head = "warn", f"批量完成：成功 {ok} 集，失败 {failed} 集"
        else:
            tone, head = "ok", f"批量完成：{ok} 集全部跑完"
        self._set_work_status(head, tone)
        self.status.mark(tone)
        self.status.setText(head + (f"；输出目录 {root}" if root else ""))
        append_log(self.log, "[批量] " + head
                   + (f"，输出目录 {root}" if root else ""))
        if root and self._batch_open_dir:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(root))
        clip = data.get("clip") or {}
        if clip:
            for line in clip.get("errors") or []:
                append_log(self.log, f"[成片] {line}")
            if clip.get("episodes"):
                self.status.setText(
                    self.status.text() + f"；已送入剪辑 {clip['episodes']} 集")
                append_log(self.log, f"[成片] {clip.get('name')} → "
                                     f"工程 #{clip.get('project_id')} / "
                                     f"{clip.get('episodes')} 集")
                self.step_seg.set_value("ep")
                self._refresh_projects()
            else:
                why = (clip.get("errors") or ["未知原因"])[0]
                append_log(self.log, f"[成片] 没有送进剪辑：{why}")
                self.status.setText(self.status.text() + "；送入剪辑未完成")
        if data.get("clip_error"):
            append_log(self.log, f"[成片] 失败：{data['clip_error']}")
            self.status.setText(self.status.text() + "；送入剪辑失败（详见日志）")

    def _on_batch_error(self, msg):
        self._set_work_status("批量失败", "error")
        self.status.mark("error")
        self.status.setText(f"批量失败：{msg}")
        append_log(self.log, f"[批量] 失败：{msg}")

    def _on_batch_finished(self):
        self._script_busy = False
        if self._script_lock.locked():
            try:
                self._script_lock.release()
            except RuntimeError:
                pass
        has_segments = bool(self._script_result and self._script_result.segments)
        self.script_run_btn.setEnabled(True)
        self.script_stop_btn.setEnabled(False)
        self.script_auto_btn.setEnabled(True)
        self.batch_btn.setEnabled(True)
        self.script_img_btn.setEnabled(has_segments)
        self.script_video_btn.setEnabled(has_segments)
        self.script_voice_btn.setEnabled(has_segments)
        self.script_srt_btn.setEnabled(has_segments)
        self.script_finish_btn.setEnabled(has_segments)
        self.script_firstframe_btn.setEnabled(has_segments)
        self.script_xlsx_btn.setEnabled(has_segments)
        self.script_md_btn.setEnabled(has_segments)
        if self._work_status_text == "停止中":
            self._set_work_status("已停止", "warn")
        self._refresh_step_enabled()


    def _on_script_progress(self, pct, msg):
        self.script_progress.setValue(int(pct))
        if msg:
            self.status.setText(f"{msg}（{int(pct)}%）")
            if not self._script_stop:
                self._set_work_status("运行中", "run")
                self._mark_stage_from_text(msg)

    def _on_script_finished(self):
        self._script_busy = False
        if self._script_lock.locked():
            try:
                self._script_lock.release()
            except RuntimeError:
                pass
        self.script_run_btn.setEnabled(True)
        self.script_stop_btn.setEnabled(False)
        self.script_auto_btn.setEnabled(True)
        self.script_img_btn.setEnabled(bool(
            self._script_result and self._script_result.segments))
        self.script_video_btn.setEnabled(bool(
            self._script_result and self._script_result.segments))
        self.script_voice_btn.setEnabled(bool(
            self._script_result and self._script_result.segments))
        self.script_srt_btn.setEnabled(bool(
            self._script_result and self._script_result.segments))
        self.script_finish_btn.setEnabled(bool(
            self._script_result and self._script_result.segments))
        self.script_firstframe_btn.setEnabled(bool(
            self._script_result and self._script_result.segments))
        if self._work_status_text == "停止中":
            self._set_work_status("已停止", "warn")
        self._script_mode = "full"
        self._rerun_key = ""
        self._refresh_step_enabled()
        if self._auto_pending_img:
            self._auto_pending_img = False
            self._generate_images()
            if self._auto_flow and not self._img_busy:
                self._end_auto_flow("已停止", "warn",
                                    "没能开始出图，检查左栏「生图（中转）」设置。")

    def _finish_step_run(self, result: dsc.DramaScriptResult):
        step = self._rerun_key
        ok = bool(result.last_step_ok)
        if step == "assets":
            for key in ("chars", "scenes", "props"):
                self._mark_step(key, "done" if ok else "error")
        elif step:
            self._mark_step(step, "done" if ok else "error")
        if result.stopped:
            self._set_work_status("已停止", "warn")
            self.status.mark("warn")
            self.status.setText(result.last_step_note or "已手动停止，结果不完整")
        elif ok:
            note = result.last_step_note or "已重跑"
            tone = "warn" if (result.errors or result.failed_count) else "ok"
            self._set_work_status("已重跑", tone)
            self.status.mark(tone)
            self.status.setText(note)
        else:
            self._set_work_status("重跑失败", "error")
            self.status.mark("error")
            self.status.setText(result.last_step_note or "重跑失败，旧结果已保留")
        self._active_step = None
        self._refresh_step_enabled()

    def _on_script_error(self, msg):
        self._log_stage_timer("分镜")
        if self._script_mode == "step":
            step = self._rerun_key
            if step == "assets":
                for key in ("chars", "scenes", "props"):
                    self._mark_step(key, "error")
            elif step:
                self._mark_step(step, "error")
            self._set_work_status("重跑失败", "error")
            self.status.mark("error")
            self.status.setText(f"重跑失败：{msg}")
            append_log(self.log, f"[分镜] 重跑失败：{msg}")
            self._active_step = None
            self._refresh_step_enabled()
            return
        if self._active_step == "assets":
            for key in ("chars", "scenes", "props"):
                if self._step_states.get(key) == "running":
                    self._mark_step(key, "error")
        elif self._active_step:
            self._mark_step(self._active_step, "error")
        self._set_work_status("失败", "error")
        self.status.mark("error")
        self.status.setText(f"分镜生成失败：{msg}")
        append_log(self.log, f"[分镜] 失败：{msg}")
        if self._auto_flow:
            self._end_auto_flow("失败", "error",
                                f"一键全流程停在分镜：{msg}")

    def _on_script_done(self, result: dsc.DramaScriptResult):
        self._log_stage_timer("分镜")
        self._script_result = result
        self._fill_seg_table(result)
        self._save_asset_snapshot(result)
        for line in result.logs:
            append_log(self.log, f"[分镜] {line}")
        for err in result.errors:
            append_log(self.log, f"[分镜] 异常：{err}")

        if self._script_mode == "step":
            self._finish_step_run(result)
            return

        if not result.segments:
            self.script_img_btn.setEnabled(False)
            self.script_video_btn.setEnabled(False)
            self.script_voice_btn.setEnabled(False)
            self.script_srt_btn.setEnabled(False)
            self.script_finish_btn.setEnabled(False)
            self.script_firstframe_btn.setEnabled(False)
            if self._active_step == "assets":
                for key in ("chars", "scenes", "props"):
                    if self._step_states.get(key) == "running":
                        self._mark_step(key, "error")
            elif self._active_step:
                self._mark_step(self._active_step, "error")
            self._set_work_status("失败", "error")
            self.status.mark("error")
            why = result.errors[0] if result.errors else "未知原因"
            self.status.setText(f"分镜没生成出来：{why}")
            self.seg_detail.setPlainText(
                "排查顺序：1) Key 是否有效、有没有余额；2) 网络 / 代理能不能连到接口；"
                "3) 是否触发限流（换引擎或稍后再试）。\n\n"
                + "\n".join(result.errors))
            if self._auto_flow:
                self._end_auto_flow("失败", "error",
                                    f"一键全流程停在分镜：{why}")
            return

        self.script_xlsx_btn.setEnabled(True)
        self.script_md_btn.setEnabled(True)
        self.script_img_btn.setEnabled(True)
        self.script_video_btn.setEnabled(True)
        self.script_voice_btn.setEnabled(True)
        self.script_srt_btn.setEnabled(True)
        self.script_finish_btn.setEnabled(True)
        self.script_firstframe_btn.setEnabled(True)
        for key, _code, _name in _SCRIPT_STEPS:
            if key == "grid":
                continue                      # 宫格图要单独点，不跟着文本链路标完成
            if self._step_states.get(key) != "skip":
                self._mark_step(key, "done")
        self._sync_grid_step()
        if result.failed_count:
            self._mark_step("video", "error")
        extra = ""
        if result.failed_count:
            extra += f"；{result.failed_count} 段视频提示词缺失（表里标红）"
        if result.stopped:
            extra += "；已手动停止，结果不完整"
            self._set_work_status("已停止", "warn")
        elif result.failed_count:
            self._set_work_status("部分完成", "warn")
        else:
            self._set_work_status("完成", "ok")
        self._active_step = None
        self.status.mark("warn" if (result.failed_count or result.stopped) else "ok")
        self.status.setText(f"分镜完成：{len(result.segments)} 段{extra}")
        self.seg_table.selectRow(0)
        self._show_segment_detail()
        if self._auto_flow:
            self._continue_auto_after_script(result)

    def _fill_seg_table(self, result: dsc.DramaScriptResult):
        rows = result.to_rows()
        t = self.seg_table
        t.setRowCount(0)
        for i, row in enumerate(rows):
            n = t.rowCount()
            t.insertRow(n)
            for c, key in enumerate(("段落", "视频生成提示词", "角色", "场景", "道具")):
                item = QTableWidgetItem(str(row.get(key, "")))
                if key == "视频生成提示词":
                    item.setToolTip(str(row.get(key, "")))
                if key == "段落":
                    item.setData(Qt.ItemDataRole.UserRole,
                                 str(row.get(key, "")))
                card = result.segments[i] if i < len(result.segments) else None
                if card is not None and card.video_error and key == "视频生成提示词":
                    item.setForeground(QBrush(QColor("#DC2626")))
                    item.setToolTip(card.video_error)
                t.setItem(n, c, item)
            self._set_row_image(n, True if dimg.segment_image_path(i + 1).is_file()
                                else None)
        self._fill_asset_info(result)

    def _set_row_image(self, row: int, ok):
        """把出图状态写在「段落」格里：√ 已出图 / × 失败 / 无色 未生成。

        不用 ✔✕ 这类符号：随包字体里没有这两个字形，渲染出来是空的，
        只剩颜色在表达状态 —— 色弱用户就完全看不出来了。
        """
        item = self.seg_table.item(row, 0)
        if item is None:
            return
        base = str(item.data(Qt.ItemDataRole.UserRole) or "").strip()
        if not base:
            base = (item.text().replace("√ ", "").replace("× ", "")
                    .replace("✔ ", "").replace("✕ ", "").strip())
            item.setData(Qt.ItemDataRole.UserRole, base)
        if ok is True:
            item.setText(f"√ {base}")
            item.setForeground(QBrush(QColor("#059669")))
            item.setToolTip("这一段的图已出，双击行打开图片")
        elif ok is False:
            item.setText(f"× {base}")
            item.setForeground(QBrush(QColor("#DC2626")))
            item.setToolTip("这一段出图失败，原因见下方日志")
        else:
            item.setText(base)
            item.setForeground(QBrush(QColor("#9CA3AF")))
            item.setToolTip("这一段还没有出图")

    def _save_asset_snapshot(self, result: dsc.DramaScriptResult):
        """把本次资产卡与已出图快照存进资产库；失败只记日志，不影响主流程。"""
        if not (result and result.segments):
            return
        try:
            images = {}
            for i in range(len(result.segments)):
                path = dimg.segment_image_path(i + 1)
                if path.is_file():
                    images[i + 1] = str(path)
            dsc.save_asset_entry(result, images=images)
        except Exception as exc:                             # noqa: BLE001
            append_log(self.log, f"[资产库] 保存失败：{exc}")

    def _fill_asset_info(self, result: dsc.DramaScriptResult):
        if not result.segments:
            self.seg_assets_info.setText("还没有生成过分镜")
            return
        a = result.assets or {}
        bits = []
        for key in ("角色", "场景", "道具"):
            items = a.get(key) or []
            if items:
                names = "、".join(str(x.get("名称", "")) for x in items
                                 if isinstance(x, dict))
                bits.append(f"{key} {len(items)} 个（{names}）")
        info = "资产卡：" + "；".join(bits) if bits else "资产卡：未提取（只出了分镜与提示词）"
        made = sum(1 for i in range(len(result.segments))
                   if dimg.segment_image_path(i + 1).is_file())
        info += f"　·　分镜图 {made}/{len(result.segments)} 段"
        if result.errors:
            info += f"　·　{len(result.errors)} 条异常，详情见下方日志"
        self.seg_assets_info.setText(info)

    def _show_segment_detail(self):
        result = self._script_result
        row = self.seg_table.currentRow()
        if result is None or row < 0 or row >= len(result.segments):
            return
        card = result.segments[row]
        if card.shots or card.dialogue:
            text = dsc.render_segment(card)
        else:
            text = (f"第 {card.index} 段没有拿到可用分镜，原文如下：\n\n"
                    f"{card.source_text or '（空）'}")
        if card.video_prompt:
            text += "\n\n— 最终视频提示词 —\n" + card.video_prompt
        if card.video_error:
            text += "\n\n— 视频提示词缺失 —\n" + card.video_error
        img = dimg.segment_image_path(row + 1)
        if img.is_file():
            text += f"\n\n— 分镜图 —\n{img}"
        self.seg_detail.setPlainText(text)

    # ── 剧本 → 分镜：导出 ────────────────────────────────────

    def _export_script(self, kind: str):
        result = self._script_result
        if result is None or not result.segments:
            self.status.setText("还没有可导出的分镜，先生成一版。")
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        if kind == "xlsx":
            default = dsc.output_dir() / f"分镜稿_{stamp}.xlsx"
            path, _ = QFileDialog.getSaveFileName(
                self, "导出 Excel", str(default), "Excel 表格 (*.xlsx)")
            if not path:
                return
            try:
                dsc.export_excel(result, path)
            except Exception as exc:                       # noqa: BLE001
                QMessageBox.warning(self, "导出失败", str(exc))
                return
        else:
            default = dsc.output_dir() / f"分镜稿_{stamp}.md"
            path, _ = QFileDialog.getSaveFileName(
                self, "导出 Markdown", str(default), "Markdown (*.md)")
            if not path:
                return
            try:
                dsc.export_markdown(result, path)
            except Exception as exc:                       # noqa: BLE001
                QMessageBox.warning(self, "导出失败", str(exc))
                return
        self.status.mark("ok")
        self.status.setText(f"已导出到 {path}")
        append_log(self.log, f"[分镜] 已导出：{path}")

    def _open_script_dir(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        d = dsc.output_dir()
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    # ── 通用回调 ──────────────────────────────────────────────

    def _on_job_progress(self, pct, msg):
        self.status.setText(f"{msg or '处理中'}（{int(pct)}%）")

    def _on_progress(self, payload):
        pct = payload.get("percent")
        msg = str(payload.get("message") or "")
        if pct is not None:
            self.status.setText(f"{msg}（{int(pct)}%）" if msg else f"{int(pct)}%")

    def _on_logline(self, payload):
        lv = payload.get("level")
        msg = str(payload.get("message") or "")
        if lv in ("warn", "error"):
            append_log(self.log, f"[{lv}] {msg}")

    def _rpc_error(self, msg):
        self.status.setText(f"操作失败：{msg}")
        append_log(self.log, f"失败：{msg}")

    def _open_outputs(self):
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtCore import QUrl
        d = drama_bundle.data_dir() / "outputs"
        if not d.is_dir():
            d = drama_bundle.data_dir()
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))


class _PromptSettingsDialog(QDialog):
    """S01–S09 提示词设置：左栏选步骤，右栏改系统提示词与用户模板。"""

    HINTS = {
        "fix": "$text = 剧本正文",
        "polish": "$text = 待洗稿文本",
        "product": "$product = 产品名；$text = 剧本正文",
        "storyboard": "$seg_text = 已经分段好的段落",
        "assets": "$tags = 段尾资产标注；$storyboard = 分镜稿",
        "video": "$style_hint = 风格前缀；$asset_bits = 资产 tag；$seg_lines = 分镜段",
    }
    REQUIRED = {
        "fix": ("$text",),
        "polish": ("$text",),
        "product": ("$product", "$text"),
        "storyboard": ("$seg_text",),
        "assets": ("$tags", "$storyboard"),
        "video": ("$asset_bits", "$seg_lines"),
    }

    def __init__(self, parent, ctx):
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("PromptDialog")
        self.setWindowTitle("提示词设置")
        self.resize(920, 660)
        self.setMinimumSize(780, 560)
        self._current_key = ""

        root = QHBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(16)

        self.nav = QListWidget(self)
        self.nav.setFixedWidth(212)
        # 关掉横向滚动条：步骤名挤出去时宁可截断，也不要一条横条压在列表底下
        self.nav.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for spec in dsc.PROMPT_SPECS:
            item = QListWidgetItem(f"{spec['code']}  {spec['name']}")
            item.setData(Qt.ItemDataRole.UserRole, spec["key"])
            item.setToolTip(f"{spec['code']} {spec['name']}")
            self.nav.addItem(item)
        root.addWidget(self.nav)

        right = QVBoxLayout()
        right.setSpacing(8)
        self.title = QLabel("")
        self.title.setObjectName("H2")
        right.addWidget(self.title)
        self.placeholders = QLabel("")
        self.placeholders.setObjectName("Caption")
        self.placeholders.setWordWrap(True)
        right.addWidget(self.placeholders)

        warn = QLabel("改动会直接影响模型输出。占位符必须保留；保存前建议先用一条小样跑一遍。")
        warn.setObjectName("Caption")
        warn.setWordWrap(True)
        right.addWidget(warn)

        right.addWidget(self._small_label("系统提示词"))
        self.sys_edit = QPlainTextEdit(self)
        self.sys_edit.setMinimumHeight(120)
        right.addWidget(self.sys_edit)

        right.addWidget(self._small_label("用户提示词模板"))
        self.user_edit = QPlainTextEdit(self)
        right.addWidget(self.user_edit, 1)

        btns = QHBoxLayout()
        self.restore_btn = QPushButton("恢复本步默认")
        self.restore_btn.setObjectName("Ghost")
        self.restore_btn.clicked.connect(self._restore)
        btns.addWidget(self.restore_btn)
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("Ghost")
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        self.save_btn = QPushButton("保存")
        self.save_btn.setObjectName("Primary")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self._save)
        btns.addWidget(self.save_btn)
        right.addLayout(btns)

        root.addLayout(right, 1)

        settings = ctx.get_setting("drama_prompts", {}) or {}
        self._draft: dict[str, dict[str, str]] = {}
        for spec in dsc.PROMPT_SPECS:
            override = (settings.get(spec["key"]) or {}) \
                if isinstance(settings, dict) else {}
            self._draft[spec["key"]] = {
                "system": str(override.get("system") or spec["system"]),
                "user": str(override.get("user") or spec["user"]),
            }
        self.nav.currentRowChanged.connect(self._load_row)
        self.nav.setCurrentRow(0)

    @staticmethod
    def _small_label(text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("Caption")
        return lab

    def _stash(self):
        key = self._current_key
        if key and key in self._draft:
            self._draft[key] = {
                "system": self.sys_edit.toPlainText(),
                "user": self.user_edit.toPlainText(),
            }

    def _load_row(self, row: int):
        self._stash()
        item = self.nav.item(row)
        if item is None:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        spec = next((x for x in dsc.PROMPT_SPECS if x["key"] == key), None)
        if spec is None:
            return
        self._current_key = key
        self.title.setText(f"{spec['code']}  {spec['name']}")
        self.placeholders.setText("可用占位符：" + self.HINTS.get(key, ""))
        data = self._draft.get(key) or dsc.PROMPT_DEFAULTS[key]
        self.sys_edit.setPlainText(data["system"])
        self.user_edit.setPlainText(data["user"])

    def _restore(self):
        key = self._current_key
        if not key:
            return
        default = dsc.PROMPT_DEFAULTS[key]
        self.sys_edit.setPlainText(default["system"])
        self.user_edit.setPlainText(default["user"])

    def _select(self, key: str):
        for i in range(self.nav.count()):
            if self.nav.item(i).data(Qt.ItemDataRole.UserRole) == key:
                self.nav.setCurrentRow(i)
                return

    def _save(self):
        self._stash()
        for spec in dsc.PROMPT_SPECS:
            key = spec["key"]
            data = self._draft.get(key) or {}
            if not data.get("system", "").strip() or not data.get("user", "").strip():
                self._select(key)
                QMessageBox.warning(self, "提示词为空",
                                    f"{spec['code']} 的系统提示词和用户模板都不能为空。")
                return
            try:
                Template(data["user"]).safe_substitute({"text": "x"})
            except ValueError:
                self._select(key)
                QMessageBox.warning(
                    self, "占位符写法不对",
                    f"{spec['code']} 的用户模板里有不合法的 $ 写法。\n\n"
                    "需要写美元符号时用 $$；占位符写成 $text 这种形式。")
                return
            missing = [p for p in self.REQUIRED.get(key, ())
                       if p not in data["user"]]
            if missing:
                self._select(key)
                QMessageBox.warning(
                    self, "缺少必要占位符",
                    f"{spec['code']} 缺少：{'、'.join(missing)}。\n\n"
                    "删掉这些占位符，模型就收不到对应内容，这一步会跑空。")
                return

        overrides: dict[str, dict[str, str]] = {}
        for spec in dsc.PROMPT_SPECS:
            key = spec["key"]
            data = self._draft[key]
            default = dsc.PROMPT_DEFAULTS[key]
            if (data["system"] != default["system"]
                    or data["user"] != default["user"]):
                overrides[key] = dict(data)
        self.ctx.set_setting("drama_prompts", overrides)
        if not self.ctx.save_settings():
            QMessageBox.warning(self, "保存失败",
                                "设置没有写进配置文件，请检查目录权限后重试。")
            return
        self.accept()


class _BatchHistoryDialog(QDialog):
    """批量记录：列历史批次，看每集结果、打开目录、重跑失败集。"""

    def __init__(self, records, parent=None):
        super().__init__(parent)
        self.setWindowTitle("批量记录")
        self.resize(780, 540)
        self.rerun_files: list[str] = []
        self._records = list(records or [])

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(10)
        tip = QLabel("双击一行打开输出目录；选中后可看每集结果。"
                     "重跑失败集会新建一批，只放失败集的原文。")
        tip.setObjectName("Caption")
        tip.setWordWrap(True)
        root.addWidget(tip)

        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(
            ["时间", "集数", "成功 / 失败", "阶段", "状态"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3, 4):
            self.table.horizontalHeader().setSectionResizeMode(
                col, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._show_detail)
        self.table.cellDoubleClicked.connect(lambda *_: self._open_dir())
        root.addWidget(self.table, 1)

        self.detail = QPlainTextEdit(self)
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(150)
        self.detail.setPlaceholderText("选中一批后显示每集结果和失败原因")
        root.addWidget(self.detail)

        btns = QHBoxLayout()
        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.setObjectName("Ghost")
        self.refresh_btn.clicked.connect(self._reload)
        btns.addWidget(self.refresh_btn)
        self.open_btn = QPushButton("打开目录")
        self.open_btn.setObjectName("Ghost")
        self.open_btn.clicked.connect(self._open_dir)
        btns.addWidget(self.open_btn)
        self.rerun_btn = QPushButton("重跑失败集")
        self.rerun_btn.setObjectName("Ghost")
        self.rerun_btn.clicked.connect(self._rerun)
        btns.addWidget(self.rerun_btn)
        btns.addStretch(1)
        close = QPushButton("关闭")
        close.setObjectName("Primary")
        close.clicked.connect(self.reject)
        btns.addWidget(close)
        root.addLayout(btns)

        self._populate()
        if self._records:
            self.table.selectRow(0)

    def _reload(self):
        self._records = dbatch.list_batches()
        self._populate()
        if self._records:
            self.table.selectRow(0)
        else:
            self.detail.clear()

    def _populate(self):
        self.table.setRowCount(len(self._records))
        for row, rec in enumerate(self._records):
            failed = rec.get("failed")
            ok = rec.get("ok")
            stages = rec.get("stages") or {}
            stage_text = "·".join(
                label for key, label in (("images", "图"), ("first", "首帧"),
                                         ("videos", "视频"), ("voice", "配音"))
                if stages.get(key))
            if not stage_text:
                stage_text = "旧记录" if rec.get("legacy") else "—"
            if rec.get("legacy"):
                status = "旧记录"
            elif rec.get("stopped"):
                status = "已停止"
            elif failed:
                status = "有失败"
            elif rec.get("finished"):
                status = "完成"
            else:
                status = "中断"
            cells = [
                str(rec.get("created") or ""),
                str(rec.get("total") or 0),
                f"{'-' if ok is None else ok} / "
                f"{'-' if failed is None else failed}",
                stage_text,
                status,
            ]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, row)
                self.table.setItem(row, col, item)

    def _selected(self) -> dict:
        row = self.table.currentRow()
        if 0 <= row < len(self._records):
            return self._records[row]
        return {}

    def _show_detail(self):
        rec = self._selected()
        if not rec:
            self.detail.clear()
            return
        lines = [f"{rec.get('name') or ''}    {rec.get('created') or ''}"]
        if rec.get("legacy"):
            lines.append("旧批量目录，没有结果清单；只能打开目录。")
        else:
            lines.append(f"共 {rec.get('total') or 0} 集 / 完成 {rec.get('done') or 0} / "
                         f"成功 {rec.get('ok') if rec.get('ok') is not None else '-'} / "
                         f"失败 {rec.get('failed') if rec.get('failed') is not None else '-'}")
        for it in rec.get("items") or []:
            state = "成功" if it.get("ok") else "失败"
            lines.append(
                f"第{it.get('index')}集《{it.get('title')}》 {state}："
                f"段 {it.get('segments', 0)} / 图 {it.get('images', 0)} / "
                f"首帧 {it.get('first', 0)} / 视频 {it.get('videos', 0)} / "
                f"配音 {it.get('voices', 0)}")
            for err in it.get("errors") or []:
                lines.append(f"    · {err}")
        self.detail.setPlainText("\n".join(lines))

    def _open_dir(self):
        rec = self._selected()
        root = str(rec.get("root") or "")
        if not root or not Path(root).is_dir():
            QMessageBox.information(self, "目录不在了",
                                    "这批输出目录已被移动或删除。")
            return
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(root))

    def _rerun(self):
        rec = self._selected()
        files = []
        for it in rec.get("items") or []:
            if it.get("ok"):
                continue
            src = Path(str(it.get("dir") or "")) / dbatch.SOURCE_COPY
            if src.is_file():
                files.append(str(src))
        if not files:
            QMessageBox.information(
                self, "没有可重跑的原文",
                "这批没有失败集，或失败集里没有「原文.txt」。\n"
                "旧批量目录需要重新添加剧本文件。")
            return
        self.rerun_files = files
        self.accept()


class _AutoFlowDialog(QDialog):
    """一键全流程：基础步骤固定，可选继续生视频、配音、合成送剪辑。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("一键全流程")
        self.resize(440, 300)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(10)
        tip = QLabel(
            "基础步骤总会跑：分镜 → 出图 → 宫格 → 导出。\n"
            "下面这些会继续往下跑，生视频和配音会产生中转费用。")
        tip.setObjectName("Caption")
        tip.setWordWrap(True)
        root.addWidget(tip)

        self.video_box = QCheckBox("继续生视频（按段）")
        self.voice_box = QCheckBox("继续配音并导出字幕")
        self.clip_box = QCheckBox("最后合成整集并送入剪辑")
        self.clip_box.setToolTip("需要先生成视频；会用剪辑组件自带的 ffmpeg 拼接")
        root.addWidget(self.video_box)
        root.addWidget(self.voice_box)
        root.addWidget(self.clip_box)
        root.addStretch(1)
        self.clip_box.toggled.connect(
            lambda on: self.video_box.setChecked(True) if on else None)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("Ghost")
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        ok = QPushButton("开始")
        ok.setObjectName("Primary")
        ok.clicked.connect(self.accept)
        btns.addWidget(ok)
        root.addLayout(btns)

    def extras(self) -> dict:
        return {"video": self.video_box.isChecked(),
                "voice": self.voice_box.isChecked(),
                "clip": self.clip_box.isChecked()}


class _CastDialog(QDialog):
    """角色音色：每个说话人一行，单独选音色和语速。"""

    def __init__(self, speakers, cast, default_voice, default_speed,
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle("角色音色")
        self.resize(520, 420)
        self.setMinimumSize(460, 320)
        self._names = list(speakers)
        self._dvoice = default_voice
        self._dspeed = float(default_speed)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(10)
        tip = QLabel(
            "给每个角色单独选音色和语速；没分配的角色用「配音」面板里的默认音色。\n"
            "分配后要重新生成配音；已存在的段需勾「已有配音的段也重跑」。")
        tip.setObjectName("Caption")
        tip.setWordWrap(True)
        root.addWidget(tip)

        self.table = QTableWidget(len(self._names), 3, self)
        self.table.setHorizontalHeaderLabels(["角色", "音色", "语速"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection)
        for row, name in enumerate(self._names):
            item = QTableWidgetItem(name)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 0, item)
            vb = QComboBox()
            for label, voice in dvoc.VOICES:
                vb.addItem(label, voice)
            idx = vb.findData((cast.get(name) or {}).get("voice")
                              or default_voice)
            vb.setCurrentIndex(idx if idx >= 0 else 0)
            self.table.setCellWidget(row, 1, vb)
            sb = QComboBox()
            for label, speed in dvoc.SPEEDS:
                sb.addItem(label, speed)
            try:
                cur = float((cast.get(name) or {}).get("speed")
                            or default_speed)
            except (TypeError, ValueError):
                cur = float(default_speed)
            idx = sb.findData(cur)
            sb.setCurrentIndex(idx if idx >= 0 else 2)
            self.table.setCellWidget(row, 2, sb)
        root.addWidget(self.table, 1)

        btns = QHBoxLayout()
        self.reset_btn = QPushButton("全部用默认")
        self.reset_btn.setObjectName("Ghost")
        self.reset_btn.clicked.connect(self._reset_default)
        btns.addWidget(self.reset_btn)
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("Ghost")
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        ok = QPushButton("保存")
        ok.setObjectName("Primary")
        ok.clicked.connect(self.accept)
        btns.addWidget(ok)
        root.addLayout(btns)

    def _reset_default(self):
        for row in range(self.table.rowCount()):
            vb = self.table.cellWidget(row, 1)
            sb = self.table.cellWidget(row, 2)
            if vb is not None:
                idx = vb.findData(self._dvoice)
                vb.setCurrentIndex(idx if idx >= 0 else 0)
            if sb is not None:
                idx = sb.findData(self._dspeed)
                sb.setCurrentIndex(idx if idx >= 0 else 2)

    def cast(self) -> dict:
        out: dict[str, dict] = {}
        for row, name in enumerate(self._names):
            vb = self.table.cellWidget(row, 1)
            sb = self.table.cellWidget(row, 2)
            if vb is None or sb is None:
                continue
            voice = str(vb.currentData() or self._dvoice)
            try:
                speed = float(sb.currentData() or self._dspeed)
            except (TypeError, ValueError):
                speed = self._dspeed
            if voice != self._dvoice or abs(speed - self._dspeed) > 1e-6:
                out[name] = {"voice": voice, "speed": speed}
        return out


class _BatchEpisodesDialog(QDialog):
    """批量多集：选剧本文件、勾选要跑的阶段。"""

    def __init__(self, parent=None, preset_files=None):
        super().__init__(parent)
        self.setObjectName("BatchDialog")
        self.setWindowTitle("批量多集")
        self.resize(560, 480)
        self.setMinimumSize(480, 420)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(10)

        tip = QLabel("每集单独一个文件夹：分镜稿、分镜图、分镜视频、配音、字幕"
                     "互不覆盖；某集失败不影响后面的集。")
        tip.setObjectName("Caption")
        tip.setWordWrap(True)
        root.addWidget(tip)

        self.file_list = QListWidget(self)
        self.file_list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection)
        self.file_list.setToolTip("按文件名里的数字排序；第2集会排在第10集前面")
        root.addWidget(self.file_list, 1)

        row = QHBoxLayout()
        self.add_files_btn = QPushButton("添加剧本文件")
        self.add_files_btn.clicked.connect(self._add_files)
        row.addWidget(self.add_files_btn)
        self.add_dir_btn = QPushButton("添加文件夹")
        self.add_dir_btn.clicked.connect(self._add_dir)
        row.addWidget(self.add_dir_btn)
        self.remove_btn = QPushButton("移除选中")
        self.remove_btn.setObjectName("Ghost")
        self.remove_btn.clicked.connect(self._remove_selected)
        row.addWidget(self.remove_btn)
        self.clear_btn = QPushButton("清空")
        self.clear_btn.setObjectName("Ghost")
        self.clear_btn.clicked.connect(self._clear)
        row.addWidget(self.clear_btn)
        row.addStretch(1)
        root.addLayout(row)

        cap = QLabel("每集跑哪些阶段（分镜必跑）")
        cap.setObjectName("Caption")
        root.addWidget(cap)
        steps = QHBoxLayout()
        self.cb_images = QCheckBox("出图")
        self.cb_images.setChecked(True)
        self.cb_videos = QCheckBox("生视频")
        self.cb_videos.setChecked(True)
        self.cb_voice = QCheckBox("配音 + 字幕")
        self.cb_voice.setChecked(True)
        self.cb_voice.setToolTip("按每段台词合成 mp3，并导出这一集的字幕.srt")
        self.cb_first = QCheckBox("首帧图")
        self.cb_first.setToolTip(
            "为每段多生成一张单帧首帧，生视频时作为图生视频输入；"
            "勾上会自动勾选生视频")
        self.cb_first.toggled.connect(
            lambda on: self.cb_videos.setChecked(True) if on else None)
        for cb in (self.cb_images, self.cb_first, self.cb_videos, self.cb_voice):
            steps.addWidget(cb)
        steps.addStretch(1)
        root.addLayout(steps)

        self.open_box = QCheckBox("跑完后打开输出目录")
        self.open_box.setChecked(True)
        root.addWidget(self.open_box)

        self.import_box = QCheckBox("跑完后合成整集并送入剪辑")
        self.import_box.setToolTip(
            "每集的分镜视频 + 配音按顺序拼成整集，统一登记成一个剪辑工程；"
            "需要先勾选「生视频」")
        root.addWidget(self.import_box)

        self.count_label = QLabel("还没有选剧本")
        self.count_label.setObjectName("Caption")
        root.addWidget(self.count_label)
        self.file_list.model().rowsInserted.connect(self._refresh_count)
        self.file_list.model().rowsRemoved.connect(self._refresh_count)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("Ghost")
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        self.ok_btn = QPushButton("开始批量")
        self.ok_btn.setObjectName("Primary")
        self.ok_btn.setEnabled(False)
        self.ok_btn.clicked.connect(self._accept)
        btns.addWidget(self.ok_btn)
        root.addLayout(btns)
        if preset_files:
            self._add_paths(preset_files)

    # ---- 选择文件 -----------------------------------------------------
    def _add_paths(self, paths):
        seen = {self.file_list.item(i).data(Qt.ItemDataRole.UserRole)
                for i in range(self.file_list.count())}
        for raw in paths or []:
            p = str(raw)
            if not p or p in seen:
                continue
            seen.add(p)
            item = QListWidgetItem(Path(p).name)
            item.setData(Qt.ItemDataRole.UserRole, p)
            item.setToolTip(p)
            self.file_list.addItem(item)
        self._refresh_count()

    def _add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择剧本文件", "", "剧本 (*.txt *.md *.docx)")
        self._add_paths(paths)

    def _add_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择剧本文件夹")
        if not d:
            return
        files = dbatch.collect_files(d)
        if not files:
            QMessageBox.information(
                self, "没有剧本",
                "这个文件夹里没有 txt / md / docx 剧本文件。")
            return
        self._add_paths([str(p) for p in files])

    def _remove_selected(self):
        for item in self.file_list.selectedItems():
            self.file_list.takeItem(self.file_list.row(item))
        self._refresh_count()

    def _clear(self):
        self.file_list.clear()
        self._refresh_count()

    def _refresh_count(self, *_args):
        n = self.file_list.count()
        self.count_label.setText(f"已选 {n} 个文件" if n else "还没有选剧本")
        self.ok_btn.setEnabled(bool(n))

    # ---- 对外 ---------------------------------------------------------
    def files(self) -> list[str]:
        return [str(self.file_list.item(i).data(Qt.ItemDataRole.UserRole))
                for i in range(self.file_list.count())]

    def steps(self) -> tuple[bool, bool, bool]:
        return (self.cb_images.isChecked(), self.cb_videos.isChecked(),
                self.cb_voice.isChecked())

    def first_frames(self) -> bool:
        return self.cb_first.isChecked()

    def open_dir(self) -> bool:
        return self.open_box.isChecked()

    def import_clip(self) -> bool:
        return self.import_box.isChecked()

    def _accept(self):
        if not self.files():
            QMessageBox.information(self, "还没有选剧本",
                                    "先添加要跑的剧本文件或文件夹。")
            return
        self.accept()

