"""页面注册表：软件里所有页面的唯一真相源。

★ 新增/下线页面只改这个文件，然后跑一条命令同步所有清单：

    C:/Python310/python.exe tools/gen_pages.py

  生成器会把下面这些数据渲染到各自文件的「标记块」里：
    · gui_qt/main_window.py  → 页面类 import / NAV_GROUPS / FREE_NAV_GROUPS / _PAGE_CLASS
    · gui_qt/icons.py        → _NAV_INNER
    · gui_qt/widgets/guide.py→ GUIDE_ORDER
    · gui_qt/widgets/command_palette.py → _ALIASES
    · gui_qt/pages/home_page.py → QUICK_ACTIONS / MORE_TOOLS / MAIN_FLOW
    · justoneapi_collector.spec → hiddenimports 的页面区块
    · tools/_validate_feature_sync.py → PAGE_FEATURE / NAV_NO_FEATURE
    · tools/_validate_ux.py  → EXPECTED

  随后跑 `python tools/_validate_page_registry.py` —— 它会核对所有清单与注册表
  一致；漏同步、手改生成块、别名不足 3 个、功能位没登记，全部当场报错。
  发版链 release_all.py 已挂上这道门禁，漂移的清单无法上线。

为什么不直接从注册表 import、让清单运行时派生？
  因为 6 个老门禁是用 AST / 字符串切源码字面量来读 NAV_GROUPS、_PAGE_CLASS
  这些清单的（改一行会让它们全部失效）。保留字面量、由生成器维护，是唯一
  既能「一处定义」又不破坏现有门禁的做法。

字段说明见 PageSpec。此模块是纯数据、零 Qt 依赖，门禁可直接 import。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PageSpec:
    """一页的全部注册属性。新增页面时照着相邻条目填一行即可。"""

    name: str
    """页面中文名，同时是导航/教程/别名/空态清单的键，全局唯一。"""

    cls: str
    """页面类名，如 XhsNotesPage；必须能从 module 里 import。"""

    module: str
    """页面模块文件名（不含 gui_qt.pages. 前缀），如 xhs_notes_page。"""

    group: str
    """完整版导航分组：开始 / 常用 / 分析 / 更多工具 / 设置。"""

    feature: str | None
    """功能位 key（对应 licensing.FEATURES）；None = 不计费入口页。"""

    aliases: tuple[str, ...]
    """Ctrl+K 搜索别名，至少 3 个，第一个通常是拼音首字母。"""

    free_group: str | None = None
    """免费版导航分组；None = 免费版不出现该页。"""

    icon: str | None = None
    """导航图标的 SVG inner 路径；None = 不登记，回退到设置图标。"""

    icon_note: str = ""
    """图标语义注释（渲染到 _NAV_INNER 对应条目的上方）。"""

    quick: tuple[str, str] | None = None
    """首页「常用功能」卡片：(一句话说明, 角标)。None = 不上首页。"""

    guide_no: int = 0
    """使用教程顺序号；0 = 不进教程。有条目请给正整数。"""

    quick_no: int = 0
    """首页「常用功能」卡片顺序号；0 = 不上首页（与 quick 文案配套）。"""

    more_no: int = 0
    """首页「其它工具」顺序号；0 = 不进。"""

    ux_no: int = 0
    """UX 门禁 EXPECTED 顺序号；0 = 不进（工作台/短剧解析历史上不进）。"""

    note: str = ""
    """渲染到 NAV_GROUPS 该行上方的注释（解释排序/上下游关系）。"""

    spec_extra: tuple[str, ...] = ()
    """该页附带的、函数体内 import 需防裁的模块（如 drama_api）。"""


PAGES: tuple[PageSpec, ...] = (
    PageSpec(
        name="工作台", cls="HomePage", module="home_page",
        group="开始", feature=None,
        aliases=("gzt", "首页", "home", "总览", "额度", "授权", "概览", "看板"),
        icon='<rect x="3.5" y="3.5" width="7" height="7" rx="1.6"/>'
             '<rect x="13.5" y="3.5" width="7" height="7" rx="1.6"/>'
             '<rect x="3.5" y="13.5" width="7" height="7" rx="1.6"/>'
             '<rect x="13.5" y="13.5" width="7" height="7" rx="1.6"/>',
        icon_note="四格仪表盘（总览 / 首页）",
        guide_no=1, quick_no=0, more_no=0, ux_no=0,
    ),
    PageSpec(
        name="文案仿写", cls="ScriptPage", module="script_page",
        group="常用", feature="script",
        aliases=("wafx", "文案", "仿写", "改写", "脚本", "分镜", "提词",
                 "ai写作", "伪原创", "口播稿", "标题"),
        icon='<path d="M14 3l6 6-9.5 9.5H5v-5.5z"/><path d="M13 4l6 6"/>'
             '<path d="M5 20h14"/>',
        quick=("粘链接扒文案，直接出分镜", "最常用"),
        icon_note="纸笔（拆结构后重写一版）",
        guide_no=4, quick_no=3, more_no=0, ux_no=8,
    ),
    PageSpec(
        name="视频下载", cls="VideoDownloadPage", module="video_download_page",
        group="素材", feature="download",
        aliases=("spxz", "下载", "视频", "去水印", "保存", "素材", "搬运"),
        free_group="下载",
        icon='<rect x="3" y="5" width="13" height="14" rx="2"/>'
             '<path d="M16 9l5-3v12l-5-3z"/>',
        quick=("批量下无水印素材", ""),
        icon_note="显示器 + 播放三角",
        guide_no=5, quick_no=4, more_no=0, ux_no=2,
    ),
    PageSpec(
        name="视频号解析", cls="WechatChannelsPage", module="wechat_channels_page",
        group="素材", feature=None,
        aliases=("sphjx", "视频号", "微信视频号", "weixin", "channels",
                 "sph", "视频号链接", "解析视频号"),
        icon='<path d="M21 11.5a8 8 0 01-8 8 8.7 8.7 0 01-3-.6L4 21l1.3-4.2A8 8 0 1121 11.5z"/>'
             '<path d="M10 8.5l4 3-4 3z"/>',
        quick=("视频号链接转作者和直链", ""),
        icon_note="对话气泡 + 播放三角（微信生态里的短视频）",
        guide_no=6, quick_no=5, more_no=0, ux_no=4,
    ),
    PageSpec(
        name="短剧下载", cls="DramaDownloadPage", module="drama_download_page",
        group="素材", feature=None,
        aliases=("djxz", "短剧", "短剧下载", "红果", "红果短剧", "番茄短剧",
                 "下载短剧", "短剧链接"),
        icon='<rect x="4" y="3" width="16" height="18" rx="2"/>'
             '<path d="M8 8h8"/><path d="M8 12h8"/>'
             '<path d="M10.5 15.5l4 2.5-4 2.5z"/>',
        icon_note="竖屏手机 + 剧集列表 + 播放三角（短剧下载）",
        guide_no=8, quick_no=0, more_no=0, ux_no=0,
        note="短剧链接 → 直链 → 本地 mp4；只做下载，不做热榜 / 凭证 / 二创。",
    ),
    # ★ 2026-12-07：客户要求「逆向借鉴晨星 AIGC 工作台，把 AI 短剧能力同步
    #   到我们的工具」。落点选了本页，首期把「剧本 → 分镜」做成不依赖剪辑
    #   组件的纯文本链路（纠错 / 洗稿 / 产品替换 / 拉片 / 资产卡 / 英文视频
    #   提示词），同时保留原有「剧集 → 成片」两档。feature=drama 的历史授权位
    #   一直留在 licensing.FEATURES 里，老授权码照样生效。
    PageSpec(
        name="短剧成片", cls="DramaPage", module="drama_page",
        group="常用", feature="drama",
        aliases=("djcp", "短剧", "成片", "剪辑", "切片", "混剪", "竖屏",
                 "自动剪辑", "剧集", "短剧分镜", "剧本分镜"),
        icon='<rect x="3" y="4" width="18" height="16" rx="2"/>'
             '<path d="M3 9h18"/><path d="M8 4v5"/><path d="M16 4v5"/>'
             '<path d="M10 13l5 3-5 3z"/>',
        icon_note="场记板 + 播放三角（剧本到成片）",
        quick=("短剧生成：剧本分镜到成片", "新"),
        spec_extra=("justoneapi_collector.drama_bridge",
                    "justoneapi_collector.drama_bundle",
                    "justoneapi_collector.drama_script",
                    "gui_qt.drama_studio"),
        guide_no=9, quick_no=1, more_no=0, ux_no=0,
        note="剧本 → 分镜（纯文本，不用下组件）与剧集 → 成片（需下载剪辑组件）"
             "共用这一页；按客户要求的「AI 短剧」落点。",
    ),
    PageSpec(
        name="评论区截流", cls="CommentPage", module="comment_page",
        group="运营", feature="comment",
        aliases=("plqjl", "评论", "截流", "挖客户", "意向", "问价", "私信",
                 "求链接", "评论区", "留资"),
        icon='<path d="M21 12a8 8 0 01-8 8H8l-5 3 1.2-4.2A8 8 0 1121 12z"/>'
             '<circle cx="10" cy="11" r="1.6"/><path d="M7.2 15.4a3.4 3.4 0 005.6 0"/>',
        quick=("从评论区找意向客户", ""),
        spec_extra=("justoneapi_collector.comment_mining",),
        icon_note="对话气泡 + 里面的小人（挖意向客户）",
        guide_no=7, quick_no=6, more_no=0, ux_no=5,
    ),
    # ★ 直播监控：客户明确说「最关键的直播监控录制」不能没有 ⇒ v1.32.1
    #   恢复进完整版导航（运营组）。免费版仍在「工具」组，两种版本都能用；
    #   live 是 FREE_FEATURES，任何授权档都放行。
    PageSpec(
        name="直播监控", cls="LivePage", module="live_page",
        group="运营", feature="live",
        aliases=("zbjk", "直播", "录屏", "录制", "直播间", "挂机", "录直播"),
        free_group="工具",
        icon='<circle cx="12" cy="12" r="2.5"/><path d="M7 7a7 7 0 000 10"/>'
             '<path d="M17 7a7 7 0 010 10"/><path d="M4 4a11 11 0 000 16"/>'
             '<path d="M20 4a11 11 0 010 16"/>',
        icon_note="电台波纹",
        guide_no=0, quick_no=0, more_no=0, ux_no=0,
    ),
    # ★ 2026-12-05：客户反馈「软件里没有文本转录了」。页面本身一直在
    #   （transcribe_page.py，本地 whisper.cpp，纯离线），只是 v1.31.0 收敛
    #   功能时从注册表里摘掉了，于是侧栏没有入口 —— 现在按原样恢复进「常用」。
    #   transcribe 功能位一直留在 licensing.FEATURES 里，老授权码照样生效。
    PageSpec(
        name="音视频转文本", cls="TranscribePage", module="transcribe_page",
        group="常用", feature="transcribe",
        aliases=("yspzwb", "文本转录", "转录", "转文字", "语音转文字", "字幕",
                 "口播稿转文字", "whisper"),
        icon='<path d="M4 10v4"/><path d="M8 6v12"/><path d="M12 3v18"/>'
             '<path d="M16 7v10"/><path d="M20 10v4"/>',
        icon_note="声波柱（本地转文字）",
        guide_no=10, quick_no=0, more_no=0, ux_no=0,
        note="本地 whisper.cpp 转写：不吃接口额度，首次使用要装引擎+模型。",
    ),
    # ★ 2026-12-06：客户要「公众号采集」，并要求每篇存 PDF、支持单篇和整号全篇。
    #   页面其实一直在（wechat_mp_page.py，走客户自己的 okdata Key），只是
    #   v1.31.0 收敛时从注册表摘掉、工作区里删了文件 —— 现已恢复并补上 PDF 导出。
    PageSpec(
        name="公众号运营", cls="WechatMpPage", module="wechat_mp_page",
        group="运营", feature="wechat_mp",
        aliases=("gzh", "公众号", "公众号运营", "微信文章", "公众号文章",
                 "采集公众号", "公众号采集", "mp"),
        icon='<path d="M5 3h10l4 4v14H5z"/><path d="M15 3v4h4"/>'
             '<path d="M8 11h8"/><path d="M8 15h8"/><path d="M8 19h5"/>',
        quick=("搜号、拉历史文章、存 PDF", ""),
        icon_note="纸张 + 折角（文章）",
        guide_no=11, quick_no=8, more_no=0, ux_no=6,
        note="按 okdata 官方接口采集：搜号 / 历史文章 / 正文互动评论 / 搜一搜；"
             "文章支持单篇或整批导出 PDF。",
    ),
    PageSpec(
        name="设置", cls="SettingsPage", module="settings_page",
        group="设置", feature=None,
        aliases=("sz", "设置", "授权码", "激活", "token", "密钥", "更新", "版本",
                 "登录", "反馈", "日志"),
        free_group="设置",
        icon='<circle cx="12" cy="12" r="3"/><path d="M12 2v3"/><path d="M12 19v3"/>'
             '<path d="M2 12h3"/><path d="M19 12h3"/><path d="M4.5 4.5l2 2"/>'
             '<path d="M17.5 17.5l2 2"/><path d="M4.5 19.5l2-2"/>'
             '<path d="M17.5 4.5l2 2"/>',
        icon_note="齿轮（中心圆 + 辐条）",
        guide_no=12, quick_no=0, more_no=0, ux_no=7,
    ),
)

# ★ 已下线但功能位仍在已签发授权码里的历史页 —— 不给页面、不给入口，
#   只保留功能位兼容（licensing.FEATURES 里仍留着这些 key，老授权码解析时
#   不会因为认不出而失效；feature_sync 门禁也靠这张表解释「为什么没有页面」）。
#   v1.31.0 起按「短视频运营只留核心功能」下线了短剧 / 直播 / 转录 / 周报 /
#   GEO / 公众号 / 小红书 / 微信聊天整理等页。
HISTORICAL_FEATURES: tuple[str, ...] = (
    "collect", "batch", "live", "transcribe", "report", "geo",
    "drama_parse", "wechat_chat", "xhs_notes",
    # ★ v1.32.0：按客户要求下线「选题挖掘」「关键词抓取」「复盘监控」三页
    #   （短视频运营用不到，界面越少越好）。两个功能位仍留在 licensing.FEATURES
    #   里 —— 已签发的老授权码解析时不会因为认不出 key 而失效。
    "analyze", "keyword",
)

# 不占功能位的入口页（与 feature_sync 的 NAV_NO_FEATURE 一致）。
# ★ 「设置」虽然也无功能位，但 feature_sync 本来就用 p != "设置" 单独排除，
#   这里刻意不列它 —— 保持与旧清单逐项一致，避免门禁语义漂移。
NAV_NO_FEATURE: tuple[str, ...] = tuple(
    p.name for p in PAGES
    if p.feature is None and p.group and p.name != "设置"
)

# ★ 展示顺序是历史形成的，与导航顺序不同 —— 顺序号存在 PageSpec 里（guide_no /
#   more_no / ux_no），这里只负责排序派生。新增页面填了号就自动进对应清单，
#   不再需要「记得去另一张表补一行」：
#   · 教程顺序里没有「短剧解析」（它靠教程链接跳转，不单列，guide_no=0）；
#   · 首页「其它工具」按运营动线排，含「数据趋势」（教程不列它）；
#   · UX 门禁 EXPECTED 历史上不含「工作台」「短剧解析」（ux_no=0）。
def _ordered(attr: str) -> tuple[str, ...]:
    items = [(getattr(p, attr), i, p.name) for i, p in enumerate(PAGES)
             if getattr(p, attr) > 0]
    items.sort()
    return tuple(n for _rank, _i, n in items)


GUIDE_ORDER: tuple[str, ...] = _ordered("guide_no")
HOME_MORE_ORDER: tuple[str, ...] = _ordered("more_no")
HOME_QUICK_ORDER: tuple[str, ...] = _ordered("quick_no")
UX_EXPECTED: tuple[str, ...] = _ordered("ux_no")

# 首页五步运营任务流：(序号, 动作名, 说明, 跳转目标页)。
# 这是跨页编排（同一个「文案仿写」页出现两步），不属于任何单页属性，故单独放。
FLOW_STEPS: tuple[tuple[str, str, str, str], ...] = (
    ("01", "扒文案", "粘链接出口播稿", "文案仿写"),
    ("02", "写同款", "选体裁出分镜", "文案仿写"),
    ("03", "存素材", "原画质进本地", "视频下载"),
    ("04", "挖客户", "评论区找意向", "评论区截流"),
    ("05", "解析直链", "视频号一键下", "视频号解析"),
)


def by_name(name: str) -> PageSpec:
    for p in PAGES:
        if p.name == name:
            return p
    raise KeyError(f"页面注册表里没有「{name}」")


def real_pages() -> tuple[PageSpec, ...]:
    """只返回真正占导航位置的页（排除为流程复用的虚拟条目）。

    ★ 免费版独有页（group=None、只有 free_group）也算：它们不进完整版导航，
    但页面类 / import / 安装包 hiddenimports 必须照样生成，否则免费版点开会崩。
    """
    return tuple(p for p in PAGES if p.group or p.free_group)
