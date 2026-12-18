# -*- coding: utf-8 -*-
"""短剧生成「流程配置下发」——同源纯规则 JSON，只当数据读，绝不执行。

设计边界（合规硬约束，改动前先读完）：
  · 本模块只依赖标准库、零 Qt 依赖，门禁可直接 import。
  · 下发内容是**纯数据**：白名单校验后写成本地缓存 JSON；不解释、不拼接
    成代码、不写 Python 文件、不触碰系统代理、不发第二次请求。
  · 远程开关默认关闭（`DEFAULT_REMOTE_ENABLED = False`）；下发数据里出现
    url / key / endpoint / enabled / switch / override 之类键名一律拒收，
    因此远端永远不能自己把开关打开，也不能改写客户模板。
  · 地址只取 branding.UPDATE_FEED_URL 的同源目录拼 drama_flow.json；
    免费版更新源分叉由 branding 自己处理，本模块不另加分支，不写死域名。
  · 客户自定义模板（drama_prompts / drama_prompt_scheme / drama_asset_refs）
    优先级最高，永远不被远程缓存覆盖；这些 settings 键本模块只读不写回。
  · 不做统计发送、不做自动外联、不做页面注入；本模块只负责规则与状态。

Deep Module：对外只有 8 个小接口（default_flow / validate_flow / load_flow /
flow_status / refresh_remote / steps_from_flow / prompt_specs_from_flow /
prompt_schemes_from_flow），合并、缓存、白名单、原子写都在内部收口。
"""
from __future__ import annotations

import copy
import json
import re
import time
from pathlib import Path
from urllib import request as _urlrequest

from . import branding

# ----------------------------------------------------------------------
#  常量与开关
# ----------------------------------------------------------------------

DEFAULTS_VERSION: str = "1"

REMOTE_ENABLED_KEY = "drama_flow_remote_enabled"
DEFAULT_REMOTE_ENABLED: bool = False          # ★ 默认关闭：绝不默认联网
_FLOW_FILE = "drama_flow.json"
_CACHE_DIR = "drama_flow"
_CACHE_FILE = "flow.json"
_MAX_BYTES = 256 * 1024

_CUSTOMER_KEYS = ("drama_prompts", "drama_prompt_scheme", "drama_asset_refs")
_STATUS_KEYS = {"source", "version", "updated_at", "remote_enabled", "last_error"}

_TOP_KEYS = frozenset({"steps", "prompt_schemes", "prompt_specs",
                       "stage_weights", "poll"})
_ALLOWED_SUBKEYS = {
    "steps": frozenset({"key", "code", "name", "words", "clickable"}),
    "prompt_specs": frozenset({"key", "code", "name", "system", "user"}),
    "prompt_schemes": frozenset({"key", "name", "hint"}),
    "stage_weights": frozenset({"story", "first", "image", "video", "voice"}),
    "poll": frozenset({"interval", "max_wait", "ok_states", "fail_states"}),
}

# 键名里的可执行 / 覆写语义。精确白名单先放行（steps 与 prompt_specs 的
# "code"、prompt_* 的 "key" 是步骤编号 / 条目编号，属于白名单内子键）；
# 命中这里的**非白名单**键一律拒收，并给出「可执行」原因。
_BAD_KEY_RE = re.compile(
    r"(?i)(url|key|endpoint|enabled|switch|override|开关|覆写|"
    r"exec|eval|script|python|import|compile|code)"
)
# 值里的可执行内容：只看字符串值，不因模板正文出现 api / model 之类普通词误判。
_EXEC_TEXT_RE = re.compile(
    r"(?i)(\bimport\s+[a-z_][\w.]*|\bfrom\s+[a-z_][\w.]*\s+import\b|"
    r"__\w+__\s*\(|\beval\s*\(|\bexec\s*\(|\bcompile\s*\(|"
    r"\bsubprocess\b|\bos\.system\b|\bos\.popen\b|\bpowershell\b|"
    r"\bpython\s+-[cmu]\b|\bbase64\.b64decode\b|\bpickle\.loads\b|"
    r"\bjavascript:|<script\b|\bgetattr\s*\(|\bglobals\s*\()"
)

_SYS_STORY = (
    "你是短剧编剧与拉片师，熟悉竖屏短剧的拍摄成本与节奏。"
    "你只输出中文，不写解释、不写总结、不做免责声明。"
)
_SYS_VIDEO = (
    "You are a prompt engineer for text-to-video models. "
    "You output only comma-separated English tags, never sentences, "
    "never numbering, never explanations."
)

# (key, code, name, words, clickable)
# clickable 只给既有 drama_page.py 的 _SCRIPT_STEPS（S01–S09 / S11）。
# S10 生视频 / S12 配音 / S13 批量多集 / S14 合成成片 只作阶段元数据，
# 不画成可点步骤（drama_page.py:81-82 明确写了「S10 属于下一阶段」）。
_STEP_ROWS = (
    ("S01", "S01", "纠错", ("纠错",), True),
    ("S02", "S02", "洗稿", ("洗稿",), True),
    ("S03", "S03", "产品替换", ("产品", "植入"), True),
    ("S04", "S04", "分镜提取", ("分镜", "拉片"), True),
    ("S05", "S05", "角色", ("角色",), True),
    ("S06", "S06", "场景", ("场景",), True),
    ("S07", "S07", "道具", ("道具",), True),
    ("S08", "S08", "宫格图", ("宫格", "出图"), True),
    ("S09", "S09", "视频提示词", ("提示词", "英文"), True),
    ("S10", "S10", "生视频", ("生视频", "生成视频"), False),
    ("S11", "S11", "提示词拼接", ("拼接", "导出"), True),
    ("S12", "S12", "配音", ("配音", "语音"), False),
    ("S13", "S13", "批量多集", ("批量", "多集"), False),
    ("S14", "S14", "合成成片", ("合成", "成片"), False),
)

# 提示词模板原样搬运自 drama_script.py 的 PROMPT_SPECS，不改写文案。
_PROMPT_SPECS = {
    "fix": {
        "key": "fix", "code": "S01", "name": "纠错",
        "system": _SYS_STORY,
        "user": """【任务】校对你收到的短剧剧本，只做文本层面的纠错。

【只处理这五类问题】
1. 错别字、同音误识别（语音转写常见：「在/再」「的/得」「他/她」）
2. 缺标点、标点错位、断句混乱
3. 重复词与语气词堆叠（嗯、啊、那个、就是说）
4. 同一个人名前后写法不一致 —— 统一成第一次出现的写法
5. 转写噪声（[音乐]、[掌声]、[笑声] 这类标记）删掉

【红线】
- 不改剧情、不改人物关系、不增删情节
- 不润色文风、不替换台词、不合并或拆分段落
- 保留原有的分段与空行
- 只输出校对后的剧本正文，前后不要任何说明

【剧本】
$text""",
    },
    "polish": {
        "key": "polish", "code": "S02", "name": "洗稿",
        "system": _SYS_STORY,
        "user": """【任务】在保留剧情的前提下，重写下面剧本的表达方式。

【必须保留】
- 人物关系、身份与称呼
- 关键情节节点与先后顺序
- 每场戏的功能：谁想要什么、阻碍是什么、结果如何
- 每句台词要传达的信息（信息不能丢）

【必须改变】
- 句式、语序、比喻与口语习惯
- 重复的修辞与口头禅
- 平铺直叙的叙述方式（换成能拍出来的动作）

【红线】
- 不新增人物、不新增情节、不改变结局
- 不写成小说或旁白，保持可拍摄的剧本体（场景 + 动作 + 台词）
- 台词长度与原文相当：原文 10 秒的戏，不许写成 30 秒
- 只输出剧本正文，不要标题、不要说明

【原剧本】
$text""",
    },
    "product": {
        "key": "product", "code": "S03", "name": "产品替换",
        "system": _SYS_STORY,
        "user": """【任务】把产品「$product」自然植入下面这部短剧的剧本。

【怎么做】
1. 先通读，找出 1~3 个最自然的植入点：人物本来就会用到、会讨论、会送人的场景
2. 植入要服务剧情，不能停下来念广告；单次植入的台词不超过两句
3. 不改变原有情节走向、人物关系与总时长
4. 每个植入段落的开头加标记：[🛒植入]
5. 正文之后另起一行，以「【植入报告】」开头，逐条写：段落位置 / 植入方式 / 涉及台词

【红线】
- 不夸大功效，不使用「最」「第一」「根治」「百分百」等极限词与医疗承诺
- 不改人物名，不改结局
- 除【植入报告】外，不要输出任何解释

【剧本】
$text""",
    },
    "storyboard": {
        "key": "storyboard", "code": "S04", "name": "分镜提取",
        "system": _SYS_STORY,
        "user": """【任务】把下面已经分好的剧本段落逐段拉片，写成可以直接拍的分镜稿。

【输出格式（必须严格遵守，字段顺序不许变）】
### 第N段 [起-止]
【整体设定】角色：…；场景：…；情绪：…
·镜头N-1 3秒（景别）：画面与动作
·镜头N-2 4秒（景别）：画面与动作
【台词】：“原台词” 说话人：角色名
【角色】角色A、角色B
【场景】场景名
【道具】道具A、道具B

【硬规则】
1. 段号 N 与时间段照抄输入，一个字都不许改；输入几段就输出几段
2. 每段 2~5 个镜头，各镜头秒数相加 ≈ 该段时长（允许 ±1 秒）
3. 景别只能从：特写 / 近景 / 中景 / 全景 / 远景 里选，需要时补机位（俯拍 / 仰拍 / 过肩）
4. 画面写「谁 + 做什么 + 表情或动作细节」；不写心理活动，不写镜头外的内容
5. 【台词】只保留原段里有的台词，不新增、不改写；没有台词就不写这一行
6. 段尾三行【角色】【场景】【道具】必须写；同一部剧里名称前后一致
7. 道具只收推动剧情或反复出现的物件，背景里一闪而过的不算
8. 只输出分镜稿，不要表格、不要解释、不要总结

【待分镜的段落】
$seg_text""",
    },
    "assets": {
        "key": "assets", "code": "S05-S07", "name": "角色 / 场景 / 道具",
        "system": _SYS_STORY,
        "user": """【任务】从下面的分镜稿里提取角色、场景、道具三类资产，供后续出图和视频生成使用。

【输出】只输出一个 JSON 对象，不要代码块、不要解释：
{"角色":[{"名称":"","定位":"主角/配角/群演","固定特征":"年龄、性别、发型、脸型、体型、服装基调","英文形象tag":"english, comma, separated"}],
 "场景":[{"名称":"","类型":"内景/外景","固定特征":"地点、时间、光线、主色调、关键陈设","英文场景tag":"english tags"}],
 "道具":[{"名称":"","出现段落":[1,3],"说明":"外观与用途","英文道具tag":"english tags"}]}

【规则】
- 名称必须是分镜稿里出现过的原词，不许另起名字
- 角色只写对剧情有作用的；群演合并成一条
- 场景按实际拍摄地点合并；同一地点不同时间算两条，名称里带时间
- 道具只收至少出现两次、或推动剧情的关键物件
- 英文 tag 用逗号分隔，不要句子

【分镜稿里的资产标注】
$tags

【分镜稿】
$storyboard""",
    },
    "video": {
        "key": "video", "code": "S09", "name": "视频提示词",
        "system": _SYS_VIDEO,
        "user": """【任务】为下面每个分镜段写一条竖屏短剧的视频生成提示词，给 AI 视频模型使用。

【输出规则】
1. 纯英文，逗号分隔的短语；不要句子、不要编号、不要引号、不要解释
2. 每条按这个顺序组织：
   subject and number of people → action and facial expression (muscle-level detail)
   → shot size and camera angle → camera movement (static / pan / tilt / dolly in / tracking)
   → lighting and color tone → quality and style
3. 必须包含 vertical 9:16
4. 人物只用固定外形描述（发型、服装、年龄），不要写名字
5. 一段一行，行首固定写「第N段|」，N 与输入段号一致；段数不许增减
$style_hint
【资产参考（英文 tag 优先用这里的写法）】
$asset_bits

【分镜稿】
$seg_lines""",
    },
}

# 方案 hint 原样搬运自 drama_script.py 的 PROMPT_SCHEMES。
_PROMPT_SCHEMES = {
    "default": {"key": "default", "name": "默认（通用短剧）", "hint": ""},
    "cinematic": {
        "key": "cinematic", "name": "真人短剧 · 强画面感",
        "hint": ("画面优先：每段都要有明确的空间关系、景别变化和人物动作细节；"
                 "能拍出来的动作优先于解释性叙述；光线与色调写具体"
                 "（时间、光源、冷暖、质感），不写心理活动。"),
    },
    "keep_all": {
        "key": "keep_all", "name": "真人短剧 · 不删减",
        "hint": ("完整保留：原剧本的每一句台词、每一个剧情节点都必须保留；"
                 "不许合并、删减、跳过或概括；段落数不减少，台词逐句落到镜头上，"
                 "宁可镜头多一点，也不要丢内容。"),
    },
    "fast": {
        "key": "fast", "name": "快节奏 · 短句",
        "hint": ("快节奏：句子短、动作利落，每段都要有钩子；删掉铺垫性的空镜与"
                 "解释性台词，冲突前移；镜头秒数偏短、切换更密，情绪直接给到脸上。"),
    },
}

# 一集内部四阶段占比，取 drama_batch.py 的 _P_STORY / _P_FIRST /
# _P_IMAGE / _P_VIDEO / _P_VOICE；用 list 以便 JSON 往返不变成 tuple。
_STAGE_WEIGHTS = {
    "story": [0.02, 0.30],
    "first": [0.30, 0.45],
    "image": [0.45, 0.58],
    "video": [0.58, 0.88],
    "voice": [0.88, 0.99],
}

# 取 drama_video.py 的 POLL_INTERVAL / MAX_WAIT / _OK_STATES / _FAIL_STATES。
_POLL = {
    "interval": 5.0,
    "max_wait": 900.0,
    "ok_states": ["succeeded", "success", "completed", "complete", "done",
                  "finished", "ready"],
    "fail_states": ["failed", "failure", "error", "cancelled", "canceled",
                     "rejected", "expired"],
}


def _builtin() -> dict:
    return {
        "steps": [
            {"key": k, "code": c, "name": n, "words": list(w), "clickable": click}
            for k, c, n, w, click in _STEP_ROWS
        ],
        "prompt_schemes": copy.deepcopy(_PROMPT_SCHEMES),
        "prompt_specs": copy.deepcopy(_PROMPT_SPECS),
        "stage_weights": copy.deepcopy(_STAGE_WEIGHTS),
        "poll": copy.deepcopy(_POLL),
    }


def default_flow() -> dict:
    """内置默认规则（每次返回独立深副本，调用方改它不影响别人）。"""
    return _builtin()


# ----------------------------------------------------------------------
#  白名单校验
# ----------------------------------------------------------------------

def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _reject_key(names, where: str) -> tuple[bool, str]:
    for k in names:
        k = str(k)
        if _BAD_KEY_RE.search(k):
            return False, f"字段「{k}」（{where}）含可执行或覆写语义，已拒绝"
    return False, (f"字段「{', '.join(str(k) for k in names)}」（{where}）"
                   "不在白名单，已拒绝")


def _walk_strings(node):
    """递归收集所有字符串值（含 dict 的键与值、list 元素）。"""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield str(k)
            yield from _walk_strings(v)
    elif isinstance(node, (list, tuple)):
        for v in node:
            yield from _walk_strings(v)


def validate_flow(data: dict) -> tuple[bool, str]:
    """白名单校验：只允许 5 个顶层键 + 精确子键；拒收可执行 / 覆写语义。

    缺顶层键是允许的（可做局部覆盖）；多余键、错类型、负权重、零轮询、
    重复或非 S 开头的步骤 key 一律拒绝，并返回中文人话原因。
    """
    if not isinstance(data, dict):
        return False, "流程配置格式不对（顶层必须是对象）"
    extra = [k for k in data if k not in _TOP_KEYS]
    if extra:
        return _reject_key(extra, "顶层")

    # 值里的可执行内容：只查字符串值，模板正文的普通英文词不误判。
    for text in _walk_strings(data):
        if _EXEC_TEXT_RE.search(text):
            return False, "流程配置的字段值里含可执行内容，已拒绝"

    if "steps" in data:
        steps = data["steps"]
        if not isinstance(steps, list):
            return False, "步骤清单格式不对（必须是数组）"
        seen: set[str] = set()
        for i, step in enumerate(steps):
            where = f"第 {i + 1} 条步骤"
            if not isinstance(step, dict):
                return False, f"{where}格式不对（必须是对象）"
            bad = [k for k in step if k not in _ALLOWED_SUBKEYS["steps"]]
            if bad:
                return _reject_key(bad, where)
            if set(step) != set(_ALLOWED_SUBKEYS["steps"]):
                return False, f"{where}缺少必需字段"
            key = step["key"]
            if not isinstance(key, str) or not key.startswith("S"):
                return False, f"{where}的 key 必须以 S 开头"
            if key in seen:
                return False, f"{where}的 key 不唯一：{key}"
            seen.add(key)
            if not isinstance(step["code"], str) or not step["code"].startswith("S"):
                return False, f"{where}的编号必须以 S 开头"
            if not isinstance(step["name"], str) or not step["name"]:
                return False, f"{where}的名称不能为空"
            if not isinstance(step["clickable"], bool):
                return False, f"{where}的 clickable 必须是布尔值"
            words = step["words"]
            if not isinstance(words, (list, tuple)) or not words or \
                    not all(isinstance(w, str) and w for w in words):
                return False, f"{where}的阶段关键词不能为空"

    for section in ("prompt_specs", "prompt_schemes"):
        if section not in data:
            continue
        group = data[section]
        if not isinstance(group, dict):
            return False, f"{section} 格式不对（必须是对象）"
        for name, item in group.items():
            where = f"{section}.{name}"
            if not isinstance(item, dict):
                return False, f"{where} 格式不对（必须是对象）"
            bad = [k for k in item if k not in _ALLOWED_SUBKEYS[section]]
            if bad:
                return _reject_key(bad, where)
            if set(item) != set(_ALLOWED_SUBKEYS[section]):
                return False, f"{where} 缺少必需字段"
            for k, v in item.items():
                if not isinstance(v, str):
                    return False, f"{where}.{k} 必须是文本"

    if "stage_weights" in data:
        weights = data["stage_weights"]
        if not isinstance(weights, dict):
            return False, "阶段权重格式不对（必须是对象）"
        bad = [k for k in weights if k not in _ALLOWED_SUBKEYS["stage_weights"]]
        if bad:
            return _reject_key(bad, "阶段权重")
        for name, pair in weights.items():
            if not isinstance(pair, (list, tuple)) or len(pair) != 2 or \
                    not all(_is_num(v) and v >= 0 for v in pair):
                return False, f"阶段权重「{name}」必须是两个非负数"
    if "poll" in data:
        poll = data["poll"]
        if not isinstance(poll, dict):
            return False, "轮询配置格式不对（必须是对象）"
        bad = [k for k in poll if k not in _ALLOWED_SUBKEYS["poll"]]
        if bad:
            return _reject_key(bad, "轮询配置")
        for field in ("interval", "max_wait"):
            if field in poll and (not _is_num(poll[field]) or poll[field] <= 0):
                return False, f"轮询「{field}」必须是大于 0 的数值"
        for field in ("ok_states", "fail_states"):
            if field in poll and (not isinstance(poll[field], (list, tuple)) or
                                 not all(isinstance(s, str) for s in poll[field])):
                return False, f"轮询「{field}」必须是文本数组"
    return True, "流程配置合规"


# ----------------------------------------------------------------------
#  本地缓存 / 合并
# ----------------------------------------------------------------------

def _cache_path() -> Path:
    """branding.app_data_dir()/drama_flow/flow.json（不创建目录，纯计算）。"""
    return branding.app_data_dir() / _CACHE_DIR / _CACHE_FILE


def _read_cache():
    p = _cache_path()
    if not p.is_file():
        return None
    raw = p.read_bytes()
    if len(raw) > _MAX_BYTES:
        return None
    return json.loads(raw.decode("utf-8-sig"))


def _has_customer_template(settings: dict) -> bool:
    for key in _CUSTOMER_KEYS:
        value = settings.get(key)
        if isinstance(value, (dict, list, tuple)) and len(value) > 0:
            return True
        if isinstance(value, str) and value.strip():
            return True
    return False


def load_flow(settings: dict) -> dict:
    """合并优先级：内置默认 < 合规本地缓存 < 客户自定义模板。

    任何异常/坏数据都静默回退到 default_flow()，绝不把异常抛给 UI；
    客户的 drama_prompts / drama_prompt_scheme / drama_asset_refs 只读，
    既不写回 settings，也不会被远程缓存盖掉。
    """
    flow = default_flow()
    try:
        cached = _read_cache()
        if cached is not None:
            ok, _ = validate_flow(cached)
            if ok:
                for section in _TOP_KEYS:
                    if section in cached:
                        flow[section] = copy.deepcopy(cached[section])
    except Exception:                                      # noqa: BLE001
        return default_flow()

    try:
        src = settings if isinstance(settings, dict) else {}
        overrides = src.get("drama_prompts")
        if isinstance(overrides, dict):
            specs = flow["prompt_specs"]
            for name, override in overrides.items():
                if name not in specs or not isinstance(override, dict):
                    continue
                for field in ("system", "user"):
                    value = override.get(field)
                    if isinstance(value, str) and value:
                        specs[name][field] = value
        # 客户选中的方案：hint 保持内置版本，远程缓存不许改写。
        scheme = src.get("drama_prompt_scheme")
        if isinstance(scheme, str) and scheme in flow.get("prompt_schemes", {}):
            flow["prompt_schemes"][scheme]["hint"] = \
                _PROMPT_SCHEMES[scheme]["hint"]
        # drama_asset_refs 只作为「客户模板存在」的标记，不进 flow、不写回。
    except Exception:                                      # noqa: BLE001
        return default_flow()
    return flow


def flow_status(settings: dict) -> dict:
    """给界面看的一行状态；source 只取三种固定取值。"""
    s = settings if isinstance(settings, dict) else {}
    remote_enabled = s.get(REMOTE_ENABLED_KEY) is True
    updated_at = str(s.get("drama_flow_updated_at") or "")
    if _has_customer_template(s):
        source = "客户模板"
    elif remote_enabled and updated_at:
        source = "远程下发"
    else:
        source = "本地默认"
    return {
        "source": source,
        "version": str(s.get("drama_flow_version") or DEFAULTS_VERSION),
        "updated_at": updated_at,
        "remote_enabled": remote_enabled,
        "last_error": str(s.get("drama_flow_last_error") or ""),
    }


# ----------------------------------------------------------------------
#  同源规则下发（默认关闭、单次请求、严格超时、绝不执行下发内容）
# ----------------------------------------------------------------------

def _remote_url(base_url: str | None = None) -> str:
    """只从 branding 的更新源目录拼 drama_flow.json，不写死任何域名。

    base_url 仅供离线测试注入；它不会进入下发数据，也不会写进缓存。
    """
    base = (base_url or branding.UPDATE_FEED_URL or "").strip()
    if not base:
        return ""
    if base.lower().rstrip("/").endswith("/" + _FLOW_FILE):
        return base
    return base.rsplit("/", 1)[0] + "/" + _FLOW_FILE


def _brief_error(exc: BaseException) -> str:
    text = str(exc or "").strip()
    return ("；".join(part for part in (text[:80],) if part) or "未知网络错误")


def refresh_remote(settings: dict, base_url: str | None = None,
                    timeout: float = 5.0) -> tuple[bool, str, dict | None]:
    """开关显式打开才发一次 GET；成功后校验通过才原子写缓存。

    失败一律返回 (False, 中文人话原因, None)，不重试、不发第二次请求、
    不破坏已有缓存；只把纯规则 JSON 落盘，绝不写成 Python 文件。
    """
    s = settings if isinstance(settings, dict) else {}

    def fail(reason: str) -> tuple[bool, str, None]:
        try:
            s["drama_flow_last_error"] = reason
        except Exception:                                  # noqa: BLE001
            pass
        return False, reason, None

    if s.get(REMOTE_ENABLED_KEY, DEFAULT_REMOTE_ENABLED) is not True:
        return fail("远程下发未开启（默认关闭），未发起任何网络请求")
    url = _remote_url(base_url)
    if not url:
        return fail("尚未配置更新地址，未拉取流程配置")
    try:
        req = _urlrequest.Request(url, headers={
            "User-Agent": "TrafficCatcher-DramaFlow/1",
            "Accept": "application/json",
            "Cache-Control": "no-cache",
        })
        # ProxyHandler({}) = 不碰系统代理；工程既有 trust 语义保持一致。
        opener = _urlrequest.build_opener(_urlrequest.ProxyHandler({}))
        with opener.open(req, timeout=float(timeout or 5.0)) as resp:
            raw = resp.read(_MAX_BYTES + 1)
    except Exception as exc:                                # noqa: BLE001
        return fail("拉取流程配置失败（" + _brief_error(exc) +
                    "），已保留原有配置")
    if not raw or len(raw) > _MAX_BYTES:
        return fail("流程配置为空或过大，已保留原有配置")
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except Exception:                                      # noqa: BLE001
        return fail("流程配置不是合法 JSON，已保留原有配置")
    ok, why = validate_flow(data)
    if not ok:
        return fail("流程配置不合规：" + why + "，已保留原有配置")
    try:
        path = _cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                   separators=(",", ":")).encode("utf-8"))
        tmp.replace(path)                                   # 原子替换，坏数据不落盘
    except OSError:
        return fail("流程配置缓存写入失败，已保留原有配置")
    try:
        s["drama_flow_version"] = DEFAULTS_VERSION
        s["drama_flow_updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        s["drama_flow_last_error"] = ""
    except Exception:                                      # noqa: BLE001
        pass
    return True, "流程配置已更新（同源规则 JSON，仅作数据不执行）", \
        copy.deepcopy(data)


# ----------------------------------------------------------------------
#  只读提取器（缺键 / 坏类型都回退内置默认，且返回深副本）
# ----------------------------------------------------------------------

def _extract(flow: dict, key: str):
    value = flow.get(key) if isinstance(flow, dict) else None
    expected = default_flow()[key]
    if not isinstance(value, type(expected)):
        return expected
    return copy.deepcopy(value)


def steps_from_flow(flow: dict) -> list[dict]:
    return _extract(flow, "steps")


def prompt_specs_from_flow(flow: dict) -> dict:
    return _extract(flow, "prompt_specs")


def prompt_schemes_from_flow(flow: dict) -> dict:
    return _extract(flow, "prompt_schemes")
