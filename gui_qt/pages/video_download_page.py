"""视频下载页（PySide6 高保真实现）。

UI 完全重写；业务逻辑复用 justoneapi_collector.video_downloader.VideoDownloader。

关键行为（修复「点解析毫无反应」）：
  - 解析 / 下载都在**后台线程**执行，不阻塞界面；
  - 未配置 API Token（仍在用占位客户端）时，点解析会**明确弹窗提示**去设置页填写，
    而不是把失败原因悄悄写进页面底部状态栏；
  - 解析成功会把视频**填入下方列表**，并默认勾选，可直接「下载选中」。
"""
import os
import re
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QSignalBlocker, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QPlainTextEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from justoneapi_collector.video_downloader import video_is_downloaded  # noqa: E402

from justoneapi_collector import quota
from justoneapi_collector import history_store
from justoneapi_collector.video_downloader import VideoDownloader
from justoneapi_collector.video_link_import import (find_links_in_text,
                                                    read_links_from_file,
                                                    read_links_from_txt,
                                                    resolve_links)

from ._base import (CardBox, CollapseBox, NullClient, Worker, _feature_ok,
                    confirm_destructive, connection_diagnosis, danger_button,
                    ensure_visible, guide_banner, notice_label, page_title)

# ★ 2026-10-31 重建补回：下面这些 import 在源码反向重建时丢失，
#   页面一打开就 NameError（按 pyflakes 的 undefined name 定位）。
from gui_qt.widgets.progress import FlowProgressBar
from gui_qt.widgets.stat import BigNumber
from gui_qt.widgets.kit import Segmented
from ._base import connect_guarded, paid_notice


# ★ v1.14.2：占位客户端统一到 _base.NullClient。它带一个「永远失败」的
#   request()，所以免费档万一撞到付费路径，拿到的是 success=False，
#   而不是 AttributeError（客户之前看到的是「API异常(AttributeError)」）。
#   这里保留 _MockClient 这个名字，页面内其余判断与自检脚本不必跟着改。
_MockClient = NullClient


# ★ 2026-12-01 双模式切换：客户原话「最好区分单视频链接和主页账号链接窗口」。
#   两套能力（单条解析 / 博主采集）本页早已完整实现，缺的只是显式的模式切换。
#   把「模式 → (输入框 placeholder, 当前模式说明)」抽成模块级纯函数，作为
#   可独立测试、可整体替换的干净 seam；页面只负责把结果贴到控件上。
MODE_SINGLE = "single"
MODE_ACCOUNT = "account"

_MODE_COPY = {
    MODE_SINGLE: (
        "粘贴抖音 / 小红书 / 快手 / 视频号作品链接（也认分享文案），一次可以粘多条",
        "解析一条分享链接，提取无水印直链",
    ),
    MODE_ACCOUNT: (
        "粘贴博主主页 / 账号链接，拉取公开作品列表…",
        "拉取主页公开作品 → 勾选 → 批量下载 / 转文本",
    ),
}


def mode_copy(mode: str) -> tuple[str, str]:
    """模式 → (输入框 placeholder, 当前模式说明)；未知模式回退到单视频模式。

    ★ 纯函数：不读控件、不发信号、不碰后端。single 的 placeholder 沿用
      现有输入框原文，客户切回单视频时不会觉得说明变了；account 的文案
      与三核心工作台预览 A 的 setMode('account') 一致。
    """
    return _MODE_COPY.get(mode, _MODE_COPY[MODE_SINGLE])


def _free_tier_active() -> bool:
    """当前是否为免费档（非授权、非试用）。仅用于文案/诊断。

    ★ 门禁**不要**用这个函数：试用期（state=trial）同样没有 Token，
      按它判断会把试用机也拦死（v1.14.1 就是这么错的）。门禁要用
      「下载这条链路允不允许」，见 `VideoDownloadPage._download_channel_ok`。
    """
    try:
        from justoneapi_collector.licensing import is_free_tier
        return bool(is_free_tier())
    except Exception:  # noqa: BLE001
        return False


def _fmt_duration(ms) -> str:
    """毫秒 → mm:ss / hh:mm:ss；无效值返回占位符。"""
    try:
        ms = int(ms or 0)
    except (TypeError, ValueError):
        ms = 0
    if ms <= 0:
        return "—"
    total = ms // 1000
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _fmt_count(n) -> str:
    """互动数 → 人话：1.2万 / 3.4亿；0 显示 0（不是占位符）。"""
    try:
        n = int(n or 0)
    except (TypeError, ValueError):
        n = 0
    if n >= 100000000:
        return f"{n / 100000000:.1f}亿"
    if n >= 10000:
        return f"{n / 10000:.1f}万"
    return str(n)


def _resolve_task(worker, downloader, url):
    """后台解析任务（在 Worker 线程中运行）。"""
    worker.emit_log("开始解析链接…")
    info, reason = downloader.resolve_share_link_with_reason(url)
    return (info, reason)


def _fmt_size(n) -> str:
    """字节数 → 人话（12.3 MB）。进度文案里用，避免让客户自己数 0。"""
    try:
        n = float(n or 0)
    except (TypeError, ValueError):
        n = 0.0
    if n <= 0:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


# ★ 2026-12-05：导出明细的列定义。顺序即 Excel 里的列序，
#   与列表里的列（平台/标题/点赞/评论/转发/状态）保持同一套口径。
_EXPORT_HEADERS = ["序号", "平台", "标题", "作者", "视频ID", "时长(秒)",
                   "点赞", "评论", "转发", "粉丝数", "涨粉量", "统计天数",
                   "发布时间", "作品链接", "状态"]

_PLATFORM_LABELS = {"douyin": "抖音", "xiaohongshu": "小红书",
                    "kuaishou": "快手", "weishi": "视频号", "bilibili": "B站"}


def _write_rows_xlsx(rows: list, path) -> str:
    """把已摊平的行写成 .xlsx；返回落盘路径。

    ★ 列宽按「中文按 2 个字符宽」估算 —— openpyxl 不自动排版，不设宽度
      打开就是一片 ####，客户第一眼会以为导出坏了。
    """
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "视频数据明细"
    ws.append(_EXPORT_HEADERS)
    for c in range(1, len(_EXPORT_HEADERS) + 1):
        cell = ws.cell(row=1, column=c)
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="FFF2F4F7")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for r in rows:
        ws.append([r.get(k, "") for k in _EXPORT_HEADERS])

    def _w(text) -> int:
        return sum(2 if ord(ch) > 127 else 1 for ch in str(text))

    for idx, head in enumerate(_EXPORT_HEADERS, start=1):
        widest = _w(head)
        for r in rows:
            widest = max(widest, _w(r.get(head, "")))
        ws.column_dimensions[get_column_letter(idx)].width = min(max(8, widest + 4), 60)

    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = (f"A1:{get_column_letter(len(_EXPORT_HEADERS))}"
                              f"{len(rows) + 1}")
    wb.save(path)
    return str(path)


def _export_task(worker, rows, path):
    """后台导出任务（在 Worker 线程中运行），避免大列表写盘时卡界面。"""
    worker.emit_log(f"正在写入 {len(rows)} 条视频数据…")
    return _write_rows_xlsx(rows, path)


def _download_task(worker, downloader, videos, media_type="video", should_stop=None):
    """后台批量下载任务（在 Worker 线程中运行）。media_type: video/audio/image/text。

    ★ 2026-11-25：should_stop 是零参闭包（复用既有「停止导入」形态），运行中
      点「停止」置位后，剩余未开始的条目跳过，不引入全局单例 / 1s 轮询。

    ★ v1.14.4：接 on_chunk 拿**实时字节进度**。
      以前只按「第几条下完」上报，一条 50 MB 的视频要下十几秒，进度条
      原地不动，客户分不清是在下还是卡死了。现在总进度按
      Σ已下字节 / Σ总字节 算，文案带上「3/10 条 · 12.3 MB / 48.1 MB」。

      节流是必须的：on_chunk 每 64 KB 回调一次，一个 50 MB 文件就是 800 次，
      不节流会把 GUI 线程的信号队列淹掉，界面反而更卡。
    """
    import threading
    import time

    total = max(len(videos), 1)
    lock = threading.Lock()
    # bytes: 作品 key -> [已下字节, 总字节]，只用来显示「12.3 MB / 48.1 MB」
    # frac : 未完成作品的字节完成比例（0~0.999），完成时删掉、改为整条计 1
    state = {"done": 0, "bytes": {}, "frac": {}}
    last_emit = [0.0]

    def _key(v):
        return str(getattr(v, "video_id", "") or id(v))

    def _label(v):
        return (getattr(v, "desc", "") or getattr(v, "video_id", ""))[:24]

    def _snapshot():
        """(已完成条数, 总百分比, 已下字节, 总字节)。

        ★ 百分比必须统一成一个口径：`(已完成条数 + 未完成条目的字节比例) / 总条数`。
          早先版本用「Σ已下 / Σ总量」，第 1 条下到 99% 时按条数算又是 50%，
          进度条会当着客户的面往回跳一大截（探针实测从 99% 掉到 50%）。
          现在完成一条就记满 1.0，未完成的按字节比例加分，全程只增不减。
        """
        with lock:
            done = state["done"]
            part = sum(state["frac"].values())
            d_sum = sum(v[0] for v in state["bytes"].values())
            t_sum = sum(v[1] for v in state["bytes"].values())
        pct = min(100.0, (done + part) * 100.0 / total)
        return done, pct, d_sum, t_sum

    def on_chunk(video, downloaded, size):
        d = int(downloaded or 0)
        t = int(size or 0)
        frac = min(0.999, d / t) if t > 0 else 0.0
        with lock:
            state["bytes"][_key(video)] = [d, t]
            # 留 0.1% 的余量：文件落盘、校验往往还要一会儿，
            # 提前显示 100% 会让客户以为已经能播了
            state["frac"][_key(video)] = frac
        now = time.time()
        if now - last_emit[0] < 0.12:      # 约 8 次/秒：够顺滑，也不卡界面
            return
        last_emit[0] = now
        # ★ 2026-12-05：这一条自己的百分比也发出去 —— 列表里那一行能实时
        #   从「未下载」变成「下载中 45%」。

        _emit_ip = getattr(worker, "emit_item_progress", None)
        if _emit_ip is not None:
            _emit_ip((video, int(frac * 100)))
        done, pct, d_sum, t_sum = _snapshot()
        worker.emit_progress(
            pct, f"已完成 {done}/{total} 条 · {_fmt_size(d_sum)} / {_fmt_size(t_sum)}")

    # ★ 2026-11-19 实时计数：逐条完成时把「这条成没成」单独发一个事件，
    #   界面据此在任务**进行中**就 +1（顶部数字 + 该行状态同时更新），
    #   不再等整批 done 才一次性跳数。判据与 _on_downloaded 完全一致：
    #   path 非空 且 err 为空 = 成功。
    def on_progress(count, tot, video, path, err):
        with lock:
            state["done"] = int(count)
            state["frac"].pop(_key(video), None)   # 完成：按整条计满
        done, pct, _d, _t = _snapshot()
        worker.emit_progress(pct, f"已完成 {done}/{total} 条：{_label(video)}")
        # 逐条完成事件：payload = (video, ok)。done/失败两条路径都覆盖。
        # getattr 兜底：无头门禁里的假 Worker 可能没有该信号，不能让它打断下载。
        _emit_item = getattr(worker, "emit_item", None)
        if _emit_item is not None:
            _emit_item((video, bool(path) and not err))

    # ★ 停止标志透传给下载器：Worker 内每条开始前检查，未开始的跳过。
    #   假下载器 / 旧实现可能没有 should_stop 形参（门禁、演示模式），
    #   退化为不带该参数调用，保证既有调用契约零破坏。
    if should_stop is not None:
        try:
            return downloader.download_videos(videos, on_progress=on_progress,
                                              on_chunk=on_chunk, media_type=media_type,
                                              should_stop=should_stop)
        except TypeError as exc:
            if "should_stop" not in str(exc):
                raise
    return downloader.download_videos(videos, on_progress=on_progress,
                                      on_chunk=on_chunk, media_type=media_type)


def _fetch_list_task(worker, downloader, list_type, sec_uid, use_own,
                     use_browser=True, profile_url=""):
    """后台拉取博主作品 / 喜欢 / 收藏列表（在 Worker 线程中运行）。

    list_type: post（作品）/ favorite（喜欢）/ collect（收藏）
    profile_url: 原始主页链接 / 分享短链，sec_uid 为空时交给浏览器解开。
    返回 (videos, error_msg)；error_msg 非空表示失败。

    默认走**真实浏览器会话**抓取：抖音的列表接口有 Argus 风控网关，
    纯 HTTP 客户端即便算对 a_bogus 也会被拦（Signature Not Found / Sign Invalid），
    由真实浏览器发起请求则与用户手动浏览完全一致，可以稳定拿到数据。
    """
    def on_progress(total):
        worker.emit_progress(min(total, 100), f"已拉取 {total} 条")

    if not use_browser:
        # 纯 HTTP 模式必须自己定位博主；浏览器模式可以直接从登录态取本人
        if use_own:
            sid, err = downloader.get_own_sec_uid()
            if err:
                return [], err
            sec_uid = sid
        elif not sec_uid:
            return [], "请粘贴博主主页链接（留空则拉取登录账号自己的列表）"
    elif not use_own and not sec_uid and not profile_url:
        return [], "请粘贴博主主页链接（留空则拉取登录账号自己的列表）"

    kind = list_type if list_type in ("post", "favorite", "collect") else "post"
    videos, err = downloader.list_user_list(
        kind, sec_uid, use_browser=use_browser, max_pages=30,
        on_progress=on_progress, profile_url=profile_url,
    )
    if err:
        return videos, err
    if not videos:
        # 不再把「该账号未公开/为空」当默认兜底；真实原因由下载器写入 _last_list_note
        return [], "列表没有拉到作品 —— 请看状态栏的具体原因，或换一条链接再试"
    return videos, ""


def _looks_like_ks_profile(text: str) -> bool:
    """这段文本像不像「快手博主主页」链接（而不是单条作品）。

    ★ 2026-11-05 客户现场同款：把快手主页链接贴进「解析」框，服务端只能
      回"解析失败"——主页本来就没有"某一条作品"。识别出来就转交
      「拉取列表」（平台自动切快手），别让客户拿着对的链接干瞪眼。
      v.kuaishou.com 短链主页/作品都可能是它 —— 只有在解析**失败**后
      才用它兜底转交（是作品的话早就解析成功了）。
    """
    u = (text or "").lower()
    if "kuaishou.com" not in u and "kuaishou.cn" not in u:
        return False
    if "/f/" in u or "/short-video/" in u or "/fw/photo" in u:
        return False          # 单条作品的链接形态
    return ("/profile/" in u) or ("v.kuaishou.com" in u)


def _fetch_ks_list_task(worker, downloader, url_text):
    """后台拉取快手博主作品列表（两段式，在 Worker 线程中运行）。

    ★ 2026-11-05：快手与抖音完全不同 —— 抖音列表有 Argus 风控，必须借
      真实浏览器会话；快手列表走 JustOneAPI 云端接口（数据采集端口），
      不需要本机登录、不开浏览器窗口。每条的下载地址由列表自带的
      main_mv_urls 直链优先提供，缺的走 zacao.top（视频采集端口）补。
    """
    def on_progress(total):
        worker.emit_progress(min(total, 100), f"已拉取 {total} 条")

    videos, err = downloader.list_kuaishou_blogger_videos(
        url_text, max_pages=30, on_progress=on_progress,
    )
    if err and not videos:
        return [], err
    if not videos:
        # 不再默认归因「可能没有公开作品」；具体类别已由下载器 err / _last_list_note 给出
        return [], "没拉到快手作品 —— 请看状态栏的具体原因，或换一条主页链接再试"
    return videos, err or ""


# ★ 2026-11-19 多博主批量采集：把「单个博主的拉取逻辑」复用成「串行多位」。
#   为什么串行不并发：抖音走本机浏览器登录会话、快手走云端接口，同一时刻
#   开多个浏览器抓取会互相抢登录态/Cookie，风控也会立刻拦。所以一个 Worker
#   里逐个跑，用 _SegmentWorker 把每位博主的 0-100 进度映射到整体区间。
class _SegmentWorker:
    """把一位博主的 0-100 进度转发成整体进度的某个切片，消息原样回传。"""

    def __init__(self, parent, lo: int, hi: int):
        self._parent = parent
        self._lo = lo
        self._hi = hi

    def emit_progress(self, pct, msg=""):
        try:
            frac = max(0.0, min(100.0, float(pct))) / 100.0
        except (TypeError, ValueError):
            frac = 0.0
        self._parent.emit_progress(
            self._lo + (self._hi - self._lo) * frac, msg)


def _batch_bloggers_task(worker, downloader, urls, list_type, platform, use_browser):
    """串行采集多位博主的作品，汇总进一张表（在 Worker 线程运行）。

    返回 (videos, failures, ok_count, total)：
      videos   —— 所有博主拉到的作品，按 video_id 去重（多人可能推同一条）
      failures —— [(主页链接, 原因)]，某位失败不打断其他位
      ok_count —— 成功拉到内容的博主数
      total    —— 本次有效链接数
    """
    valid = [str(u).strip() for u in urls if str(u).strip()]
    total = len(valid)
    if not total:
        return [], [], 0, 0

    seen: set = set()
    all_videos = []
    failures = []
    ok_count = 0

    for i, url in enumerate(valid):
        lo = int(i * 100 / total)
        hi = int((i + 1) * 100 / total)
        seg = _SegmentWorker(worker, lo, hi)
        worker.emit_progress(lo, f"正在采集第 {i + 1}/{total} 位：{url[:28]}…")
        try:
            if platform == "kuaishou":
                vids, err = _fetch_ks_list_task(seg, downloader, url)
            else:
                # 与单次入口同款：先零联网解析 sec_uid，失败则交给浏览器解开
                try:
                    sec_uid, _reason = downloader.resolve_sec_uid(
                        url, allow_network=False)
                except TypeError:                      # 演示/旧假下载器兼容
                    sec_uid, _reason = downloader.resolve_sec_uid(url)
                vids, err = _fetch_list_task(
                    seg, downloader, list_type, sec_uid or None, False,
                    use_browser=use_browser, profile_url="" if sec_uid else url)
        except Exception as exc:  # noqa: BLE001 —— 单博主的异常不能毁掉整批
            vids, err = [], str(exc)

        if err and not vids:
            failures.append((url, err))
            continue
        added = 0
        for v in (vids or []):
            key = getattr(v, "video_id", "") or id(v)
            if key in seen:
                continue
            seen.add(key)
            all_videos.append(v)
            added += 1
        ok_count += 1
        if err:                                        # 部分成功也要记账
            failures.append((url, f"已取 {added} 条，另有提示：{err}"))
        worker.emit_progress(hi, f"第 {i + 1}/{total} 位完成：新增 {added} 条")

    return all_videos, failures, ok_count, total


def _batch_resolve_task(worker, downloader, urls, skip_ids, should_stop):
    """后台批量解析链接任务（导入的 Excel/粘贴链接都走这里）。

    返回 (videos, failures, total_urls)：videos 已按作品 ID 去重，
    失败项逐条带回原因，最后由界面汇总提示，不打断整批。
    """
    def on_progress(i, total, url):
        pct = (i / total * 100.0) if total else 0.0
        worker.emit_progress(pct, f"批量解析中 {i}/{total} …")
        worker.emit_log(f"  [{i}/{total}] {url[:90]}")

    worker.emit_progress(0, f"共 {len(urls)} 条链接，开始批量解析…")
    videos, failures = resolve_links(
        downloader, urls, on_progress=on_progress,
        should_stop=should_stop, skip_ids=skip_ids,
    )
    return videos, failures, len(urls)


class VideoDownloadPage(QWidget):
    def __init__(self, ctx=None):
        super().__init__()
        self.ctx = ctx
        self._mode = "light"          # KPI 卡自己画边框，要跟着主题换色
        # ★ 2026-12-01：业务模式（单视频链接 / 主页账号链接）。与上面的主题
        #   模式 _mode（light/dark）分开：这里只决定输入框文案与两组卡片主次。
        self.mode = MODE_SINGLE
        self._videos: list = []          # 与表格行一一对应的 VideoInfo（演示行为 None）
        self._resolve_worker = None
        self._download_worker = None
        self._download_stop = False       # 下载「停止」标志（复用 Worker 信号，无全局单例）
        self._list_worker = None          # 博主列表批量拉取（作品/喜欢/收藏）
        self._batch_bloggers_worker = None  # 多博主串行批量采集（独立 worker，不与单次互斥）
        self._import_worker = None        # 批量导入（Excel / 粘贴链接）解析
        self._import_stop = False
        self._export_worker = None        # 导出视频数据明细（xlsx）
        # ★ 2026-12-05：粉丝快照攒批。客户要「涨粉量」——抖音没有给第三方
        #   查别人日涨粉的公开接口，只能靠自己每天记一次粉丝数再相减。
        #   这里把刚解析出的视频攒 0.6 秒再一次性落库，避免几百条各写一次。
        self._pending_snap = []
        self._snap_timer = QTimer(self)
        self._snap_timer.setSingleShot(True)
        self._snap_timer.timeout.connect(self._flush_snap_history)
        # ★ 2026-10-24：单条「解析」识别出输入其实是博主主页链接时暂存于此，
        #   等本轮回调收尾后再启动拉列表（见 _on_resolve_finished）。
        self._pending_blogger_url = ""
        # ★ 2026-10-27：本批成果计数（顶部大号数字条用）。
        #   只统计"这一批"，清空列表时归零 —— 它回答的是"我这次干了多少"，
        #   不是"这软件一共干了多少"（后者要翻台账，不该摆在下载页）。
        self._stat_ok = 0
        self._stat_fail = 0

        # 优先用上下文的真实下载器；缺失时按需现场构造；仍无则退化为占位（仅供演示行）
        downloader = None
        if ctx is not None:
            downloader = getattr(ctx, "downloader", None)
            # ★ v1.14.2：免费档 / 没配 Token 的试用机也要真的构造一次下载器 ——
            #   ctx.ensure_downloader() 会把「抖音登录 Cookie」注入进去，
            #   免费通道（抓页面）带上 Cookie 命中率明显更高。以前这里只看
            #   ctx.demo，免费用户拿到的是裸占位下载器，连 Cookie 都没有。
            if downloader is None and (not getattr(ctx, "demo", True)
                                       or _feature_ok("download")):
                try:
                    downloader = ctx.ensure_downloader()
                except Exception:  # noqa: BLE001
                    downloader = None
        self.downloader = downloader or VideoDownloader(_MockClient(), save_dir=None)

        self._build_ui()
        # ★ 2026-12-01：统一从这里应用初始模式，让 mode_copy 成为文案的
        #   唯一真相源（不在控件创建处再写一遍同样的中文）。
        self.set_mode(MODE_SINGLE)
        # 仅演示模式才铺演示行；真实环境中列表从空开始，避免误导
        # ★ 免费档能真下载，铺三行假数据等于骗人（客户会以为那是自己解析出来的）
        if not self._has_real_client() and not self._free_mode():
            self._load_demo_rows()
        if self._free_mode():
            self.status.setText(self._free_status())
        self._sync_actions()
        self._refresh_stats()

    def set_mode(self, mode: str) -> None:
        """切换「单视频链接 / 主页账号链接」模式（公共接口）。

        ★ 只叠加文案 / 焦点 / 卡片主次，不改任何后端行为，也**不隐藏、不禁用**
          任何入口：把主页链接贴进解析框仍由 _on_resolved 自动改道到拉取列表，
          把单条链接贴进主页框也不会假死（两个入口始终可用）。
        """
        key = mode if mode in (MODE_SINGLE, MODE_ACCOUNT) else MODE_SINGLE
        self.mode = key
        # ★ 程序化调用 set_mode 时也让按钮选中态跟上；QSignalBlocker 挡住
        #   set_value 发出的 changed，避免回到本方法形成递归。
        if self.mode_switch.value() != key:
            _blocker = QSignalBlocker(self.mode_switch)
            self.mode_switch.set_value(key)
            del _blocker
        placeholder, hint = mode_copy(key)
        self.url_edit.setPlaceholderText(placeholder)
        self.mode_hint.setText(hint)
        single = key == MODE_SINGLE
        # 两组卡片的主次：卡头说明里标出「当前模式」，两张卡始终都可见可点。
        self._parse_card.set_hint("服务端解析 · 不用登录"
                                  + ("　● 当前模式" if single else ""))
        self._list_card.set_hint("作品 · 喜欢 · 收藏"
                                 + ("" if single else "　● 当前模式"))
        # 焦点给到当前模式的主入口（纯视觉引导，不影响任何解析/拉取逻辑）。
        (self.url_edit if single else self.list_url_edit).setFocus()

    def _build_ui(self):
        root = QVBoxLayout(self)
        # 设计稿留白：22 / 16，卡与卡之间 14（原来是 18/20/12）
        # ★ 2026-12-01：对齐设计稿 .view 的留白（左右 28 / 上 22），卡间距 16。
        root.setContentsMargins(28, 22, 28, 28)
        root.setSpacing(16)

        # ---------- ① 页头：标题 + 一句话说明（说明由 PageHeader 带出） ----------
        # ★ 2026-12-01：页头一行到底 —— 标题/说明左侧，「使用提示」右上角。
        self._head = page_title("视频下载", self)
        self._head.add_action(guide_banner("视频下载", self))
        root.addWidget(self._head)

        # ★ 2026-12-06：布局借鉴晨星那套「左侧操作 + 右侧阶段面板」。
        #   但本页表格有 8 列，硬压成窄右栏会挂横向滚动条（门禁 F 实测超 166px），
        #   所以只在首屏做左右分栏：左边解析输入，右边流程清单；
        #   博主采集与下载列表保持整宽，保证表格整列装得下。
        #   硬约束：所有控件的创建语句与行内布局原样不动（门禁读源码字面量），
        #   只改卡片挂载点。
        top_row = QHBoxLayout()
        top_row.setSpacing(16)

        # ---------- ①-b 显式双模式切换：单视频链接 / 主页账号链接 ----------
        # ★ 2026-12-01：客户原话「最好区分单视频链接和主页账号链接窗口」。
        #   两套能力（单条解析 / 博主采集）本页早已完整实现，这里只**叠加**
        #   一层模式切换：改 placeholder / 提示语 / 卡片主次 / 焦点。
        #   ★ 硬约束：绝不重命名或重构 url_edit / resolve_btn / list_url_edit /
        #     fetch_list_btn 的声明与布局块（多道门禁按源码字面量读它们），
        #     也绝不隐藏或禁用任一入口 —— 贴错框仍能自动改道，不会假死。
        mode_row = QHBoxLayout()
        mode_row.setSpacing(12)
        self.mode_switch = Segmented(
            [("单视频链接", MODE_SINGLE), ("主页 / 账号链接", MODE_ACCOUNT)],
            mode=self._mode)
        self.mode_switch.setObjectName("LinkModeSwitch")
        mode_row.addWidget(self.mode_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        self.mode_hint = QLabel(mode_copy(MODE_SINGLE)[1])
        self.mode_hint.setObjectName("Caption")
        self.mode_hint.setWordWrap(True)
        mode_row.addWidget(self.mode_hint, 1, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(mode_row)
        connect_guarded(self.mode_switch.changed, lambda k, *_: self.set_mode(k),
                        on_error=lambda msg: self.status.setText(msg),
                        label="链接模式切换")

        # ---------- ② 本批成果：四张独立 KPI 卡（设计稿 .kpi） ----------
        # ★ 只回答「我这一批干了多少」，不是全店累计（后者要翻台账）。
        # ★ 只做自查，不做任何拦截 —— 下载页是免费引流漏斗，拦一次少一个客户。
        # ★ 2026-12-02：客户要求「视频解析页清爽」，这组统计不再占首屏，
        #   收进下面的「高级设置」。控件与刷新逻辑保持不变，只换挂载点。
        krow = QWidget()
        krow.setStyleSheet("background:transparent;")
        kh = QHBoxLayout(krow)
        kh.setContentsMargins(0, 0, 0, 0)
        kh.setSpacing(16)
        self.kpi_pending = BigNumber("待下载", "0", unit="条", sub="列表里的条数",
                                     mode=self._mode, size=25, boxed=True)
        self.kpi_ok = BigNumber("已下载", "0", unit="个", sub="这一批落地成功",
                                mode=self._mode, size=25, boxed=True)
        self.kpi_fail = BigNumber("失败", "0", unit="条", sub="解析 / 下载未成功",
                                  mode=self._mode, size=25, boxed=True)
        self.kpi_quota = BigNumber("今日剩余", "—", unit="次", sub="按次扣额度",
                                   mode=self._mode, size=25, boxed=True)
        self._kpis = [self.kpi_pending, self.kpi_ok,
                      self.kpi_fail, self.kpi_quota]
        for c in self._kpis:
            kh.addWidget(c, 1)

        # 页面使用引导（新手直接看到这一页怎么用）：页头右侧的小入口，
        # 不再单独占一整行（设计稿的页头只有一行）。
        # （入口在 page_title 那一行挂到右上角，这里不再 addWidget）

        # ---------- ③ 首屏只留三步：粘链接 → 点解析 → 看结果 ----------
        # ★ 2026-12-02：客户原话「视频解析的界面太复杂，不够清爽」。
        #   平台登录 / 批量导入 / 本批统计 / 保存目录全部收进「高级设置」，
        #   默认收起；首屏只剩一个输入框、一颗主按钮、进度和结果表。
        parse_card = CardBox("解析链接", "粘贴链接，点「解析」")
        self._parse_card = parse_card          # 双模式切换要改卡头主次标记
        ml = parse_card.body()
        ml.setSpacing(12)

        ir = QHBoxLayout()
        ir.setSpacing(8)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText(
            "粘贴抖音 / 小红书 / 快手 / 视频号作品链接（也认分享文案），一次可以粘多条")
        self.url_edit.returnPressed.connect(self._resolve)
        ir.addWidget(self.url_edit, 1)
        self.resolve_btn = QPushButton("解析")
        self.resolve_btn.setObjectName("Primary")
        connect_guarded(self.resolve_btn.clicked, lambda *_: self._resolve(), on_error=lambda msg: self.status.setText(msg), label="resolve")
        ir.addWidget(self.resolve_btn)
        ml.addLayout(ir)

        # 进度与状态紧贴主按钮 —— 点完立刻看得见反应，不用往下翻。
        self.progress = FlowProgressBar()
        self.progress.setValue(0)
        ml.addWidget(self.progress)

        self.status = QLabel("就绪")
        self.status.setObjectName("Caption")
        self.status.setWordWrap(True)
        ml.addWidget(self.status)

        # ---- 高级设置（默认收起）：平台登录 / 批量导入 / 本批统计 / 保存目录 ----
        advanced = CollapseBox("高级设置")

        lr = QHBoxLayout()
        lr.setSpacing(8)
        _plat_lab = QLabel("平台登录")
        _plat_lab.setObjectName("Caption")
        # 对齐必须显式给：QLabel 默认竖向 Preferred，旁边一行矮按钮时
        # 它会被拉成整行高（实测 132px），一行字浮在卡片中间。
        lr.addWidget(_plat_lab, 0, Qt.AlignmentFlag.AlignVCenter)
        # ★ 2026-10-17 二次改版：原来是「每个平台一套品牌色描边」（抖音红 /
        #   小红书红 / 快手橙）用内联样式写死，两个问题：
        #   ① 内联样式优先级最高，深色主题下白底盖不掉，一排白块浮在黑面板上；
        #   ② 三个高饱和彩色按钮并排，把整屏唯一的柠檬主按钮彻底压没了。
        #   改成中性的 #PlatformChip（见 QSS），平台名本身就是标识 ——
        #   苹果的登录页也是「一堆同款灰按钮，只有名字不同」。
        # ★ 2026-10-23（v1.24.0）：解析彻底不调付费接口，小红书 / 快手只有
        #   付费解析接口这一条路 ⇒ 等于下不了。按家规「禁用按钮 = 烂门禁，
        #   点了没反应像软件坏了」，这里直接撤掉这两个平台的登录按钮，
        #   不留死按钮；同时在右边一行小字说清楚为什么没有。
        platforms = [
            ("抖音", "douyin", "", False),
        ]
        for label, plat, _color, disabled in platforms:
            b = QPushButton(label)
            b.setObjectName("PlatformChip")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            if disabled:
                b.setEnabled(False)
                b.setToolTip("该平台不提供登录入口，作品链接直接粘贴即可解析")
            connect_guarded(b.clicked,
                            lambda *_b, p=plat, d=disabled: self._login(p, d),
                            on_error=lambda msg: self.status.setText(msg),
                            label="login")
            lr.addWidget(b)
        # ★ 2026-10-25（v1.24.6）：作品解析改成**服务端解析**之后，抖音 /
        #   小红书 / 快手三个平台都能下了，而且**都不需要登录** —— 打开链接的
        #   是服务端，不是客户本机。这行小字要说清两件事：
        #   ① 支持哪些平台；② 为什么这里只有一个登录按钮（因为用不着）。
        # ★ 2026-10-25（v1.24.7）：补上微信视频号。它跟小红书 / 快手是同一类：
        #   本机拿不到（微信不给抓），服务端能拿到，且同样不用登录。
        _only = QLabel("抖音 / 小红书 / 快手 / 视频号 直接粘贴分享链接；TikTok 粘贴完整作品链接")
        _only.setObjectName("Caption")
        _only.setToolTip("作品链接是由服务端去打开解析的，跟本机有没有登录态无关，"
                         "所以这几个平台都不用登录。\n"
                         "TikTok 请用浏览器地址栏里的完整网址"
                         "（形如 tiktok.com/@作者/video/数字ID）。\n"
                         "这里唯一的「抖音」按钮是给「拉取列表」用的 —— "
                         "拉博主作品列表要走浏览器会话，那个必须有抖音登录态。")
        lr.addWidget(_only, 0, Qt.AlignmentFlag.AlignVCenter)
        lr.addStretch()
        advanced.add(lr)

        # 批量导入：Excel / TXT / 粘贴多行（默认收在高级设置里）
        ir0 = QHBoxLayout()
        ir0.setSpacing(8)
        self.import_btn = QPushButton("导入 Excel")
        # 这是"另一条入口"，不是本页主操作：一页里三颗柠檬按钮就没人分得清
        # 该先点哪个。留白描边即可（QSS 默认样式），主操作仍归「解析 / 下载选中」。
        self.import_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_btn.setToolTip(
            "选择 .xlsx / .csv，自动读取其中的「链接」列，\n"
            "逐条解析后全部加入下方列表并勾选，你只需再点「下载选中」。")
        connect_guarded(self.import_btn.clicked, lambda *_: self._import_excel(), on_error=lambda msg: self.status.setText(msg), label="import excel")
        ir0.addWidget(self.import_btn)
        # ★ v1.24.6：客户原话「批量解析的失败率比较高，可以创建一个导入 txt
        #   格式的按钮，方便需要大批量解析的用户」。做几十上百条时没人愿意
        #   先去 Excel 里拼一张表 —— 记事本一行一条才是真实工作流。
        self.import_txt_btn = QPushButton("导入 TXT 链接清单")
        self.import_txt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_txt_btn.setToolTip(
            "选一个 .txt，一行一条链接：\n"
            "  https://www.douyin.com/video/xxxxxxxxx\n"
            "  https://v.douyin.com/xxxxx/\n"
            "行首的数字、标题、 emoji 都不影响识别（软件只抠链接）；\n"
            "记事本直接保存的 ANSI/GBK 也能读；重复链接会自动去重。")
        connect_guarded(self.import_txt_btn.clicked, lambda *_: self._import_txt(), on_error=lambda msg: self.status.setText(msg), label="import txt")
        ir0.addWidget(self.import_txt_btn)
        self.paste_btn = QPushButton("解析下方链接")
        self.paste_btn.setToolTip("解析下面文本框里粘贴的多行链接（一行一条）")
        connect_guarded(self.paste_btn.clicked, lambda *_: self._resolve_pasted(), on_error=lambda msg: self.status.setText(msg), label="resolve pasted")
        ir0.addWidget(self.paste_btn)
        self.import_stop_btn = QPushButton("停止导入")
        self.import_stop_btn.setEnabled(False)
        connect_guarded(self.import_stop_btn.clicked, lambda *_: self._stop_import(), on_error=lambda msg: self.status.setText(msg), label="stop import")
        ir0.addWidget(self.import_stop_btn)
        ir0.addStretch()
        advanced.add(ir0)

        self.import_links = QPlainTextEdit()
        self.import_links.setFixedHeight(72)
        self.import_links.setPlaceholderText(
            "导入后链接会显示在这里；也可以直接粘贴多行链接（一行一条），再点「解析下方链接」")
        advanced.add(self.import_links)

        imp_hint = notice_label(
            "手上有大批量链接时：用记事本一行一条存成 .txt 直接导入，或选择 Excel / CSV。"
            "重复链接自动去重，解析失败的单列原因，不影响其余视频。", "info")
        advanced.add(imp_hint)

        # 本批统计也收进高级设置（默认收起，不抢首屏）
        advanced.add(krow)
        ml.addWidget(advanced)
        top_row.addWidget(parse_card, 1)
        stages_box = self._build_stages()
        stages_box.setFixedWidth(310)
        top_row.addWidget(stages_box, 0)
        root.addLayout(top_row)

        # 博主列表批量拉取卡片（作品 / 喜欢 / 收藏 一键拉取）
        list_card = CardBox("博主采集", "作品 · 喜欢 · 收藏")
        self._list_card = list_card            # 双模式切换要改卡头主次标记
        ll = list_card.body()
        ll.setSpacing(10)

        lr2 = QHBoxLayout()
        lr2.setSpacing(8)
        # ★ 2026-11-05：快手账号作品批量采集上线 —— 博主拉取加「平台」选择。
        #   抖音走本机浏览器会话（Argus 风控），快手走云端列表接口（免登录），
        #   两条链路在后端完全分开，这里只是让客户选哪个账号体系。
        lr2.addWidget(QLabel("平台"))
        self.blogger_platform_combo = QComboBox()
        self.blogger_platform_combo.addItem("抖音", "douyin")
        self.blogger_platform_combo.addItem("快手", "kuaishou")
        self.blogger_platform_combo.setToolTip(
            "抖音：走本机浏览器会话抓取（需登录，能过风控）。\n"
            "快手：走云端列表接口，无需登录、不开浏览器窗口。")
        lr2.addWidget(self.blogger_platform_combo)
        lr2.addWidget(QLabel("列表类型"))
        self.list_type_combo = QComboBox()
        self.list_type_combo.addItem("作品", "post")
        self.list_type_combo.addItem("喜欢", "favorite")
        self.list_type_combo.addItem("收藏", "collect")
        self.list_type_combo.setToolTip("作品=该博主公开发布；喜欢/收藏=本人或公开账号可见，需先登录")
        lr2.addWidget(self.list_type_combo)
        self.use_browser_chk = QCheckBox("浏览器会话抓取")
        self.use_browser_chk.setChecked(True)
        self.use_browser_chk.setToolTip(
            "推荐开启：用本机 Chrome/Edge 的登录会话抓取，能过抖音风控。\n"
            "关闭则改为纯 HTTP 直连（多数情况下会被抖音风控拦截，仅供排查）。"
        )
        lr2.addWidget(self.use_browser_chk)
        lr2.addWidget(QLabel("博主主页链接"))
        self.list_url_edit = QLineEdit()
        self.list_url_edit.setPlaceholderText(
            "粘贴博主主页链接拉取作品/喜欢/收藏；留空 = 拉取【登录账号本人】的喜欢/收藏"
        )
        self.list_url_edit.returnPressed.connect(self._fetch_list)
        lr2.addWidget(self.list_url_edit, 1)
        self.fetch_list_btn = QPushButton("拉取列表")
        # ★ 2026-12-06 全局按钮层级：一页只留「入口（解析）+ 收尾（下载选中）」
        #   两个主色，采集类中间动作降为描边 —— 四个橙色按钮并排时客户不知道先点哪个。
        connect_guarded(self.fetch_list_btn.clicked, lambda *_: self._fetch_list(), on_error=lambda msg: self.status.setText(msg), label="fetch list")
        lr2.addWidget(self.fetch_list_btn)
        ll.addLayout(lr2)

        # ★ 2026-11-19 多博主批量采集：上面那行一次只拉一位博主。
        #   客户手上常是一整串主页链接（一行一个），这里给独立的多行入口，
        #   串行逐个采集、结果汇总进同一张表。不改动上面单次入口（门禁钉着它）。
        lr3 = QHBoxLayout()
        lr3.setSpacing(8)
        lr3.addWidget(QLabel("批量采集："))
        self.batch_urls_edit = QPlainTextEdit()
        # ★ 2026-12-07：58px 装不下 3 行提示，第三行被裁一半；与「导入链接」
        #   的 72px 对齐，三条示例都能看全。
        self.batch_urls_edit.setFixedHeight(72)
        self.batch_urls_edit.setPlaceholderText(
            "一行一位博主主页链接（抖音/快手均可），例如：\n"
            "https://www.douyin.com/user/MS4w…\nhttps://www.kuaishou.com/profile/3x…")
        self.batch_urls_edit.setToolTip(
            "多位博主会按行串行采集（浏览器登录会话只有一个，不能并发）；"
            "平台/列表类型沿用上方选择；各博主作品合并去重后进下方表格。")
        lr3.addWidget(self.batch_urls_edit, 1)
        self.batch_fetch_btn = QPushButton("批量采集博主")
        self.batch_fetch_btn.setToolTip(
            "按行粘贴多位博主主页链接，逐个采集作品并合并进下载列表（失败的不影响其他位）")
        connect_guarded(self.batch_fetch_btn.clicked,
                        lambda *_: self._batch_fetch_bloggers(),
                        on_error=self._slot_failed, label="批量采集博主")
        lr3.addWidget(self.batch_fetch_btn)
        ll.addLayout(lr3)

        hint = notice_label(
            "「喜欢 / 收藏」仅抖音支持，需先在「设置 → 抖音登录」扫码；"
            "留空链接 = 拉登录账号本人。快手只拉作品，走云端接口、免登录。"
            "多博主：主页链接一行一个粘进「批量采集」框，串行采集、自动去重合并。",
            "info")
        hint.setToolTip(
            "浏览器会话抓取会自动打开 Chrome/Edge 窗口并滚动加载页面"
            "（抖音风控较严，这是目前唯一稳定的方式），抓取期间请勿关闭该窗口。\n"
            "抖音博主会串行打开浏览器；某位失败不影响其他位。\n"
            "结果会加入下方列表，勾选后点「下载选中」。")
        ll.addWidget(hint)
        # ★ 信号必须等 list_type_combo / use_browser_chk 都建好再连：
        #   addItem 首项会让 currentIndex 从 -1 变 0 并立刻发一次信号，
        #   连早了会在槽里摸到不存在的属性，把整个 _build_ui 炸断。
        self.blogger_platform_combo.currentIndexChanged.connect(
            self._on_blogger_platform_changed)
        # 博主采集这一卡的行内控件太宽（平台/类型/登录态/主页链接/按钮），
        # 塞进 372 的左栏会横向溢出，所以让它整宽横在页面上方；
        # 两栏只分「解析输入」和「下载结果」。
        root.addWidget(list_card)

        # ---------- ④ 下载列表：整宽卡（卡头 + 工具栏 + 进度 + 表格） ----------
        dl_card = CardBox("下载列表", "勾选后点「下载选中」")
        dl = dl_card.body()
        dl.setSpacing(10)

        # ★ 2026-12-04：保存目录原来塞在「采集」卡的高级设置里，客户在下载列表
        #   找不到，以为没有这个选项。现在提到下载列表卡顶部，一眼可见。
        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        _dir_lab = QLabel("保存到")
        _dir_lab.setObjectName("Caption")
        dir_row.addWidget(_dir_lab)
        default_dir = "D:\\流量捕手\\下载"
        if self.ctx is not None:
            default_dir = str(self.ctx.settings.get("dl_save_dir") or default_dir)
        self.dir_edit = QLineEdit(default_dir)
        self.dir_edit.setToolTip("下载文件落盘目录（留给已有逻辑读写，别删）")
        dir_row.addWidget(self.dir_edit, 1)
        _browse = QPushButton("浏览...")
        _browse.setCursor(Qt.CursorShape.PointingHandCursor)
        connect_guarded(_browse.clicked, lambda *_: self._choose_dir(),
                        on_error=lambda msg: self.status.setText(msg),
                        label="choose dir")
        dir_row.addWidget(_browse)
        connect_guarded(self.dir_edit.editingFinished, lambda *_: self._apply_save_dir(),
                        on_error=lambda msg: self.status.setText(msg),
                        label="apply dir")
        dl.addLayout(dir_row)

        # 操作工具栏
        tb = QHBoxLayout()
        tb.setSpacing(8)
        self.sel_all = QCheckBox("全选")
        # ★ 2026-12-05：客户报「全选点了没反应」。根因是 clicked 信号经守卫
        #   转发后拿不到 checked 实参（拿到的是默认 False），于是每次点都走
        #   「取消全选」分支。改用 toggled —— 它一定带新状态，不再靠默认值。
        connect_guarded(self.sel_all.toggled,
                        lambda checked=False: self._toggle_all(bool(checked)),
                        on_error=lambda msg: self.status.setText(msg), label="toggle all")
        tb.addWidget(self.sel_all)
        tb.addStretch()
        self.archive = QCheckBox("下载后归档到项目素材库")
        self.archive.setChecked(True)
        tb.addWidget(self.archive)
        # 破坏性动作放主操作左侧，样式弱化 + 二次确认（避免误点）
        self.clear_btn = danger_button("清空列表")
        self.clear_btn.setToolTip("清空下方待下载列表（不会删除已经下载到本地的文件）")
        connect_guarded(self.clear_btn.clicked, lambda *_: self._clear_list(), on_error=lambda msg: self.status.setText(msg), label="clear list")
        tb.addWidget(self.clear_btn)
        # ★ 2026-12-05：客户要「导出 Excel 明细」—— 把这个对标账号整批视频的
        #   点赞 / 评论 / 转发 一次性摊到表格里，方便复盘时排序、对比、存档。
        self.export_btn = QPushButton("导出 Excel 明细")
        self.export_btn.setToolTip(
            "把列表里全部视频导出成 Excel（含点赞/评论/转发/发布时间/作品链接），"
            "用于对标账号数据复盘；演示行不导出")
        connect_guarded(self.export_btn.clicked, lambda *_: self._export_excel(),
                        on_error=lambda msg: self.status.setText(msg), label="export excel")
        tb.addWidget(self.export_btn)
        dl.addLayout(tb)

        # ★ 2026-12-06：右栏变窄后，原来一行塞七个控件会横向顶出窗口。
        #   拆成两行：上一行「选/归档/清空/导出」，下一行「内容类型 + 主按钮」。
        #   「下载选中」放右下角，跟客户视线终点的动作一致。
        tb2 = QHBoxLayout()
        tb2.setSpacing(8)
        # 下载内容类型选择：视频 / 音频 / 图文 / 文案
        tb2.addWidget(QLabel("下载内容"))
        self.media_combo = QComboBox()
        self.media_combo.addItem("视频", "video")
        self.media_combo.addItem("音频(抽mp3)", "audio")
        self.media_combo.addItem("图文(图集)", "image")
        self.media_combo.addItem("文案", "text")
        self.media_combo.setToolTip("视频=无水印mp4；音频=从视频抽取mp3；图文=下载图集图片；文案=仅保存文字")
        tb2.addWidget(self.media_combo)
        tb2.addStretch(1)
        self.download_btn = QPushButton("下载选中")
        self.download_btn.setObjectName("Primary")
        connect_guarded(self.download_btn.clicked, lambda *_: self._on_download_button(), on_error=lambda msg: self.status.setText(msg), label="on download button")
        tb2.addWidget(self.download_btn)
        dl.addLayout(tb2)

        # ★ 2026-12-05：下载列表自己的**总进度条**。客户要「一边下一边看到整体
        #   走到哪了」，不该把视线挪回上面「解析链接」卡里那一条。两条都跟同
        #   一个进度信号走：上面那条负责解析，这条负责本批下载。
        self.dl_progress = FlowProgressBar()
        self.dl_progress.setRange(0, 100)
        self.dl_progress.setValue(0)
        dl.addWidget(self.dl_progress)

        # 进度条与状态文字已在「解析链接」卡里创建（紧贴主按钮），
        # 下载时复用同一组控件，不再重复创建。

        # 视频表格
        # ★ 2026-11-19：加第 5 列「状态」，直接显示这条在保存目录里是否已下载。
        #   判断走 video_is_downloaded —— 与下载器真正跳过下载的文件名判据同源。
        # ★ 2026-12-05：再加 点赞 / 评论 / 转发 三列 —— 客户拉主页列表或解析单条
        #   时就能直接看到互动数据，不用再去抖音里一个个翻。
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["选择", "平台", "标题", "时长 / 大小", "点赞", "评论", "转发", "状态"])
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for _c in (0, 3, 4, 5, 6, 7):
            hh.setSectionResizeMode(_c, QHeaderView.ResizeMode.Fixed)
        # ★ 2026-12-06：右栏收窄后，按内容自适应会把 8 列撑到 900+，
        #   表格底部因此挂横向滚动条（门禁 F 直接判死）。改成固定列宽：
        #   数字列只要放得下「1.2万」和「下载中 45%」，标题列吃掉剩余宽度。
        for _c, _w in ((0, 52), (1, 60), (3, 112), (4, 64), (5, 64), (6, 64), (7, 86)):
            self.table.setColumnWidth(_c, _w)
        # ★ 2026-11-30：给表格一个像样的最小高度。一页内容变多之后，Qt 会把
        #   表格压到只剩一行表头（实测 70px），列表反而看不见 —— 宁可让
        #   页面滚动，也不要吃掉「列表」这块唯一的主内容。
        self.table.setMinimumHeight(240)
        dl.addWidget(self.table, 1)
        # 手动改某一行的勾选后，「全选」框要跟着对（全勾才亮）
        connect_guarded(self.table.itemChanged, self._on_table_item_changed,
                        on_error=lambda msg: self.status.setText(msg),
                        label="表格勾选")
        root.addWidget(dl_card, 1)



    def _build_stages(self) -> QWidget:
        """三段式流程清单：解析 → 挑选 → 下载，圆点跟着真实进度变色。

        为什么用「圆点 + 状态词」而不是再加一根进度条：客户看这一页最常问的是
        「我现在该干嘛」，不是「走到 47% 了」。右边已经有两条进度条负责百分比，
        这里只回答阶段。
        """
        box = CardBox("流程", "跟着圆点走")
        lay = box.body()
        lay.setSpacing(10)
        self._stage_rows: list[tuple[QLabel, QLabel]] = []
        stages = [
            ("解析链接", "粘链接点解析，先把清单拿到"),
            ("挑选视频", "勾选要下的，或用「全选」"),
            ("下载文件", "点「下载选中」，进度在右上"),
        ]
        for title, sub in stages:
            row = QHBoxLayout()
            row.setSpacing(8)
            dot = QLabel("●")
            dot.setStyleSheet("color:#8a8f98; font-size:13px;")
            row.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(0)
            t = QLabel(title)
            t.setStyleSheet("font-weight:600;")
            col.addWidget(t)
            s = QLabel(sub)
            s.setObjectName("Caption")
            s.setWordWrap(True)
            col.addWidget(s)
            row.addLayout(col, 1)
            st = QLabel("未开始")
            st.setObjectName("Caption")
            row.addWidget(st, 0, Qt.AlignmentFlag.AlignTop)
            lay.addLayout(row)
            self._stage_rows.append((dot, st))
        return box

    def _stage(self, idx: int, state: str) -> None:
        """state: wait / run / done —— 只改圆点颜色和状态词，不碰业务逻辑。

        颜色取自 theme.py 的语义色，不再在页面里写十六进制：同一套「进行中=橙、
        完成=青绿」以后可以原样搬到直播监控和转录页。
        """
        rows = getattr(self, "_stage_rows", None)
        if not rows or idx >= len(rows):
            return
        from ..theme import STAGE_DONE, STAGE_RUN, STAGE_WAIT
        color = {"run": STAGE_RUN, "done": STAGE_DONE}.get(state, STAGE_WAIT)
        text = {"run": "进行中", "done": "完成"}.get(state, "未开始")
        dot, st = rows[idx]
        dot.setStyleSheet(f"color:{color}; font-size:13px;")
        st.setText(text)

    def _reset_stages(self) -> None:
        for i in range(len(getattr(self, "_stage_rows", []) or [])):
            self._stage(i, "wait")

    # ------------------------------------------------------- 状态 / 提示
    def _has_real_client(self) -> bool:
        """当前是否已接入真实采集服务（而非占位客户端）。"""
        return not isinstance(getattr(self.downloader, "client", None), _MockClient)

    def _download_channel_ok(self) -> bool:
        """「视频下载」这条链路本身允不允许用（免费档 / 试用 / 已过期都算允许）。

        ★ v1.14.2：判据只能用「下载功能是否被授权放开」，**不能**用
          `is_free_tier()`。因为试用期（state=trial）虽然不是免费档，但试用
          机器上同样没有 Token —— 按旧判据会被门禁拦死，客户看到的还是
          「请填 API Token」（2026-10-17 客户第二次反馈的正是这个）。
          真正该拦的只有一种：改系统时间作弊（tamper>=3），那时
          licensing.check('download') 本身就是 False。
        """
        return _feature_ok("download")

    def _free_mode(self) -> bool:
        """是否只走免费页面解析通道（v1.24.0 起：恒为 True）。

        ★ 2026-10-23：解析彻底不调付费接口（见 VideoDownloader.PAID_FALLBACK_ENABLED）。
          完整版和免费版走的是**同一条零成本通道**，所以这里不再看有没有真实
          client —— 以前完整版客户明明有授权，也会被算成"不是免费模式"，
          状态栏因此显示「免费通道（未配置 Token）」，客户以为自己哪里没配好。

        唯一还要判的是「下载功能本身允许不允许用」：免费档、试用期、
        授权过期都允许（视频下载与直播录制是永久免费的两条路）。
        """
        return self._download_channel_ok()

    def _ensure_ready(self) -> bool:
        """门禁：能干活就放行 —— 有真实 client，或免费通道可用（走页面解析）。"""
        if self._has_real_client():
            return True
        if self._free_mode():
            return True
        return self._ensure_real_downloader()

    def _free_left(self) -> int:
        """免费档今日剩余次数。-1 = 不限量（v1.20.0 起就是这种情况）。

        读不到也当作不限，绝不因为计数问题拦住人 —— 计数只是诊断用的。
        """
        try:
            return int(quota.free_remaining())
        except Exception:  # noqa: BLE001
            return -1

    def _free_status(self) -> str:
        """状态栏文案：把「能免费用到什么程度」摆在明面上，别让人摸黑用。

        ★ v1.24.0：解析与下载全程不消耗接口额度（见 PAID_FALLBACK_ENABLED），
          完整版走的也是同一条零成本通道，所以不再区分「免费版」还是
          「免费通道（未配置 Token）」—— 后一句对有授权的完整版客户是错的：
          他明明激活了，却被告知"未配置 Token"。
        """
        left = self._free_left()
        if left < 0:
            # ★ 别写「额度」两个字：免费版用户看到"额度"就以为有限制
            #   （_probe_free_edition.py 有断言盯着）。
            # ★ v1.24.6：解析搬到服务端后三个平台都支持了，只写抖音是在骗人
            #   —— 客户会以为小红书不能用。
            return "抖音 / 小红书 / 快手 / 视频号 视频下载　·　直播录制　·　不花钱，不限次数"
        return (f"抖音 / 小红书 / 快手 / 视频号 视频下载　·　直播录制　·　"
                f"今日剩余 {left}/{quota.free_limit()} 次")

    def _prompt_paid_feature(self, name: str):
        """免费档点了付费功能 —— 统一弹「付费须知」（v1.21.0）。

        ★ 只用于「博主主页作品批量入库」这类要调采集接口的附加动作；
          视频下载本身免费不限量，一根手指都不碰（见 _free_mode）。
        """
        self.status.setText(f"「{name}」需要激活授权码后使用")
        paid_notice(self, "collect", name)

    def _prompt_need_token(self):
        """确实用不了的时候，说清「哪一步坏了」，并把版本号带上。

        ★ v1.14.2：这个弹窗本来只在「下载功能本身被禁」（例如 tamper>=3）时
          才会出现。以前它一律写「去填 API Token」—— 而免费档/试用机根本没有
          Token，这句话等于把人引到死路，客户反复反馈"填了也没用"。
          现在改成走统一诊断 `connection_diagnosis()`，并带上版本号：
          万一是旧版本没升级，客户自己就能看出来。
        """
        try:
            from justoneapi_collector import branding
            ver = str(getattr(branding, "APP_VERSION", "") or "")
        except Exception:  # noqa: BLE001
            ver = ""
        title, detail = connection_diagnosis()
        self.status.setText(f"无法解析：{title}" + (f"（v{ver}）" if ver else ""))
        hint = ""
        if ver and tuple(int(x) for x in re.findall(r"\d+", ver)[:3] or [0]) < (1, 14, 2):
            hint = ("\n\n当前版本偏低：v1.14.0 / v1.14.1 在免费版下会误报本提示，"
                    "请点右上角「检查更新」升级到 v1.14.2 后再试。")
        QMessageBox.warning(self, "未能操作", f"{detail}{hint}")

    def _ensure_real_downloader(self) -> bool:
        """确保 self.downloader 是真实下载器；失败返回 False。"""
        if self._has_real_client():
            return True
        if self.ctx is not None and not getattr(self.ctx, "demo", True):
            try:
                real = self.ctx.ensure_downloader()
            except Exception:  # noqa: BLE001
                real = None
            if real is not None and not isinstance(getattr(real, "client", None), _MockClient):
                self.downloader = real
                return True
        return False

    def _apply_save_dir(self):
        """把界面上的保存目录同步到下载器，并写回配置。

        ★ v1.19.1：顺手探一次可写性。目录不可写时当场在状态栏说清楚，
          不要等客户点了下载、4 条全失败、弹一个「保存目录不可写」才知道。
          下载器本身也会自动改存到备用目录，这里只是提前告知。
        """
        d = self.dir_edit.text().strip()
        if not d:
            return
        p = Path(d)
        self.downloader.save_dir = p
        self.downloader.last_save_dir_used = p
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        problem = ""
        try:
            from justoneapi_collector.video_downloader import writable_problem
            problem = writable_problem(p)
        except Exception:  # noqa: BLE001
            pass
        if problem:
            self.status.setText(
                f"⚠ 保存目录写不进去（{problem}）。下载时会自动改存到「文档」下的备用目录；"
                "建议点「浏览」换成可写的位置。")
        if self.ctx is not None:
            self.ctx.settings["dl_save_dir"] = d
            self.ctx.save_settings()
        # ★ 2026-11-19：换保存目录后，每行「是否已下载」的判据目录变了，整表重算
        if hasattr(self, "table") and self.table is not None:
            self._refresh_all_status()

    def _choose_dir(self):
        """「浏览...」：选一个目录并立刻生效（原来这颗按钮没有接线，点了没反应）。"""
        start = self.dir_edit.text().strip() or str(Path.home())
        d = QFileDialog.getExistingDirectory(self, "选择下载保存目录", start)
        if not d:
            return
        self.dir_edit.setText(d)
        self._apply_save_dir()

    def _login(self, platform, disabled):
        if disabled:
            self.status.setText("该平台不提供登录入口，作品链接直接粘贴即可解析")
            return
        self.status.setText(f"打开内置浏览器登录 {platform}：请到「设置」页扫码登录")

    # ------------------------------------------------ 批量导入（Excel / 粘贴）
    def _import_excel(self):
        """选 Excel / CSV → 读出链接 → 自动批量解析并加入下载列表。"""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择要导入的表格", "",
            "表格文件 (*.xlsx *.xlsm *.csv *.txt);;所有文件 (*.*)")
        if not path:
            return
        links, err = read_links_from_file(path)
        if err:
            QMessageBox.warning(self, "导入失败", err)
            self.status.setText(f"导入失败：{err}")
            return
        if not links:
            QMessageBox.information(
                self, "没找到视频链接",
                "这个文件里没有识别到可用的视频链接。\n\n"
                "请确认它是含链接列的表格（表头含「链接」列）；"
                "也可以直接把链接粘贴到下方文本框，再点「解析下方链接」。")
            self.status.setText("导入的文件里没有链接")
            return
        self.import_links.setPlainText("\n".join(links))
        self.status.setText(f"已读取 {len(links)} 条链接，开始批量解析…")
        self._start_batch_resolve(links)

    def _import_txt(self):
        """选一个 txt 链接清单 → 批量解析。

        ★ v1.24.6 客户要的入口：大批量时人家手上就是一个记事本清单，
          行首还写着序号和标题。read_links_from_txt 会替他把链接抠出来，
          并且忍耐记事本默认存出来的 ANSI/GBK。
        """
        path, _ = QFileDialog.getOpenFileName(
            self, "选择链接清单（.txt，一行一条）", "",
            "文本文件 (*.txt);;所有文件 (*.*)")
        if not path:
            return
        links, err = read_links_from_txt(path)
        if err:
            QMessageBox.warning(self, "导入失败", err)
            self.status.setText(f"导入失败：{err}")
            return
        if not links:
            QMessageBox.information(
                self, "没找到视频链接",
                "这个文件里没有识别到链接。\n\n"
                "txt 里请一行写一条链接，例如：\n"
                "  https://www.douyin.com/video/7644834211292280293\n"
                "  https://v.douyin.com/iabcdef/\n\n"
                "行首可以带序号、标题和 emoji，软件只抠链接那一段；\n"
                "抖音 / 小红书 / 快手 / 视频号的分享链接都认。")
            self.status.setText("导入的 txt 里没有链接")
            return
        self.import_links.setPlainText("\n".join(links))
        self.status.setText(f"已读取 {len(links)} 条链接，开始批量解析…")
        self._start_batch_resolve(links)

    def _resolve_pasted(self):
        """解析文本框里粘贴的多行链接。"""
        links = self._pasted_links()
        if not links:
            self.status.setText("请在文本框里粘贴至少一条链接（一行一条）")
            return
        self._start_batch_resolve(links)

    def _pasted_links(self) -> list[str]:
        """从文本框抓链接：一行一条，也容忍一行里夹着说明文字 / emoji。"""
        out: list[str] = []
        seen: set[str] = set()
        for line in self.import_links.toPlainText().splitlines():
            line = line.strip()
            if not line:
                continue
            found = find_links_in_text(line)
            if not found and "http" in line.lower():
                found = [line]
            for u in found:
                if u not in seen:
                    seen.add(u)
                    out.append(u)
        return out

    def _start_batch_resolve(self, urls):
        if not urls:
            return
        if not self._ensure_ready():
            self._prompt_need_token()
            return
        # ★ v1.20.0：免费档的下载/录制已改成不限量，这里不再按「免费次数」拦人。
        #   这条路走零成本的页面解析，不花接口费，卡次数只会把用户赶走。
        #   （计数仍然记着，仅用于状态栏展示与诊断。）
        if self._import_worker is not None and self._import_worker.isRunning():
            self.status.setText("已有导入解析任务在进行中…")
            return
        # ★ v1.22.0：拆掉了付费额度的「预检闸门」（原 _quota_confirmed）。
        #   2026-10-22 客户现场：导入 192 条链接，被弹「今天的额度只剩 30 次，
        #   大约只能完成前 30 条」，客户只能手动删到 30 条再跑 —— 而
        #   「视频下载不限量」是 v1.20.0 亲口承诺过的，下载页是免费引流入口。
        #   这个闸门从一开始就不该存在，三个理由：
        #    ① 它假设「每条链接都要花 1 次额度」。实际上解析**优先走免费的
        #       页面解析通道**，只有页面拿不到时才调接口，大部分链接一分钱
        #       不花 —— 预警里的「只能完成前 N 条」本身就是一句错话；
        #    ② 它把免费路径一起堵了：付费客户额度见底时，明明还能免费解析，
        #       却连批量导入都启动不了；而免费用户从来没有这个闸门 ——
        #       等于付费客户比免费客户受更多限制，正是客户投诉的原话；
        #    ③ 该说清的是**每一条**链接为什么失败（今日额度用完 / 接口欠费 /
        #       页面没读到数据 / 要登录），而不是在动手前把整批拦下。
        #   现在改成：不拦截、批量照跑；这一批实际花了多少接口额度，
        #   收尾时在结果里算给客户看（_import_quota_before）。
        if self._import_worker is not None and self._import_worker.isRunning():
            self.status.setText("已有导入解析任务在进行中…")
            return
        # 记账：批量开始前的今日接口调用数，收尾时对比出「本批实际消耗」
        try:
            self._import_quota_before = int(quota.today_count())
        except Exception:                                    # noqa: BLE001
            self._import_quota_before = None
        self._apply_save_dir()

        # 已在列表里的作品 ID —— 跨批去重，避免同一视频被重复加入
        skip = {str(getattr(v, "video_id", "") or "")
                for v in self._videos if v is not None}
        skip.discard("")

        self._import_stop = False
        self.import_btn.setEnabled(False)
        self.paste_btn.setEnabled(False)
        self.import_stop_btn.setEnabled(True)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.status.setText(
            f"开始批量解析 {len(urls)} 条链接…"
            "（全程零成本；页面读不到时会自动用浏览器补一次，这一步每条要几秒）")

        w = Worker(_batch_resolve_task, self.downloader, urls, skip,
                   lambda: self._import_stop)
        w.progress.connect(self._on_dl_progress)
        connect_guarded(w.done, self._on_batch_resolved,
                        on_error=self._slot_failed, label="批量导入结果")
        connect_guarded(w.error, lambda m: self.status.setText(f"批量解析出错：{m}"))
        connect_guarded(w.finished, self._on_batch_finished, label="批量导入收尾")
        self._import_worker = w
        w.start()

    def _stop_import(self):
        self._import_stop = True
        self.import_stop_btn.setEnabled(False)
        self.status.setText("正在停止导入…（已发出的解析会跑完）")

    def _import_cost_note(self) -> str:
        """本批接口兜底消耗了几次、今日还剩几次（v1.22.0 加的"事后算账"）。

        ★ v1.24.0：解析已经彻底不调付费接口（见 PAID_FALLBACK_ENABLED），
          这一批永远花 0 次，所以恒返回空串 —— 界面上不该再出现
          「接口兜底消耗 X 次，今日还剩 Y 次」这种已经不成立的话。

        方法留着而不是删掉：调用点不用改，而且哪天把付费兜底改回来，
        算账能立刻恢复（把下面这个短路去掉即可）。
        """
        # —— 原来的算账逻辑留在下面（注释状态）。哪天把 VideoDownloader.
        #    PAID_FALLBACK_ENABLED 改回 True，把上面那行 return "" 删掉、
        #    下面这段取消注释，事后算账就立刻恢复了 —— 这个项目没有 git，
        #    删掉的代码找不回来。
        # before = getattr(self, "_import_quota_before", None)
        # if before is None:
        #     return ""
        # try:
        #     used = max(0, int(quota.today_count()) - int(before))
        #     left = quota.remaining()
        # except Exception:
        #     return ""
        # if left < 0:                      # 不限量套餐
        #     return ""
        # return f"接口兜底消耗 {used} 次，今日还剩 {left} 次"
        return ""

    def _on_batch_resolved(self, result):
        try:
            videos, failures, total = result
        except Exception:                                    # noqa: BLE001
            videos, failures, total = [], [], 0
        for v in videos:
            self._add_video_info_row(v)          # 内部已默认勾选
        ok = len(videos)
        if self._free_mode() and ok:
            # 只按"真正解析出来的条数"扣次数（失败的链接不占额度）
            quota.consume_free(ok)
        cost_note = self._import_cost_note()
        if ok:
            msg = f"批量导入完成：新增 {ok} 条（已自动勾选，共解析 {total} 条链接）"
            if failures:
                msg += f"，{len(failures)} 条失败"
            if self._free_mode():
                msg += f"　·　{self._free_status()}"
            elif cost_note:
                msg += f"　·　{cost_note}"
            self.status.setText(msg + " —— 可直接点「下载选中」")
        else:
            # ★ v1.24.6：删掉「去扫码登录」这句引导。解析已经在服务端做了，
            #   整批失败跟本机有没有登录态没有关系 —— 留着它只会让客户去
            #   做一件对结果毫无影响的事（这正是上一轮投诉的成因之一）。
            self.status.setText(
                f"批量导入结束：{total} 条链接都没解析成功。"
                "多半是这批链接已经失效（分享链接有有效期），"
                "请在 App 里重新复制几条试试；也可能是解析通道需要刷新 —— "
                "确认新链接也失败时把截图发给作者"
                + (f"（{cost_note}）" if cost_note else ""))
        if failures:
            head = failures[:5]
            sample = "\n".join(f"· {u[:70]}\n  {r}" for u, r in head)
            extra = f"\n…另有 {len(failures) - 5} 条失败" if len(failures) > 5 else ""
            # ★ v1.22.0 那句「多半是没登录」在 v1.24.6 已经不成立了 ——
            #   解析搬到服务端之后跟本机登录态一点关系都没有，再这么说
            #   就是把客户往一条永远走不通的路上推（客户已被这条提示坑过）。
            #   现在按**这批失败的真实原因**来劝：
            joined = " ".join(str(r or "") for _u, r in failures)
            if "没有登录态" in joined or "登录态已经失效" in joined:
                hint = ("\n\n这批里有的是本机登录态的问题："
                        "到「设置 → 平台登录」扫码登录后，单独重试这几条。")
            else:
                hint = ("\n\n最常见的原因是链接本身已经失效（分享链接有有效期），"
                        "到 App 里重新「分享 → 复制链接」再导一次；"
                        "抖音 / 小红书 / 快手 / 视频号都支持，不需要登录。")
            QMessageBox.information(self, "部分链接未能解析",
                                    f"以下 {len(head)} 条未能解析：\n\n{sample}{extra}{hint}")

    def _on_batch_finished(self):
        self.import_btn.setEnabled(True)
        self.import_txt_btn.setEnabled(True)
        self.paste_btn.setEnabled(True)
        self.import_stop_btn.setEnabled(False)
        self.progress.setRange(0, 100)
        self._sync_actions()

    # ----------------------------------------------------------- 解析
    def _resolve(self):
        url = self.url_edit.text().strip()
        if not url:
            self.status.setText("请先粘贴链接")
            return
        # 未接入采集服务：明确提示（不再静默失败）
        # ★ 免费档不需要 Token：抖音走页面解析，所以这里放行
        # ★ v1.20.0：免费档不限次数，这里不再按「今日剩余」拦人
        if not self._ensure_ready():
            self._prompt_need_token()
            return
        if self._resolve_worker is not None and self._resolve_worker.isRunning():
            self.status.setText("正在解析中，请稍候…")
            return

        self._apply_save_dir()
        self.resolve_btn.setEnabled(False)
        self.resolve_btn.setText("解析中…")
        # ★ 2026-10-25：解析主力已搬到服务端，多数链接 1~3 秒出结果。
        #   兜底的本机通道（浏览器渲染）仍然可能用到，所以"十几秒"这句留着。
        self.status.setText(
            "正在解析，请稍候…（多数 1~3 秒出结果；拿不到时会换本机通道再试一次，可能要十几秒）")
        self.progress.setRange(0, 0)   # 0/0 = 忙碌指示

        w = Worker(_resolve_task, self.downloader, url)
        self._stage(0, "run")
        # ★ 必须走 connect_guarded：解析成功后的列表填充一旦抛异常，
        #   直接 connect 会让界面永远停在「正在解析，请稍候…」（客户现场）。
        connect_guarded(w.done, self._on_resolved,
                        on_error=self._slot_failed, label="解析结果")
        connect_guarded(w.error, self._on_resolve_error)
        connect_guarded(w.finished, self._on_resolve_finished, label="解析收尾")
        self._resolve_worker = w
        w.start()

    def _on_resolved(self, result):
        self._stage(0, "done")
        try:
            info, reason = result
        except Exception:  # noqa: BLE001
            info, reason = None, "解析返回结果异常"
        if info is None:
            # ★ 2026-10-24 客户现场：把博主主页链接贴进上面的「视频 / 博主链接」
            #   点「解析」，软件报「作品被删除 / 仅粉丝可见」。可主页里本来就没有
            #   "某一条作品"，这句错话只会让客户反复重试、反复扫码。
            #   这里识别出来就直接接手，转成拉这个账号的作品列表。
            #   （必须等收尾再启动，否则会被 _on_resolve_finished 重置进度条打断）
            if (getattr(self.downloader, "_last_blogger_sec_uid", "") or ""):
                self._pending_blogger_url = self.url_edit.text().strip()
                self.status.setText("这是博主主页链接（不是单条作品），正在改用「拉取列表」…")
                return
            # ★ 2026-11-05：快手主页链接同样转交 —— 服务端解析不了主页
            #   （它只解析单条作品），对客户说"解析失败"等于让他反复重试。
            if _looks_like_ks_profile(self.url_edit.text().strip()):
                self._pending_blogger_url = self.url_edit.text().strip()
                self.status.setText("这是快手博主主页链接（不是单条作品），正在改用「拉取列表」…")
                return
            self.status.setText(f"解析失败：{reason or '未知原因'}")
            return
        self._add_video_info_row(info)
        title = getattr(info, "desc", "") or getattr(info, "video_id", "")
        if self._free_mode():
            # ★ 只对"真的解析出来了"计数：失败不扣次数，否则风控页会把次数白吃光
            quota.consume_free(1)
            self.status.setText(f"解析成功：{title}　·　{self._free_status()}")
        else:
            self.status.setText(f"解析成功：{title}")

    def _on_resolve_error(self, msg):
        self.status.setText(f"解析出错：{msg}")

    def _slot_failed(self, msg: str):
        """后台任务回调内部出错时的统一出口。

        绝不能让界面停在「正在解析，请稍候…」—— 客户会一直等下去，
        我们这边也拿不到任何线索。这里把类型和原因直接摆到状态栏，
        同时 connect_guarded 已把堆栈写进运行日志。
        """
        self.status.setText(f"{msg}　·　已记录到运行日志，可截图发给服务方")

    def _on_resolve_finished(self):
        self.resolve_btn.setEnabled(True)
        self.resolve_btn.setText("解析")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        # ★ 主页链接的自动转交放在这里：必须在上面几行把进度条复位之后再启动，
        #   否则拉列表刚设好的忙碌指示会被立刻清掉，客户以为没反应。
        pending = self._pending_blogger_url
        if pending:
            self._pending_blogger_url = ""
            self._start_blogger_fetch(pending)

    def _start_blogger_fetch(self, url_text: str):
        """把「解析」框里的主页链接交给「拉取列表」流程。

        ★ 2026-10-24：客户手上的链接是对的，错的是他点了「解析」。
          以前软件只回一句「作品被删除 / 仅粉丝可见」，等于让他拿着对的链接
          去做一件不可能成功的事。现在自动接手：填进下方的「博主主页链接」，
          按客户本来勾选的「列表类型 / 浏览器会话抓取」开跑（浏览器抓取免费）。
        """
        text = (url_text or "").strip()
        try:
            links = VideoDownloader.extract_urls(text)
            if links:
                text = links[0]          # 多条链接时先拉第一个账号
        except Exception:                # noqa: BLE001
            pass
        self.list_url_edit.setText(text)

        # ★ 2026-11-05：快手主页转交时把「平台」也切到快手 ——
        #   否则会按抖音链路去 resolve_sec_uid，必然报"无法识别博主"。
        is_ks = _looks_like_ks_profile(text)
        if is_ks:
            for i in range(self.blogger_platform_combo.count()):
                if self.blogger_platform_combo.itemData(i) == "kuaishou":
                    self.blogger_platform_combo.setCurrentIndex(i)
                    break
        else:
            self.blogger_platform_combo.setCurrentIndex(0)

        if self._free_mode():
            # 免费档不自动开跑：这一步在套餐里属于「博主主页作品批量入库」，
            # 直接把链接填好、把话说明白，客户自己点那个按钮（点了才会弹付费须知）。
            # 绝不在这里偷偷弹窗 —— 客户点的是「解析」，弹付费窗会莫名其妙。
            self.status.setText(
                "这是博主主页链接（不是单条作品）—— 已填到下方「博主主页链接」，"
                "点「拉取列表」即可批量获取该账号的作品（此项需激活后使用）")
            return

        if is_ks:
            self.status.setText("这是快手博主主页链接（不是单条作品），"
                                "正在自动拉取该账号的作品列表…（云端接口，无需登录）")
        else:
            self.status.setText("这是博主主页链接（不是单条作品），正在自动拉取该账号的作品列表…"
                                "（会自动打开浏览器滚动加载，请稍候）")
        self._fetch_list()

    # --------------------------------------------------- 博主列表批量拉取
    def _blogger_platform(self) -> str:
        return self.blogger_platform_combo.currentData() or "douyin"

    def _on_blogger_platform_changed(self):
        """平台切换：快手没有「喜欢/收藏」（云端接口只有作品列表），
        也没有浏览器会话一说 —— 相关选项灰掉，免得客户选了再吃一句报错。
        ★ 家规「禁用按钮＝烂门禁」针对的是**主动作**；这两个是条件选项，
          灰掉并配提示是正确姿势（主动作「拉取列表」永远可点）。
        """
        ks = self._blogger_platform() == "kuaishou"
        model = self.list_type_combo.model()
        for i in range(self.list_type_combo.count()):
            model.item(i).setEnabled(not ks or i == 0)
        if ks:
            self.list_type_combo.setCurrentIndex(0)
            self.list_type_combo.setToolTip("快手云端接口只提供「作品」列表；喜欢/收藏是抖音专属")
        else:
            self.list_type_combo.setToolTip(
                "作品=该博主公开发布；喜欢/收藏=本人或公开账号可见，需先登录")
        self.use_browser_chk.setEnabled(not ks)
        if ks:
            self.use_browser_chk.setChecked(False)
        self.list_url_edit.setPlaceholderText(
            "粘贴快手博主主页链接拉取作品列表（云端接口，无需登录）" if ks else
            "粘贴博主主页链接拉取作品/喜欢/收藏；留空 = 拉取【登录账号本人】的喜欢/收藏")

    def _fetch_list(self):
        """拉取博主作品 / 喜欢 / 收藏列表并加入表格。"""
        if not self._ensure_real_downloader():
            # ★ 免费档：这一项要调采集接口（真花钱），不能白送，但话要说清楚
            if self._free_mode():
                self._prompt_paid_feature("博主主页作品批量入库")
            else:
                self._prompt_need_token()
            return
        list_type = self.list_type_combo.currentData() or "post"
        url = self.list_url_edit.text().strip()
        if self._list_worker is not None and self._list_worker.isRunning():
            self.status.setText("列表拉取中，请稍候…")
            return

        # ---- 快手链路（2026-11-05）：云端接口两段式，与抖音完全分开
        if self._blogger_platform() == "kuaishou":
            if list_type != "post":
                self.status.setText("快手目前只支持「作品」列表（喜欢/收藏是抖音专属）")
                return
            if not url:
                self.status.setText("快手请粘贴博主主页链接（不支持拉取登录账号本人的列表）")
                return
            self.fetch_list_btn.setEnabled(False)
            self.fetch_list_btn.setText("拉取中…")
            self.status.setText("正在拉取快手作品列表…（云端接口，无需登录，请稍候）")
            self.progress.setRange(0, 0)
            w = Worker(_fetch_ks_list_task, self.downloader, url)
            connect_guarded(w.done, self._on_list_fetched,
                            on_error=self._slot_failed, label="快手列表结果")
            connect_guarded(w.error, lambda m: self.status.setText(f"拉取出错：{m}"))
            connect_guarded(w.finished, self._on_list_finished, label="快手列表收尾")
            self._list_worker = w
            w.start()
            return

        # ---- 抖音链路
        # ★ 2026-11-10 客户「无法直接提取抖音博主主页实现批量下载」：
        #   以前这里同步跑 resolve_sec_uid（内含 JustOneAPI 兜底 + 两个 UA 的
        #   本地 302 跟随，最多卡主线程 30 秒），一旦短链跳回抖音首页就直接
        #   return「无法识别博主」，客户勾了「浏览器会话抓取」也用不上。
        #   现在浏览器模式下只做零耗时的正则判断，剩下的交给带登录态的浏览器。
        use_browser = self.use_browser_chk.isChecked()
        use_own = (not url)
        sec_uid = None
        profile_url = ""
        if url:
            try:
                sec_uid, reason = self.downloader.resolve_sec_uid(
                    url, allow_network=False)
            except TypeError:
                # 演示模式 / 旧版假下载器只有单参签名，保持兼容
                sec_uid, reason = self.downloader.resolve_sec_uid(url)
            if not sec_uid:
                if not use_browser:
                    self.status.setText(
                        f"无法识别博主：{reason}；请勾选「浏览器会话抓取」，"
                        "或粘贴含 MS4w… 的完整主页链接")
                    return
                profile_url = url
        if self._list_worker is not None and self._list_worker.isRunning():
            self.status.setText("列表拉取中，请稍候…")
            return

        self.fetch_list_btn.setEnabled(False)
        self.fetch_list_btn.setText("拉取中…")
        if use_browser and profile_url:
            self.status.setText(
                "正在用浏览器打开主页链接识别博主…（请勿关闭弹出的窗口）")
        elif use_browser:
            self.status.setText("正在唤起浏览器抓取…（会自动滚动加载，请勿关闭弹出的窗口）")
        else:
            self.status.setText("正在拉取列表…（纯 HTTP 模式，可能被抖音风控拦截）")
        self.progress.setRange(0, 0)   # 忙碌指示

        w = Worker(_fetch_list_task, self.downloader, list_type, sec_uid,
                   use_own, use_browser, profile_url)
        connect_guarded(w.done, self._on_list_fetched,
                        on_error=self._slot_failed, label="列表结果")
        connect_guarded(w.error, lambda m: self.status.setText(f"拉取出错：{m}"))
        connect_guarded(w.finished, self._on_list_finished, label="列表收尾")
        self._list_worker = w
        w.start()

    def _on_list_fetched(self, result):
        try:
            videos, err = result
        except Exception:  # noqa: BLE001
            videos, err = [], "返回结果异常"
        if err:
            self.status.setText(f"拉取失败：{err}")
            return
        if not videos:
            self.status.setText("拉取完成但没拿到作品 —— 请看上面的具体原因，或换一条链接再试")
            return
        for v in videos:
            self._add_video_info_row(v)
        # ★ 拉全了／没拉全要分开说（v1.24.4）。以前不管拉多少都只说
        #   "已拉取 N 条"，客户拿抖音主页一对比发现少了十几条，以为软件吃数据。
        note = getattr(self.downloader, "_last_list_note", "") or ""
        if note:
            self.status.setText(f"已拉取 {len(videos)} 条（{note}）")
        else:
            self.status.setText(
                f"已拉取 {len(videos)} 条，已加入下方列表；勾选后点「下载选中」即可批量下载"
            )

    def _on_list_finished(self):
        self.fetch_list_btn.setEnabled(True)
        self.fetch_list_btn.setText("拉取列表")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)

    # ------------------------------------------- 多博主批量采集（2026-11-19）
    def _batch_fetch_bloggers(self):
        """按行读取多个博主主页链接，串行采集后合并进下载表。"""
        if not self._ensure_real_downloader():
            if self._free_mode():
                self._prompt_paid_feature("博主主页作品批量入库")
            else:
                self._prompt_need_token()
            return
        if (self._batch_bloggers_worker is not None
                and self._batch_bloggers_worker.isRunning()):
            self.status.setText("多博主批量采集中，请稍候…")
            return
        urls = [ln.strip() for ln in
                self.batch_urls_edit.toPlainText().splitlines() if ln.strip()]
        if not urls:
            self.status.setText("请在「批量采集」框里一行粘贴一位博主的主页链接")
            return
        platform = self._blogger_platform()
        list_type = self.list_type_combo.currentData() or "post"
        if platform == "kuaishou" and list_type != "post":
            self.status.setText("快手只支持「作品」列表（喜欢/收藏是抖音专属）")
            return
        use_browser = self.use_browser_chk.isChecked() if platform != "kuaishou" else False

        self.batch_fetch_btn.setEnabled(False)
        self.batch_fetch_btn.setText("采集中…")
        self.status.setText(f"开始串行采集 {len(urls)} 位博主…（请勿关闭浏览器窗口）")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        w = Worker(_batch_bloggers_task, self.downloader, urls, list_type,
                   platform, use_browser)
        connect_guarded(w.done, self._on_batch_bloggers_done,
                        on_error=self._slot_failed, label="多博主采集结果")
        connect_guarded(
            w.progress,
            lambda pct, msg: (self.progress.setValue(int(max(0, min(100, pct)))),
                              self.status.setText(msg) if msg else None),
            on_error=self._slot_failed, label="多博主采集进度")
        connect_guarded(w.error, lambda m: self.status.setText(f"批量采集中断：{m}"))
        connect_guarded(w.finished, self._on_batch_bloggers_finished,
                        label="多博主采集收尾")
        self._batch_bloggers_worker = w
        w.start()

    def _on_batch_bloggers_done(self, result):
        try:
            videos, failures, ok_count, total = result
        except Exception:  # noqa: BLE001
            videos, failures, ok_count, total = [], [("<未知>", "返回结果异常")], 0, 0
        added = 0
        for v in (videos or []):
            self._add_video_info_row(v)
            added += 1
        # 汇总：成功几位、合并去重后几条、哪几位失败——一次性说清楚
        parts = [f"批量采集完成：{ok_count}/{total} 位博主成功"]
        parts.append(f"合并去重后新增 {added} 条")
        if failures:
            detail = "；".join(f"{u[:20]}（{e}）" for u, e in failures[:4])
            more = f" 等 {len(failures)} 位" if len(failures) > 4 else ""
            parts.append(f"失败：{detail}{more}")
        parts.append("勾选后点「下载选中」即可批量下载")
        self.status.setText("；".join(parts))

    def _on_batch_bloggers_finished(self):
        self.batch_fetch_btn.setEnabled(True)
        self.batch_fetch_btn.setText("批量采集博主")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)

    def _add_video_info_row(self, info):
        plat = getattr(info, "platform", "douyin") or "douyin"
        # ★ 视频号 / 小红书的标题里常夹着换行（后面跟一整串 #话题标签）。
        #   换行符直接扔进表格单元格，Qt 会拿 fallback 字体去画这个字符，
        #   客户看到的是一个小方块或者空白 —— 像乱码。
        #   进表格前压成单行：**保留**话题标签（列表里它们有信息量，
        #   客户看标题本来就习惯带标签），只有写文件名时才剥掉
        #   （见 video_downloader._clean_desc_for_name）。
        _raw = getattr(info, "desc", "") or getattr(info, "video_id", "") or "（无标题）"
        title = " ".join(str(_raw).split())
        self._add_row(plat, title, _fmt_duration(getattr(info, "duration", 0)), video=info)
        r = self.table.rowCount() - 1
        it = self.table.item(r, 0)
        if it is not None:
            it.setCheckState(Qt.CheckState.Checked)   # 新解析出的默认勾选，便于直接下载
        # 攒一条粉丝快照（0.6 秒后成批落库，见 _flush_snap_history）
        self._pending_snap.append(info)
        if not self._snap_timer.isActive():
            self._snap_timer.start(600)
        self._sync_actions()

    # ----------------------------------------------------------- 下载
    def _on_download_button(self):
        """下载按钮分派：运行中=停止（按钮保持可点），空闲=正常下载。"""
        if self._download_worker is not None and self._download_worker.isRunning():
            self._stop_download()
            return
        self._download_selected()

    def _stop_download(self):
        self._download_stop = True
        self.download_btn.setText("停止中…")
        self.status.setText("正在停止下载…（已发出的会跑完，其余跳过）")

    def _download_selected(self):
        rows = self._checked_rows()
        if not rows:
            self.status.setText("请先勾选要下载的视频（标题左侧方框）")
            return
        picked = [self._videos[r] for r in rows
                  if 0 <= r < len(self._videos) and self._videos[r] is not None]
        if not picked:
            self.status.setText("勾选的是演示数据；请先「解析」出真实视频后再下载")
            return
        if not self._ensure_ready():
            self._prompt_need_token()
            return
        if self._download_worker is not None and self._download_worker.isRunning():
            self.status.setText("已有下载任务在进行中…（再点一次「停止」可中止）")
            return

        self._apply_save_dir()
        # ★ 运行中按钮保持可点，文案改「停止」（不 setEnabled(False) 代替控制）
        self._download_stop = False
        self._stage(1, "done")
        self._stage(2, "run")
        self.download_btn.setEnabled(True)
        self.download_btn.setText("停止")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.dl_progress.setRange(0, 100)
        self.dl_progress.setValue(0)
        # 排队的行先标「等待中」：客户一眼能看到这一批都进了队列，
        # 正在下的那条随后会变成「下载中 45%」。
        for r in rows:
            it_st = self.table.item(r, 7)
            if it_st is not None and r < len(self._videos) and self._videos[r] is not None:
                it_st.setText("等待中")
        self.status.setText(
            f"正在下载第 0/{len(picked)} 条…（点「停止」可中止，已发出的会跑完）")

        media_type = self.media_combo.currentData() or "video"
        # ★ 2026-11-19：本轮逐条实时计数的基线。逐条信号边跑边加，done 时
        #   用 results 的真实结果**对账校正**，两个口径都以"这批"为单位。
        self._live_ok = 0
        self._live_fail = 0
        w = Worker(_download_task, self.downloader, picked, media_type,
                   lambda: self._download_stop)
        w.progress.connect(self._on_dl_progress)
        # 逐条完成 → 实时 +1（数字滚动 + 该行状态列同步）
        connect_guarded(w.item_done, self._on_dl_item,
                        on_error=self._slot_failed, label="逐条下载计数")
        # 逐条进度 → 把那一行状态写成「下载中 45%」（2026-12-05）
        connect_guarded(w.item_progress, self._on_dl_item_progress,
                        on_error=self._slot_failed, label="逐条下载进度")
        connect_guarded(w.done, self._on_downloaded,
                        on_error=self._slot_failed, label="下载结果")
        connect_guarded(w.error, lambda m: self.status.setText(f"下载出错：{m}"))
        connect_guarded(w.finished, self._on_dl_finished, label="下载收尾")
        self._download_worker = w
        w.start()

    def _on_dl_progress(self, pct, msg):
        self.progress.setRange(0, 100)
        self.progress.setValue(int(pct))
        # 下载列表里那条总进度条跟同一个信号走，两边永远一致
        self.dl_progress.setRange(0, 100)
        self.dl_progress.setValue(int(pct))
        if msg:
            self.status.setText(msg)

    def _on_dl_item_progress(self, payload):
        """逐条进度：把对应行的「状态」列写成「下载中 45%」。

        ★ 用 `is` 身份匹配，理由同 _refresh_one_video_status：同一 id 可能在
          列表里出现多次，按 id 相等会刷错行。
        """
        try:
            video, pct = payload
            text = f"下载中 {max(0, min(99, int(pct)))}%"
            for r, v in enumerate(self._videos):
                if v is video:
                    it = self.table.item(r, 7)
                    if it is not None:
                        it.setText(text)
                    return
        except Exception:                                    # noqa: BLE001
            pass

    def _on_dl_item(self, payload):
        """逐条下载完成：实时累加计数 + 刷新该行状态（任务进行中就可见）。

        ★ 2026-11-19：以前统计只在整批 done 时更新一次，客户批量下 30 条，
          中途数字纹丝不动，像卡死。现在每条下完就 +1，数字滚动动画跟着走。
        ★ 这里只做"实时累加"；done 里会用 results 真实结果对账校正，
          所以即使某条信号漏发或重复，最终数字仍与真实落盘一致。
        """
        try:
            video, ok = payload
            if ok:
                self._live_ok += 1
                self._stat_ok += 1
            else:
                self._live_fail += 1
                self._stat_fail += 1
            self._refresh_stats()
            # 同步该行「状态」列：下成的那条立刻从"未下载"变"已下载"
            self._refresh_one_video_status(video)
        except Exception:                                    # noqa: BLE001
            pass

    def _on_downloaded(self, results):
        self._stage(2, "done")
        ok = sum(1 for item in results if item and item[1] and not item[2])
        fail = len(results) - ok
        # ★ 2026-11-19 对账：逐条信号边跑边加过了（_live_ok/_live_fail），
        #   done 时以 results 的**真实结果为准校正**，绝不能再 += 一次
        #   （否则数字翻倍），也不怕逐条信号漏发（校正会补上）。
        # getattr 兜底：无头门禁用假页面直调本方法时没走 __init__，
        # 就当逐条信号一条都没发，全部由 results 对账出来。
        if not hasattr(self, "_live_ok"):
            self._live_ok = 0
        if not hasattr(self, "_live_fail"):
            self._live_fail = 0
        self._stat_ok += ok - self._live_ok
        self._stat_fail += fail - self._live_fail
        self._refresh_stats()
        # ★ 2026-11-19：文件已落盘，立刻重算每行的「状态」列（成功/失败分支都覆盖）
        self._refresh_all_status()
        # ★ v1.19.1：弹窗/状态栏展示**实际落盘**目录（last_save_dir_used）——
        #   下载器发现原目录写不进去时会自动改存到备用目录，还拿用户填的
        #   那个说事，客户会去一个根本没文件的文件夹里找。
        actual_dir = str(getattr(self.downloader, "last_save_dir_used", "") or "")
        if not actual_dir:
            actual_dir = str(getattr(self.downloader, "save_dir", "") or "")
        dir_note = str(getattr(self.downloader, "last_dir_note", "") or "")

        if not fail:
            if dir_note:
                # 全部成功但中途改存过 —— 单独告知，别让客户按原目录找文件
                self.status.setText(f"下载完成：{ok} 条 → {actual_dir}（{dir_note}）")
                QMessageBox.information(
                    self, "下载完成",
                    f"下载完成：{ok} 条 → {actual_dir}\n\n{dir_note}")
            else:
                self.status.setText(f"下载完成：{ok} 条 → {actual_dir}")
            return

        # ★ v1.14.3：以前只报"失败 N 条"，客户和服务方都无从下手。
        #   现在把每条的真实原因摆出来（状态栏给第一条，弹窗列前三条）。
        bad = [(v, e) for v, p, e in (r for r in results if r)
               if not (p and not e)]
        first = bad[0][1] if bad else "未知原因"
        self.status.setText(f"下载完成：成功 {ok} 条，失败 {fail} 条 —— 原因：{first}")

        lines = []
        for v, e in bad[:3]:
            title = (getattr(v, "desc", "") or getattr(v, "video_id", "") or "（无标题）")[:22]
            lines.append(f"· {title}\n  {e}")
        extra = f"\n…另有 {len(bad) - 3} 条失败" if len(bad) > 3 else ""
        # ★ 写入失败要给专门的指引 —— 三条通用建议里没有一条能解决它
        write_hint = ""
        if any("写入失败" in (e or "") for _v, e in bad):
            write_hint = ("\n写入失败怎么办：到「设置 → 下载保存位置」换一个能写入的"
                          "目录（比如「文档」下的默认目录）再试一次。\n")
        # ★ 2026-11-25 客户现场：选「图文(图集)」下视频作品 → 「这条是视频作品，
        #   请切到「视频」」。三条通用建议（过期/目录/网络）没一条能解决，命中时优先显示。
        type_hint = ""
        if any(("下载类型" in (e or "") or "切到「视频」" in (e or "")
                or "不是图集" in (e or "") or "视频作品" in (e or ""))
               for _v, e in bad):
            type_hint = ("\n★ 类型不匹配：这条是视频作品，请到上方「下载类型」切到「视频」"
                         "再点下载；图集作品才选「图文(图集)」。下面三条建议解决不了这个问题。\n")
        note_block = f"\n{dir_note}\n" if dir_note else ""
        QMessageBox.warning(
            self, "下载未完成",
            f"成功 {ok} 条，失败 {fail} 条 → {actual_dir}\n"
            + note_block + "\n"
            + "\n".join(lines) + extra + "\n"
            + type_hint + write_hint + "\n"
            "最常见的三种情况：\n"
            "① 播放地址已过期 —— 把这条链接重新解析一次再下载；\n"
            "② 保存目录写不进去 —— 到「设置 → 下载保存位置」换个目录再试；\n"
            "③ 网络或代理拦截 —— 关掉代理 / 换网络再试。\n\n"
            "如果一直失败，把这段原因截图发给服务方即可定位。")

    def _on_dl_finished(self):
        # 停止后 finished 在 done 之后触发：补一句「已停止」，按钮恢复「下载选中」仍可点
        if getattr(self, "_download_stop", False):
            self.status.setText(self.status.text() + "（本次已手动停止，未下载的可重新勾选再下）")
            self._download_stop = False
        self.download_btn.setText("下载选中")
        self.download_btn.setEnabled(True)
        self._sync_actions()

    # ------------------------------------------------------- 列表操作
    def _refresh_stats(self):
        """刷新顶部那排大号数字。

        ★ 三个"本批"计数是页面自己的（_stat_ok / _stat_fail），
          额度那一格才是全局的 —— 混在一起会让人以为"已下载"是全店累计。
        ★ 免费版这一格写「今日已用」而不是「今日剩余」：
          免费档不限量，说"剩余"等于撒谎；而且免费版状态栏不许出现"额度"
          二字（_probe_free_edition 有断言，别改回去）。
        """
        k = getattr(self, "kpi_pending", None)
        if k is None:
            return
        try:
            rows = self.table.rowCount()
            self.kpi_pending.set_value(f"{rows}", "条")
            self.kpi_ok.set_value(f"{self._stat_ok}", "个")
            self.kpi_fail.set_value(f"{self._stat_fail}", "条",
                                    tone=("bad" if self._stat_fail else "normal"))
        except Exception:                                    # noqa: BLE001
            pass
        try:
            from justoneapi_collector import quota
            s = quota.summary() or {}
            unlimited = bool(s.get("unlimited")) or self._free_mode()
            used = int(s.get("used") or 0)
            left = int(s.get("remaining") or 0) if not unlimited else 0
            cell = self.kpi_quota
            if unlimited:
                # ★ 2026-12-03：已激活客户真不限量 —— 主数字用 ∞，别写死次数。
                cell.set_title("采集额度")
                cell.set_value("∞", "", sub=f"今日已用 {used} 次 · 不限量")
            else:
                cell.set_title("今日剩余")
                cell.set_value(f"{left}", "次",
                               tone=("warn" if left <= 5 else "normal"))
        except Exception:                                    # noqa: BLE001
            pass

    def apply_theme(self, mode: str):
        """KPI 卡是自己画的（boxed），换主题时要单独重刷一遍。"""
        self._mode = mode
        for c in getattr(self, "_kpis", []):
            c.apply_theme(mode)

    def _empty_action(self):
        """空态按钮的落点：把光标送进「视频 / 博主链接」输入框。

        ★ 为什么不直接调解析（2026-10-26 的坑，见 main_window._EMPTY_HINTS）
          这一页进链接有三条路（单条粘贴 / 批量导入 / 博主主页列表），空态里
          固定挂一颗「解析」＝在批量场景下拿一个空输入框去解析，点了像坏了。
          所以空态出口只做「把你送到能动手的地方」，不替用户选哪条路。
        """
        try:
            self.url_edit.setFocus()
            self.url_edit.setSelection(0, len(self.url_edit.text()))
        except Exception:                                    # noqa: BLE001
            pass
        try:
            from PySide6.QtWidgets import QScrollArea
            w = self.parent()
            while w is not None and not isinstance(w, QScrollArea):
                w = w.parent()
            if w is not None:
                w.ensureWidgetVisible(self.url_edit)
        except Exception:                                    # noqa: BLE001
            pass

    def _sync_actions(self):
        """按列表状态同步控件可用性：空列表时禁用「下载选中 / 清空列表」。"""
        has_rows = self.table.rowCount() > 0
        self.clear_btn.setEnabled(has_rows)
        # 导出中别因列表有行就误启用（和下载按钮同一条规则）
        if self._export_worker is None or not self._export_worker.isRunning():
            self.export_btn.setEnabled(has_rows)
        # 下载中不要因列表有行就误启用
        if self._download_worker is None or not self._download_worker.isRunning():
            self.download_btn.setEnabled(has_rows)

    def _checked_rows(self) -> list:
        rows = []
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it is not None and it.checkState() == Qt.CheckState.Checked:
                rows.append(r)
        return rows

    def _toggle_all(self, checked: bool):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it is not None:
                it.setCheckState(state)
        self.status.setText(
            f"已选中 {self.table.rowCount()} 条" if checked else "已取消全选"
        )

    def _sync_select_all(self):
        """让「全选」框反映真实勾选情况：整表都勾上才亮，否则保持空。

        ★ 用 QSignalBlocker 挡住 setChecked 触发的 toggled，否则会反过来
          再跑一次 _toggle_all，把客户刚手动取消的那一行又勾回去。
        """
        n = self.table.rowCount()
        all_checked = n > 0
        for r in range(n):
            it = self.table.item(r, 0)
            if it is None or it.checkState() != Qt.CheckState.Checked:
                all_checked = False
                break
        with QSignalBlocker(self.sel_all):
            self.sel_all.setChecked(all_checked)

    def _on_table_item_changed(self, item):
        """表里任意一行的勾选框被手动改过 → 重算「全选」的外观。"""
        if item is not None and item.column() == 0:
            self._sync_select_all()

    # ----------------------------------------------------------- 导出明细
    def _flush_snap_history(self):
        """把攒下的视频一次性写进本地历史库（粉丝数 + 互动数）。

        ★ 为什么要有（2026-12-05 客户要「涨粉量」）
          抖音没有面向第三方的「任意账号日涨粉」公开接口：官方接口只返回
          「授权给你自己的号」，星图 / 第三方数据平台的日涨粉接口全是付费的。
          唯一免费且真实的办法，就是每次解析时把粉丝数记一笔，用两次记录
          的差算涨粉 —— 这本账存在客户自己电脑上，也就是 history.db。
        """
        pending, self._pending_snap = self._pending_snap, []
        if not pending:
            return
        try:
            posts, authors = [], {}
            for v in pending:
                plat = str(getattr(v, "platform", "") or "douyin")
                vid = str(getattr(v, "video_id", "") or "")
                if not vid:
                    continue
                sec = str(getattr(v, "sec_uid", "") or "")
                fans = int(getattr(v, "follower_count", 0) or 0)
                posts.append({
                    "platform": plat, "post_id": vid,
                    "title": str(getattr(v, "desc", "") or ""),
                    "author_id": sec,
                    "author_name": str(getattr(v, "author", "") or ""),
                    "author_fans": fans,
                    "digg": int(getattr(v, "digg_count", 0) or 0),
                    "comment": int(getattr(v, "comment_count", 0) or 0),
                    "collect": 0,
                    "share": int(getattr(v, "share_count", 0) or 0),
                    "play": 0,
                    "duration": int(getattr(v, "duration", 0) or 0),
                    "publish_ts": int(getattr(v, "create_time", 0) or 0),
                    "url": str(getattr(v, "share_url", "") or ""),
                })
                if sec and fans > 0:
                    authors[sec] = {
                        "platform": plat, "author_id": sec,
                        "nickname": str(getattr(v, "author", "") or ""),
                        "fans": fans,
                    }
            history_store.snap_posts(posts, source="视频下载")
            if authors:
                history_store.snap_authors(list(authors.values()), source="视频下载")
        except Exception:                                # noqa: BLE001
            pass      # 落库是附加价值，绝不能把解析/界面拖垮

    def _export_rows(self) -> list:
        """把列表里的真实视频摊平成导出用的行（演示行跳过）。

        ★ 点赞/评论/转发的显示口径与表格一致：三列全 0 时留空，
          不写 0 —— 0 是"真的没人赞"，空才是"这条通道没给数据"。
        """
        import datetime

        # 导出前先把攒着的快照落库，保证「今天这个点」已经进粉丝曲线
        self._flush_snap_history()
        trend_cache = {}

        def _trend(plat, sec):
            key = (plat, sec)
            if key not in trend_cache:
                try:
                    trend_cache[key] = (history_store.author_trend(plat, sec, days=90)
                                        if sec else [])
                except Exception:                        # noqa: BLE001
                    trend_cache[key] = []
            return trend_cache[key]

        rows = []
        for r in range(self.table.rowCount()):
            video = self._videos[r] if r < len(self._videos) else None
            if video is None:
                continue
            plat = str(getattr(video, "platform", "") or "")
            counts = (int(getattr(video, "digg_count", 0) or 0),
                      int(getattr(video, "comment_count", 0) or 0),
                      int(getattr(video, "share_count", 0) or 0))
            has_stats = any(counts)
            ts = int(getattr(video, "create_time", 0) or 0)
            created = ""
            if ts > 0:
                try:
                    created = datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
                except (OSError, ValueError, OverflowError):
                    created = ""
            vid = str(getattr(video, "video_id", "") or "")
            link = str(getattr(video, "share_url", "") or "")
            if not link and vid:
                link = (f"https://www.douyin.com/video/{vid}" if plat in ("", "douyin")
                        else "")
            title = ""
            cell = self.table.item(r, 2)
            if cell is not None:
                title = cell.text()
            title = title or str(getattr(video, "desc", "") or "")
            # 状态列直接取表格里那一格，保证 Excel 与客户眼前看到的一致；
            # 万一那格还没写（构造中途），才回退到同源判断。
            st = self.table.item(r, 7)
            status = st.text() if st is not None else ""
            if status not in ("已下载", "未下载"):
                status = ("已下载" if video_is_downloaded(video, self._save_dir_for_status())
                          else "未下载")
            # 粉丝 / 涨粉：取该账号在本地历史库里的首个与最新快照相减。
            # 只有一天记录时不编数字 —— 留空比写 0 诚实（0 会被当成"没涨粉"）。
            sec = str(getattr(video, "sec_uid", "") or "")
            trend = _trend(plat, sec)
            fans = (trend[-1]["fans"] if trend
                    else int(getattr(video, "follower_count", 0) or 0))
            grow = span = ""
            if len(trend) >= 2 and trend[0]["fans"] > 0:
                grow = trend[-1]["fans"] - trend[0]["fans"]
                try:
                    d0 = datetime.date.fromisoformat(trend[0]["day"])
                    d1 = datetime.date.fromisoformat(trend[-1]["day"])
                    span = (d1 - d0).days
                except ValueError:
                    span = ""
            rows.append({
                "序号": len(rows) + 1,
                "平台": _PLATFORM_LABELS.get(plat, plat or "—"),
                "标题": title,
                "作者": str(getattr(video, "author", "") or ""),
                "视频ID": vid,
                "时长(秒)": int((int(getattr(video, "duration", 0) or 0)) / 1000) or "",
                "点赞": counts[0] if has_stats else "",
                "评论": counts[1] if has_stats else "",
                "转发": counts[2] if has_stats else "",
                "粉丝数": fans or "",
                "涨粉量": grow,
                "统计天数": span,
                "发布时间": created,
                "作品链接": link,
                "状态": status,
            })
        return rows

    def _export_excel(self):
        """导出当前列表全部视频数据为 .xlsx（客户复盘用）。"""
        import time as _time

        rows = self._export_rows()
        if not rows:
            self.status.setText("列表里还没有可导出的视频；先解析或采集一批再来导出")
            return
        if self._export_worker is not None and self._export_worker.isRunning():
            self.status.setText("上一次导出还没写完，请稍等一下…")
            return
        base_dir = Path(self.dir_edit.text().strip() or ".")
        default = base_dir / f"视频数据明细_{_time.strftime('%Y%m%d_%H%M')}.xlsx"
        path, _ = QFileDialog.getSaveFileName(
            self, "导出视频数据明细", str(default), "Excel 文件 (*.xlsx)")
        if not path:
            return
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"

        self.export_btn.setEnabled(False)
        self.export_btn.setText("导出中…")
        self.status.setText(f"正在导出 {len(rows)} 条视频数据…")
        w = Worker(_export_task, rows, path)
        connect_guarded(w.done, lambda p: self._on_exported(p, len(rows)),
                        on_error=self._slot_failed, label="导出结果")
        connect_guarded(w.error, lambda m: self.status.setText(f"导出失败：{m}"),
                        label="导出错误")
        connect_guarded(w.finished, self._on_export_finished, label="导出收尾")
        self._export_worker = w
        w.start()

    def _on_exported(self, path, n):
        """导出成功：状态栏给出条数与落盘路径（客户要能立刻去打开它）。"""
        self.status.setText(f"已导出 {n} 条视频数据：{path}")

    def _on_export_finished(self):
        self.export_btn.setText("导出 Excel 明细")
        self.export_btn.setEnabled(self.table.rowCount() > 0)

    def _load_demo_rows(self):
        demo = [
            ("douyin", "3分钟学会的爆款开头公式", "00:32"),
            ("xiaohongshu", "新手做账号的5个误区", "00:45"),
            ("kuaishou", "实体店引流实操", "01:12"),
        ]
        for plat, title, meta in demo:
            self._add_row(plat, title, meta)

    def _add_row(self, plat, title, meta, video=None):
        r = self.table.rowCount()
        self.table.insertRow(r)
        chk = QTableWidgetItem()
        chk.setCheckState(Qt.CheckState.Unchecked)
        chk.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
        self.table.setItem(r, 0, chk)
        self.table.setItem(r, 1, QTableWidgetItem(str(plat)))
        self.table.setItem(r, 2, QTableWidgetItem(str(title)))
        self.table.setItem(r, 3, QTableWidgetItem(str(meta)))
        # 互动数据：主页列表来自 aweme.statistics，单条解析来自页面里的同名字段
        counts = (getattr(video, "digg_count", 0),
                  getattr(video, "comment_count", 0),
                  getattr(video, "share_count", 0))
        # 三项全 0 时显示「—」：解析通道没带这几个字段，比亮一排 0 诚实
        no_stats = video is None or not any(counts)
        for col, val in zip((4, 5, 6), counts):
            it_num = QTableWidgetItem("—" if no_stats else _fmt_count(val))
            it_num.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(r, col, it_num)
        # 维护与行一一对应的 VideoInfo（演示行为 None）
        while len(self._videos) < r:
            self._videos.append(None)
        self._videos.append(video)
        self._set_row_status(r)
        self._sync_select_all()
        self._sync_actions()

    def _save_dir_for_status(self) -> Path:
        """状态列用哪個目录：优先下载器记下的「实际落盘目录」。

        ★ v1.19.1 下载器发现原目录写不进会自动改存备用目录，
          last_save_dir_used 记的是真目录。状态列必须跟它对齐，
          否则客户按状态说「已下载」，去原目录却找不到文件。
        """
        actual = getattr(self.downloader, "last_save_dir_used", None)
        return Path(actual or self.dir_edit.text().strip() or ".")

    def _set_row_status(self, r: int):
        """刷新单行的「状态」格：已下载 / 未下载（演示行显示 —）。"""
        if r < 0 or r >= self.table.rowCount():
            return
        video = self._videos[r] if r < len(self._videos) else None
        if video is None:
            txt = "—"
        else:
            txt = "已下载" if video_is_downloaded(video, self._save_dir_for_status()) else "未下载"
        it = QTableWidgetItem(txt)
        it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        # 不写死颜色：深浅主题的文字色交给 QSS 统一管（品牌门禁会查色板）
        self.table.setItem(r, 7, it)

    def _refresh_all_status(self):
        """目录变化 / 下载完成后，整表重算状态。"""
        for r in range(self.table.rowCount()):
            self._set_row_status(r)

    def _refresh_one_video_status(self, video):
        """逐条下载完成后，只刷新这一条对应的行（按对象身份定位）。

        ★ 用 `is` 身份匹配而不是 video_id 相等：同一 id 可能在列表里重复
          出现，用相等会刷错行；下载回调带回的就是同一个对象引用。
        """
        if video is None:
            return
        for r, v in enumerate(self._videos):
            if v is video:
                self._set_row_status(r)
                return

    def _clear_list(self):
        """清空待下载列表：二次确认 → 清空 → 明确反馈清掉了几条。"""
        n = self.table.rowCount()
        if n == 0:
            self.status.setText("列表已经是空的")
            return
        if not confirm_destructive(
            self,
            "清空下载列表",
            f"确定清空当前 {n} 条待下载视频吗？",
            ok_text="确认清空",
            detail="只清空本页的待下载清单，不会删除已经下载到本地的文件。",
        ):
            self.status.setText("已取消，列表未做改动")
            return
        self.table.setRowCount(0)
        self._videos.clear()
        self.sel_all.setChecked(False)
        # 清空 = 开新一批，成果基数跟着归零（否则"已下载 12 个"会跨批累计，
        # 客户看着数字对不上这一批的 3 条，会以为软件记错了）
        self._stat_ok = 0
        self._stat_fail = 0
        self._reset_stages()
        self._sync_actions()
        self.status.setText(f"已清空 {n} 条待下载视频")
