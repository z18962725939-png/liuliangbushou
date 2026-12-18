"""工作台首页：一打开就知道现在什么状态、下一步该干什么。

★ 为什么要有这一页（2026-10-14 体验重构）：
  改版前打开软件默认停在通用接口调试页——那是给开发者用的页面
  （选分类 → 选平台 → 选接口 → 手填参数），客户第一眼看到的是一堆
  自己看不懂的下拉框，第一印象就是"这软件好难"。

★ 2026-11-23 四次改版（不换框架的视觉语言精修）
  客户反馈「界面太丑」。查证结论：瓶颈不是缺组件库（现有 QSS 已有完整
  双主题体系），而是视觉语言——首页像功能清单、字号层级偏平、选中态发灰。
  这次只改能一眼看出的四处：页头加场景标签、三步链扩成完整五步运营任务流、
  新功能卡挂「新」角标、浅色导航选中改柠檬指示条。**不装新库、不动页面结构。**

★ 2026-11-16 三次改版（按分享链接里的《v2 界面重构方案》落地）
  方案的核心判断：首页不该是一条「设置项一样的长列表」。现在把高频功能区
  改成 3 列 × 2 行功能宫格，每块卡自带图标块 + 标题 + 说明，hover 时边框
  转柠檬；上方的状态面板（驾驶舱）与三步引导保留 —— 一屏里三种信息形状
  （数据 / 流程 / 入口）各司其职，眼睛有落点。配色同步换成 v2 浅色对比度体系。

★ 2026-10-17 二次改版（客户反馈「首页看起来怪怪的、不够整洁」）
  问题不在配色，在**结构**：原版是「三张指标卡 + 三张步骤卡 + 六张功能卡」，
  九块一样大、一样白、一样圆角的卡堆在一起，眼睛没有落点；侧栏还是实心高亮条，
  整屏像被荧光笔划过。现在按苹果系统 / App Store 的信息层级重排：

    1. 页面标题（26px）＋ 一句问候，右上角一个「搜索功能」胶囊
    2. 一块状态面板：三格数据 + 一条额度进度（不再是三张独立卡）
    3. 三步流程：序号圆点 + 两行字，放在一块面板里，用 hairline 分列
    4. 天天要用的功能：**一行一条**的列表（图标 + 名称 + 说明 + 箭头）
    5. 其它工具：一排淡胶囊按钮
  一条原则：一屏里只允许「一块面」有边框，其余靠留白和 hairline 分。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from ._base import (CardBox, connect_guarded, menu_link,
                    notice_label, page_title)
from gui_qt.icons import nav_icon
from gui_qt.shell.shell import tokens
from gui_qt.widgets.stat import (ActionCard, BigNumber, GlowPanel, StepFlow,
                                 palette)

# 常用功能（工作台主区）：名称 → (一句话说明, 角标)
# >>> PAGE-REGISTRY BEGIN quick_actions >>>
QUICK_ACTIONS = [
    ("短剧成片", "短剧生成：剧本分镜到成片", "新"),
    ("文案仿写", "粘链接扒文案，直接出分镜", "最常用"),
    ("视频下载", "批量下无水印素材", ""),
    ("视频号解析", "视频号链接转作者和直链", ""),
    ("评论区截流", "从评论区找意向客户", ""),
    ("公众号运营", "搜号、拉历史文章、存 PDF", ""),
]
# >>> PAGE-REGISTRY END quick_actions <<<
# 五步运营任务流：从"不知道发什么"到"手里有一条能发的成片"
# ★ 2026-11-23：三步链扩成完整链路（找选题 → 扒文案 → 仿写 → 下载 → 成片），
#   客户一眼能看到「这条软件是干什么的、我现在走到哪一步」。
# ★ 说明文字 ≤10 汉字：五步时每格只有约 200px，扣掉序号 44px 内边距，
#   正文只剩 ~140px；超过就会掉字，第二步和第三步高低不齐，首页又变"不整洁"。
# ★ 免费版没有工作台页，这五步的跳转目标对免费版零影响。
# >>> PAGE-REGISTRY BEGIN main_flow >>>
MAIN_FLOW = [
    ("01", "扒文案", "粘链接出口播稿", "文案仿写"),
    ("02", "写同款", "选体裁出分镜", "文案仿写"),
    ("03", "存素材", "原画质进本地", "视频下载"),
    ("04", "挖客户", "评论区找意向", "评论区截流"),
    ("05", "解析直链", "视频号一键下", "视频号解析"),
]
# >>> PAGE-REGISTRY END main_flow <<<
# 次要功能：收在这里，不再占用主导航的位置
# >>> PAGE-REGISTRY BEGIN more_tools >>>
MORE_TOOLS = []
# >>> PAGE-REGISTRY END more_tools <<<
# 内容最大宽度：苹果的正文区会被约束在 ~980–1100px，超宽屏靠留白吸收。
# 不约束的话，21:9 显示器上一行说明会拉成 1800px，读起来很累、也不像产品。
_MAX_CONTENT_WIDTH = 1040


def _vsep() -> QFrame:
    f = QFrame()
    f.setObjectName("VLine")
    f.setFixedWidth(1)
    return f


_SEC_N = [0]


def _sec_title(text: str, right: str = "") -> QWidget:
    """小节标题行：mono 编号框 + 小写字距标题 + 右侧灰说明（设计稿写法）。

    ★ 2026-11-30：设计稿的 .section-title 是「01 ｜ 小节名 」——
      mono 橙色编号小框 + 13px 灰字 + 1.6px 字距。编号按页面内的顺序自增。
    """
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(9)
    _SEC_N[0] += 1
    idx = QLabel(f"{_SEC_N[0]:02d}")
    idx.setObjectName("SectionIndex")
    h.addWidget(idx)
    lab = QLabel(text)
    lab.setObjectName("SectionLabel")
    h.addWidget(lab)
    h.addStretch(1)
    if right:
        r = QLabel(right)
        r.setObjectName("Caption")
        h.addWidget(r)
    return w


class HomePage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._mode = "light"
        self._cards: list[ActionCard] = []
        self._card_pairs: list[tuple[ActionCard, str]] = []   # 换主题时按名字重取图标
        self._stat_cards: list[BigNumber] = []
        self._build_ui()
        self.refresh()

    # ---------------------------------------------------------------- 界面
    def _build_ui(self):
        outer = QVBoxLayout(self)
        # ★ 2026-12-01：与其余页面、设计稿 .view 同一套留白（左右 28 / 上 22）。
        outer.setContentsMargins(28, 22, 28, 28)
        outer.setSpacing(0)
        self._outer = outer

        # ★ 内容宽度约束：不用两侧 stretch 包夹（那样内容只会拿到 sizeHint 宽度，
        #   截图里实测只有 679px，右边空一大片）。改成 resizeEvent 里按可用宽度
        #   算左右留白 —— 窄屏时贴边铺满，宽屏时最多 1040 并居中。
        content = QWidget()
        content.setSizePolicy(QSizePolicy.Policy.Expanding,
                              QSizePolicy.Policy.Preferred)
        self._content = content
        root = QVBoxLayout(content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        # ---------- ① 页头：H1 + 一句话，右侧额度胶囊 ----------
        # ★ 2026-12-04：胶囊改挂到页头的动作位。旧版把 PageHeader 和问候语
        #   叠成两段，页头自带的那条细线就卡在标题与问候语中间，而且到胶囊
        #   左边就断了 —— 截图里那条「断头线」就是它。现在标题 / 问候 / 细线 /
        #   胶囊属于同一块页头，细线贯穿整行。
        self.hero = page_title("工作台")
        self.title_lab = self.hero.title_lab
        self.sub = self.hero.sub_lab
        self.quota_pill = QLabel("额度 —")
        self.hero.add_action(self.quota_pill)
        root.addWidget(self.hero)

        # ---------- ② 命令条：粘链接直达视频下载 ----------
        cmd = QFrame()
        cmd.setObjectName("CmdBar")
        cmd.setFixedHeight(48)
        ch = QHBoxLayout(cmd)
        ch.setContentsMargins(16, 0, 10, 0)
        ch.setSpacing(12)
        self.cmd_edit = QLineEdit()
        # ★ 独立 objectName：复用 #CmdInput 会撞上 Ctrl+K 命令面板的
        #   「聚焦橙边 + 38px 左内边距」，首页这条输入框就会凭空多一圈橙框。
        self.cmd_edit.setObjectName("HomeCmd")
        self.cmd_edit.setPlaceholderText("粘贴视频链接，回车直达视频下载")
        connect_guarded(self.cmd_edit.returnPressed,
                        lambda *_: self._on_cmd_go(),
                        on_error=lambda msg: None, label="cmd")
        ch.addWidget(self.cmd_edit, 1)
        # 平台提示：纯文字标签，不再画成一排小按钮（那是可点的暗示，实际不可点）
        chips = QLabel("抖音 · 快手 · 小红书 · 视频号")
        chips.setObjectName("PlatformChip")
        ch.addWidget(chips, 0, Qt.AlignmentFlag.AlignVCenter)
        self.cmd_btn = QPushButton("开始")
        self.cmd_btn.setObjectName("Primary")
        self.cmd_btn.setFixedSize(64, 32)
        self.cmd_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        connect_guarded(self.cmd_btn.clicked, lambda *_: self._on_cmd_go(),
                        on_error=lambda msg: None, label="cmd go")
        ch.addWidget(self.cmd_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(cmd)

        # ---------- ③ 状态条：一行摘要（取代原来的四张大 KPI 卡） ----------
        # ★ 2026-12-02：客户要求「纯粹好用的工具」，首页不再铺一屏卡片。
        #   授权 / 额度 / 登录压成一条轻量摘要，仍可一眼看到。
        #   GlowPanel 保留为 _panel_status（主题门禁按它的 _mode 验重绘）。
        panel = GlowPanel(self._mode)
        # ★ 2026-12-02：状态条只占一行高度，不许被纵向拉伸成一整块空面板。
        panel.setSizePolicy(QSizePolicy.Policy.Expanding,
                            QSizePolicy.Policy.Fixed)
        self._panel_status = panel
        ph = QHBoxLayout(panel)
        ph.setContentsMargins(20, 11, 20, 11)
        ph.setSpacing(18)
        # 三格同字号：这是「一条状态」，不是三张抢主次的 KPI 卡。
        self.lic_card = BigNumber("授权状态", "—", mode=self._mode,
                                  size=20, boxed=False)
        self.quota_card = BigNumber("今日额度", "—", mode=self._mode,
                                    size=20, spark=[], boxed=False)
        self.login_card = BigNumber("抖音登录", "—", mode=self._mode,
                                    size=20, boxed=False)
        self._stat_cards = [self.lic_card, self.quota_card, self.login_card]
        for i, c in enumerate(self._stat_cards):
            if i:
                ph.addWidget(_vsep())
            ph.addWidget(c, 1)
        root.addWidget(panel)

        # 结论提示：只在真的需要处理时才出现，正常时整条隐藏。
        self.hints_lab = notice_label("", "warn")
        self.hints_lab.setVisible(False)
        root.addWidget(self.hints_lab)

        # ---------- ④ 常用功能：4 张卡（一屏直达） ----------
        grid_card = CardBox("常用功能", "点一下就到")
        grid = QWidget()
        grid.setStyleSheet("background:transparent;")
        grid.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Preferred)
        gl = QGridLayout(grid)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(12)
        # ★ 2026-12-02：常用功能排成一行 4 张，和左侧导航一一对应；
        #   不再出现「3 列 + 第 4 张单独掉到第二行」的孤儿卡。
        # ★ 2026-12-07：常用功能加到 5 个（公众号运营回归）后，4 列会把第 5 张
        #   单独甩到第二行、右侧空出 3/4 行 —— 又回到当年那个"孤儿卡"。
        #   改 3 列：第一行 3 张、第二行 2 张，两行都成组，卡片也宽得能放下说明。
        cols = min(3, len(QUICK_ACTIONS)) or 1
        for i, (name, desc, badge) in enumerate(QUICK_ACTIONS):
            # 图标染成能量色（浅色 #C4F13E / 深色 #C8F751），落在柠檬浅底上
            card = ActionCard(nav_icon(name, palette(self._mode)["acid"], 24),
                              name, desc, self._mode, badge, vertical=True)
            # ★ 2026-12-04：四张卡说明都收成一行短句，去掉 168 的定高 ——
            #   同高靠同一套内边距自然对齐，不必再用"撑高"掩盖两行字。
            # ★ 2026-12-05：这里原来写的是 `self._goto(n)` —— 循环变量叫 name，
            #   没有 n，点卡片就抛 NameError，被 connect_guarded 静默吞掉，
            #   客户看到的就是「常用功能点了没反应」。用默认参数把名字钉住。
            connect_guarded(card.clicked,
                            lambda *_a, target=name: self._goto(target),
                            on_error=lambda msg: None, label="goto")  # 首页无状态栏，异常已由守卫写日志
            gl.addWidget(card, i // cols, i % cols)
            self._cards.append(card)
            self._card_pairs.append((card, name))
        for col in range(cols):
            gl.setColumnStretch(col, 1)
        grid_card.add(grid)
        root.addWidget(grid_card)
        self._panel_grid = grid

        # ---------- ⑤ 运营流程：从一条对标到一条成片，点哪步去哪步 ----------
        # ★ 2026-12-04：底部原来是一大片纯留白（客户截图里近 1/3 是空的）。
        #   现在用它画完整链路：四张卡回答「有哪些工具」，这条流程回答
        #   「先做什么、后做什么」，同一屏里两种信息形状各司其职。
        flow_steps = [(num, title, desc,
                       lambda *_a, target=page: self._goto(target))
                      for num, title, desc, page in MAIN_FLOW]
        self.flow = StepFlow(flow_steps, self._mode)
        flow_card = CardBox("运营流程", "从一条对标到一条成片")
        flow_card.add(self.flow)
        root.addWidget(flow_card)
        self._panel_flow = flow_card

        # ---------- ⑥ 其它工具（有内容才出现） ----------
        if MORE_TOOLS:
            more_card = CardBox("其它工具", "")
            self.more_row = QHBoxLayout()
            self.more_row.setSpacing(8)
            for name in MORE_TOOLS:
                b = QPushButton(name)
                b.setObjectName("ToolPill")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                connect_guarded(b.clicked, lambda *_c, target=name: self._goto(target), on_error=lambda msg: None, label="goto")  # 首页无状态栏，异常已由守卫写日志
                self.more_row.addWidget(b)
            self.more_row.addStretch()
            more_card.add(self.more_row)
            root.addWidget(more_card)

        root.addStretch(1)

        outer.addWidget(content)

    def resizeEvent(self, e):                                # noqa: N802
        """宽屏时把内容居中：可用宽度超过 1040 就把差值的一半变成左右留白。"""
        super().resizeEvent(e)
        avail = max(0, self.width())
        side = 28 if avail <= _MAX_CONTENT_WIDTH + 64 \
            else int((avail - _MAX_CONTENT_WIDTH) / 2)
        m = self._outer.contentsMargins()
        if m.left() != side:
            self._outer.setContentsMargins(side, m.top(), side, m.bottom())

    def _on_cmd_go(self):
        """命令条：把粘进来的内容送进「视频下载」的链接框。

        ★ 只做「填好 + 切页」，不替客户按「开始解析」—— 自动化一次真实请求
          必须由客户自己确认（额度是按次扣的）。
        """
        text = self.cmd_edit.text().strip()
        if not text:
            self.cmd_edit.setPlaceholderText("先粘一条视频链接")
            self.cmd_edit.setFocus()
            return
        page, box = "视频下载", "import_links"
        win = getattr(self.ctx, "main_window", None)
        target_page = None
        getter = getattr(win, "page", None)
        if callable(getter):
            try:
                target_page = getter(page)
            except Exception:                                  # noqa: BLE001
                target_page = None
        box_w = getattr(target_page, box, None)
        if box_w is not None and hasattr(box_w, "setPlainText"):
            try:
                box_w.setPlainText(text)
            except Exception:                                  # noqa: BLE001
                pass
        self.cmd_edit.clear()
        self._goto(page)

    # ---------------------------------------------------------------- 跳转
    def _goto(self, name: str):
        """切到指定页面。拿不到主窗口时静默失败（不该因为跳转崩首页）。"""
        win = getattr(self.ctx, "main_window", None)
        if win is not None and hasattr(win, "switch_to"):
            win.switch_to(name)

    # ---------------------------------------------------------------- 入场
    def entrance_order(self):
        """切到本页时按阅读顺序依次浮现的几块（编排式入场）。

        ★ 依据 tasteskill《motion》：入场要"编排"，不是一整块一起亮 ——
          先标题、再状态、再流程、最后列表，间隔 70ms（它给的区间是
          60~90ms：再快就看成同时亮，再慢就变成一个一个往外蹦）。
        ★ 只排 4 个：再多的队列就是那种 AI 味的瀑布流入场。
        ★ 其它页面没有这个方法时，主窗口退回整页淡入。
        """
        return [w for w in (getattr(self, "hero", None),
                            getattr(self, "_panel_status", None),
                            getattr(self, "_panel_flow", None),
                            getattr(self, "_panel_grid", None)) if w is not None]

    # ---------------------------------------------------------------- 刷新
    def refresh(self):
        """刷新授权 / 额度 / 登录状态。每次切回本页都会重跑。"""
        p = palette(self._mode)
        self.hero.set_sub(self._greeting())

        # ---- 授权 ----
        st = {}
        try:
            from justoneapi_collector import licensing
            st = licensing.status() or {}
        except Exception:                                    # noqa: BLE001
            st = {}
        state = st.get("state") or "none"
        if state == "licensed":
            days = st.get("days_left")
            tone = "normal" if (days is None or days > 3) else "warn"
            self.lic_card.set_value(
                "已激活", sub=st.get("label") or "授权有效", tone=tone)
        elif state == "trial":
            days = st.get("days_left")
            # ★ 2026-11-16 v2：BigNumber.set_value 的位置参数是
            #   (value, unit, sub, tone)。这里原来把「剩 N 天」当 unit、
            #   把 "warn" 当 sub —— 截图里授权格直接冒出一行 "normal"，
            #   客户会以为是报错。授权状态没有单位，说明一律走 sub。
            self.lic_card.set_value(
                "试用期",
                sub=f"剩 {days:.0f} 天 · 到期后需激活" if days else "试用中",
                tone="warn")
        elif state == "free":
            # 免费版是一个能正常干活的档位 —— 用 ok 色，别标成"未激活"吓走人。
            # 副标题直接写清可用边界，避免客户点进采集页才发现用不了。
            self.lic_card.set_value(
                "免费版", sub="下载 · 录制 永久可用，其余需激活", tone="normal")
        elif state == "expired":
            self.lic_card.set_value(
                "已过期", sub=f"{st.get('label') or '授权已到期'} · 请联系服务方续费",
                tone="bad")
        else:
            self.lic_card.set_value(
                "未激活", sub="需激活授权码 · 到「设置 → 授权与激活」粘贴",
                tone="bad")

        # ---- 额度 ----
        used = limit = 0
        unlimited = False
        try:
            from justoneapi_collector import quota
            s = quota.summary() or {}
            used = int(s.get("used") or 0)
            limit = int(s.get("limit") or 0)
            unlimited = bool(s.get("unlimited"))
        except Exception:                                    # noqa: BLE001
            pass
        # 近 7 天用量（正序，末项是今天）—— 额度格的迷你趋势线用它
        try:
            hist = list((s or {}).get("history") or [])
        except Exception:                                    # noqa: BLE001
            hist = []
        # ★ 迷你线要"够形状"才画：至少 3 天有量、且数值有起伏。
        #   第一天客户的 7 天历史是 [0,0,0,0,0,0,3]，画出来是一条贴底的
        #   直线加末端陡升 —— 那不像"趋势"，像加载失败的折线图。
        nonzero = sum(1 for v in hist if v)
        flat = (not hist) or (max(hist) - min(hist) == 0)
        spark = hist if (nonzero >= 3 and not flat) else None
        # ★ 2026-10-27：「不限量」这三个字也要让位给数字。
        #   原来这一格在不限量档一直写着「不限量」—— 一枚 32px 的位置被
        #   三个汉字占着，客户天天看也看不出今天到底用了多少。
        #   现在同一格改叫「今日已用」，数字是真实的次数。
        if state == "free":
            # 免费功能走零成本链路、不经过额度统计，显示次数反而误导。
            # ★ 必须传 unlimited=True：传 (0, 0, False) 会走「额度为 0」分支，
            #   免费用户一打开首页就看到一条**满格红条 + 今日额度为 0**，
            #   明明能正常下载却像欠费了。
            # ★ v1.20.0：文案从「不计额度」改成「不限量」—— 免费档现在就是
            #   「下载 + 录制随便用」，说「不计额度」反而像在含糊其辞。
            free_used = 0
            try:
                free_used = int(quota.free_used_today())
            except Exception:                                # noqa: BLE001
                free_used = 0
            self.quota_card.set_title("今日已用")
            self.quota_card.set_value(
                f"{free_used}", unit="次",
                sub="下载与录制免费不限次数", tone="normal", spark=spark)
        elif unlimited:
            # ★ 2026-12-03：已激活客户按「真不限量」放行，主数字直接用 ∞，
            #   而不是写「已用 N 次」—— 客户要的是一眼看到"随便用"的底气。
            self.quota_card.set_title("采集额度")
            self.quota_card.set_value(
                "∞", unit="",
                sub=f"今日已用 {used} 次 · 不限量",
                tone="normal", spark=spark)
        else:
            left = max(0, limit - used)
            tone = "normal" if left > limit * 0.3 else "warn" if left > 0 else "bad"
            self.quota_card.set_title("今日额度")
            self.quota_card.set_value(
                f"{left}", unit="次",
                sub=f"今日已用 {used} 次 · 每天 0 点重置",
                tone=tone, spark=spark)

        # ---- 登录 ----
        cookie = str(self.ctx.settings.get("douyin_cookie") or "")
        logged = ("sessionid" in cookie) or ("sid_tt" in cookie)
        if logged:
            self.login_card.set_value(
                "已登录", sub="可直接抓评论 ·  Cookie 未过期", tone="normal")
        else:
            self.login_card.set_value(
                "未登录", sub="抓取走付费接口，建议登录后用", tone="warn")

        # ---- 结论提示：只在需要处理时出现，正常时整条隐藏 ----
        hints = []
        if state == "free":
            # 先说能用的，再说要激活的 —— 上来就一句"用不了"会让客户以为软件坏了
            hints.append("免费版：视频下载和直播录制可以一直用、不限次数；"
                         "采集、截流、仿写需激活授权码。")
        elif state in ("none", "expired"):
            hints.append("还没激活授权码，采集功能暂时用不了：到「设置 → 授权与激活」粘贴。")
        if not logged and state == "licensed":
            hints.append("没登录抖音：作品抓取会走付费接口，同样的数据多花额度。")
        if not unlimited and limit > 0 and used >= limit:
            hints.append("今日额度已用完，明天 0 点自动重置。")
        self.hints_lab.setText(" · ".join(hints))
        self.hints_lab.setVisible(bool(hints))
        wanted = "NoticeWarn" if hints else "NoticeInfo"
        if self.hints_lab.objectName() != wanted:
            self.hints_lab.setObjectName(wanted)
            st = self.hints_lab.style()
            st.unpolish(self.hints_lab)
            st.polish(self.hints_lab)
        self._style_quota_pill(state, used, limit, unlimited)

    def _style_quota_pill(self, state: str, used: int, limit: int,
                          unlimited: bool):
        """右上角额度胶囊：把「今天还剩多少」放在页头，不用滚到指标行才看见。"""
        p = palette(self._mode)
        if state == "free":
            text = "免费版 · 不限量"
        elif unlimited:
            text = f"额度 ∞ · 今日已用 {used}"
        elif limit > 0:
            text = f"额度 {max(0, limit - used)} · 今日"
        else:
            text = "额度 —"
        self.quota_pill.setText(text)
        self.quota_pill.setStyleSheet(
            f"color:{p['sub']};border:1px solid {p['border']};border-radius:7px;"
            f"padding:5px 9px;font-size:11.5px;background:transparent;")

    @staticmethod
    def _greeting() -> str:
        """根据时间给一句人话开场，比"就绪"两个字有温度。"""
        from datetime import datetime
        h = datetime.now().hour
        if h < 6:
            return "这么晚还在忙？先看一眼额度和授权，再开工。"
        if h < 11:
            return "早上好。粘一条对标链接，文案和素材就都有了。"
        if h < 14:
            return "中午好。数据最好的时段通常在傍晚，现在备稿正好。"
        if h < 18:
            return "下午好。扒两条对标视频，晚上发正好赶上流量高峰。"
        return "晚上好。把明天的素材先备好，早上直接开拍。"

    # ---------------------------------------------------------------- 主题
    def apply_theme(self, mode: str):
        self._mode = mode
        acid = palette(mode)["acid"]
        # ★ 2026-11-10 客户「切深色，工作台右侧颜色不一致」：
        #   这里原来读的是 _PANEL_STATUS（全大写），而 __init__ 里存的是
        #   _panel_status（小写）⇒ getattr 永远拿到 None ⇒ 状态面板
        #   从来没刷过主题，深色下仍是构造时的白底，子控件却已切成浅色字，
        #   于是变成一块「白底白字」的瞎眼面板。属性名必须和构造处一致。
        for panel in (getattr(self, "_panel_status", None),):
            # ★ 2026-11-30：状态区现在是「4 张独立 KPI 卡」的容器（裸 QWidget），
            #   不再自带 apply_theme；这里只同步它的 mode 标记，真正的重绘
            #   由下面逐个 _stat_cards 完成。门禁按这个标记判断主题有没有落地。
            if panel is not None:
                panel._mode = mode
                if hasattr(panel, "apply_theme"):
                    panel.apply_theme(mode)
        for c in self._stat_cards:
            c.apply_theme(mode)
        for c, name in self._card_pairs:
            c.set_icon(nav_icon(name, acid, 24))     # 图标是位图，得手动换色
            c.apply_theme(mode)
        flow = getattr(self, "flow", None)           # 五步任务流已下线，兼容旧引用
        if flow is not None:
            flow.apply_theme(mode)
        # 分隔线是内联色（QSS 的 #HSep 只在首次套主题时生效，
        # 页面内联样式优先级更高），跟着主题重刷一遍
        for f in self.findChildren(QFrame):
            name = f.objectName()
            if name == "HSep":
                f.setStyleSheet(f"background:{palette(mode)['border']};border:none;")
            elif name == "VLine":
                f.setStyleSheet(f"background:{palette(mode)['border']};border:none;")
        self.refresh()

    def showEvent(self, e):                                  # noqa: N802
        """切回本页时刷新状态（额度会随抓取实时变化）。"""
        super().showEvent(e)
        self.refresh()
