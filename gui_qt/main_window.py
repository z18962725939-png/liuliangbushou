"""流量捕手主窗口：左侧分组导航 + 右侧堆叠内容区（替代原 Tkinter 顶部 10 tab）。"""
import traceback

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout,
                               QLabel, QMainWindow, QPushButton, QScrollArea,
                               QStackedWidget, QVBoxLayout, QWidget)

from justoneapi_collector import branding
from gui_qt.guide_dialog import open_guide
from gui_qt.subwindow import SubWindow
from gui_qt.icons import group_caret_icon, help_icon, logo_icon, nav_icon
from gui_qt.pages._base import AppContext, connect_guarded
# 后台常驻：系统托盘。构造失败静默降级，不影响主窗口。
from gui_qt.tray import TrayManager
# >>> PAGE-REGISTRY BEGIN page_imports >>>
from gui_qt.pages.home_page import HomePage
from gui_qt.pages.script_page import ScriptPage
from gui_qt.pages.video_download_page import VideoDownloadPage
from gui_qt.pages.wechat_channels_page import WechatChannelsPage
from gui_qt.pages.drama_download_page import DramaDownloadPage
from gui_qt.pages.drama_page import DramaPage
from gui_qt.pages.comment_page import CommentPage
from gui_qt.pages.live_page import LivePage
from gui_qt.pages.transcribe_page import TranscribePage
from gui_qt.pages.wechat_mp_page import WechatMpPage
from gui_qt.pages.settings_page import SettingsPage
# >>> PAGE-REGISTRY END page_imports <<<
from gui_qt.theme import accent_color, nav_text_color
from gui_qt.shell.shell import ContextPanel, Rail, TitleBar, build_qss, tokens
# 精装外壳：无边框自绘窗口内核 + Win11 Mica 云母背景（双轨，Win10 静默降级）
from gui_qt.frameless import FramelessWindowMixin
from gui_qt.widgets.command_palette import install_shortcut
from gui_qt.widgets.empty import attach_empty_hint, refresh_empty_hints
from gui_qt.widgets.guide import GuideBanner
from gui_qt.widgets.motion import fade_in, stagger
# 四标签工作区外壳：业务页（含三个非在册页）由 tab_shell transit import 并构造，
# 本文件不得直接 import drama_page / drama_parse_page / transcribe_page
# （_validate_ui_copy 按源码字面量拦「已下线残留页被主窗口重新 import」）。
from gui_qt.workspace.tab_shell import WorkspaceTabs
# ★ 预览 A 推倒重做：默认内容区改成自绘效率控制台（旧 WorkspaceTabs 保留给
#   公共接口回归，不再作为默认壳）。四标签控制台 v1.32.3 起下线，
#   只保留侧栏导航这一套界面。

# ★ 导航顺序 = 使用频率（2026-10-14 体验重构）
# 改版前 14 个功能平铺，且默认停在通用的接口调试页，客户打开第一眼看到一堆
# 看不懂的下拉框，第一印象就是"难"。现在：工作台打头，天天用的排前面，低频的
# 收进「更多工具」。2026-11-23 起「数据采集」「批量采集」两个通用调试页已下线
# ——同类需求由「关键词抓取」「公众号运营」「小红书笔记」等专用页承接。
# >>> PAGE-REGISTRY BEGIN nav_groups >>>
NAV_GROUPS = [
    ("开始", [
        "工作台",
    ]),
    ("常用", [
        "文案仿写",
        # 剧本 → 分镜（纯文本，不用下组件）与剧集 → 成片（需下载剪辑组件）共用这一页；按客户要求的「AI 短剧」落点。
        "短剧成片",
        # 本地 whisper.cpp 转写：不吃接口额度，首次使用要装引擎+模型。
        "音视频转文本",
    ]),
    ("素材", [
        "视频下载",
        "视频号解析",
        # 短剧链接 → 直链 → 本地 mp4；只做下载，不做热榜 / 凭证 / 二创。
        "短剧下载",
    ]),
    ("运营", [
        "评论区截流",
        "直播监控",
        # 按 okdata 官方接口采集：搜号 / 历史文章 / 正文互动评论 / 搜一搜；文章支持单篇或整批导出 PDF。
        "公众号运营",
    ]),
    ("设置", [
        "设置",
    ]),
]
# >>> PAGE-REGISTRY END nav_groups <<<
# ★ 免费版导航（2026-10-23）——只有三个入口，一个都不许加回来。
#   客户要的很明确：「只有视频解析和直播录制的功能工具」。所以：
#     · 「视频下载」放第一组并默认打开：这是客户装它的唯一理由；
#     · 「直播监控」单独一组：第二个真功能；
#     · 「设置」必须留：保存目录、抖音扫码登录、代理都在这里。没有它，
#       客户解析失败时无处可去（而失败的第一大原因就是没登录）。
#   不加「工作台」：那页的核心是授权 / 额度 / 登录三张卡，免费版没有
#   授权和额度，摆上去只剩两张看不懂的空卡。
#   也不加任何「更多工具」：付费页在免费版里点开只会弹「需要激活」，
#   那正是客户这次投诉的观感——一排点不动的按钮。
# >>> PAGE-REGISTRY BEGIN free_nav >>>
FREE_NAV_GROUPS = [
    ("下载", ['视频下载']),
    ("工具", ['直播监控']),
    ("设置", ['设置']),
]
# >>> PAGE-REGISTRY END free_nav <<<
if branding.APP_IS_FREE:
    NAV_GROUPS = FREE_NAV_GROUPS

# ★ 侧栏分组折叠（2026-10-17 UI 诊断 P2）
# 改版前 16 个导航项全部平铺，每项视觉重量一样，找功能只能逐字读。
# 现在：天天用的常驻，低频的收进分组并默认折叠 —— 侧栏从「一张长清单」
# 变成「一张有重点的清单」。
# 两条硬约束：
#   1. **一个功能都不删**（项目既定契约）：折叠只是收起，不是隐藏；
#   2. **折叠必须配 Ctrl+K**：否则客户会认为功能被砍了。这两个是打包交付的，
#      不许只做一半。
# 「开始」和「设置」不参与折叠：前者只有一个入口，后者是客户遇到问题时
# 唯一会去找的落点，藏起来纯属给自己找麻烦。
_NAV_PINNED = ("开始", "设置")
# 默认收起的分组
_NAV_DEFAULT_COLLAPSED = ("分析", "更多工具")
# ★ 2026-12-04：这些分组开机永远展开（客户自己收起的也忽略）。
#   客户的 config.json 里留着「运营: 已收起」的旧状态，于是评论区截流和
#   直播监控两个入口整组消失，他的原话是「最关键的直播监控录制怎么没有了」。
#   入口被自己的记忆藏起来，比折叠本身糟得多 —— 关键组每次开机都摊开。
_NAV_ALWAYS_OPEN = ("运营",)
_NAV_STATE_KEY = "nav_collapsed"

# ★ v3 图标栏（2026-11-29）：只有 76px 宽，一组两个字；
#   完整组名走 tooltip。图标栏是「一级入口 = 分组」，二级列表再列组内功能，
#   所以 20 个页面不必挤进一根竖条。
_RAIL_LABEL = {
    "开始": "开始",
    "常用": "常用",
    "素材": "素材",
    "运营": "运营",
    "设置": "设置",
    # 免费版分组
    "下载": "下载",
    "工具": "工具",
}

# >>> PAGE-REGISTRY BEGIN page_class >>>
_PAGE_CLASS = {
    "工作台": HomePage,
    "文案仿写": ScriptPage,
    "视频下载": VideoDownloadPage,
    "视频号解析": WechatChannelsPage,
    "短剧下载": DramaDownloadPage,
    "短剧成片": DramaPage,
    "评论区截流": CommentPage,
    "直播监控": LivePage,
    "音视频转文本": TranscribePage,
    "公众号运营": WechatMpPage,
    "设置": SettingsPage,
}
# >>> PAGE-REGISTRY END page_class <<<
# ----------------------------------------------------------------------
#  单页故障降级（2026-10-19）
#
#  ★ 为什么加这一段（客户现场报障）
#    一位授权已过期的客户一打开软件就是「启动失败」红框：
#        StatCard.set_value() takes from 2 to 4 positional arguments
#        but 5 were given
#    根因是旧版首页在「试用期 / 已过期」两个分支里给指标卡多传了一个参数，
#    而首页的 refresh() 在主窗口构造过程中就被调用 —— 一个页面的 TypeError
#    把**整个窗口**带走了，客户连设置页都进不去，只能重装。
#    该调用本身在新版已改成三参（v1.19.2 起），但「一个页面出错 = 全软件不可用」
#    这个结构性问题必须一并堵死：以后任何页面再抛异常，最多是那一页打不开，
#    其余功能照常可用，同时 traceback 落进日志，客户把日志发来即可定位。
# ----------------------------------------------------------------------

def _page_fault_log() -> str:
    """返回可读的日志路径（用于在占位页上告诉客户去哪找日志）。"""
    try:
        from justoneapi_collector.logger import log_file_path
        return str(log_file_path())
    except Exception:                                           # noqa: BLE001
        return ""


def _log_page_fault(name: str, where: str, exc: BaseException) -> None:
    """把页面故障写进运行日志（打包后没有控制台，日志是唯一线索）。"""
    try:
        from justoneapi_collector.logger import get_logger
        get_logger().error(
            "页面「%s」%s失败，已降级为占位页：%r\n%s",
            name, where, exc, traceback.format_exc())
    except Exception:                                           # noqa: BLE001
        pass


def _fault_page(name: str, where: str) -> QWidget:
    """构造失败的页面的替身：说明发生了什么、日志在哪，不阻断其它功能。"""
    p = QFrame()
    p.setObjectName("Panel")
    p.setMinimumSize(520, 320)
    lay = QVBoxLayout(p)
    lay.setContentsMargins(28, 28, 28, 28)
    lay.setSpacing(10)
    lay.addStretch(1)

    title = QLabel(f"「{name}」这一页暂时打不开")
    title.setObjectName("H2")
    lay.addWidget(title)

    body = QLabel(
        "软件的其它功能都可以正常使用。这一页在打开时出了点问题，"
        "我们已经把它隔开了，不会影响你继续干活。\n\n"
        "如果想让它恢复，把下面的日志文件发给服务方即可定位：")
    body.setObjectName("Body")
    body.setWordWrap(True)
    lay.addWidget(body)

    path = _page_fault_log()
    log_lab = QLabel(path or "（日志路径不可用）")
    log_lab.setObjectName("Meta")
    log_lab.setWordWrap(True)
    log_lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lay.addWidget(log_lab)

    hint = QLabel(f"故障位置：{where}")
    hint.setObjectName("Meta")
    lay.addWidget(hint)

    lay.addStretch(1)
    return p


def _scroll_wrap(widget: QWidget) -> QScrollArea:
    """把页面包进滚动容器：内容高于窗口时出现滚动条，而不是被压缩到重叠。

    ★ 为什么必须这么做（2026-10-11 客户反馈修复）：
      设置页内容实测高 1701px、音视频转文本 1267px、选题挖掘 1088px，
      而窗口默认只有 760px（笔记本 768 屏可用约 690px）。
      没有滚动区时，页面的 QVBoxLayout 会把各卡片强行压到 minimumSizeHint，
      卡片内部控件（标签、按钮、输入框）于是互相重叠 —— 客户截图里的
      「扫码登录按钮被压扁」「授权区文字糊成一团」就是这个原因。
      套上 QScrollArea 后，页面按自身理想高度布局，超出部分改为滚动。
    """
    sa = QScrollArea()
    sa.setObjectName("PageScroll")
    sa.setWidgetResizable(True)                 # 页面宽度跟随视口，随窗口缩放
    sa.setFrameShape(QFrame.Shape.NoFrame)      # 去掉默认边框，保持无边框观感
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    sa.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    sa.setWidget(widget)
    return sa


def _shrink_long_combos(page: QWidget) -> None:
    """压扁「选项文字特别长」的下拉，避免它把整页撑出横向滚动条。

    ★ 为什么要这一步（2026-10-17 视觉改版时发现）
      文案仿写页的转写模型下拉，item 是「large-v3-turbo　·　接近 large 的
      准确率，速度很快」这种长描述，QComboBox 默认按最长 item 算 sizeHint
      ⇒ 单个下拉的 sizeHint 有 759px。**即使它自己 setFixedWidth(340)**，
      QComboBox 的 minimumSizeHint 仍然按内容算，页面的 minimumSizeHint
      于是被顶到 1053px（视口只有 950px）—— 整页出现横向滚动条，
      右侧的「语速」「来源」列被切掉。

      修法有两步，缺一不可：
        1. sizeAdjustPolicy 改成按「若干字符宽」估算 —— 这会把 sizeHint()
           降下来（606 → 170），但 **minimumSizeHint() 仍然按最长 item 算**
           （Qt 的这个行为与直觉相反，实测如此）；
        2. 水平 sizePolicy 设成 Ignored —— 布局计算最小宽度时不再采信控件
           自己报的 minimumSizeHint，页面 therefore 不会被单个下拉顶宽。
           Ignored 只在"控件已有固定/最大宽度"时安全，所以顺手给没设上限的
           补一个 360px 上限，避免它转而把整行拉满。
      只处理 minimumSizeHint > 380px 的，正常宽度的下拉一概不动。
    """
    from PySide6.QtWidgets import QComboBox, QSizePolicy

    for cb in page.findChildren(QComboBox):
        if cb.minimumSizeHint().width() <= 380:
            continue
        try:
            cb.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            if cb.minimumContentsLength() < 10:
                cb.setMinimumContentsLength(10)
            if cb.maximumWidth() > 800:          # 没设过上限 → 补一个
                cb.setMaximumWidth(360)
            if cb.minimumWidth() < 160:
                cb.setMinimumWidth(160)
            cb.setSizePolicy(QSizePolicy.Policy.Ignored,
                             cb.sizePolicy().verticalPolicy())
            cb.updateGeometry()
        except Exception:                                    # noqa: BLE001
            pass


# 表头名 → 建议列宽（px）。只按「这一列里会放什么」来估，不看具体页面。
# 没列到的表头保持 Qt 默认的 100px，不会被这次调整波及。
_TABLE_COL_WIDTHS = {
    # —— 二三个字的短字段：基本是枚举/计数，不需要 100px ——
    "选择": 52, "平台": 62, "接口": 64, "版本": 56, "体裁": 72, "评分": 56,
    "时长": 62, "字数": 62, "语速": 62, "来源": 62, "状态": 86, "情感": 56,
    "点赞": 64, "评论": 64, "收藏": 62, "分享": 62, "播放": 62, "转发": 64,
    "钩子": 120, "违规词": 82, "爆粉比": 72,
    "粉丝数": 76, "作者粉丝": 84, "作品数": 74, "获赞总数": 86, "回复数": 68,
    "发布时间": 94, "评论时间": 94, "最近记录": 94, "观察天数": 82,
    "意图分类": 84, "意向强度": 82, "实测口播": 84, "预估时长": 84,
    "关键词": 92, "抖音号": 100, "用户主页": 96, "视频链接": 96, "来源视频": 110,
    "命中意图词": 110, "用户昵称": 96, "用户": 96, "作者": 96,
    "直播状态": 84, "房间ID": 96, "录制状态": 84, "录制时长": 84,
    # ★ v1.26.2 直播监控备注列：写给赛道/用途（「美妆-护肤」这种），
    #   给 140px 才不至于把「母婴-待对标」截成「母婴-待…」
    "备注": 140,
    "提问词": 120, "引擎": 66, "采样次数": 82, "提及次数": 82, "提及率": 68,
    "首次位次": 78, "竞品提及": 78, "引用信源": 120,
    "账号昵称": 110, "sec_uid": 110, "平均互动(近N条)": 116,
    "赞粉比(互动率%)": 116, "近30天更新数": 108, "体检时间": 92,
    "时长 / 大小": 96, "博主昵称": 104,
    # v1.28.9 直播录制历史表：大小/时间两列走短字段宽度，文件名列走 Stretch
    "大小": 76, "录制时间": 148,
    # v1.28.3 转录页状态表格：首列徽标最长是「源文件已更新」，64px 会截字
    "转录状态": 108, "大小": 84, "所在目录": 140, "转录稿": 96,
    # v1.28.15 公众号运营四张表：ID/链接给足宽，短枚举压窄，长文本交给拉伸列
    "公众号": 118, "微信号": 104, "原始ID": 154, "认证": 68,
    "文章数": 72, "简介": 210, "阅读": 74, "链接": 170,
    "评论者": 104, "内容": 240, "IP 属地": 92,
    "类型": 68, "来源账号": 112, "阅读档位": 96,
    # v1.28.15 小红书笔记五张表：链接给足宽，数字列压窄，标题/内容走拉伸列
    "发布时间": 148, "点赞": 74, "收藏": 74, "评论": 74,
    "名次": 60, "联想词": 180,
}

# 装长文本的列：不给固定宽，让它吃掉剩下的横向空间。
# 按优先级排列 —— 一张表里能拉伸的通常不止一列，取最靠前的那一个。
# ★ 不要把枚举列（状态/平台/时长）留给 setStretchLastSection：
#   否则「正常」两个字会被撑进一块 350px 的空白里，比滚动条更难看。
_TABLE_STRETCH = ("文件名", "标题", "评论内容", "消息", "参数(JSON)", "爆款Top5(标题|赞)",
                  "账号昵称", "博主昵称", "用户昵称", "作者", "关键词",
                  "来源视频", "违规词", "引用信源", "触发原因", "简介", "内容", "联想词")


def _tune_tables(page: QWidget) -> None:
    """按表头名给各列定宽，别让「一堆 100px」把表格顶出横向滚动条。

    ★ 为什么要这一步（2026-10-17 视觉改版时发现）
      Qt 的 QTableWidget 每一列默认 100px。9 列就 900px，超过内容区视口
      （默认窗口下约 866px）—— 于是 10 个列以上的表格（选题挖掘、关键词抓取、
      竞品体检、评论区截流、数据趋势）在**默认窗口大小**下底部就挂着一根
      横向滚动条，右侧最后一列被切一半。客户第一眼看到的就是「没做完」。

      改法：短字段（平台/时长/点赞…）收到 52~96px，长文本列设 Stretch 吃掉
      余量。★ 收窄前先跟「表头文字本身的宽度」取大值 —— 否则表头会被省略成
      「粉丝…」，那比滚动条更难看。

      仍然装不下的（13 列的表格本来就放不进 866px）允许它滚，
      那是数据密度问题，不是排版问题。
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFontMetrics
    from PySide6.QtWidgets import QHeaderView, QTableView

    for table in page.findChildren(QTableView):
        hdr = table.horizontalHeader()
        count = hdr.count()
        if count <= 0:
            continue
        try:
            hdr.setMinimumSectionSize(48)
            # 表头左对齐，跟单元格文字对齐成一条线。
            # ★ 这条只能走 API：QSS 里给 QHeaderView::section 写 text-align 是无效的
            #   （不会报错，看着像改好了，实际一点没变）。
            hdr.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft |
                                    Qt.AlignmentFlag.AlignVCenter)
            fm = QFontMetrics(hdr.font())
            names = []
            for i in range(count):
                item = table.horizontalHeaderItem(i)
                names.append((item.text() if item is not None else "").strip())

            # 按 _TABLE_STRETCH 的优先级挑一列来拉伸（越靠前越适合装长文本）
            stretch_idx = -1
            for want in _TABLE_STRETCH:
                if want in names:
                    stretch_idx = names.index(want)
                    break

            for i in range(count):
                name = names[i]
                if i == stretch_idx:
                    hdr.setSectionResizeMode(i, QHeaderView.ResizeMode.Stretch)
                    continue
                if name in _TABLE_COL_WIDTHS:
                    # 表头文字本身要放得下（padding 左右各 10px，再留一点余量）
                    need = fm.horizontalAdvance(name) + 28
                    hdr.setSectionResizeMode(i, QHeaderView.ResizeMode.Interactive)
                    table.setColumnWidth(i, max(need, _TABLE_COL_WIDTHS[name]))

            # 没有可拉伸的列时让最后一列吃掉余量，右侧不留一条空白带
            hdr.setStretchLastSection(stretch_idx < 0)
        except Exception:                                    # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# ★ 空态文案中心（2026-10-17 UI 诊断 P1）
#
# 表格空着的时候是一片纯白：客户既不知道这格是干什么的，也不知道下一步点哪。
# 每张表配「一句话说明 + 一个能点得动的出口」，空态才算完成。
#
# 结构：页面名 -> [ (首列表头名, 标题, 正文, 按钮文案, 回调) ]
#   · 首列表头名用来在多表页面里认出具体是哪张表（比 findChildren 的序号稳）；
#     只有一张表的页面用 None。
#   · 回调是页面的方法名（字符串），取不到就只显示文案不给按钮 —— 宁可少一个
#     按钮，也不要挂一个点下去报错的按钮。
#   · 回调也支持 "goto:页面名"，用于「数据的来源在别的页面」这种跨页引导。
_EMPTY_HINTS = {
    "视频号解析": [
        (None, "还没有解析结果",
         "在上方粘贴视频号分享链接（一行一条），点「开始解析」，"
         "作者、标题、封面和直链就会逐条列在这里。",
         "填入示例", "_fill_demo"),
    ],
    "选题挖掘": [
        ("爆粉比", "还没有挖到选题",
         "在上面填一个你所在行业的关键词，找出粉丝不多但数据很好的视频 —— "
         "这类最值得学结构。", "开始挖掘", "_mine"),
        ("平台", "还没有挖到评论",
         "粘贴一条对标作品的链接，从用户的提问和吐槽里找选题 —— "
         "评论区里的原话，往往是最真实的需求。", "挖掘评论", "_mine_comments"),
    ],
    "关键词抓取": [
        (None, "还没有抓到视频",
         "在上面填一个或多个关键词（一行一个），点「开始抓取」，"
         "把这个词下数据最好的视频尽量抓全。", "开始抓取", "_run"),
    ],
    "文案仿写": [
        ("作者", "还没有提取到文案",
         "粘贴对标视频的链接，软件会下载视频并在本机把声音转成文字，"
         "连前 3 秒的钩子在第几秒都算出来 —— 视频不出本机。",
         "提取文案", "_extract_start"),
        ("版本", "还没有仿写结果",
         "载入一篇对标原文（不填就按体裁骨架直接原创），选好体裁和目标时长，"
         "点「开始仿写」出能拍的分镜稿。", "开始仿写", "_run"),
    ],
    "视频下载": [
        # ★ 2026-10-26 / 2026-11-01 再改：这里原来固定挂一颗「解析」指向 _resolve，
        #   但页面有「单条粘贴 / 批量导入 / 博主主页列表」三条进链接的路，切到批量
        #   或主页场景时那颗按钮仍然去调单条解析 —— 点了会解析一个空输入框，
        #   看着像坏了。所以按钮改成 _empty_action：只把光标送进链接输入框，
        #   **不替用户选哪条路**（空态可以没有按钮，但不能有一颗"点了没反应"的按钮）。
        # ★ 文案必须手动断行、且每行 ≤16 字，这是量出来的：
        #   EmptyHint 正文是「居中 + wordWrap + 限宽 460」的 QLabel，但实际
        #   可用宽度只有 220px 左右（居中布局 + 表格内边距吃掉），Qt 又按 460
        #   去算 sizeHint 高度 —— 结论是**它只会显示 2 行**，第 3 行直接裁掉。
        #   所以这里写成两行短句，每行都不触发折行，跟 sizeHint 对齐。
        #   （第一次写成 23 字/行，截图上就少了半句，看着像文字被吞了。）
        (None, "待下载列表是空的",
         "三条路任选一种加入链接。\n"
         "识别后勾选，再点「下载选中」。",
         "去粘贴链接", "_empty_action"),
    ],
    "短剧下载": [
        (None, "还没有解析结果",
         "在上方粘贴短剧分享链接（一行一条），点「开始解析」，\n"
         "解析成功后勾选，再点「下载选中」。",
         "填入示例", "_fill_demo"),
    ],
    # ★ 2026-12-07：短剧成片恢复上架，四张表各给一句「下一步点哪」。
    #   首列表头用来在多表页面里认出具体是哪张表（剧名 / # / 成片 / 段落）。
    "短剧成片": [
        ("剧名", "还没有剧集项目",
         "点「新增剧集」，选一个装着整部剧的文件夹。\n"
         "文件夹名就是剧名，集数会自动扫出来。",
         "新增剧集", "_new_project"),
        ("#", "还没有集数",
         "先在上面选中一部剧，集数会自动列在这里。\n"
         "换了素材就点「重新扫描」再读一遍。",
         "重新扫描", "_scan"),
        ("成片", "还没有成片",
         "分析完选中剧集后，点「生成成片并导出」，\n"
         "这里会列出每次导出的竖屏成片。",
         "生成成片并导出", "_export"),
        ("段落", "还没有分镜",
         "在上面粘贴剧本，点「开始生成分镜」。\n"
         "选中任意一段，下面会显示完整镜头与提示词。",
         "开始生成分镜", "_run_script"),
    ],
    "评论区截流": [
        (None, "还没有截流结果",
         "粘贴对标视频的链接，点「开始截流」，把评论区里想买、问价、求链接的人"
         "挖出来，导出给运营去跟进。", "开始截流", "_run"),
    ],
    "复盘监控": [
        (None, "还没有监控的账号",
         "粘贴对标账号的主页链接或 sec_uid，点「加入监控」；以后每次回到这一页"
         "刷新一次快照，慢慢就能看出他在涨还是在掉。", "加入监控", "_add"),
    ],
    # 直播监控：完整版已下线，但免费版仍在售，空态照旧要挂（否则免费版
    # 的历史回放表空着没有任何引导）。
    "直播监控": [
        ("文件名", "还没有录制的回放",
         "录完的直播会自动列在这里，双击就能用电脑默认播放器打开。"
         "也可以点右边按钮先看看文件都存在哪。", "打开保存目录", "_open_save_dir"),
        (None, "还没有监控目标",
         "粘贴抖音直播间链接，或先搜索博主再选中；添加后软件会立刻查一次"
         "是不是正在直播，在播就直接开始录。", "添加监控", "_add"),
    ],
    # ★ 2026-12-05：转文本页恢复上线后补挂空态（品牌门禁 G 会逐个在册页点名）。
    "音视频转文本": [
        (None, "还没有待转写的文件",
         "点「添加文件」选视频或音频，或直接把文件拖进窗口。\n"
         "第一次用先到「引擎与模型」装引擎和模型。",
         "添加文件", "_add_files"),
    ],
    # ★ 2026-12-06：公众号运营页恢复上线，四张结果表都要有各自的第一句引导。
    "公众号运营": [
        ("公众号", "还没有搜到公众号",
         "输入名称或关键词，点「搜索公众号」。", "填入示例看效果", "_fill_demo"),
        ("发布时间", "还没有拉到历史文章",
         "先填公众号 ID（gh_…）或微信号，再查历史文章。", "去搜公众号 →", "_goto_accounts"),
        ("评论者", "还没有选文章",
         "在历史文章里选一条，点「查互动数据 →」。", "去拉历史文章 →", "_goto_article"),
        ("类型", "还没有搜一搜选题",
         "输入关键词，按文章 / 视频号筛一遍。", "填入示例关键词", "_fill_search_demo"),
    ],
}


def _attach_empty_hints(page: QWidget, page_name: str,
                        goto=None) -> int:
    """给页面里的表格挂空态引导。返回实际挂载数量。

    ★ 为什么集中在这里，而不是改 14 个页面文件
      同样的四行代码复制 14 遍 = 14 处漂移；文案一旦和按钮对不上（比如按钮改名、
      流程改了），没有一个地方能一次性核出来。集中成一张表之后，自检只要跑一遍
      就能验证「每张表的回调是不是真的存在」。
    """
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QTableView

    rules = _EMPTY_HINTS.get(page_name)
    if not rules:
        return 0
    tables = list(page.findChildren(QTableView))
    mounted = 0
    for table in tables:
        model = table.model()
        first = ""
        if model is not None and model.columnCount() > 0:
            try:
                first = str(model.headerData(0, Qt.Orientation.Horizontal) or "")
            except Exception:                                # noqa: BLE001
                first = ""
        rule = next((r for r in rules if r[0] == first), None) or \
            next((r for r in rules if r[0] is None), None)
        if rule is None:
            continue
        _first, title, body, btn_text, cb = rule
        if callable(cb):
            handler = cb                                     # 跨页跳转移交给主窗口
        elif isinstance(cb, str) and cb.startswith("goto:"):
            target = cb.split(":", 1)[1].strip()
            handler = (lambda t=target: goto(t)) if goto else None
        else:
            handler = getattr(page, str(cb), None)
        hint = attach_empty_hint(table, title, body, btn_text, handler,
                                 icon_name=page_name)
        if hint is not None:
            mounted += 1
    return mounted


class MainWindow(FramelessWindowMixin, QMainWindow):
    def __init__(self, ctx: AppContext | None = None):
        super().__init__()
        # ★ 精装外壳：无边框自绘窗口内核。mixin 必须在 super().__init__() 后
        #   初始化；拖动/八向缩放/双击最大化/贴靠/Win11 圆角都藏在模块里。
        #   任何平台异常都静默降级（见 gui_qt/frameless.py 兜底纪律）。
        self.init_frameless()
        self.ctx = ctx or AppContext()
        # 让各页面能回调主窗口做跳转（工作台卡片、结果表「写同款文案」都靠它）
        self.ctx.main_window = self
        self.setWindowTitle(branding.APP_DISPLAY_NAME)
        # ★ 窗口尺寸边界（2026-11-18 客户反馈「右侧内容过多会拉长整个窗口」）：
        #   页面全都套了 QScrollArea（见 _scroll_wrap），内容再长也不会撑大窗口；
        #   真正缺的是窗口本身的上下限 —— 之前只有 app.py 里一句 resize，
        #   最大化/拖边缘就能把它拉到铺满整屏，长页面摊开后视觉上像「被内容撑大」。
        #   锁一个舒适区间：默认见 app.py 的 resize(1180,760)，这里只管边界。
        #   · 下限保证控件不被压到重叠（实测最小可读宽约 1080）；
        #   · 上限 1520×940 —— 大屏仍能放大看表格，但不会一根拉满 4K。
        #   注意用 setMinimum/MaximumSize 而非 setFixedSize：后者连最大化都禁掉，
        #   对需要看宽表的客户反而是倒退。
        self.setMinimumSize(1080, 680)
        self.setMaximumSize(1520, 940)
        # ★ 窗口自己接管初始焦点（2026-10-18）：TAB 顺序的第一站如果不是窗口，
        #   Qt 会把焦点交给第一个可聚焦子控件 —— 也就是侧栏第一项，于是客户
        #   一打开软件就看见一个焦点环，误以为"这项被选中了"。窗口拿住焦点，
        #   启动时整屏干净；按下 Tab 才依次进入控件（键盘可达性不受影响）。
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._focus_given = False
        # ★ 2026-11-30：构造期先按浅色把控件都建出来（页面里有大量
        #   mode="light" 的自绘组件），启动时由 app.py 调 set_theme("dark")
        #   统一翻一遍 —— 直接在这里写 "dark" 会得到「深色外壳 + 浅色页面」。
        self._theme_mode = "light"
        self._nav_buttons = []
        self._pages = {}        # 页面名 -> 真实页面对象（业务用）
        self._scrolls = {}      # 页面名 -> 承载该页面的滚动容器（放进 stack）
        self._stack = QStackedWidget()
        self._guide_btn = None
        self._login_bar = None      # 顶部「未登录」提示条（跳过登录后才显示）
        self._group_heads = {}      # 分组名 -> 可点击的分组标题按钮
        self._group_bodies = {}     # 分组名 -> 该组导航按钮列表（折叠时一起隐藏）
        # ★ 自己记的展开状态：不能读 head.isChecked()（详见 _is_expanded 注释）。
        #   2026-10-31 重建补回 —— 这一行丢失后，一点一级菜单就 AttributeError。
        self._expanded = {}         # 分组名 -> 当前是否展开
        # 点一级菜单时回到「这一组上次看的那一页」，而不是组内第一页
        # （2026-10-31 重建补回：这一行丢失后点一级菜单直接 AttributeError）
        self._last_in_group = {}    # 分组名 -> 组内上次停留的页面名
        # ★ 分组名 -> 组内页面列表（2026-10-31 重建补回：这一行丢失后，
        #   _on_root_clicked 读 self._group_items 直接 AttributeError，
        #   表现为「点一级菜单（开始/常用/分析/更多工具/设置）完全没反应」）
        self._group_items = {}
        self._group_of = {}         # 页面名 -> 所属分组（Ctrl+K 跳过去要展开用）
        self._cmd_palette = None
        # 独立窗口：页面名 -> SubWindow。同一页只弹一个，重复点「独立窗口」
        # 把已开的那个 raise 出来，避免把 widget 借给两个父控件而崩掉。
        self._popouts = {}
        # v3 外壳（标题栏 / 图标栏 / 二级列表 / 详情栏）
        self._title_bar = None
        self._rail = None
        self._sub = None
        self._sub_title = None
        self._inspector = None
        self._inspector_wanted = True
        self._current_name = ""
        # 四标签工作区外壳（tab_shell）；侧栏 nav 退为「全部功能」抽屉。
        self._workspace = None
        self._workspace_view = False     # 只有一个界面：侧栏导航 + 注册页栈
        self._drawer_visible = False
        # ★ 2026-11-29：详情栏「最近日志」只显示本次启动之后写的行。
        #   原来直接读 app.log 末尾，客户会看到几天前甚至上一版的旧 Traceback，
        #   以为软件一直在报错。这里记下启动时的文件大小当起点。
        self._log_start = self._log_size()
        self._build_ui()
        self._refresh_nav_icons()
        # ★ 后台常驻：× 关闭 = 隐藏到托盘，进程留在右下角。
        #   托盘不可用（离屏/无桌面/构造异常）一律静默降级，主窗口照常工作。
        self._tray = None
        try:
            self._tray = TrayManager(self, self.ctx, on_quit=self._quit_from_tray)
        except Exception:                                    # noqa: BLE001
            self._tray = None

    # ------------------------------------------------------------ 系统托盘
    def closeEvent(self, e):                                 # noqa: N802
        """右上角 × / 标题栏关闭 → 隐藏到托盘；托盘不可用才真退出。"""
        tray = getattr(self, "_tray", None)
        if tray is not None and tray.is_tray_supported():
            e.ignore()
            tray.hide_to_tray()
            return
        super().closeEvent(e)

    def _quit_from_tray(self):
        """托盘菜单「退出」：绕开 closeEvent，否则会被再次拦成隐藏。"""
        tray = getattr(self, "_tray", None)
        if tray is not None:
            try:
                tray.shutdown()
            except Exception:                                # noqa: BLE001
                pass
        QApplication.quit()

    @staticmethod
    def _log_size():
        """当前日志文件大小（拿不到就是 0，读日志时从 0 开始 = 退化为原行为）。"""
        try:
            from pathlib import Path
            from justoneapi_collector.logger import log_file_path
            p = Path(log_file_path())
            return p.stat().st_size if p.exists() else 0
        except Exception:                                    # noqa: BLE001
            return 0

    def _build_login_banner(self) -> QFrame:
        """顶部「未登录」常驻提示条（跳过强制登录后才出现）。

        未登录时抓取与解析都得走付费接口，额度消耗明显更快 —— 这条提示让
        客户随时能补登，而不是一路默默烧额度。
        """
        bar = QFrame()
        bar.setObjectName("LoginWarnBar")
        # 品牌柠檬浅底：顶部常驻条属于"轻量提醒"，用和引导条同一套语言，
        # 不再用外来的暖黄（#FEF3C7）—— 那是改版前唯一的黄，看着像另一套系统。
        bar.setStyleSheet("background:#F2FCD9;border-bottom:1px solid #DCF3A0;")
        h = QHBoxLayout(bar)
        h.setContentsMargins(16, 8, 16, 8)
        h.setSpacing(10)
        lab = QLabel("未登录抖音：作品抓取与视频解析会走付费接口，额度消耗更快")
        lab.setStyleSheet("color:#0B0E14;font-size:12px;")
        h.addWidget(lab)
        h.addStretch()
        btn = QPushButton("立即登录")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setStyleSheet(
            "color:#0B0E14;font-size:12px;font-weight:600;"
            "background:transparent;border:none;text-decoration:underline;")
        btn.clicked.connect(self._on_banner_login)
        h.addWidget(btn)
        bar.setVisible(False)
        return bar

    def show_login_warning(self, show: bool = True):
        """显示 / 隐藏顶部未登录提示条。"""
        if self._login_bar is not None:
            self._login_bar.setVisible(bool(show))

    def _on_banner_login(self):
        """提示条上的「立即登录」：当场拉起登录门，成功后自动隐藏。"""
        try:
            from gui_qt.login_gate import ensure_login, is_logged_in
            ensure_login(self, self.ctx, window=self, force=True)
            self.show_login_warning(not is_logged_in(self.ctx.settings))
        except Exception:                     # noqa: BLE001
            pass

    def _build_ui(self):
        t = tokens(self._theme_mode)
        root = QWidget()
        root.setObjectName("v3Root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setSpacing(0)
        outer.setContentsMargins(0, 0, 0, 0)
        self._login_bar = self._build_login_banner()
        outer.addWidget(self._login_bar)

        # ── v3 标题栏（40px）────────────────────────────────────────────
        # 系统边框保留（见 showEvent 的 apply_native_titlebar），这里只做内容区
        # 顶部那条：品牌 / 面包屑 / Ctrl+K 搜索 / 详情栏开关。
        self._title_bar = TitleBar(
            t, branding.APP_DISPLAY_NAME, f"v{branding.APP_VERSION}")
        self._title_bar.searchClicked.connect(self._open_palette)
        self._title_bar.inspectorToggled.connect(self._set_inspector_visible)
        # ★ 精装外壳：顶栏 = 拖动区 + 窗口三按钮。信号连到 mixin 原语，
        #   双击顶栏切换最大化；最大化态变化时回写按钮图标（单/双方块）。
        self.set_drag_widget(self._title_bar.drag_handle())
        self._title_bar.windowMinimizeRequested.connect(self.minimize_window)
        self._title_bar.windowMaximizeRequested.connect(self.toggle_maximize)
        self._title_bar.windowCloseRequested.connect(self.close_window)
        self._title_bar.titleDoubleClicked.connect(self.toggle_maximize)
        # ★ 2026-12-03：客户反馈「怎么还有两个不同的界面」——四标签控制台
        #   与侧栏导航同时存在。这里统一成**唯一**的侧栏导航界面（就是近几版
        #   一直在改的那套），不再提供「全部功能」抽屉切换入口。
        outer.addWidget(self._title_bar)

        h = QHBoxLayout()
        h.setSpacing(0)
        h.setContentsMargins(0, 0, 0, 0)

        # ── v3 导航（单栏，2026-11-30）────────────────────────────────
        # ★ 原来图标栏 + 二级列表是两栏：左边一组两个字的图标按钮，右边再列
        #   一列同名分组的功能。客户看到的是「两套导航并排」，1024 窗口下
        #   光导航就吃掉 250px，而且两块选中态互相打架。
        #   概念稿（以及客户说「布局清晰」的那版预览）都是**一栏分组列表**：
        #   分组名一行小灰字，下面是功能项。这里把图标栏收进代码（对象保留，
        #   切页同步逻辑不用改），只留一栏。
        self._rail = Rail(
            t, [(g, _RAIL_LABEL.get(g, g[:2])) for g, _ in NAV_GROUPS],
            current=NAV_GROUPS[0][0], with_settings=False, width=68)
        self._rail.changed.connect(self._on_rail_clicked)
        self._rail.setVisible(False)

        # ── 分组列表：品牌块 + 分组标题 + 组内功能（224px）─────────────
        nav = QFrame()
        nav.setObjectName("NavBar")
        nav.setFixedWidth(224)
        nv = QVBoxLayout(nav)
        nv.setContentsMargins(14, 18, 14, 14)
        nv.setSpacing(2)

        # 品牌块：34px 橙渐变圆角方块 + 名称 + 版本小字（设计稿 .brand）
        brand = QWidget()
        brand.setObjectName("NavBrandBlock")
        bl = QHBoxLayout(brand)
        bl.setContentsMargins(4, 0, 4, 12)
        bl.setSpacing(10)
        mark = QLabel((branding.APP_DISPLAY_NAME or "捕")[:1])
        mark.setObjectName("NavBrandMark")
        mark.setMinimumSize(34, 34)
        mark.setMaximumSize(34, 34)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setStyleSheet(
            "background: qlineargradient(x1:0, y1:0, x2:1, y2:1,"
            " stop:0 #FF6A3D, stop:0.6 #FF9A5A, stop:1 #FFCF6B);"
            "color:#1A0D06; border-radius:11px;"
            "font-size:16px; font-weight:700;")
        btxt = QVBoxLayout()
        btxt.setContentsMargins(0, 0, 0, 0)
        btxt.setSpacing(0)
        bname = QLabel(branding.APP_DISPLAY_NAME)
        bname.setObjectName("NavBrand")
        bsub = QLabel(f"v{branding.APP_VERSION}")
        bsub.setObjectName("NavBrandSub")
        btxt.addWidget(bname)
        btxt.addWidget(bsub)
        bl.addWidget(mark)
        bl.addLayout(btxt, 1)
        nv.addWidget(brand)

        # 当前分组名（图标栏点了哪一组，这里显示哪一组）
        # ★ 单栏之后分组标题自己就在列表里，这行标题会变成重复信息，隐藏。
        self._sub_title = QLabel(NAV_GROUPS[0][0])
        self._sub_title.setObjectName("NavGroupTitle")
        self._sub_title.setVisible(False)
        nv.addWidget(self._sub_title)

        # 每组一块：分组标题 + 组内功能，全部竖排在栏里（单栏导航）
        self._sub = QWidget()
        self._sub.setObjectName("v3Sub")
        self._sub_lay = QVBoxLayout(self._sub)
        self._sub_lay.setContentsMargins(0, 0, 0, 0)
        self._sub_lay.setSpacing(2)
        # 分组列表放进滚动区：设计稿里所有分组都摊开（一列看全），
        # 20 个页面在 760 高的窗口里一定超高 —— 让列表自己滚，
        # 而不是把每个条目压扁到看不清（旧行为）。
        from PySide6.QtWidgets import QScrollArea as _QSA
        nav_scroll = _QSA()
        nav_scroll.setObjectName("NavScroll")
        nav_scroll.setWidgetResizable(True)
        nav_scroll.setFrameShape(QFrame.Shape.NoFrame)
        nav_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        nav_scroll.setWidget(self._sub)
        nv.addWidget(nav_scroll, 1)

        first_name = None
        saved = self.ctx.settings.get(_NAV_STATE_KEY) or {}
        for group, items in NAV_GROUPS:
            collapsible = group not in _NAV_PINNED
            # body 必须是 QFrame：QWidget 没有 paintEvent，QSS 的边框不生效
            body = QFrame()
            body.setObjectName("NavGroupBody")
            body.setFrameShape(QFrame.Shape.NoFrame)
            bv = QVBoxLayout(body)
            bv.setContentsMargins(0, 0, 0, 0)
            bv.setSpacing(4)
            self._group_bodies[group] = []

            # ★ 分组标题就是这一栏里的小节名（11px 灰字），点它收起/展开组内功能
            gt = QPushButton(group)
            gt.setObjectName("NavRoot")
            gt.setParent(body)
            gt.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            gt.setIconSize(QSize(12, 12))
            gt.setText(group)
            gt.setCheckable(True)
            # 「开始」「设置」各只有一个入口，标题和条目同名 —— 只留条目
            gt.setVisible(group not in _NAV_PINNED)
            gt.clicked.connect(lambda _c=False, g=group: self._on_root_toggle(g))
            bv.addWidget(gt)
            self._group_heads[group] = gt

            for name in items:
                btn = QPushButton(name)
                btn.setObjectName("NavItem")
                btn.setCheckable(True)
                btn.setIconSize(QSize(18, 18))
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _checked=False, n=name: self._switch(n))
                bv.addWidget(btn)
                self._nav_buttons.append((name, btn))
                self._group_bodies[group].append(btn)
                # ★ 单个页面构造失败绝不能拖垮整个窗口（2026-10-19 客户报障）：
                #   以前这里是裸调用，某个页面抛一次异常，客户看到的就是
                #   「启动失败」红框，连设置页都进不去。现在退化成占位页，
                #   其余功能照常可用；traceback 同时写进日志。
                try:
                    page = _PAGE_CLASS[name](self.ctx)
                except Exception as exc:                        # noqa: BLE001
                    _log_page_fault(name, "打开", exc)
                    page = _fault_page(name, "打开页面")
                # 后处理同样可能抛异常（它们要在页面里翻控件），
                # 失败了顶多是这一页少了某项润色，不能让窗口起不来。
                try:
                    # 长选项下拉会顶宽整页（详见 _shrink_long_combos 注释）
                    _shrink_long_combos(page)
                    # 「一堆 100px」的表格会挂横向滚动条（详见 _tune_tables 注释）
                    _tune_tables(page)
                    # 空表格给「下一步点哪」的引导（详见 _EMPTY_HINTS 注释）
                    _attach_empty_hints(page, name, goto=self._switch)
                except Exception as exc:                        # noqa: BLE001
                    _log_page_fault(name, "界面润色", exc)
                self._pages[name] = page
                # 页面统一包进滚动容器：长页面（设置/转文本/选题挖掘…）
                # 内容高于窗口时滚动查看，不再被压缩到控件重叠。
                scroll = _scroll_wrap(page)
                self._scrolls[name] = scroll
                self._stack.addWidget(scroll)
                if first_name is None:
                    first_name = name

            # 组内按钮不需要均分整列高度：靠外层唯一一根 stretch 顶住即可
            self._sub_lay.addWidget(body)
            # 沿用上次的收纳状态（完整版默认收起「分析 / 更多工具」）；
            # 免费版每组只有唯一入口，必须常驻，不参与折叠。
            collapsed = False if group in _NAV_ALWAYS_OPEN else (
                bool(saved.get(group, group in _NAV_DEFAULT_COLLAPSED))
                if collapsible else False)
            self._set_group_collapsed(group, collapsed, persist=False)
            self._group_items[group] = list(items)
            for name in items:
                self._group_of[name] = group
                self._last_in_group.setdefault(group, name)

        self._sub_lay.addStretch(1)

        # 手风琴收敛：★ 2026-11-30 取消开机时"只留第一组展开"。
        # 设计稿的左栏是一整列分组 + 功能项（一眼看全），而开机只摊开第一组
        # 会让侧栏大半是空的、像加载失败。现在按上次保存的状态（默认只收起
        # 「分析 / 更多工具」）恢复；客户自己收起的分组仍然保持收起。
        nv.addStretch()
        # ★ 2026-12-04：去掉浅色主题 —— 客户反馈白底和这套深色视觉放一起违和。
        #   软件固定深色（app.py 启动 set_theme("dark")），侧栏不再有切换入口。
        #   _toggle_theme 仍保留给离屏自检 / 截图脚本使用。

        # 「使用教程」入口：打开快速上手对话框，与左侧页面导航平级
        self._guide_btn = QPushButton("使用教程")
        self._guide_btn.setObjectName("NavItem")
        self._guide_btn.setIconSize(QSize(18, 18))
        self._guide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._guide_btn.setToolTip("查看各功能的使用教程与操作步骤")
        self._guide_btn.clicked.connect(lambda: open_guide(self, None))
        nv.addWidget(self._guide_btn)

        # ★ 独立窗口（2026-11-18）：把当前页弹出去单独看，主窗口继续干活。
        #   页面内容多时不必主窗口拉到铺满屏 —— 弹出来自成一个可缩放窗口，
        #   关闭自动归位。全站通用，任何页面都能用。
        self._popout_btn = QPushButton("独立窗口打开本页")
        self._popout_btn.setObjectName("NavItem")
        self._popout_btn.setIconSize(QSize(18, 18))
        self._popout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._popout_btn.setToolTip(
            "把当前这一页弹到独立窗口，方便单独查看；\n"
            "关闭窗口后页面自动回到主界面")
        self._popout_btn.clicked.connect(lambda *_: self.popout_current())
        nv.addWidget(self._popout_btn)

        # ★ 一键导出日志（2026-11-15）：常驻侧栏底部，任何页面都能点。
        #   背景：出口原来只在「设置 → 系统档」里，客户遇到问题时（如
        #   TikTok 录制失败）根本找不到 —— 拿不到日志只能来回猜。
        self._log_export_btn = QPushButton("导出日志")
        self._log_export_btn.setObjectName("NavItem")
        self._log_export_btn.setIconSize(QSize(18, 18))
        self._log_export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._log_export_btn.setToolTip(
            "把最近的运行日志和环境信息打包成压缩包放到桌面，\n"
            "发给作者即可精准定位问题（遇到任何报错都建议先点这里）")
        self._log_export_btn.clicked.connect(
            lambda *_: self._export_logs())
        nv.addWidget(self._log_export_btn)

        # 版本号：大公司软件的侧栏底部都有这一行（Slack / Linear / Raycast）。
        # 它的作用是「客户报问题时能直接说出来」，顺带让界面看起来是正式版。
        try:
            from justoneapi_collector.branding import APP_VERSION
        except Exception:                                    # noqa: BLE001
            APP_VERSION = ""
        if APP_VERSION:
            ver = QLabel(f"v{APP_VERSION}")
            ver.setObjectName("Meta")
            ver.setStyleSheet("padding:10px 12px 2px;background:transparent;")
            ver.setToolTip("当前版本 · 反馈问题时请附上这个版本号")
            # 版本号已经写在品牌块里，这里不再重复显示（对象保留给排障定位）。
            ver.setVisible(False)
            self._ver_label = ver
            nv.addWidget(ver)

        # 栏底状态：设计稿 .rail-foot —— 分隔线 + 圆点状态 + 一行 mono 小字
        foot = QFrame()
        foot.setObjectName("NavFoot")
        fv = QVBoxLayout(foot)
        fv.setContentsMargins(10, 10, 10, 0)
        fv.setSpacing(2)
        foot_line = QFrame()
        foot_line.setObjectName("HSep")
        foot_line.setFixedHeight(1)
        fv.addWidget(foot_line)
        demo_mode = bool(getattr(self.ctx, "demo", False))
        dot_color = "#F3C453" if demo_mode else "#3DDC97"
        st = QLabel(
            f'<span style="color:{dot_color};">●</span> '
            f'{"演示模式" if demo_mode else "采集服务已连接"}')
        st.setObjectName("NavStatus")
        fv.addWidget(st)
        note = QLabel(f"v{APP_VERSION}" if APP_VERSION else "")
        note.setObjectName("NavNote")
        fv.addWidget(note)
        nv.addWidget(foot)

        # ── 侧栏降级为「全部功能」抽屉 ────────────────────────────────
        #   224px NavBar 与它承载的注册页栈整体保留（门禁钉死 _switch /
        #   _scrolls / popout_current 全部还靠它们），默认隐藏，由 GlobalBar
        #   的「全部功能」按钮唤出。四标签才是默认的内容区展示壳。
        nav.setVisible(False)
        self._nav_drawer = nav
        h.addWidget(nav)
        # ★ 顺序要害：self._stack 必须先于 workspace 加进布局。_smoke.py
        #   用 window.findChild(QStackedWidget) 取「第一个」栈并断言它有
        #   NAV_GROUPS 那么多项；workspace 内部的栈是它的孙节点，排后面。
        h.addWidget(self._stack, 1)
        self._stack.setVisible(False)

        # ── 单一界面：侧栏导航 + 注册页栈 ──────────────────────────────
        # ★ 2026-12-03：四标签控制台（ConsoleShell）整套下线，避免客户看到
        #   两套界面。业务能力全部由 page_registry 的注册页承载。
        self._workspace = None

        # ── 详情栏：设计稿里没有右栏，信息全部落到页面里 ──────────────
        #   对象置空（相关同步函数都有 None 守卫），布局里不再占 260px。
        self._inspector = None

        outer.addLayout(h, 1)
        # Ctrl+K 功能搜索：折叠分组之后，这是「按名字直达」的唯一出口
        install_shortcut(self, self._open_palette)
        self._apply_shell_qss()
        if first_name:
            self._switch(first_name)
        # _switch 会唤出抽屉视图（见 _switch 里的 _reveal_registered_page）；
        # 构建完成后再明确一次：只有侧栏导航这一套界面。
        self._set_view(workspace=False)

    # ------------------------------------------------------------ 四标签 / 抽屉
    def _set_view(self, workspace: bool):
        """在「四标签工作区」与「全部功能抽屉（原导航+注册页栈）」之间切换。"""
        self._workspace_view = bool(workspace)
        if self._nav_drawer is not None:
            self._nav_drawer.setVisible(not workspace)
        if self._stack is not None:
            self._stack.setVisible(not workspace)
        if self._workspace is not None:
            self._workspace.setVisible(workspace)
        # 预览 A 没有独立的 40px GlobalBar：控制台自己带顶栏（面包屑 + 在线点），
        # 因此默认界面把它收起；切到「全部功能」抽屉时再放出来（按钮在 Bar 上）。
        if self._title_bar is not None:
            self._title_bar.setVisible(not workspace)

    def _toggle_all_functions_drawer(self):
        """GlobalBar「全部功能」按钮：展开/收起抽屉侧栏。"""
        self._set_view(workspace=not self._workspace_view)

    def _reveal_registered_page(self):
        """切到在册页时露出抽屉侧栏：让 _switch 后的页面真能看见。"""
        if not self._workspace_view:
            return
        self._set_view(workspace=False)

    def _on_workspace_tab(self, key: str):
        """四标签切换：只更新面包屑与当前页名，页面内容由 WorkspaceTabs 自管。"""
        label = {
            "short_video": "短视频解析", "drama": "短剧工作台",
            "live": "直播录制监控", "transcribe": "本地转文本",
        }.get(key, key)
        self._current_name = label
        if self._title_bar is not None:
            self._title_bar.set_crumb(label)

    def switch_to(self, name: str):
        """切到指定页面（对外：工作台卡片与跨页跳转用）。页面不存在时忽略。

        「短剧成片 / 音视频转文本」这类只在四标签里、不在注册页栈里的页面
        走工作区；其余在册页始终走原 ``_switch``（门禁与跨页跳转都依赖它）。
        """
        if self._workspace is not None and name in (
                "短剧成片", "短剧解析", "音频转文本", "音视频转文本",
                "本地转文本", "转文本") \
                and self._workspace.switch_to(name):
            self._set_view(workspace=True)
            return
        self._switch(name)

    # ------------------------------------------------------------ 一键导出日志
    def _export_logs(self):
        """侧栏「导出日志」：打包诊断报告 + 最近日志到桌面（Worker 后台跑）。"""
        from gui_qt.widgets.log_export import export_logs
        export_logs(self, self.ctx, kind="日志",
                    success_note="作者微信见「设置 → 系统档 → 反馈与日志」。")

    def page(self, name: str):
        """取页面实例（跨页传参用，例如把爆款链接送到文案仿写页）。"""
        return self._pages.get(name)

    def showEvent(self, e):                                   # noqa: N802
        """首次显示时把焦点收回到窗口本身（见 __init__ 里的说明）。"""
        super().showEvent(e)
        self._update_inspector_visibility()
        if not self._focus_given:
            self._focus_given = True
            self.setFocus(Qt.FocusReason.OtherFocusReason)
        # ★ 系统标题栏跟随应用主题（2026-11-17）：必须在 show 之后，
        #   此时 winId() 才落地。首次显示同步一次，避免深色界面顶白条。
        from gui_qt.titlebar import apply_native_titlebar
        apply_native_titlebar(self, self._theme_mode)
        # ★ 精装外壳：Win11 Mica 云母背景必须在 show 之后施加（句柄已落地）。
        #   Win10（含客户机 19045）/ 非 Windows 在版本探测处即短路返回 False，
        #   不碰 DWM、不抛异常，宿主继续用现有深色 QSS 画布。
        from gui_qt.backdrop import apply_mica
        apply_mica(self, self._theme_mode)
        # 顶栏最大化按钮图标跟随窗口初始状态
        if self._title_bar is not None:
            self._title_bar.set_maximized(self.is_maximized())

    # ------------------------------------------------------------ 侧栏分组折叠
    def _refresh_group_icon(self, group: str):
        """刷新分组标题上的展开/收起箭头。

        ★ 为什么不用 QSS 的 ::indicator
          QPushButton 不支持 indicator 子控件（那是 QCheckBox / QTreeView 的），
          写了不报错但也不生效 —— 于是标题看着就是一行纯文字，没人知道能点。
          所以箭头用 group_caret_icon 画上去，顺带吃到当前主题色。
        """
        head = self._group_heads.get(group)
        if head is None or group in _NAV_PINNED:
            return
        # ★ 2026-11-30：设计稿的分组标题是一行纯小字（没有箭头 / 展开符）。
        #   折叠仍然可用（点标题就摊开），只是不再画那个 ▸ / ▾。
        from PySide6.QtGui import QIcon
        head.setIcon(QIcon())

    def _apply_group_collapsed(self, group: str, collapsed: bool):
        """实际显隐一组里的导航项，并记下展开状态（见 _is_expanded 注释）。"""
        self._expanded[group] = not collapsed
        for btn in self._group_bodies.get(group, []):
            btn.setVisible(not collapsed)
        self._refresh_group_icon(group)

    def _set_group_collapsed(self, group: str, collapsed: bool,
                             persist: bool = True):
        """收起 / 展开一组，可按需把状态写回配置。

        ★ 为什么要持久化
          折叠是客户自己整理出来的侧栏。每次启动都重置回默认，等于每天都把他
          摆好的东西推乱一次 —— 那还不如不做。

        ★ 为什么 persist 要能关（2026-10-17 踩过）
          程序跳转（Ctrl+K、工作台卡片、跨页「写同款文案」）也会走到这里。
          如果这些也写盘，客户访问过一次某组，这组就**再也收不回去了** ——
          用几天侧栏又变回全展开，折叠等于白做。
          所以：只有客户亲手点分组标题才 persist=True。
        """
        head = self._group_heads.get(group)
        if head is not None:
            # 用 blockSignals 截断「setChecked → toggled → 再调回来」的死循环
            head.blockSignals(True)
            head.setChecked(not collapsed)
            head.blockSignals(False)
        self._apply_group_collapsed(group, collapsed)
        if not collapsed:
            # 展开 = 这一组进前台：二级列表换页、图标栏选中同步
            self._show_group_panel(group)
        if not persist:
            return
        try:
            saved = dict(self.ctx.settings.get(_NAV_STATE_KEY) or {})
            saved[group] = bool(collapsed)
            self.ctx.settings[_NAV_STATE_KEY] = saved
            save = getattr(self.ctx, "save_settings", None)
            if callable(save):
                save()
        except Exception:                                    # noqa: BLE001
            pass

    # ------------------------------------------------------- 一级菜单（手风琴）
    def _collapsible_groups(self) -> list:
        """可折叠的一级菜单名（「开始」「设置」不参与 —— 见 _NAV_PINNED 注释）。"""
        # ★ 2026-11-24 P0：免费版只有「下载」「工具」「设置」三组、每组一个
        #   功能，折叠毫无价值；而启动时的手风琴会把同时摊开的两组压成一组，
        #   第二个真功能「直播监控」就这么被藏起来了。免费版一律常驻、
        #   不参与自动折叠；完整版逻辑原样保留。
        if branding.APP_IS_FREE:
            return []
        return [g for g, _items in NAV_GROUPS if g not in _NAV_PINNED]

    def _is_expanded(self, group: str) -> bool:
        """这一组当前是不是摊开的。

        ★ 必须读自己记的状态，不能读 head.isChecked()（2026-10-26 实测踩坑）
          QPushButton 是 checkable 时，click() **先翻转 checked、再发 clicked**。
          在 clicked 槽里问 isChecked()，拿到的永远是"翻完之后"的值 —— 于是
          「点一下展开」被自己判成「已经展开 → 收起」，表现就是**点一级菜单
          完全没反应**（第一次实测就是这么翻车的）。状态自己记一份，最稳。
        """
        if group in self._expanded:
            return bool(self._expanded[group])
        head = self._group_heads.get(group)
        return bool(head is not None and head.isChecked())

    def _collapse_others(self, keep: str | None):
        """手风琴：收起除 keep 外的所有一级组。

        ★ 为什么一定要 pass `keep=None` 的用法
          启动时调用一次，把「上次同时摊开的三组」压成一组 —— 否则这次改版
          对老客户等于没做（他一打开还是一长串）。此时不写盘：这是本次会话的
          临时整理，不能覆盖他亲手存下的侧栏状态。
        """
        if keep is None:
            keep = next((g for g in self._collapsible_groups()
                         if self._is_expanded(g)), None)
        for g in self._collapsible_groups():
            if g != keep and self._is_expanded(g):
                self._set_group_collapsed(g, True, persist=False)

    def _on_root_clicked(self, group: str):
        """一级入口被点：落到组内上次的功能。

        ★ v3 起一级入口由图标栏承担（见 _on_rail_clicked），这个方法保留为
          同一套语义的入口 —— 收起 / 展开不再靠点标题，而是「选哪一组」。
        """
        items = self._group_items.get(group) or []
        if not items:
            return
        target = self._last_in_group.get(group) or items[0]
        self._switch(target)

    def _on_root_toggle(self, group: str):
        """点分组标题：收起 / 展开这一组（单栏导航里的手风琴）。

        「开始」「设置」不参与折叠：各自只有一个入口，点标题等于「进那一页」。
        """
        if group in _NAV_PINNED:
            self._on_root_clicked(group)
            return
        if self._is_expanded(group):
            self._set_group_collapsed(group, True, persist=True)
        else:
            self._collapse_others(group)
            self._set_group_collapsed(group, False, persist=True)

    def _on_rail_clicked(self, group: str):
        """图标栏选组：直接落到这一组上次看的那一页。"""
        self._on_root_clicked(group)

    def _show_group_panel(self, group: str):
        """把二级列表切到某一组，并同步图标栏选中态与组名标题。"""
        if not group:
            return
        groups = [g for g, _ in NAV_GROUPS]
        # ★ 单栏导航后列表不再分页（所有分组竖排），setCurrentIndex 不再适用。
        if self._sub is not None and group in groups and hasattr(self._sub, "setCurrentIndex"):
            self._sub.setCurrentIndex(groups.index(group))
        if self._sub_title is not None:
            self._sub_title.setText(group)
        if self._rail is not None:
            self._rail.set_current(group)

    def _ensure_group_expanded(self, name: str):
        """跳到某个页面时，把它所在的组切到前台。

        ★ 不这么做就会出现最难受的一种 bug：从 Ctrl+K 跳到一个收起的组里的
          页面，内容区已经换了，但侧栏里看不到这个页面被选中 —— 客户会以为
          点错了。
        """
        group = self._group_of.get(name)
        if not group:
            return
        # ★ 2026-11-30：不再「一切页就把别的组压平」。
        #   设计稿的左栏是一整列常驻列表，客户跳页时侧栏不该突然缩水；
        #   这里只保证目标组是展开的（客户亲手收起的分组仍然保持收起）。
        # persist=False：只是「让客户看见他跳到了哪」，不代表他改了侧栏布局
        self._set_group_collapsed(group, False, persist=False)

    def _open_palette(self):
        """唤起 Ctrl+K 功能搜索。"""
        from PySide6.QtWidgets import QApplication

        from gui_qt.widgets.command_palette import CommandPalette, build_commands

        def pick(text: str):
            if text == "使用教程":
                open_guide(self, None)
                return
            self._switch(text)

        app = QApplication.instance()
        mode = (app.property("theme_mode") or "light") if app else "light"
        palette = CommandPalette(self, build_commands(NAV_GROUPS), pick)
        self._cmd_palette = palette
        palette.exec_at(self)

    def _mark_active_root(self, group: str | None):
        """把当前所在的一级入口标成「你在这里」——图标栏选中 + 组名标题。"""
        if group:
            self._show_group_panel(group)

    # ------------------------------------------------------------ v3 外壳
    def _apply_shell_qss(self):
        """把 v3 组件自己的样式表重套一遍（主题切换后必须调用）。

        ★ 只套在标题栏 / 图标栏 / 详情栏三个子树上，不套 root：
          build_qss 里有 QWidget{color;font-size} 通配，套到 root 会顺着
          级联压掉各页面自己的字号与配色（改版前踩过同样的坑）。
        """
        t = tokens(self._theme_mode)
        qss = build_qss(t)
        for w in (self._title_bar, self._rail, self._inspector):
            if w is not None:
                w.setStyleSheet(qss)
        if self._title_bar is not None:
            self._title_bar.apply_theme(t)
        if self._inspector is not None:
            self._inspector.apply_theme(t)
            self._sync_inspector(self._current_name)

    def _sync_inspector(self, name: str):
        """把当前页的真实信息推给详情栏（不造任何假指标）。"""
        self._current_name = name
        group = self._group_of.get(name, "")
        if self._title_bar is not None:
            self._title_bar.set_crumb(f"{group} / {name}" if group else name)
        if self._inspector is None:
            return
        rows = [
            ("分组", group or "-"),
            ("版本", f"v{branding.APP_VERSION}"),
            ("主题", "深色" if self._theme_mode == "dark" else "浅色"),
        ]
        self._inspector.set_context(name, rows, self._log_tail())

    def _log_tail(self, lines: int = 8) -> str:
        """读「本次启动之后」的日志尾部（只读尾部 4KB，不整读大文件）。

        ★ 2026-11-29：从启动时记下的字节位置开始读。旧实现读的是文件最后
          8 行，客户一打开软件就能看到上一版留下的 Traceback，误以为当前
          版本一直在崩。这次还没写日志就明确说「本次启动还没有日志」。
        """
        try:
            from pathlib import Path
            from justoneapi_collector.logger import log_file_path
            p = Path(log_file_path())
            if not p.exists():
                return "（还没有日志）"
            start = int(getattr(self, "_log_start", 0) or 0)
            with p.open("rb") as fh:
                fh.seek(0, 2)
                size = fh.tell()
                if start > size:                 # 日志轮转/被清空过 → 退回读末尾
                    start = 0
                fh.seek(max(start, size - 4096))
                text = fh.read().decode("utf-8", "replace")
            kept = [ln for ln in text.splitlines() if ln.strip()]
            if not kept and start:
                return "（本次启动还没有日志）"
            return "\n".join(kept[-lines:]) or "（日志为空）"
        except Exception:                                    # noqa: BLE001
            return "（日志不可读）"

    def _on_inspector_action(self, action: str):
        if action == "log":
            self._export_logs()
        elif action == "guide":
            open_guide(self, None)

    def _set_inspector_visible(self, on: bool):
        """标题栏「详情栏」开关：记住意愿，再由窗口宽度决定实际显隐。"""
        self._inspector_wanted = bool(on)
        self._update_inspector_visibility()

    def _update_inspector_visibility(self):
        if self._inspector is None:
            return
        # 页面最小宽度最大的一页（文案仿写）要 901px：图标栏 68 + 二级列表
        # 184 + 详情栏 260 = 512，所以窗口到 1424 宽才敢常驻详情栏；
        # 窄窗口自动收起，标题栏的「详情栏」按钮随时能叫回来。
        show = self._inspector_wanted and self.width() >= 1424
        if self._inspector.isVisible() != show:
            self._inspector.setVisible(show)
        if self._title_bar is not None:
            self._title_bar.set_inspector_checked(show)

    def resizeEvent(self, e):                                 # noqa: N802
        super().resizeEvent(e)
        self._update_inspector_visibility()

    def changeEvent(self, e):                                 # noqa: N802
        """窗口状态变化（系统最大化 / Aero Snap 还原）时同步顶栏按钮图标。"""
        super().changeEvent(e)
        try:
            if e.type() == QEvent.Type.WindowStateChange and self._title_bar is not None:
                self._title_bar.set_maximized(self.is_maximized())
        except Exception:                                      # noqa: BLE001
            pass

    # ------------------------------------------------------------ 独立窗口
    def popout_current(self):
        """把当前页弹到独立窗口；关闭自动归还主界面。

        ★ 为什么这样做（2026-11-18 客户「内容多拉长窗口」）：
          页面本身在 QScrollArea 里不会被内容撑大，但客户想要「把这一页
          抽出来单独盯、主窗口继续干别的」。做法是**借**出页面 widget 给
          独立窗口（同一时刻一个 QWidget 只能有一个父控件），关闭时再还回
          原滚动容器 —— 页面对象、Worker、状态全部保留，不重建。
        """
        cur = self._stack.currentWidget()
        if cur is None:
            return
        # 反查当前页名（stack 里放的是 QScrollArea，名字映射在 _scrolls）
        name = None
        for n, scroll in self._scrolls.items():
            if scroll is cur:
                name = n
                break
        if not name:
            return
        # 已弹出 → 激活已有窗口，不重复借出
        existing = self._popouts.get(name)
        if existing is not None and existing.isVisible():
            existing.raise_()
            existing.activateWindow()
            return
        page_widget = cur.widget()
        if page_widget is None:
            return

        scroll_ref = cur  # 关闭时还回这里

        def _on_closed(win, name=name):
            w = win.take_content()
            if w is not None:
                scroll_ref.setWidget(w)
                w.setGraphicsEffect(None)
                w.setVisible(True)
            self._popouts.pop(name, None)

        try:
            sub = SubWindow(f"{name} · 独立窗口", parent=self,
                            on_closed=_on_closed)
            cur.takeWidget()                 # 从滚动容器摘下（不销毁）
            sub.set_content(page_widget)
            self._popouts[name] = sub
            sub.show()
            self.statusBar().showMessage(
                f"已把「{name}」弹到独立窗口，关闭后自动回到主界面", 4000) \
                if hasattr(self, "statusBar") else None
        except Exception as exc:             # noqa: BLE001
            # 弹出失败必须把 widget 还回去，否则主界面这块永久空白
            try:
                cur.setWidget(page_widget)
            except Exception:                # noqa: BLE001
                pass
            import traceback
            traceback.print_exc()

    def _switch(self, name):
        # ★ 短剧生成：点「短剧成片」弹出独立短剧工作台窗口，主窗口保持原页不动。
        #   工作台包由独立模块提供；落地前用函数体内 import + ImportError 降级
        #   到原切页逻辑，保证单测与门禁在模块落地前不崩，落地后自动生效。
        #   hiddenimports 防裁登记见 page_registry.py 该页的 spec_extra。
        if name == "短剧成片":
            try:
                from gui_qt.drama_studio import open_drama_studio
            except ImportError:
                pass
            else:
                open_drama_studio(self)
                return
        # 切到在册页时露出抽屉侧栏（_build_ui 结束时再显式回到四标签视图）。
        # 门禁 _validate_window_sizing 直接调 _switch("工作台") 后取
        # _stack.currentWidget()，这条调用链必须原样可用。
        self._reveal_registered_page()
        # 若目标页此刻正被借到独立窗口里，先关闭它把 widget 还回来，
        # 否则主界面这一格会是空白（widget 同时只能有一个父控件）。
        popped = self._popouts.get(name)
        if popped is not None:
            try:
                popped.close()
            except Exception:                                # noqa: BLE001
                pass
        self._ensure_group_expanded(name)
        group = self._group_of.get(name)
        if group:
            self._last_in_group[group] = name
        self._mark_active_root(group)
        for n, btn in self._nav_buttons:
            btn.setChecked(n == name)
        self._refresh_nav_icons()
        page = self._pages.get(name)
        if name in self._scrolls:
            scroll = self._scrolls[name]
            # 防御：若上一轮 fade_in 动画异常未结束，可能把页面留在透明态
            # （看起来像"切了但空白"，用户会误判为跳转失效）。切页前强制清掉
            # 残留的透明度效果并复位可见性，保证目标页一定显示出来。
            try:
                w = scroll.widget()
                if w is not None:
                    w.setGraphicsEffect(None)
                    w.setVisible(True)
                scroll.setVisible(True)
            except Exception:  # noqa: BLE001
                pass
            self._stack.setCurrentWidget(scroll)
            # 切页淡入：硬切会让"点了导航"和"内容换了"之间没有因果感。
            # 只淡化内容页，不碰 QScrollArea 本身（滚动条跟着变透明会闪）。
            # 入场：有编排清单的页面（目前是工作台）按阅读顺序依次浮现，
            # 其它页面退回整页淡入。依据见 home_page.entrance_order() 的注释。
            order = None
            if page is not None and hasattr(page, "entrance_order"):
                try:
                    order = page.entrance_order()
                except Exception:                            # noqa: BLE001
                    order = None
            if order:
                stagger(order)
            else:
                fade_in(scroll.widget() or scroll)
            # 字距 / 等宽数字是逐控件的字体属性，新页面第一次显示时要补一遍
            # （否则只有切过一次主题的页面才有"紧排"，看起来两套风格）
            try:
                from gui_qt.theme import apply_tracking
                apply_tracking(scroll.widget(), self._theme_mode)
            except Exception:                                # noqa: BLE001
                pass
        # 离开工作台再回来，额度/授权可能已经变过，顺手刷新一次
        if page is not None and hasattr(page, "refresh"):
            try:
                page.refresh()
            except Exception as exc:                            # noqa: BLE001
                # ★ 不能只是 pass：静默吞掉意味着客户看到的是"数字不动了"，
                #   而我们这边什么线索都没有。写进日志，客户把日志发过来
                #   就能直接看到是哪一页、哪一行、什么异常。
                _log_page_fault(name, "刷新数据", exc)
        # 详情栏 / 面包屑跟着当前页走（只推真实信息）
        self._sync_inspector(name)

    def _refresh_nav_icons(self):
        """按当前主题色与选中态刷新所有导航图标 + 主题切换按钮图标。

        ★ v3 起选中态背景是浅柠檬（QSS NavItem:checked），图标用与文字同色
          的深/浅墨色即可；老版的「反白图标」是为实心靛蓝底准备的，放在
          浅底上会变成白底白字。
        """
        normal = nav_text_color(self._theme_mode)
        accent = accent_color(self._theme_mode)
        for n, btn in self._nav_buttons:
            active = btn.isChecked()
            btn.setIcon(nav_icon(n, normal))
        # 图标栏：用组内第一个功能的图标代表这一组，主题切换后一起重画
        if self._rail is not None:
            for g, rb in self._rail.buttons().items():
                first = (self._group_items.get(g) or [None])[0]
                if first:
                    rb.setIcon(nav_icon(first, normal))
        # 品牌名与 logo 也跟主题色走（浅色墨 / 深色柠檬）——
        # 改版前这里写死 #6366F1，切主题后紫标孤零零留在左上一整个版本。
        if getattr(self, "_logo_label", None) is not None:
            self._logo_label.setStyleSheet(
                f"font-size:16px;font-weight:700;color:{accent};"
                f"padding:2px 4px 10px;letter-spacing:1px;")
        if getattr(self, "_logo_icon", None) is not None:
            self._logo_icon.setPixmap(logo_icon(accent).pixmap(QSize(20, 20)))
        if self._guide_btn is not None:
            # 问号圈图标：与导航文字同色，保持低调
            self._guide_btn.setIcon(help_icon(normal))
        # 「导出日志」：与教程按钮同色，主题切换后必须跟着重画（否则深色下
        # 会留一枚浅色描边图标，和旁边两个不一样）
        if getattr(self, "_log_export_btn", None) is not None:
            try:
                from gui_qt.icons import export_icon
                self._log_export_btn.setIcon(export_icon(normal))
            except Exception:                                # noqa: BLE001
                pass
        # 分组的展开/收起箭头也是画上去的，同样漏了就会留在旧主题色
        for _g in self._group_heads:
            self._refresh_group_icon(_g)

    def set_theme(self, mode: str):
        """对外指定主题（启动时用）。与当前一致则什么都不做。

        ★ 为什么不在构造期直接写 self._theme_mode = "dark"：
          页面里大量自绘组件（指标条、分段页签、图表）构造时写死 mode="light"，
          只在主题切换流程里才会被 apply_theme 重刷。启动时统一翻一遍，
          才能保证「外壳深色 + 页面也是深色」，不会出现半深半浅。
        """
        if mode not in ("light", "dark") or mode == self._theme_mode:
            return
        self._toggle_theme()

    def _toggle_theme(self):
        self._theme_mode = "dark" if self._theme_mode == "light" else "light"
        # 系统标题栏跟着变（QSS 管不到它，必须单独调 DWM）。
        from gui_qt.titlebar import apply_native_titlebar
        apply_native_titlebar(self, self._theme_mode)
        # ★ 精装外壳主题联动：Win11 Mica + 圆角/深色边框跟随主题。
        #   两者都是静默降级，Win10 返回 False 不影响现有 QSS 主题切换。
        from gui_qt.backdrop import on_theme_changed
        on_theme_changed(self, self._theme_mode)
        self.apply_frameless_theme(self._theme_mode)
        app = QApplication.instance()
        if app is not None:
            from gui_qt.theme import apply_theme, restyle_tree
            apply_theme(app, self._theme_mode)
            # 页面里 130 多处内联色值是浅色时写死的（内联优先级高于 QSS），
            # 不置换的话深色下标题会变成黑底黑字。先粗粒度置换，
            # 后面 _refresh_guide_banners 里各页面的 apply_theme 会用 palette 精修。
            restyle_tree(self, self._theme_mode)
        self._refresh_nav_icons()
        # v3 外壳（标题栏 / 图标栏 / 详情栏）的样式表是自己按 token 生成的，
        # app 级 QSS 重套不到它，必须单独再来一遍，否则深色下壳还是浅色。
        self._apply_shell_qss()
        # 四标签条 / 工作区内已构造的页面自绘组件也跟着换色
        if self._workspace is not None:
            self._workspace.apply_theme(self._theme_mode)
        self._refresh_guide_banners()
        # ★ 字距 / 等宽数字必须最后补：QSS 每次重套都会把字体重置回默认字距，
        #   它又没有 letter-spacing 属性，只能在样式全部落定之后走 QFont。
        from gui_qt.theme import apply_tracking
        apply_tracking(self, self._theme_mode)

    def _refresh_guide_banners(self):
        """主题切换后刷新所有页面里「按主题自绘/自设样式」的组件。

        别看这个名字只提了引导条 —— 它是目前唯一一处"遍历所有页面 + 页面内
        组件"的钩子，所以凡是**自己持有内联样式、不靠 QSS 伪状态**的组件都要
        挂进来。目前三处：
          · GuideBanner：图标色
          · StatusLine：状态行的四档语义色（idle/ok/warn/error）
          · EmptyHint：空态引导层的图标色
        颜色写死在内联样式里的组件，切主题时不会自动变 —— 漏一个就是深色主题
        下某处还是浅色底。
        """
        from gui_qt.pages._base import StatusLine

        for page in self._pages.values():
            for banner in page.findChildren(GuideBanner):
                banner.apply_theme(self._theme_mode)
            for line in page.findChildren(StatusLine):
                line.apply_theme(self._theme_mode)
            refresh_empty_hints(page, self._theme_mode)
            # ★ 自绘交互组件（刻度尺 / 展开面板 / 节点轴 / 标签 / 数据板）同样
            #   不读 QSS，谁都不会自己变。在这里统一扫一遍，省得以后每加一个
            #   页面又忘了转发 —— 漏掉的表现是"深色下突然冒出一块浅色"。
            from gui_qt.widgets import kit
            for cls in (kit.RulerSlider, kit.DisclosurePanel, kit.NodeTimeline,
                        kit.MetricBoard, kit.ChoiceFlow, kit.StepDots,
                        kit.ChoiceChips, kit.Segmented, kit.IconToggle):
                for w in page.findChildren(cls):
                    try:
                        w.apply_theme(self._theme_mode)
                    except Exception:                        # noqa: BLE001
                        pass
            # 工作台的自绘组件（指标卡 / 卡片 / 额度条）也要跟着换色
            apply = getattr(page, "apply_theme", None)
            if callable(apply):
                try:
                    apply(self._theme_mode)
                except Exception:                            # noqa: BLE001
                    pass
