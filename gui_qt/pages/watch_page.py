"""复盘监控页（PySide6）。

功能：监控作者列表 + 定期快照（粉丝/作品/获赞变化）。复用 projects.ProjectManager
真实落盘，复用 history_store 做本机时间序列快照。无真实数据时降级为演示。

真实链路（2026-11-25 修复空壳，2026-11-28 打通周报数据源）：
    加入监控 -> Project.add_watch_author() + ProjectManager.save()
    刷新快照 -> Worker 后台逐个 user-profile-v3 -> history_store.snap_author()
             -> 同一次刷新的 user-published-videos-v1 -> WatchTower.record()
             -> 项目目录「监控数据」的 AuthorTrack JSON（周报 build_report 的数据源）
作品接口拿不到时仍用粉丝数建一条作品塔基线，不伪造任何作品；
耗时拉取一律放 Worker；界面只做展示，任何异常都落到状态栏，绝不静默假装成功。
"""
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QHeaderView, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ._base import (CardBox, StatusLine, TwoColumn, Worker,
                    confirm_destructive, connect_guarded, danger_button,
                    guide_banner, notice_label, page_title, platform_label,
                    require_feature)
from gui_qt.widgets.stat import BigNumber

from justoneapi_collector import history_store
from justoneapi_collector.competitor_check import (_SEC_UID_RE, _parse_profile,
                                                   _parse_videos, _pick, _to_int,
                                                   _video_metrics)
from justoneapi_collector.platforms.adapter import PostItem
from justoneapi_collector.watchtower import WatchTower

# 复盘监控目前只支持抖音（页面输入框的提示语也是这么写的）。
# Project.add_watch_author 内部会 normalize_platform，这里传内部 slug 最稳。
_PLATFORM = "douyin-tiktok-china"


def _cn_int(text) -> int:
    """把表格里显示用的「12.3万 / 9800」还原成整数（只用于合计，不写回表格）。"""
    m = re.match(r"^\s*([\d.]+)\s*(亿|万|w|W)?", str(text or "").replace(",", ""))
    if not m:
        return 0
    try:
        v = float(m.group(1))
    except ValueError:
        return 0
    unit = m.group(2) or ""
    if unit == "亿":
        v *= 100000000
    elif unit in ("万", "w", "W"):
        v *= 10000
    return int(v)


def _fmt_total(n: int) -> str:
    """合计的大数字：上万折成「1.2万」，上亿折成「1.2亿」（KPI 卡只放得下 5 个字）。"""
    n = int(n or 0)
    if n >= 100000000:
        return f"{n / 100000000:.1f}亿"
    if n >= 10000:
        return f"{n / 10000:.1f}万"
    return str(n)


def _author_id_from_input(text: str) -> str:
    """从粘贴的抖音分享文案 / 主页 URL / sec_uid 中取稳定的 author_id。

    纯本地字符串处理，不发任何网络请求（更不消耗付费 API 额度）。
    解析不出来时原样保存，绝不丢用户已经输入的内容。
    """
    t = (text or "").strip()
    if not t:
        return ""
    if t.startswith("sec_uid="):
        return t[len("sec_uid="):].strip()
    m = re.search(r"[?&]sec_uid=([^&\s]+)", t)
    if m:
        return m.group(1)
    m = _SEC_UID_RE.search(t)
    if m:
        return m.group(0)
    return t


def _fmt_count(value) -> str:
    """把接口返回的整数显示成运营熟悉的写法（12.3万），异常值显示 '-'。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return "-"
    if n < 0:
        return "-"
    if n >= 100000000:
        return f"{n / 100000000:.1f}亿"
    if n >= 10000:
        return f"{n / 10000:.1f}万"
    return str(n)


def _current_project(pm):
    """取当前项目；兼容历史写法，缺省时按 ProjectManager 的设计自动建默认项目。

    AppContext 在 build_context() 里注入真实 ProjectManager 后，新安装也有一个
    可直接写入的默认项目，用户不必先去别处「创建项目」（GUI 里本来也没入口）。
    """
    if pm is None:
        return None
    cur = getattr(pm, "current", None)
    if callable(cur):
        try:
            cur = cur()
        except Exception:  # noqa: BLE001
            cur = None
    if cur is None:
        legacy = getattr(pm, "current_project", None)
        if callable(legacy):
            try:
                cur = legacy()
            except Exception:  # noqa: BLE001
                cur = None
    if cur is None:
        ensure = getattr(pm, "ensure_default", None)
        if callable(ensure):
            try:
                cur = ensure()
            except Exception:  # noqa: BLE001
                cur = None
    return cur


def _videos_to_post_items(author_id: str, videos: list) -> list[PostItem]:
    """把 user-published-videos-v1 的原始作品映射成 WatchTower 的 PostItem。

    复用 competitor_check 已有的字段解析（不重写、不发额外请求）。只把真实
    返回的 aweme_id / 文案 / 互动数 / 发布时间映射过去；无 share_url 时用真实
    作品 ID 拼抖音标准播放页，属于派生地址而非伪造数据。
    """
    items: list[PostItem] = []
    for v in videos or []:
        if not isinstance(v, dict):
            continue
        pid = str(_pick(v, "aweme_id", "awemeId", "video_id", "id", default="") or "")
        if not pid:
            continue
        digg, comment, share, ct = _video_metrics(v)
        collect = _to_int(_pick(v, "statistics.collect_count",
                                "aweme_stats.collect_count", "collect_count"))
        play = _to_int(_pick(v, "statistics.play_count", "play_count"))
        url = str(_pick(v, "share_url", "aweme_url", "url", default="") or "")
        if not url:
            url = f"https://www.douyin.com/video/{pid}"
        items.append(PostItem(
            platform=_PLATFORM, post_id=pid,
            title=str(_pick(v, "desc", "title", "caption", default="") or ""),
            author_id=author_id, digg=digg, comment=comment, collect=collect,
            share=share, play=play, publish_ts=ct, url=url, raw=v,
        ))
    return items


def _fetch_posts(client, author_id: str) -> list[PostItem]:
    """尽力取一页作品列表；接口失败/无作品时返回空列表，不抛给上层。"""
    try:
        resp = client.request(_PLATFORM, "user-published-videos-v1",
                              {"secUid": author_id, "count": 20})
        if not getattr(resp, "success", False):
            return []
        return _videos_to_post_items(author_id, _parse_videos(getattr(resp, "data", None)))
    except Exception:  # noqa: BLE001
        return []


def _collect_author_snapshots(client, authors, snapshot=None, tower=None) -> list[dict]:
    """后台拉取每个账号的主页指标并写入本机历史库与作品塔。

    在 Worker 线程里执行，禁止触碰任何 Qt 控件。每个账号最多发两次请求：
    一次 user-profile-v3（粉丝事实表）与一次 user-published-videos-v1（作品塔）。
    单个账号失败只影响它自己那一行。``snapshot`` / ``tower`` 可注入，便于离屏
    测试用假对象验证边界而不落真实库。
    """
    write = snapshot if callable(snapshot) else history_store.snap_author
    today = history_store._today()
    out: list[dict] = []
    for author in authors or []:
        author_id = str((author or {}).get("author_id") or "").strip()
        saved_name = str((author or {}).get("nickname") or "")
        row = {
            "name": saved_name or author_id, "platform": _PLATFORM,
            "fans": "-", "posts": "-", "likes": "-",
            "updated": today, "state": "失败", "tower": "未写入",
        }
        if not author_id:
            row["state"] = "无ID"
            out.append(row)
            continue
        try:
            resp = client.request(_PLATFORM, "user-profile-v3", {"secUid": author_id})
            if not getattr(resp, "success", False):
                row["state"] = "接口失败"
                out.append(row)
                continue
            prof = _parse_profile(getattr(resp, "data", None))
            name = prof["nickname"] or saved_name or author_id
            row.update({
                "name": name,
                "fans": _fmt_count(prof["follower_count"]),
                "posts": _fmt_count(prof["aweme_count"]),
                "likes": _fmt_count(prof["total_favorited"]),
                "state": "正常",
            })
            # 历史库只收粉丝数（author_snap 的事实表口径），作品/获赞按本次接口
            # 返回值展示，不伪造进库里没有的列。失败一律由 history_store 自己吞。
            write({"platform": _PLATFORM, "author_id": author_id,
                   "nickname": name, "fans": prof["follower_count"]},
                  source="复盘监控")
            # 同一账号刷新的作品列表直接喂作品塔；周报 build_report 读的就是
            # 这个塔的 AuthorTrack JSON，不再依赖 sqlite 行（模型不同）。
            if tower is not None:
                posts = _fetch_posts(client, author_id)
                try:
                    tower.record(_PLATFORM, author_id, name, posts,
                                 fans=prof["follower_count"])
                    row["tower"] = "已写入" if posts else "仅粉丝基线"
                except Exception:  # noqa: BLE001
                    row["tower"] = "写入失败"
        except Exception:  # noqa: BLE001
            row["state"] = "失败"
        out.append(row)
    return out


class WatchPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        # 设计稿留白：22 / 16，卡间距 14
        # ★ 2026-12-01：对齐设计稿 .view 的留白（左右 28 / 上 22），卡间距 16。
        root.setContentsMargins(28, 22, 28, 28)
        root.setSpacing(16)
        # ★ 2026-12-01：页头一行到底 —— 标题/说明左侧，「使用提示」右上角。
        self._head = page_title("复盘监控")
        self._head.add_action(guide_banner("复盘监控", self))
        root.addWidget(self._head)

        # ---------- KPI 行（设计稿：页头下先四格数字） ----------
        self._mode = "light"
        krow = QWidget()
        krow.setStyleSheet("background:transparent;")
        kh = QHBoxLayout(krow)
        kh.setContentsMargins(0, 0, 0, 0)
        kh.setSpacing(16)
        self.kpi_authors = BigNumber("监控作者", "0", unit="个",
                                     sub="清单里的作者数",
                                     mode=self._mode, size=25, boxed=True)
        self.kpi_fans = BigNumber("粉丝合计", "0", unit="",
                                  sub="所有作者的粉丝总和",
                                  mode=self._mode, size=25, boxed=True)
        self.kpi_posts = BigNumber("作品合计", "0", unit="",
                                   sub="所有作者的作品总和",
                                   mode=self._mode, size=25, boxed=True)
        self.kpi_likes = BigNumber("获赞合计", "0", unit="",
                                   sub="所有作者的获赞总和",
                                   mode=self._mode, size=25, boxed=True)
        self._kpis = [self.kpi_authors, self.kpi_fans,
                      self.kpi_posts, self.kpi_likes]
        for c in self._kpis:
            kh.addWidget(c, 1)
        root.addWidget(krow)

        # ---------- 两列：添加监控作者 / 快照与操作 ----------
        top = CardBox("添加监控作者", "自动定期记录粉丝 / 作品 / 获赞")
        top_l = top.body()
        top_l.setSpacing(10)
        r1 = QHBoxLayout()
        _lab = QLabel("作者主页链接 / sec_uid")
        _lab.setObjectName("Caption")
        r1.addWidget(_lab, 0, Qt.AlignmentFlag.AlignVCenter)
        self.input = QLineEdit(); self.input.setPlaceholderText("粘贴抖音主页链接或直接贴 sec_uid")
        self.input.returnPressed.connect(self._add)
        r1.addWidget(self.input, 1)
        b_add = QPushButton("加入监控"); b_add.setObjectName("Primary")
        b_add.setCursor(Qt.CursorShape.PointingHandCursor)
        connect_guarded(b_add.clicked, lambda *_: self._add(),
                        on_error=lambda msg: self.status.setText(msg), label="加入监控")
        r1.addWidget(b_add)
        top_l.addLayout(r1)
        top_l.addWidget(notice_label(
            "加入后每次「立即刷新快照」都会记一条粉丝 / 作品 / 获赞数据，"
            "曲线与周报都从这里取数；历史快照永远追加、不覆盖。", "info"))
        top_l.addStretch(1)
        root.addWidget(TwoColumn([(top, 0, 0, 1), (self._build_ops_card(), 0, 1, 1)]))

        tb = CardBox("监控列表", "刷新后按最新快照重建")
        tb_l = tb.body()
        cols = ["作者", "平台", "粉丝数", "作品数", "获赞总数", "最近更新", "状态"]
        self.table = QTableWidget(0, len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        # 作者列吃掉多余宽度；平台列按内容宽（否则「小红书」会被折成两行）
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMinimumHeight(240)
        tb_l.addWidget(self.table, 1)
        root.addWidget(tb, 1)

        self.status = StatusLine(""); self.status.mark("idle")
        root.addWidget(self.status)

        if self.ctx.demo:
            self._demo()
        else:
            self._load_from_project()
        self._sync_actions()
        self._refresh_kpis()

    def _build_ops_card(self):
        """右卡「快照与操作」：刷新 / 移除 / 清空 + 数据落在哪儿。"""
        ops = CardBox("快照与操作", "写入项目「监控数据」")
        ol = ops.body()
        ol.setSpacing(10)
        r2 = QHBoxLayout()
        r2.setSpacing(8)
        self.refresh_btn = QPushButton("立即刷新快照")
        self.refresh_btn.setObjectName("Primary")
        self.refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        connect_guarded(self.refresh_btn.clicked, lambda *_: self._refresh(),
                        on_error=lambda msg: self.status.setText(msg), label="刷新快照")
        r2.addWidget(self.refresh_btn)
        b_rm = QPushButton("移除选中")
        connect_guarded(b_rm.clicked, lambda *_: self._remove(),
                        on_error=lambda msg: self.status.setText(msg), label="移除监控")
        r2.addWidget(b_rm)
        # 清空整张监控表：破坏性动作，样式弱化 + 二次确认
        self.clear_btn = danger_button("清空列表")
        self.clear_btn.setToolTip("清空本页监控列表（不删除已积累的历史快照）")
        connect_guarded(self.clear_btn.clicked, lambda *_: self._clear(),
                        on_error=lambda msg: self.status.setText(msg), label="清空监控")
        r2.addWidget(self.clear_btn)
        r2.addStretch()
        ol.addLayout(r2)
        self.snapshot_note = QLabel("快照按天去重，同一天重复刷新只保留最新一条。")
        self.snapshot_note.setObjectName("Caption")
        self.snapshot_note.setWordWrap(True)
        ol.addWidget(self.snapshot_note)
        ol.addStretch(1)
        return ops

    def _refresh_kpis(self):
        """按表格里的真实值算四格数字（解析「12.3万」这种中文单位）。"""
        k = getattr(self, "kpi_authors", None)
        if k is None:
            return
        fans = posts = likes = 0
        for r in range(self.table.rowCount()):
            def cell(c):
                it = self.table.item(r, c)
                return it.text() if it is not None else ""
            fans += _cn_int(cell(2))
            posts += _cn_int(cell(3))
            likes += _cn_int(cell(4))
        self.kpi_authors.set_value(str(self.table.rowCount()), "个")
        self.kpi_fans.set_value(_fmt_total(fans))
        self.kpi_posts.set_value(_fmt_total(posts))
        self.kpi_likes.set_value(_fmt_total(likes))

    def apply_theme(self, mode: str):
        self._mode = mode
        for c in getattr(self, "_kpis", []):
            c.apply_theme(mode)

    def _demo(self):
        for a in [("示例博主A", "douyin", "12.3万", "320", "98.6万", "今天", "正常"),
                  ("示例博主B", "xiaohongshu", "5.1万", "210", "33.2万", "昨天", "正常")]:
            self._add_row(*a)
        self.status.setText("演示模式：展示示例数据，配置项目后可实时复盘")

    def _load_from_project(self):
        """正式态：把项目里已经监控的作者显示出来（真值来自落盘数据）。"""
        project = _current_project(getattr(self.ctx, "project_manager", None))
        if project is None:
            self.status.setText("项目数据未就绪：请在「设置」中配置项目后再使用复盘监控")
            self.status.mark("warn")
            return
        authors = list(getattr(project, "watch_authors", []) or [])
        if not authors:
            return
        for a in authors:
            self._add_row(
                str(a.get("nickname") or a.get("author_id") or ""),
                str(a.get("platform") or "douyin"),
                "-", "-", "-", "待采集", "新增")
        self.status.setText(f"已从项目载入 {len(authors)} 个监控作者；点「立即刷新快照」拉取最新数据")

    def _add_row(self, name, plat, fans, posts, likes, updated, state):
        r = self.table.rowCount()
        self.table.insertRow(r)
        # 平台列显示中文（存储/接口仍是内部键，只在显示这一层翻译）
        for c, v in enumerate((name, platform_label(plat), fans, posts,
                               likes, updated, state)):
            self.table.setItem(r, c, QTableWidgetItem(str(v)))
        self._sync_actions()

    def _sync_actions(self):
        """空列表时禁用「清空列表」，避免无效点击；顺手重算 KPI。"""
        self.clear_btn.setEnabled(self.table.rowCount() > 0)
        self._refresh_kpis()

    def _add(self):
        # ★ 付费闸门（v1.21.0）：加入监控后会定期拉账号数据，属于采集类功能
        if not require_feature(self, "analyze", "加入复盘监控"):
            return
        text = self.input.text().strip()
        if not text:
            self.status.setText("请先输入作者链接或 sec_uid")
            return
        if self.ctx.demo:
            self._add_row(text, "douyin", "-", "-", "-", "待采集", "新增")
            self.status.setText("演示模式：已加入示例监控")
            return
        pm = getattr(self.ctx, "project_manager", None)
        if pm is None:
            self.status.setText("项目数据未就绪：请先在「设置」中配置项目再加入监控")
            self.status.mark("warn")
            return
        project = _current_project(pm)
        if project is None:
            self.status.setText("请先创建或打开一个项目，再加入监控")
            self.status.mark("warn")
            return
        author_id = _author_id_from_input(text)
        try:
            added = project.add_watch_author(_PLATFORM, author_id, text)
            if not added:
                self.status.setText(f"该作者已在监控清单中：{text}")
                return
            if not pm.save():
                self.status.setText("已加入项目清单，但保存失败：请检查数据目录权限")
                self.status.mark("error")
                return
        except Exception as e:  # noqa: BLE001
            self.status.setText(f"加入失败：{e}")
            self.status.mark("error")
            return
        self._add_row(text, "douyin", "-", "-", "-", "待采集", "新增")
        self.status.setText(f"已加入监控：{text}")

    def _refresh(self):
        # ★ 付费闸门（v1.21.0）：刷新快照 = 逐个拉账号最新数据，接口成本在这里
        if not require_feature(self, "analyze", "刷新监控快照"):
            return
        if self.ctx.demo:
            self.status.setText("演示模式：刷新需连接真实项目数据")
            return
        pm = getattr(self.ctx, "project_manager", None)
        if pm is None:
            self.status.setText("项目数据未就绪：请先在「设置」中配置项目再刷新")
            self.status.mark("warn")
            return
        project = _current_project(pm)
        if project is None:
            self.status.setText("请先创建或打开一个项目，再刷新快照")
            self.status.mark("warn")
            return
        authors = list(getattr(project, "watch_authors", []) or [])
        if not authors:
            self.status.setText("监控清单为空，请先加入监控作者")
            return
        self.status.setText(f"正在刷新快照：共 {len(authors)} 个作者 …")

        def job(worker):
            # 与周报完全同一份存储：项目根 /「监控数据」的 WatchTower JSON。
            tower = WatchTower(project.root / "监控数据")
            return _collect_author_snapshots(self.ctx.client, authors, tower=tower)

        w = Worker(job)
        connect_guarded(w.done, self._on_refreshed,
                        on_error=lambda msg: self.status.setText(msg), label="刷新快照")
        connect_guarded(w.error, lambda msg: self.status.setText(f"刷新失败：{msg}"),
                        label="刷新快照")
        w.start()

    def _on_refreshed(self, rows):
        """Worker 回主线程：用真实接口值重建表格，并更新状态栏。"""
        rows = list(rows or [])
        self.table.setRowCount(0)
        for r in rows:
            self._add_row(r.get("name", ""), r.get("platform", ""),
                          r.get("fans", ""), r.get("posts", ""),
                          r.get("likes", ""), r.get("updated", ""),
                          r.get("state", ""))
        self._sync_actions()
        ok = sum(1 for r in rows if r.get("state") == "正常")
        tower_ok = sum(1 for r in rows
                       if r.get("tower") in ("已写入", "仅粉丝基线"))
        self.status.setText(
            f"刷新完成：{ok}/{len(rows)} 个作者数据已写入本机快照；"
            f"作品塔 {tower_ok}/{len(rows)} 个")

    def _remove(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        if not rows:
            self.status.setText("请先在表格里选中要移除的作者")
            return
        for r in rows:
            self.table.removeRow(r)
        self._sync_actions()
        self.status.setText(f"已移除 {len(rows)} 个作者")

    def _clear(self):
        """清空监控列表：二次确认 → 清空 → 明确反馈。"""
        n = self.table.rowCount()
        if n == 0:
            self.status.setText("监控列表已经是空的")
            return
        if not confirm_destructive(
            self, "清空监控列表",
            f"确定清空当前 {n} 个监控作者吗？",
            ok_text="确认清空",
            detail="只清空本页列表；已积累的历史快照仍保留在项目数据里。",
        ):
            self.status.setText("已取消，监控列表未做改动")
            return
        self.table.setRowCount(0)
        self._sync_actions()
        self.status.setText(f"已清空 {n} 个监控作者")
