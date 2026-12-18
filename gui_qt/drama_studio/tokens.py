"""短剧独立工作台的「信息架构常量」：只放纯数据，不 import Qt、不碰业务。

对标对象：晨星 AIGC 工作台主界面 index.html（壳层信息架构）。
这里只描述**骨架与语义**，颜色与圆角沿用工程主题 QSS 的 objectName，
不复制任何第三方模型名、接口地址或云端能力。

为什么单独成文件：窗口 / 设置弹窗 / 测试都从这一处取 9 tab、12 nav、
动作映射，避免三处各写一份字面量慢慢漂移（MattPocock · Deep Module：
把易变的知识收进一个深模块，调用方只依赖稳定接口）。
"""
from __future__ import annotations

# ── 顶栏 / 三栏骨架 ────────────────────────────────────────────────────
HUD_HEIGHT = 38
# 晨星 .workspace-panel: grid-template-columns: 360px 18px 1fr
WORKSPACE_SIZES = (360, 18, 1)
WORKSPACE_COLLAPSIBLE = True

# (键, 显示名, 空态文案)；顺序与晨星 .out-tab 一致。
OUT_TABS = (
    ("rewrite", "洗稿", "请先选择方案并生成分镜，洗稿结果会显示在这里。"),
    ("product", "产品", "还没有产品植入报告，填好产品名再跑一次 S03。"),
    ("storyboard", "分镜", "请选择方案，当前还没有分镜稿。"),
    ("shot_opt", "镜头优化", "当前画廊空空如也! 生成分镜后这里显示最终视频提示词。"),
    ("chars", "角色", "请先选择方案，当前还没有角色卡。"),
    ("scenes", "场景", "请先选择方案，当前还没有场景卡。"),
    ("props", "道具", "请先选择方案，当前还没有道具卡。"),
    ("gallery", "画图", "当前画廊空空如也! 出图完成后这里显示分镜图与资产库。"),
    ("overview", "剧本总览", "请先选择方案，生成分镜后这里显示只读总览表。"),
)

# (键, 显示名, 页型, 目标)；页型 prompt=提示词编辑器 / params=参数页。
# S05/S06/S07 共用工程真实的 "assets" 模板（角色/场景/道具一次提取），
# 每个 nav 仍给独立说明与独立编辑器，不做成一个空壳分组。
SETTINGS_NAV = (
    ("s01", "S01 纠错", "prompt", "fix"),
    ("s02", "S02 洗稿", "prompt", "polish"),
    ("s03", "S03 产品替换", "prompt", "product"),
    ("s04", "S04 分镜提取", "prompt", "storyboard"),
    ("s05", "S05 角色提取", "prompt", "assets"),
    ("s06", "S06 场景提取", "prompt", "assets"),
    ("s07", "S07 道具提取", "prompt", "assets"),
    ("s08", "S08 宫格分镜图", "params", "image"),
    ("s09", "S09 视频提示词", "prompt", "video"),
    ("s11", "S11 视频前后缀", "params", "affix"),
    ("copy", "📋 分段复制后缀", "params", "copy"),
    ("net", "📡 API配置", "params", "net"),
)

# nav → 提示词编辑器上方的一句人话（说明工程里这一个模板覆盖什么）。
NAV_NOTES = {
    "s05": "工程里角色 / 场景 / 道具由同一条 S05–S07 资产提取模板一次产出；这里改的是该模板。",
    "s06": "场景提取与角色、道具共用资产模板；改动会同时影响三张资产卡。",
    "s07": "道具提取与角色、场景共用资产模板；占位符必须保留。",
}

# ── 视觉 token（仅颜色/圆角；字号一律走工程 QSS 语义类）──────────
COLORS = {
    "dark": {
        "bg": "#0f0f13", "card": "rgba(26,26,36,0.8)",
        "accent": "#2563EB", "text": "#F8FAFC", "meta": "#94A3B8",
        "ok": "#10B981", "border": "rgba(50,50,65,0.5)",
        "tab": "rgba(26,26,36,0.5)", "input": "#0f0f13",
    },
    "light": {
        "bg": "#F8FAFC", "card": "rgba(255,255,255,0.92)",
        "accent": "#2563EB", "text": "#0F172A", "meta": "#64748B",
        "ok": "#10B981", "border": "rgba(148,163,184,0.45)",
        "tab": "rgba(241,245,249,0.9)", "input": "#FFFFFF",
    },
}
RADIUS = (8, 12, 16)

# ── 晨星按钮分组 → 工程真实方法 ───────────────────────────────────────
# (晨星按钮文案, DramaPage 方法名, 位置参数或 None, pipeline-group 分组名)
# ★ 这里的 method 必须全是 DramaPage 既有方法；测试逐条用 getattr 核对，
#   接线统一走 bridge.action_slot + connect_guarded，不许出现空壳槽。
ACTIONS = (
    ("导入剧本", "_import_script_text", None, "剧本输入"),
    ("导入 Word 剧本", "_import_script_docx", None, "剧本输入"),
    ("导入分镜", "_import_script_text", None, "剧本输入"),
    ("清空剧本", "_clear_script", None, "剧本输入"),
    ("+ 新建一集", "_new_project", None, "剧集"),
    ("保存 Key", "_save_ai_key", None, "API 配置"),
    ("测试连接", "_test_ai_connection", None, "API 配置"),
    ("保存生图设置", "_save_image_settings", None, "API 配置"),
    ("保存生视频设置", "_save_video_settings", None, "API 配置"),
    ("保存配音设置", "_save_voice_settings", None, "API 配置"),
    ("开始洗稿", "_rerun_step", "polish", "文本链路"),
    ("产品替换", "_rerun_step", "product", "文本链路"),
    ("开始分镜", "_run_script", None, "文本链路"),
    ("镜头优化", "_rerun_step", "storyboard", "文本链路"),
    ("重跑资产卡", "_rerun_step", "assets", "文本链路"),
    ("导出 Excel 总览", "_export_script", "xlsx", "总览与导出"),
    ("导出 Markdown", "_export_script", "md", "总览与导出"),
    ("只导出字幕", "_export_srt", None, "总览与导出"),
    ("批量记录", "_open_batch_history", None, "总览与导出"),
    ("一键全流程", "_run_auto_flow", None, "一键流程"),
    ("停止", "_stop_script", None, "一键流程"),
    ("批量多集", "_run_batch_episodes", None, "一键流程"),
    ("链路自检", "_run_link_check", None, "一键流程"),
    ("刷新流程状态", "_refresh_flow_status", None, "流程配置"),
    ("抽帧 / 首帧图", "_generate_first_frames", None, "画图与成片"),
    ("全部生成", "_generate_images", None, "画图与成片"),
    ("生成分镜视频", "_generate_videos", None, "画图与成片"),
    ("生成配音 + 字幕", "_generate_voice", None, "画图与成片"),
    ("拼接视频 / 开始成片", "_compose_and_import", None, "画图与成片"),
    ("下载图片", "_open_outputs", None, "画图与成片"),
    ("打开图片目录", "_open_image_dir", None, "画图与成片"),
    ("角色音色", "_open_voice_cast", None, "设置与资产"),
    ("提示词配置", "_open_prompt_settings", None, "设置与资产"),
)

# 窗口层补的四个「组合动作」：内部仍调用引擎真实方法 / 既有视图类，
# 单独列出来是为了让「晨星元素 → 工程真实方法」映射表一眼可审。
STUDIO_ACTIONS = (
    ("一键提取角色场景道具", "_studio_extract_assets", "文本链路",
     "勾上 cb_assets 后走 _run_script(do_assets=True) 的同一条真实路径"),
    ("生成剧本总览", "_studio_overview", "总览与导出",
     "调 _fill_seg_table(result) 回填只读总览表，无结果时提示先生成"),
    ("资产库", "_studio_assets", "设置与资产",
     "显示 DramaAssetsView 既有类"),
    ("⚙ 提示词", "_studio_settings", "设置与资产",
     "打开 12 nav 设置弹窗（读写 drama_prompts 与三套中转）"),
)

# ── 窗口层「面板 + 反馈」接线（按钮仍走 connect_guarded）────────────
# (按钮文案, 窗口槽名, DramaPage 真实方法, 为什么绕一层)
# 槽只补晨星式配置面板 / 可见反馈，随即调引擎真实方法，不重写业务逻辑。
PANEL_WIRING = (
    ("一键全流程", "_studio_auto_flow", "_run_auto_flow",
     "晨星 .cx-pipe-body grid 1fr 1fr 双栏：左步骤勾选取 _AutoFlowDialog.extras 语义，"
     "右参数镜像窗口既有控件；确认后仍由 _run_auto_flow 执行真实流程"),
    ("刷新流程状态", "_studio_refresh_flow_status", "_refresh_flow_status",
     "窗口「流程配置」下建同名可见 flow_status_label / flow_counts_label，"
     "bridge_engine 自动覆盖；槽里再补 studio_status / studio_log / toast 反馈"),
)

# 「一键全流程」双栏面板的左栏步骤（与 _AutoFlowDialog 同语义，不新写业务）。
AUTO_FLOW_BASE_STEPS = ("分镜", "出图", "宫格", "导出")
AUTO_FLOW_EXTRAS = (
    ("video", "继续生视频（按段）"),
    ("voice", "继续配音并导出字幕"),
    ("clip", "最后合成整集并送入剪辑"),
)

# 「导入分镜」与「导入剧本」共用引擎 _import_script_text 的真实业务路径：
# 文件对话框标题沿用「导入剧本」，这里在窗口层把导入内容说清楚，不改业务路径。
IMPORT_STORYBOARD_HINT = (
    "导入分镜：选含「### 第N段」结构的 txt / md / srt 分镜稿，"
    "与「导入剧本」共用同一个文本框，工程会自动识别分镜结构；"
    "文件对话框标题沿用「导入剧本」。")

# 晨星专有能力、工程没有真实能力承接：形态对齐但不实现，不摆按钮。
# 只描述约束性质，不在源码里复刻这些第三方专有名词（合规门禁全文扫）。
ALIGNED_ONLY = (
    "软件内收款 / 计费生成（不内置支付、不代收任何费用）",
    "代理 / 隧道 / 页面注入类通道（不内置中转通道能力）",
    "第三方平台专有痕迹清理（不进入复刻范围）",
    "第三方引擎矩阵 / 云端打分 / 多账号群控（不内置）",
    "上传图片到第三方图床（工程产物只落本机目录）",
)

# 集 tab 空态（晨星式空态文案 + 指向真实方法）
NO_EPISODES_TEXT = "暂无剧集"
NO_EPISODES_HINT = "点「刷新剧集」读取本机剧集项目，或点「+ 新建一集」选素材文件夹。"
