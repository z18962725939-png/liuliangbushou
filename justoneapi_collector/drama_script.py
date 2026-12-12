# -*- coding: utf-8 -*-
"""短剧剧本 → 分镜流水线（纯文本，不依赖剪辑组件）。

═══════════════════════════════════════════════════════════════════════════
这里做的是什么
═══════════════════════════════════════════════════════════════════════════
客户手里通常只有两种东西：一段小说 / 口播稿式的剧本，或者一堆语音转写出来的
台词。要变成能拍、能生成视频的东西，中间缺四步：

    纠错（S01）→ 洗稿（S02）→ 产品植入（S03）
        → 分段 + 拉片分镜（S04）
        → 角色 / 场景 / 道具卡（S05–S07）
        → 每段英文视频提示词（S09）
        → 前缀 + 正文 + 后缀拼成最终提示词（S11）

流程与字段契约参考了「晨星 AIGC 工作台」的做法（先洗文本、再拉片、资产卡
单独抽、视频提示词纯英文 tag、最终提示词可加前后缀），**提示词全部按这里的
结构重写**，不是照搬对方正文。

═══════════════════════════════════════════════════════════════════════════
三条不能破的规矩
═══════════════════════════════════════════════════════════════════════════
  1. **段号与时间段是契约。** 分段由本地算法算好，模型只许照抄，不许自己
     改段数、改时间。模型爱把 10 秒的戏写成一分钟，改了就全乱。
  2. **失败不能伪装成成功。** 哪一段没拿到可用结果就明确标红并说明原因，
     不拿模板文字充数（GEO 那次「失败被算成未提及」的教训）。
  3. **资产名必须前后一致。** 分镜段尾的【角色】【场景】【道具】是后续出图
     和视频提示词的索引，同一部剧里换个叫法，下游就全对不上。

═══════════════════════════════════════════════════════════════════════════
引擎
═══════════════════════════════════════════════════════════════════════════
复用 geo_monitor 的引擎表与 chat_completion()：Key 存在本机
（设置项 geo_api_keys，与文案仿写 / GEO 页共用），本软件不加价、不经手。
也支持「自定义（OpenAI 兼容）」，地址与模型名存在 custom_base_url /
custom_model 两个设置项里。
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from string import Template
from typing import Callable

from . import geo_monitor as gm

# 每段时长档位（秒）——与界面下拉一致
SEGMENT_SECONDS: tuple[int, ...] = (10, 15, 30)

# 中文口播估算语速（字/秒）。只用来估段数与时长的合理性，不作为审核依据。
WPS = 4.5


# ======================================================================
#  一、数据结构
# ======================================================================

@dataclass
class ShotLine:
    """一个镜头。"""

    no: str = ""              # 1-1
    seconds: int = 3
    shot_type: str = ""       # 特写 / 近景 / 中景 / 全景 / 远景
    action: str = ""          # 谁 + 做什么 + 表情动作


@dataclass
class DialogueLine:
    text: str = ""
    speaker: str = ""


@dataclass
class SegmentCard:
    """一段分镜。字段与导出表一一对应。"""

    index: int = 1
    start: int = 0
    end: int = 10
    setting_characters: str = ""
    setting_scene: str = ""
    setting_mood: str = ""
    shots: list[ShotLine] = field(default_factory=list)
    dialogue: list[DialogueLine] = field(default_factory=list)
    characters: list[str] = field(default_factory=list)
    scenes: list[str] = field(default_factory=list)
    props: list[str] = field(default_factory=list)
    video_prompt: str = ""           # S09 正文（纯英文 tag）
    video_body: str = ""              # 未拼前后缀的英文正文，供 S11 重跑
    video_error: str = ""             # 没拿到提示词时的原因
    source_text: str = ""             # 本段对应的原始剧本

    @property
    def duration(self) -> int:
        return max(0, self.end - self.start)


@dataclass
class DramaScriptResult:
    """一次完整生成的结果。"""

    source: str = ""
    fixed_text: str = ""              # S01 之后、S02 之前
    polished_text: str = ""           # S02 之后、S03 之前
    working_text: str = ""            # 走完 S01–S03 的工作文本
    segments: list[SegmentCard] = field(default_factory=list)
    assets: dict = field(default_factory=dict)
    product_report: str = ""          # S03 末尾的【植入报告】原文
    prefix: str = ""
    suffix: str = ""
    errors: list[str] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
    engine: str = ""
    engine_label: str = ""
    segment_seconds: int = 10
    stopped: bool = False
    started_at: str = ""
    # 单步重跑的契约：界面只看这三个字段，不靠猜 errors 里哪条是失败
    last_step: str = ""
    last_step_ok: bool = True
    last_step_note: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.segments)

    @property
    def failed_count(self) -> int:
        return sum(1 for s in self.segments if s.video_error)

    def to_rows(self) -> list[dict]:
        """分镜总览表的数据行。"""
        rows = []
        for s in self.segments:
            rows.append({
                "段落": f"第{s.index}段 {fmt_tc(s.start)}-{fmt_tc(s.end)}",
                "视频生成提示词": s.video_prompt or (f"（未生成：{s.video_error}）"
                                                 if s.video_error else ""),
                "角色": "、".join(s.characters),
                "场景": "、".join(s.scenes),
                "道具": "、".join(s.props),
            })
        return rows


# ======================================================================
#  二、时间码与文本工具
# ======================================================================

def fmt_tc(seconds: int) -> str:
    """秒 → mm:ss（超过 1 小时用 h:mm:ss）。"""
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def parse_tc(text: str) -> int:
    """mm:ss / h:mm:ss → 秒。认不出来返回 -1。"""
    parts = [p for p in re.split(r"[:：]", str(text or "").strip()) if p != ""]
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return -1
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    return -1


def _norm(text: str) -> str:
    return (str(text or "").replace("\r\n", "\n").replace("\r", "\n")
            .replace("\u3000", " ").strip())


def _chars(text: str) -> int:
    return len(re.sub(r"\s+", "", str(text or "")))


def _clean_model_text(text: str) -> str:
    """去掉模型爱加的 ``` 围栏与前后客套。"""
    s = _norm(text)
    s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    return s.strip()


def _split_names(text: str) -> list[str]:
    """把「林晚、陈默 / 助理」拆成名单，去空去重保序。"""
    out: list[str] = []
    for part in re.split(r"[、,，;；/／|｜\s]+", str(text or "")):
        p = part.strip(" 　·•-—:：()（）[]【】")
        if p and p not in out:
            out.append(p)
    return out


def _json_block(text: str) -> dict | None:
    """从模型输出里抠出第一个 JSON 对象。"""
    s = _clean_model_text(text)
    s = re.sub(r"^```json\s*|```$", "", s, flags=re.I)
    start, end = s.find("{"), s.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(s[start:end + 1])
    except Exception:                                      # noqa: BLE001
        return None
    return data if isinstance(data, dict) else None


def _split_product_output(text: str) -> tuple[str, str]:
    """拆掉 S03 的【植入报告】与 [🛒植入] 标记，只把剧本正文交给分段。

    报告是给人看的总结，留在正文里会被当成最后一场戏去拉片；
    植入标记同理，模型看到会把它写成画面内容。
    """
    body = _norm(text)
    report = ""
    m = re.search(r"【\s*植入报告\s*】", body)
    if m:
        report = body[m.end():].strip()
        body = body[:m.start()].strip()
    body = re.sub(r"[\[【]?\s*🛒[^\]】\n]*[\]】]?", "", body)
    return body.strip(), report.strip()


# ======================================================================
#  三、分镜稿的解析与序列化（硬格式）
# ======================================================================

_SEG_HEAD = re.compile(
    r"^\s*#{0,6}\s*第\s*(\d+)\s*段\s*(?:[\[【(（]?\s*"
    r"(\d{1,2}(?::\d{1,2}){1,2})\s*[-~—–至到]\s*"
    r"(\d{1,2}(?::\d{1,2}){1,2})\s*[\]】)）]?)?")
_SHOT_RE = re.compile(
    r"^\s*[·•\-\*　]*\s*镜头\s*(\d+)\s*[-－—]\s*(\d+)\s*[，,]?\s*"
    r"(\d+(?:\.\d+)?)\s*秒?\s*(?:[（(]\s*([^）)]*?)\s*[）)])?\s*"
    r"[:：]\s*(.+)$")
_SET_RE = re.compile(r"^\s*【\s*整体设定\s*】\s*(.*)$")
_TAG_RE = re.compile(r"^\s*【\s*(角色|场景|道具)\s*】\s*[:：]?\s*(.*)$")
_DIALOG_RE = re.compile(
    r"^\s*【\s*台词\s*】\s*[:：]?\s*[“\"「『]?(.+?)[”\"」』]?\s*"
    r"(?:说话人\s*[:：]\s*(.+?))?\s*$")


def _parse_setting(line: str) -> tuple[str, str, str]:
    """解析「角色：…；场景：…；情绪：…」。"""
    body = re.sub(r"^【\s*整体设定\s*】\s*", "", line)
    kv: dict[str, str] = {}
    for m in re.finditer(r"(角色|场景|情绪|氛围)\s*[:：]\s*([^；;|｜]+)", body):
        kv[m.group(1)] = m.group(2).strip(" 　,，。")
    return (kv.get("角色", ""), kv.get("场景", ""),
            kv.get("情绪", kv.get("氛围", "")))


def parse_storyboard(text: str, renumber: bool = True) -> list[SegmentCard]:
    """解析分镜稿。没有 ### 第N段 结构就返回空列表（交给分镜步骤生成）。

    renumber=False 用于「分批拉片」：模型返回的是第 5–8 段，必须保留原段号
    才能跟输入对上；按 1 重新编号会让每一批都错位。
    """
    body = _norm(text)
    if not body:
        return []
    cards: list[SegmentCard] = []
    cur: SegmentCard | None = None
    shot_order = 0

    for raw_line in body.splitlines():
        line = raw_line.strip()
        m = _SEG_HEAD.match(line)
        if m:
            cur = SegmentCard(index=int(m.group(1)))
            if m.group(2) and m.group(3):
                cur.start = parse_tc(m.group(2))
                cur.end = parse_tc(m.group(3))
                if cur.start < 0 or cur.end <= cur.start:
                    cur.start, cur.end = 0, 10
            else:
                prev_end = cards[-1].end if cards else 0
                cur.start, cur.end = prev_end, prev_end + 10
            cards.append(cur)
            shot_order = 0
            continue
        if cur is None:
            continue
        if not line:
            continue
        if "【植入】" in line or "🛒" in line:
            continue
        m = _SHOT_RE.match(line)
        if m:
            shot_order += 1
            try:
                sec = int(round(float(m.group(3))))
            except ValueError:
                sec = 3
            cur.shots.append(ShotLine(
                no=f"{cur.index}-{m.group(2) or shot_order}",
                seconds=max(1, sec),
                shot_type=(m.group(4) or "").strip(),
                action=m.group(5).strip()))
            continue
        if "【整体设定】" in line:
            (cur.setting_characters, cur.setting_scene,
             cur.setting_mood) = _parse_setting(line)
            continue
        if "【台词】" in line:
            payload = re.sub(r"^\s*【\s*台词\s*】\s*[:：]?\s*", "", line)
            quotes = list(re.finditer(r"[“\"「『]([^”\"」』]+)[”\"」』]",
                                      payload))
            if quotes:
                # 中转模型不一定一句一行，实测会把多句用「；」挤在一行：
                #   “A” 说话人：甲；“B” 说话人：乙；“C” 说话人：甲
                # 按引号切段，每段后面就近找「说话人：」，避免把后两句
                # 一起塞进第一个说话人。
                for i, q in enumerate(quotes):
                    tail_end = (quotes[i + 1].start()
                                if i + 1 < len(quotes) else len(payload))
                    tail = payload[q.end():tail_end]
                    wm = re.search(r"说话人\s*[:：]\s*([^\s；;，,、]+)", tail)
                    say = q.group(1).strip().strip("“”\"「」『』")
                    if say:
                        cur.dialogue.append(DialogueLine(
                            text=say, speaker=(wm.group(1) if wm else "")))
            else:
                m = _DIALOG_RE.match(line)
                if m:
                    say = m.group(1).strip().strip("“”\"「」『』")
                    who = (m.group(2) or "").strip()
                    if say:
                        cur.dialogue.append(DialogueLine(text=say, speaker=who))
            continue
        m = _TAG_RE.match(line)
        if m:
            names = _split_names(m.group(2))
            if m.group(1) == "角色":
                cur.characters = names
            elif m.group(1) == "场景":
                cur.scenes = names
            else:
                cur.props = names
            continue
        # 段内其他描述（例如分镜备注）：有镜头动作就并入最后一个镜头
        if cur.shots and line:
            cur.shots[-1].action = (cur.shots[-1].action + " " + line).strip()

    # 丢掉没有镜头也没有台词的伪段（模型偶尔会单独吐一个段头）
    cards = [c for c in cards if c.shots or c.dialogue or c.source_text]
    for i, c in enumerate(cards, 1):
        if renumber:
            c.index = i
        for j, s in enumerate(c.shots, 1):
            s.no = f"{c.index}-{j}"
        if not c.characters and c.setting_characters:
            c.characters = _split_names(c.setting_characters)
        if not c.scenes and c.setting_scene:
            c.scenes = _split_names(c.setting_scene)
    return cards


def render_segment(card: SegmentCard) -> str:
    """把一段序列化成硬格式（段头 + 整体设定 + 镜头 + 台词 + 三行标签）。"""
    lines = [f"### 第{card.index}段 [{fmt_tc(card.start)}-{fmt_tc(card.end)}]"]
    setting_bits = []
    if card.setting_characters:
        setting_bits.append(f"角色：{card.setting_characters}")
    if card.setting_scene:
        setting_bits.append(f"场景：{card.setting_scene}")
    if card.setting_mood:
        setting_bits.append(f"情绪：{card.setting_mood}")
    lines.append("【整体设定】" + "；".join(setting_bits))
    for i, shot in enumerate(card.shots, 1):
        head = f"·镜头{card.index}-{i} {max(1, int(shot.seconds))}秒"
        if shot.shot_type:
            head += f"（{shot.shot_type}）"
        lines.append(f"{head}：{shot.action}" if shot.action else head)
    for d in card.dialogue:
        tail = f" 说话人：{d.speaker}" if d.speaker else ""
        lines.append(f"【台词】：“{d.text}”{tail}")
    if card.characters:
        lines.append("【角色】" + "、".join(card.characters))
    if card.scenes:
        lines.append("【场景】" + "、".join(card.scenes))
    if card.props:
        lines.append("【道具】" + "、".join(card.props))
    return "\n".join(lines)


def render_storyboard(cards: list[SegmentCard]) -> str:
    return "\n\n".join(render_segment(c) for c in cards)


# ======================================================================
#  四、分段（本地算，模型不许改）
# ======================================================================

_SENT_SPLIT = re.compile(r"(?<=[。！？!?…；;])\s*|\n+")


def split_script(text: str, segment_seconds: int = 10,
                 target_count: int = 0) -> list[SegmentCard]:
    """把一段剧本切成等时长的段落，段号与时间码由这里定死。

    target_count=0 时按「总字数 ÷ (时长 × 语速)」自动匹配段数；
    给了段数就严格按段数切。切点永远落在句子边界上 —— 从句子中间切开会
    让模型把半句话补全，等于凭空加台词。
    """
    body = _norm(text)
    if not body:
        return []
    seconds = int(segment_seconds if segment_seconds in SEGMENT_SECONDS else 10)
    units: list[str] = []
    for para in re.split(r"\n\s*\n", body):
        for sent in _SENT_SPLIT.split(para):
            s = sent.strip()
            if s:
                units.append(s)
    if not units:
        return []

    total = sum(_chars(u) for u in units)
    per = max(1, int(seconds * WPS))
    count = int(target_count) if target_count and target_count > 0 else \
        max(1, round(total / per))
    count = max(1, min(count, len(units)))

    # 累积字数 → 在目标切点附近找最近的句子边界
    cum: list[int] = []
    acc = 0
    for u in units:
        acc += _chars(u)
        cum.append(acc)
    cuts: list[int] = []
    prev = 0
    for k in range(1, count):
        target = total * k / count
        # 给后面的段至少留一句
        hi = len(units) - (count - k) - 1
        lo = prev
        if hi < lo:
            break
        best = min(range(lo, hi + 1), key=lambda i: abs(cum[i] - target))
        cuts.append(best)
        prev = best + 1

    bounds = [0] + [c + 1 for c in cuts] + [len(units)]
    cards: list[SegmentCard] = []
    for i in range(len(bounds) - 1):
        chunk = units[bounds[i]:bounds[i + 1]]
        if not chunk:
            continue
        cards.append(SegmentCard(
            index=len(cards) + 1,
            start=len(cards) * seconds,
            end=(len(cards) + 1) * seconds,
            source_text="".join(chunk)))
    return cards


# ======================================================================
#  五、提示词（按这里的结构重写，不照搬第三方正文）
# ======================================================================

_SYS_STORY = (
    "你是短剧编剧与拉片师，熟悉竖屏短剧的拍摄成本与节奏。"
    "你只输出中文，不写解释、不写总结、不做免责声明。"
)

_SYS_VIDEO = (
    "You are a prompt engineer for text-to-video models. "
    "You output only comma-separated English tags, never sentences, "
    "never numbering, never explanations."
)


PROMPT_SPECS = (
    {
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
    {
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
    {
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
    {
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
    {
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
    {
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
)

PROMPT_DEFAULTS = {
    spec["key"]: {"system": spec["system"], "user": spec["user"]}
    for spec in PROMPT_SPECS
}

# 提示词方案：只往 system 末尾追加一段「创作要求」，不覆盖客户自定义模板。
# hint 为空 = 完全用默认模板，行为与加方案前一致。
PROMPT_SCHEMES = (
    {
        "key": "default",
        "name": "默认（通用短剧）",
        "hint": "",
    },
    {
        "key": "cinematic",
        "name": "真人短剧 · 强画面感",
        "hint": ("画面优先：每段都要有明确的空间关系、景别变化和人物动作细节；"
                 "能拍出来的动作优先于解释性叙述；光线与色调写具体"
                 "（时间、光源、冷暖、质感），不写心理活动。"),
    },
    {
        "key": "keep_all",
        "name": "真人短剧 · 不删减",
        "hint": ("完整保留：原剧本的每一句台词、每一个剧情节点都必须保留；"
                 "不许合并、删减、跳过或概括；段落数不减少，台词逐句落到镜头上，"
                 "宁可镜头多一点，也不要丢内容。"),
    },
    {
        "key": "fast",
        "name": "快节奏 · 短句",
        "hint": ("快节奏：句子短、动作利落，每段都要有钩子；删掉铺垫性的空镜与"
                 "解释性台词，冲突前移；镜头秒数偏短、切换更密，情绪直接给到脸上。"),
    },
)
PROMPT_SCHEME_DEFAULT = "default"
PROMPT_SCHEME_HINTS = {s["key"]: s["hint"] for s in PROMPT_SCHEMES}
# 纠错只做文本校对、资产卡是结构化提取，都不吃创作方案，避免互相打架。
_SCHEME_KEYS = ("polish", "product", "storyboard", "video")


def scheme_hint(scheme: str) -> str:
    return PROMPT_SCHEME_HINTS.get(str(scheme or "").strip(), "")


def apply_scheme(prompts: dict | None, scheme: str) -> dict:
    """把方案要求追加到 system 末尾；客户改过的模板原样保留在前面。"""
    out = {k: dict(v) for k, v in (prompts or {}).items()
           if isinstance(v, dict)}
    hint = scheme_hint(scheme)
    if not hint:
        return out
    for key in _SCHEME_KEYS:
        spec = PROMPT_DEFAULTS[key]
        item = out.get(key) or {}
        system = str(item.get("system") or spec["system"]).rstrip()
        merged = dict(item)
        merged["system"] = f"{system}\n\n【创作方案】\n{hint}"
        out[key] = merged
    return out


def _render_prompt(key: str, prompts: dict | None = None,
                   **values) -> tuple[str, str]:
    """默认模板 + 客户覆盖；用 $ 占位符，避免 JSON 花括号被 format 吃掉。"""
    spec = PROMPT_DEFAULTS[key]
    override = (prompts or {}).get(key) or {}
    system = str(override.get("system") or spec["system"])
    user_tpl = str(override.get("user") or spec["user"])
    try:
        user = Template(user_tpl).safe_substitute(**values)
    except ValueError:
        user = user_tpl
    return system, user


def _prompt_fix(text: str, prompts: dict | None = None) -> tuple[str, str]:
    return _render_prompt("fix", prompts, text=text)


def _prompt_polish(text: str, prompts: dict | None = None) -> tuple[str, str]:
    return _render_prompt("polish", prompts, text=text)


def _prompt_product(text: str, product: str,
                    prompts: dict | None = None) -> tuple[str, str]:
    return _render_prompt("product", prompts, text=text, product=product)


def _prompt_storyboard(cards: list[SegmentCard],
                       prompts: dict | None = None) -> tuple[str, str]:
    lines: list[str] = []
    for c in cards:
        lines.append(f"### 第{c.index}段 [{fmt_tc(c.start)}-{fmt_tc(c.end)}]")
        lines.append(c.source_text or "（本段没有正文，按上下文补一个过场镜头）")
        lines.append("")
    seg_text = "\n".join(lines).strip()
    return _render_prompt("storyboard", prompts, seg_text=seg_text)


def _prompt_assets(storyboard: str, cards: list[SegmentCard],
                   prompts: dict | None = None) -> tuple[str, str]:
    tags = []
    for c in cards:
        tags.append(f"第{c.index}段：角色={'、'.join(c.characters) or '无'}；"
                    f"场景={'、'.join(c.scenes) or '无'}；"
                    f"道具={'、'.join(c.props) or '无'}")
    return _render_prompt("assets", prompts, tags="\n".join(tags),
                          storyboard=storyboard[:6000])


def _prompt_video(cards: list[SegmentCard], assets: dict,
                  prefix: str = "",
                  prompts: dict | None = None) -> tuple[str, str]:
    """S09：每段一条英文视频提示词。

    prefix 只作为「风格基线」给模型参考，最终拼接仍由 compose_prompt 做，
    避免模型把前缀吃掉或重复写两遍。
    """
    asset_bits = []
    for role in (assets.get("角色") or [])[:8]:
        if isinstance(role, dict):
            asset_bits.append(f"角色 {role.get('名称','')}："
                              f"{role.get('英文形象tag') or role.get('固定特征') or ''}")
    for sc in (assets.get("场景") or [])[:8]:
        if isinstance(sc, dict):
            asset_bits.append(f"场景 {sc.get('名称','')}："
                              f"{sc.get('英文场景tag') or sc.get('固定特征') or ''}")
    for pr in (assets.get("道具") or [])[:8]:
        if isinstance(pr, dict):
            asset_bits.append(f"道具 {pr.get('名称','')}："
                              f"{pr.get('英文道具tag') or pr.get('说明') or ''}")

    seg_lines = []
    for c in cards:
        seg_lines.append(f"### 第{c.index}段（{c.duration}秒）")
        if c.setting_scene:
            seg_lines.append(f"场景：{c.setting_scene}")
        for s in c.shots:
            seg_lines.append(f"镜头：{s.shot_type or ''} {s.action}".strip())
        for d in c.dialogue:
            seg_lines.append(f"台词（{d.speaker or '旁白'}）：{d.text}")
        seg_lines.append("")

    style_hint = f"\n【客户指定的风格前缀（参考，不要原样重复）】\n{prefix}\n" if prefix.strip() else ""
    return _render_prompt(
        "video", prompts,
        style_hint=style_hint,
        asset_bits="\n".join(asset_bits) or "（无）",
        seg_lines="\n".join(seg_lines))


# ======================================================================
#  六、引擎校验与单次调用
# ======================================================================

def engine_problem(engine: str, settings: dict | None = None,
                   api_keys: dict[str, str] | None = None) -> str:
    """开跑前把「这台引擎还缺什么」说清。返回空串表示没问题。"""
    spec = gm.get_engine(engine, settings)
    if spec is None:
        return f"未知引擎：{engine}"
    if spec.kind != "api":
        return f"{spec.label} 走浏览器通道，当前版本没接通，请改用 API 引擎。"
    if engine == gm.CUSTOM_KEY:
        if not spec.base_url.strip():
            return ("还没填「接口地址」。\n\n"
                    "填成 https://api.xxx.com/v1 这样（带不带 /v1 都能识别），"
                    "本机模型填 http://127.0.0.1:11434/v1。")
        if not spec.model.strip():
            return ("还没填「模型名」。\n\n"
                    "它就是你填的接口文档里 model 那一栏的值，例如 gpt-4o-mini。")
        if not (api_keys or {}).get(engine, "").strip() \
                and not gm.is_local_url(spec.base_url):
            return f"还没填 {spec.label} 的接口 Key。"
        return ""
    if not (api_keys or {}).get(engine, "").strip():
        return (f"还没填 {spec.label} 的接口 Key。\n\n"
                "在这页「AI 引擎与接口 Key」里填写并保存后再生成。")
    return ""


def _retryable(text: str) -> bool:
    """401/403/余额不足这类重试也没用，别拿客户额度反复撞墙。"""
    low = str(text or "").lower()
    return not any(k in low for k in (
        "401", "403", "invalid api key", "unauthorized", "forbidden",
        "余额", "欠费", "未配置", "没有 key", "模型不存在", "not found",
    ))


class _Runner:
    """把「调用 + 记日志 + 停表」收在一处，主流程读起来才像流程。"""

    def __init__(self, engine: str, api_keys, models, settings,
                 timeout: float, progress, should_stop, total_steps: int,
                 retries: int = 1):
        self.spec = gm.get_engine(engine, settings)
        self.engine = engine
        self.api_keys = api_keys or {}
        self.models = models or {}
        self.timeout = timeout
        self.progress = progress
        self.should_stop = should_stop
        self.total_steps = max(1, total_steps)
        self.retries = max(0, int(retries))
        self.done = 0

    def stop_requested(self) -> bool:
        try:
            return bool(self.should_stop and self.should_stop())
        except Exception:                                  # noqa: BLE001
            return False

    def tick(self, label: str, advance: bool = True):
        if advance:
            self.done += 1
        if self.progress:
            try:
                self.progress(min(self.done, self.total_steps),
                              self.total_steps, label)
            except Exception:                              # noqa: BLE001
                pass

    def ask(self, system: str, user: str, label: str,
            temperature: float = 0.6) -> tuple[bool, str]:
        """返回 (成功, 正文或错误原因)。失败按 retries 重试，但 401/余额不足不重试。"""
        self.tick(label, advance=False)
        attempts = self.retries + 1
        last = "接口没有返回内容"
        for i in range(attempts):
            if i and self.stop_requested():
                return False, "已手动停止"
            ok, text, note = gm.chat_completion(
                self.spec, system, user,             # type: ignore[arg-type]
                api_keys=self.api_keys, models=self.models,
                temperature=temperature, timeout=self.timeout)
            if ok:
                cleaned = _clean_model_text(text)
                if cleaned:
                    if i:
                        self.tick(f"{label}（第 {i + 1} 次重试成功）", advance=False)
                    return True, cleaned
                last = "接口返回了空内容"
            else:
                last = text or note or "接口没有返回内容"
            if i < attempts - 1 and not _retryable(last):
                break
            if i < attempts - 1:
                time.sleep(min(1.5 * (i + 1), 4.0))
        return False, last


# ======================================================================
#  七、主流程
# ======================================================================

def _stopped(result: DramaScriptResult) -> DramaScriptResult:
    """标记手动停止，并留一条可读原因（否则界面只能报「未知原因」）。"""
    result.stopped = True
    msg = "已手动停止，本次为不完整结果"
    if msg not in result.errors:
        result.errors.append(msg)
    return result


def run_pipeline(source: str, *,
                 engine: str = "deepseek",
                 api_keys: dict[str, str] | None = None,
                 models: dict[str, str] | None = None,
                 settings: dict | None = None,
                 segment_seconds: int = 10,
                 target_count: int = 0,
                 product: str = "",
                 do_fix: bool = True,
                 do_polish: bool = True,
                 do_product: bool = True,
                 do_assets: bool = True,
                 do_video: bool = True,
                 prefix: str = "",
                 suffix: str = "",
                 prompts: dict | None = None,
                 progress: Callable[[int, int, str], None] | None = None,
                 should_stop: Callable[[], bool] | None = None,
                 retries: int = 1,
                 timeout: float = 180.0) -> DramaScriptResult:
    """跑完整条文本流水线。失败会写进 errors，不抛异常。"""
    seconds = int(segment_seconds if segment_seconds in SEGMENT_SECONDS else 10)
    result = DramaScriptResult(
        source=_norm(source), engine=engine, segment_seconds=seconds,
        prefix=(prefix or "").strip(), suffix=(suffix or "").strip(),
        started_at=datetime.now().strftime("%Y-%m-%d %H:%M"))

    spec = gm.get_engine(engine, settings)
    result.engine_label = spec.label if spec else engine

    problem = engine_problem(engine, settings, api_keys)
    if problem:
        result.errors.append(problem)
        return result
    if not result.source:
        result.errors.append("剧本是空的，先粘贴或导入一份剧本。")
        return result

    # 已经是一份分镜稿：跳过所有文本改写，直接补资产与视频提示词。
    pre_cards = parse_storyboard(result.source)
    already_storyboard = bool(pre_cards)

    steps = 0
    if not already_storyboard:
        if do_fix:
            steps += 1
        if do_polish:
            steps += 1
        if do_product and product.strip():
            steps += 1
        steps += 1                                  # 拉片分镜（必跑）
    if do_assets:
        steps += 1
    if do_video:
        steps += 1
    steps = max(1, steps)

    runner = _Runner(engine, api_keys, models, settings, timeout,
                     progress, should_stop, steps, retries=retries)
    result.logs.append(f"引擎：{result.engine_label}；每段 {seconds} 秒")

    text = result.source
    if already_storyboard:
        result.logs.append("检测到已经是分镜稿：跳过纠错 / 洗稿 / 产品替换 / 拉片")
        result.working_text = text
        cards = pre_cards
        runner.done = steps - (1 if do_assets else 0) - (1 if do_video else 0)
    else:
        # S01 纠错
        if do_fix:
            if runner.stop_requested():
                return _stopped(result)
            ok, out = runner.ask(*_prompt_fix(text, prompts), "S01 纠错")
            if ok:
                text = out
                result.logs.append("S01 纠错完成")
            else:
                result.errors.append(f"纠错没跑通，已保留原文继续：{out}")
                result.logs.append(f"S01 跳过：{out}")
            runner.tick("S01 纠错")
            result.fixed_text = text

        # S02 洗稿
        if do_polish:
            if runner.stop_requested():
                return _stopped(result)
            ok, out = runner.ask(*_prompt_polish(text, prompts), "S02 洗稿", 0.8)
            if ok:
                text = out
                result.logs.append("S02 洗稿完成")
            else:
                result.errors.append(f"洗稿没跑通，已保留上一版继续：{out}")
                result.logs.append(f"S02 跳过：{out}")
            runner.tick("S02 洗稿")
            result.polished_text = text

        # S03 产品替换
        if do_product and product.strip():
            if runner.stop_requested():
                return _stopped(result)
            ok, out = runner.ask(*_prompt_product(text, product.strip(), prompts),
                                 "S03 产品替换", 0.7)
            if ok:
                # 【植入报告】是给人看的，不是剧本正文 —— 不剥掉会被当成
                # 最后一段戏去拉片，凭空多出一段「报告镜头」。
                text, report = _split_product_output(out)
                result.product_report = report
                result.logs.append(f"S03 产品替换完成（{product.strip()}）")
                if report:
                    result.logs.append("植入报告：" + report.splitlines()[0][:60])
            else:
                result.errors.append(f"产品替换没跑通，已保留上一版继续：{out}")
            runner.tick("S03 产品替换")

        result.working_text = text
        cards = split_script(text, seconds, target_count)
        if not cards:
            result.errors.append("分段失败：剧本里没有可用的句子。")
            return result
        result.logs.append(f"分成 {len(cards)} 段，每段 {seconds} 秒")

        # S04 拉片分镜：分批调用，段号原样带回
        if runner.stop_requested():
            _stopped(result)
            return result
        cards = _storyboard_in_batches(runner, cards, result, prompts)
        runner.tick("S04 拉片分镜")

    result.segments = cards

    # S05–S07 资产卡
    if do_assets:
        if runner.stop_requested():
            _stopped(result)
            return result
        storyboard = render_storyboard(cards)
        ok, out = runner.ask(*_prompt_assets(storyboard, cards, prompts), "S05–S07 资产卡")
        if ok:
            data = _json_block(out)
            if data:
                result.assets = data
                result.logs.append(
                    f"资产卡完成：角色 {len(data.get('角色') or [])}、"
                    f"场景 {len(data.get('场景') or [])}、"
                    f"道具 {len(data.get('道具') or [])}")
            else:
                result.errors.append("资产卡返回的不是合法 JSON，已跳过（分镜正文不受影响）")
        else:
            result.errors.append(f"资产卡没跑通，已跳过：{out}")
        runner.tick("S05–S07 资产卡")

    # S09 视频提示词
    if do_video:
        if runner.stop_requested():
            _stopped(result)
            return result
        _fill_video_prompts(runner, cards, result, prompts)

    # S11 前缀 + 正文 + 后缀
    for c in cards:
        if c.video_prompt:
            c.video_body = c.video_body or c.video_prompt
            c.video_prompt = compose_prompt(result.prefix, c.video_body,
                                            result.suffix)
    return result


def _step_fail(result: DramaScriptResult, step: str,
               msg: str) -> DramaScriptResult:
    """单步失败时保留旧结果，只把失败写进契约字段。"""
    result.last_step = step
    result.last_step_ok = False
    result.last_step_note = msg
    if msg not in result.errors:
        result.errors.append(msg)
    result.logs.append(f"{step} 重跑失败：{msg}")
    return result


def rerun_step(result: DramaScriptResult | None, step: str, *,
               source: str = "",
               engine: str = "",
               api_keys: dict[str, str] | None = None,
               models: dict[str, str] | None = None,
               settings: dict | None = None,
               product: str = "",
               prefix: str | None = None,
               suffix: str | None = None,
               prompts: dict | None = None,
               segment_seconds: int | None = None,
               target_count: int = 0,
               retries: int = 1,
               progress: Callable[[int, int, str], None] | None = None,
               should_stop: Callable[[], bool] | None = None,
               timeout: float = 180.0) -> DramaScriptResult:
    """只重跑一步。

    语义：
      · S01/S02/S03 成功后，下游文本/分镜/资产/提示词全部失效，界面要把
        S02–S11 标回待运行；不拿旧分镜冒充新文本的结果。
      · S04 成功后，资产与视频提示词失效；S05–S07 只影响资产；S09 只影响
        视频提示词；S11 只重新拼前后缀。
      · 失败时返回**原结果**，旧分镜不丢，只写 last_step_ok / errors。
    """
    allowed = {"fix", "polish", "product", "storyboard", "assets",
               "video", "concat"}
    step = str(step or "")
    if result is None:
        result = DramaScriptResult(
            source=_norm(source), engine=engine or "deepseek",
            segment_seconds=int(segment_seconds or 10),
            started_at=datetime.now().strftime("%Y-%m-%d %H:%M"))
    if step not in allowed:
        return _step_fail(result, step, f"未知步骤：{step}")
    if not result.source and source.strip():
        result.source = _norm(source)

    eng = engine or result.engine or "deepseek"
    spec = gm.get_engine(eng, settings)
    result.engine = eng
    result.engine_label = spec.label if spec else eng
    problem = engine_problem(eng, settings, api_keys)
    if problem:
        return _step_fail(result, step, problem)

    work = copy.deepcopy(result)
    if prefix is not None:
        work.prefix = prefix.strip()
    if suffix is not None:
        work.suffix = suffix.strip()
    seconds = int(segment_seconds if segment_seconds in SEGMENT_SECONDS
                  else work.segment_seconds)
    runner = _Runner(eng, api_keys, models, settings, timeout, progress,
                     should_stop, 1, retries=retries)

    def ok(note: str) -> DramaScriptResult:
        work.last_step = step
        work.last_step_ok = True
        work.last_step_note = note
        work.logs.append(note)
        return work

    def fail(msg: str) -> DramaScriptResult:
        result.stopped = bool(runner.stop_requested()) or result.stopped
        return _step_fail(result, step, msg)

    if runner.stop_requested():
        return fail("已手动停止")

    # S01 纠错：从原稿重来，下游全部失效
    if step == "fix":
        text = _norm(source) or work.source
        if not text:
            return fail("剧本是空的，先粘贴或导入一份剧本")
        ok_call, out = runner.ask(*_prompt_fix(text, prompts), "S01 纠错")
        if not ok_call:
            return fail(f"纠错没跑通：{out}")
        work.source = text
        work.fixed_text = out
        work.polished_text = ""
        work.working_text = ""
        work.product_report = ""
        work.segments = []
        work.assets = {}
        return ok("S01 已重跑；S02–S11 需要重新运行")

    # S02 洗稿：优先用 S01 的结果，没有就从原稿开始
    if step == "polish":
        text = work.fixed_text or work.source
        if not text:
            return fail("没有可洗稿的文本，先跑 S01 或粘贴剧本")
        ok_call, out = runner.ask(*_prompt_polish(text, prompts), "S02 洗稿", 0.8)
        if not ok_call:
            return fail(f"洗稿没跑通：{out}")
        work.polished_text = out
        work.working_text = ""
        work.product_report = ""
        work.segments = []
        work.assets = {}
        return ok("S02 已重跑；S03–S11 需要重新运行")

    # S03 产品替换
    if step == "product":
        text = work.polished_text or work.fixed_text or work.source
        product = product.strip()
        if not product:
            return fail("没有填产品名，S03 无法重跑")
        if not text:
            return fail("没有可替换的文本，先跑 S01/S02 或粘贴剧本")
        ok_call, out = runner.ask(*_prompt_product(text, product, prompts),
                                  "S03 产品替换", 0.7)
        if not ok_call:
            return fail(f"产品替换没跑通：{out}")
        work.working_text, work.product_report = _split_product_output(out)
        work.segments = []
        work.assets = {}
        return ok("S03 已重跑；S04–S11 需要重新运行")

    # S04 拉片分镜
    if step == "storyboard":
        text = (work.working_text or work.polished_text or work.fixed_text
                or work.source)
        if not text:
            return fail("没有可拉片的文本，先跑前面的文本步骤或粘贴剧本")
        cards = split_script(text, seconds, target_count)
        if not cards:
            return fail("分段失败：剧本里没有可用的句子")
        work.working_text = text
        work.segment_seconds = seconds
        work.segments = _storyboard_in_batches(runner, cards, work, prompts)
        work.assets = {}
        for c in work.segments:
            c.video_prompt = ""
            c.video_body = ""
            c.video_error = ""
        if not work.segments:
            return fail("没有拿到任何分镜")
        note = f"S04 已重跑（{len(work.segments)} 段）；S05–S11 需要重新运行"
        if work.errors:
            note += f"；有 {len(work.errors)} 条批次异常"
        return ok(note)

    # S05–S07 资产卡
    if step == "assets":
        if not work.segments:
            return fail("还没有分镜，先跑 S04 分镜提取")
        storyboard = render_storyboard(work.segments)
        ok_call, out = runner.ask(*_prompt_assets(storyboard, work.segments, prompts),
                                  "S05–S07 资产卡")
        if not ok_call:
            return fail(f"资产卡没跑通：{out}")
        data = _json_block(out)
        if not data:
            return fail("资产卡返回的不是合法 JSON")
        work.assets = data
        return ok(
            f"S05–S07 已重跑：角色 {len(data.get('角色') or [])}、"
            f"场景 {len(data.get('场景') or [])}、道具 {len(data.get('道具') or [])}")

    # S09 视频提示词
    if step == "video":
        if not work.segments:
            return fail("还没有分镜，先跑 S04 分镜提取")
        for c in work.segments:
            c.video_prompt = ""
            c.video_body = ""
            c.video_error = ""
        _fill_video_prompts(runner, work.segments, work, prompts)
        for c in work.segments:
            if c.video_body:
                c.video_prompt = compose_prompt(work.prefix, c.video_body,
                                                work.suffix)
        got = sum(1 for c in work.segments if c.video_prompt)
        if not got:
            return fail("没有拿到任何视频提示词")
        note = f"S09 已重跑：{got}/{len(work.segments)} 段"
        if got < len(work.segments):
            note += "；缺失段已标红"
        return ok(note)

    # S11 前缀 + 正文 + 后缀
    if not work.segments:
        return fail("还没有分镜，先跑 S04 分镜提取")
    got = 0
    for c in work.segments:
        body = c.video_body or c.video_prompt
        if body:
            c.video_prompt = compose_prompt(work.prefix, body, work.suffix)
            got += 1
    if not got:
        return fail("还没有视频提示词，先跑 S09")
    return ok(f"S11 已重跑：{got}/{len(work.segments)} 段提示词已重新拼接")


def _storyboard_in_batches(runner: _Runner, cards: list[SegmentCard],
                           result: DramaScriptResult,
                           prompts: dict | None = None) -> list[SegmentCard]:
    """分批拉片，避免一次输出太长被截断。

    每批最多 4 段 / 约 3500 字。某一批失败时保留该批原始段落并标注原因 ——
    绝不拿模型风格的空话补一个假分镜。
    """
    out: list[SegmentCard] = []
    batch: list[SegmentCard] = []
    size = 0
    batches: list[list[SegmentCard]] = []
    for c in cards:
        n = _chars(c.source_text)
        if batch and (len(batch) >= 4 or size + n > 3500):
            batches.append(batch)
            batch, size = [], 0
        batch.append(c)
        size += n
    if batch:
        batches.append(batch)

    for i, group in enumerate(batches, 1):
        if runner.stop_requested():
            _stopped(result)
            out.extend(group)                    # 剩余段落原样保留
            continue
        ok, text = runner.ask(*_prompt_storyboard(group, prompts), f"S04 分镜（第 {i} 批）", 0.5)
        parsed = parse_storyboard(text, renumber=False) if ok else []
        got = {c.index: c for c in parsed}
        # 模型偶尔会从 1 重新编号：段号全对不上时按出现顺序对齐，
        # 但只在条数一致时这么做，否则宁可标失败也不张冠李戴。
        if parsed and not (set(got) & {c.index for c in group}) \
                and len(parsed) == len(group):
            got = {c.index: parsed[k] for k, c in enumerate(group)}
        for c in group:
            card = got.get(c.index)
            if card is None:
                # 模型没给这一段：保留原文并明确标失败，不补假镜头
                c.video_error = ""
                c.shots = []
                c.dialogue = []
                result.errors.append(
                    f"第 {c.index} 段没拿到分镜（模型漏段），已保留原段落文本")
                out.append(c)
                continue
            card.source_text = c.source_text
            card.start, card.end = c.start, c.end
            out.append(card)
    out.sort(key=lambda c: c.index)
    for i, c in enumerate(out, 1):
        c.index = i
    return out


def _fill_video_prompts(runner: _Runner, cards: list[SegmentCard],
                        result: DramaScriptResult,
                        prompts: dict | None = None):
    """S09：按批生成英文视频提示词，行首「第N段|」对齐。"""
    groups = [cards[i:i + 4] for i in range(0, len(cards), 4)] or [[]]
    for gi, group in enumerate(groups, 1):
        if not group:
            continue
        if runner.stop_requested():
            _stopped(result)
            for c in group:
                if not c.video_prompt:
                    c.video_error = "已手动停止"
            continue
        ok, text = runner.ask(*_prompt_video(group, result.assets, result.prefix, prompts),
                              f"S09 视频提示词（第 {gi} 批）", 0.4)
        if not ok:
            for c in group:
                c.video_error = f"接口没返回：{text}"
            result.errors.append(f"第 {gi} 批视频提示词失败：{text}")
            continue
        mapping = _parse_video_output(text, group)
        for c in group:
            body = (mapping.get(c.index) or "").strip(" ,，")
            if body:
                c.video_prompt = body
                c.video_body = body
                c.video_error = ""
            else:
                c.video_error = "模型没给这一段提示词"
    runner.tick("S09 视频提示词")


def _parse_video_output(text: str, cards: list[SegmentCard]) -> dict[int, str]:
    """解析「第N段|…」。模型不按格式时按出现顺序对齐。"""
    out: dict[int, str] = {}
    loose: list[str] = []
    for line in _norm(text).splitlines():
        line = line.strip().strip("`")
        if not line:
            continue
        m = re.match(r"^[\-\*\d\s]*第\s*(\d+)\s*段\s*[|｜:：\-\s]+(.+)$", line)
        if m:
            out[int(m.group(1))] = m.group(2).strip()
        else:
            # 去掉可能的编号前缀，其余当正文
            body = re.sub(r"^[\-\*\d.\s]+", "", line)
            if re.search(r"[A-Za-z]{3}", body):
                loose.append(body)
    if not out and loose:
        for c, body in zip(cards, loose):
            out[c.index] = body
    return out


def compose_prompt(prefix: str, body: str, suffix: str) -> str:
    """前缀 + 正文 + 后缀。英文 tag 之间用逗号接，避免出现双逗号。"""
    parts = [p.strip().strip(",，") for p in (prefix, body, suffix) if p and p.strip()]
    return ", ".join(parts)


# ======================================================================
#  八、输出目录
# ======================================================================

def output_dir() -> Path:
    """默认导出目录：%APPDATA%/TrafficCatcher/drama_script/"""
    try:
        from . import branding
        base = branding.app_data_dir()
    except Exception:                                      # noqa: BLE001
        import os
        base = Path(os.environ.get("APPDATA") or str(Path.home())) / "TrafficCatcher"
    d = base / "drama_script"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ======================================================================
#  九、剧本资产库（每次生成留档，缩略图另存快照）
# ======================================================================

_ASSET_FIELDS = {
    "角色": ("characters", ("定位", "固定特征")),
    "场景": ("scenes", ("类型", "固定特征")),
    "道具": ("props", ("说明",)),
}


def asset_library_dir() -> Path:
    d = output_dir() / "资产库"
    d.mkdir(parents=True, exist_ok=True)
    return d


def asset_entry_id(result: DramaScriptResult) -> str:
    """同一次运行固定同一个 id：重跑生图只刷新缩略图，不会多出一条。"""
    stamp = re.sub(r"[^0-9]", "", result.started_at or "")
    if not stamp:
        stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    digest = hashlib.sha1(_norm(result.source).encode("utf-8")).hexdigest()[:6]
    return f"{stamp}-{digest}"


def _safe_name(text: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", str(text or "")).strip("_")
    return cleaned[:24] or "素材"


def save_asset_entry(result: DramaScriptResult, title: str = "",
                     images: dict | None = None) -> Path | None:
    """把一次结果的资产卡与分镜图整理成一条资产库记录。

    · 分镜图目录是全剧共享、每次覆盖的，所以必须在保存时复制快照；
    · 每个资产取它第一次出现那段的图当缩略图，找不到就留空。
    """
    if not (result and result.segments):
        return None
    root = asset_library_dir() / asset_entry_id(result)
    root.mkdir(parents=True, exist_ok=True)

    assets = result.assets if isinstance(result.assets, dict) else {}
    images = images or {}
    appear: dict[str, dict[str, list[int]]] = {}
    thumbs: dict[str, dict[str, str]] = {}
    for kind, (attr, _fields) in _ASSET_FIELDS.items():
        for item in assets.get(kind) or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("名称") or "").strip()
            if not name:
                continue
            segs = [s.index for s in result.segments
                    if name in (getattr(s, attr, None) or [])]
            appear.setdefault(kind, {})[name] = segs
            src = None
            for idx in (segs or [result.segments[0].index]):
                p = Path(str(images.get(idx) or ""))
                if str(p) and p.is_file():
                    src = p
                    break
            if src is None:
                continue
            dest = root / f"{kind}_{_safe_name(name)}{src.suffix or '.png'}"
            try:
                shutil.copyfile(src, dest)
            except OSError:
                continue
            thumbs.setdefault(kind, {})[name] = dest.name

    first_line = next((ln.strip() for ln in _norm(result.source).splitlines()
                       if ln.strip()), "")
    entry = {
        "id": root.name,
        "created": result.started_at or datetime.now().strftime("%Y-%m-%d %H:%M"),
        "title": (title or first_line or "未命名剧本")[:28],
        "segments": len(result.segments),
        "engine": result.engine_label or result.engine,
        "assets": assets,
        "appear": appear,
        "thumbs": thumbs,
    }
    (root / "entry.json").write_text(
        json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")
    return root


def load_asset_entries() -> list[dict]:
    """按时间倒序列出资产库记录；坏文件跳过，不影响别的记录。"""
    items: list[dict] = []
    for path in asset_library_dir().glob("*/entry.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        data["dir"] = str(path.parent)
        items.append(data)
    items.sort(key=lambda x: str(x.get("created") or ""), reverse=True)
    return items



# ======================================================================
#  十、导出
# ======================================================================

def to_markdown(result: DramaScriptResult) -> str:
    lines = [
        "# 短剧分镜稿",
        "",
        f"- 生成时间：{result.started_at}",
        f"- 引擎：{result.engine_label or result.engine}",
        f"- 每段时长：{result.segment_seconds} 秒　共 {len(result.segments)} 段",
        f"- 角色 {len(result.assets.get('角色') or [])} / "
        f"场景 {len(result.assets.get('场景') or [])} / "
        f"道具 {len(result.assets.get('道具') or [])}",
        "",
        "## 分镜总览",
        "",
        "| 段落 | 视频生成提示词 | 角色 | 场景 | 道具 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in result.to_rows():
        cells = [str(row[k]).replace("|", "/") for k in
                 ("段落", "视频生成提示词", "角色", "场景", "道具")]
        lines.append("| " + " | ".join(cells) + " |")
    lines += ["", "## 分镜正文", ""]
    for c in result.segments:
        lines.append(render_segment(c))
        lines.append("")
    if result.assets:
        lines += ["## 资产卡", "", "```json",
                  json.dumps(result.assets, ensure_ascii=False, indent=2), "```", ""]
    if result.product_report:
        lines += ["## 植入报告", "", result.product_report, ""]
    if result.errors:
        lines += ["## 异常", ""] + [f"- {e}" for e in result.errors] + [""]
    return "\n".join(lines)


def export_markdown(result: DramaScriptResult, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_markdown(result), encoding="utf-8")
    return path


def export_excel(result: DramaScriptResult, path: str | Path) -> Path:
    """导出 Excel：分镜总览 / 分镜正文 / 角色 / 场景 / 道具 / 异常。"""
    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill
    except ImportError as e:                               # pragma: no cover
        raise ImportError("导出 Excel 需要 openpyxl：pip install openpyxl") from e

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="374151")

    def sheet(ws, headers: list[str], rows: list[list]):
        ws.append(headers)
        for c in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=c)
            cell.font = head_font
            cell.fill = head_fill
        for r in rows:
            ws.append(r)
        for col in ws.columns:
            width = max((len(str(c.value)) for c in col if c.value is not None),
                        default=8)
            ws.column_dimensions[col[0].column_letter].width = min(max(width + 4, 10), 70)

    ws = wb.active
    ws.title = "分镜总览"
    keys = ["段落", "视频生成提示词", "角色", "场景", "道具"]
    sheet(ws, keys, [[r.get(k, "") for k in keys] for r in result.to_rows()])

    ws2 = wb.create_sheet("分镜正文")
    rows2 = []
    for c in result.segments:
        rows2.append([f"第{c.index}段", fmt_tc(c.start), fmt_tc(c.end),
                      c.setting_characters, c.setting_scene, c.setting_mood,
                      " / ".join(f"{s.no} {s.shot_type} {s.seconds}s {s.action}"
                                 for s in c.shots),
                      " / ".join(f"{d.speaker}：{d.text}" for d in c.dialogue),
                      "、".join(c.characters), "、".join(c.scenes),
                      "、".join(c.props), c.video_error or ""])
    sheet(ws2, ["段落", "开始", "结束", "整体角色", "整体场景", "情绪",
                "镜头", "台词", "角色", "场景", "道具", "备注"],
          rows2 or [["（没有分镜）"] + [""] * 11])

    for title, key, cols in (
            ("角色", "角色", ["名称", "定位", "固定特征", "英文形象tag"]),
            ("场景", "场景", ["名称", "类型", "固定特征", "英文场景tag"]),
            ("道具", "道具", ["名称", "出现段落", "说明", "英文道具tag"])):
        wsx = wb.create_sheet(title)
        rows = result.assets.get(key) or []
        data = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            data.append([
                item.get("名称", ""), item.get("定位", "") or item.get("类型", ""),
                item.get("固定特征", "") or item.get("说明", ""),
                item.get("英文形象tag", "") or item.get("英文场景tag", "")
                or item.get("英文道具tag", ""),
            ])
        sheet(wsx, cols, data or [["（没有提取到）"] + [""] * 3])

    if result.product_report:
        ws6 = wb.create_sheet("植入报告")
        sheet(ws6, ["段落 / 方式 / 台词"], [[line]
                                          for line in result.product_report.splitlines()
                                          if line.strip()])
    if result.errors:
        ws5 = wb.create_sheet("异常")
        sheet(ws5, ["异常"], [[e] for e in result.errors[:200]])

    wb.save(path)
    return path
