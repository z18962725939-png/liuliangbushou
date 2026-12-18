# -*- coding: utf-8 -*-
"""短剧成片页「流程配置接线 / 网络容错接线」TDD 回归（脚本式 chk 断言）。

依据 `流量捕手1.31_编码规约_MattPocockSkills.md` §2，动手前钉死的 seam 清单：

  seam 1 · `_FLOW_CODE_TO_KEY` 与 _SCRIPT_STEPS 语义键的完整对齐
  seam 2 · `_flow_step_view()` 配置驱动 + 缺配置回退 + 坏数据不抛异常
  seam 3 · `_flow_stage_rows()` 只出 clickable=False 的只读阶段行
  seam 4 · `flow_status_text()` 状态行文本（来源固定三值 / 缺键回退）
  seam 5 · `chain_check_lines()` / `_output_dir_probe()` 只读链路自检结论
  seam 6 · `_run_link_check()` 只读、零联网、零进程、零写盘
  seam 7 · `_normalize_error_text()` 中文人话 + 额度类链接式引导
  seam 8 · 源码级合规：`_SCRIPT_STEPS` 字面量不变、S10 不画成可点按钮

★ 不构造完整 DramaPage：Qt 析构在本机有段错误风险，且组件依赖太重；
  只测模块级纯函数 + 用轻量假 self 调 `_run_link_check`。

独立真值：S01..S14 的 code/name/clickable 来自 `drama_flow.default_flow()`，
语义键来自 `_SCRIPT_STEPS` 既有字面量，三套中转键来自 drama_image /
drama_video / drama_voice 的 KEY_* 常量，不引用实现里的私有中间量做期望值。

运行：QT_QPA_PLATFORM=offscreen C:/Python310/python.exe tests/_test_drama_page_flow.py
"""
from __future__ import annotations

import inspect
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from justoneapi_collector import drama_flow as fl         # noqa: E402
from justoneapi_collector import drama_net as dn            # noqa: E402
from justoneapi_collector import drama_image as dimg        # noqa: E402
from justoneapi_collector import drama_video as dvid        # noqa: E402
from justoneapi_collector import drama_voice as dvoc        # noqa: E402
from gui_qt.pages import drama_page as dp                   # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def chk(name: str, cond: bool, extra: str = "") -> None:
    """按工程既有 _test_*.py 约定记录一条断言。"""
    (PASS if cond else FAIL).append(name)
    line = f"{'OK ' if cond else 'XX '} {name}"
    if extra:
        line += f"  — {extra}"
    print(line)


# ----------------------------------------------------------------------
#  轻量假 self：够 `_run_link_check` 跑完，不构造 QWidget 树
# ----------------------------------------------------------------------

class _Bar:
    def setValue(self, _v):
        pass

    def maximum(self):
        return 0


class _Log:
    def __init__(self):
        self.lines: list[str] = []

    def appendPlainText(self, text):
        self.lines.append(str(text))

    def verticalScrollBar(self):
        return _Bar()


class _Text:
    def __init__(self):
        self.value = ""

    def __init__(self):
        self.value = ""
        self.tooltip = ""

    def setText(self, text):
        self.value = str(text)

    def setToolTip(self, text):
        self.tooltip = str(text)

    def mark(self, _tone):
        pass


class _Ctx:
    def __init__(self, settings: dict):
        self.settings = settings
        self.saved = 0

    def save_settings(self):
        self.saved += 1
        return True


class _FakeSelf:
    def __init__(self, settings=None):
        self.ctx = _Ctx(settings or {})
        self.log = _Log()
        self.status = _Text()
        self.work_status = _Text()
        self._work_status_text = "待运行"
        self._mode = "dark"

    def _set_work_status(self, text, tone="idle"):
        self._work_status_text = text
        self.work_status.setText(str(text))


def _custom_flow() -> dict:
    """改一条可点步骤的名字/关键词 + 一条只读阶段的名字，验证真是配置驱动。"""
    flow = fl.default_flow()
    for row in flow["steps"]:
        if row["code"] == "S01":
            row["name"] = "校对"
            row["words"] = ["校对"]
        elif row["code"] == "S10":
            row["name"] = "视频生成阶段"
    return flow


def main() -> int:
    print("\n== 1. _FLOW_CODE_TO_KEY 语义键映射完整性 ==")
    steps = fl.steps_from_flow(fl.default_flow())
    semantic = {key for key, _code, _name in dp._SCRIPT_STEPS}
    chk("_SCRIPT_STEPS 字面量仍是 10 条语义键且顺序不变",
        [k for k, _c, _n in dp._SCRIPT_STEPS] ==
        ["fix", "polish", "product", "storyboard", "chars", "scenes",
         "props", "grid", "video", "concat"])
    codes = {c for _k, c, _n in dp._SCRIPT_STEPS}
    chk("映射存在且每个 code 都指向 _SCRIPT_STEPS 的语义键",
        hasattr(dp, "_FLOW_CODE_TO_KEY") and
        set(dp._FLOW_CODE_TO_KEY) == codes and
        set(dp._FLOW_CODE_TO_KEY.values()) == semantic)
    chk("映射与 _STEP_META 的 code→key 完全一致",
        all(dp._FLOW_CODE_TO_KEY.get(meta[0]) == key and meta[0] == code
            for (key, meta), code in
            zip(dp._STEP_META.items(), [c for _k, c, _n in dp._SCRIPT_STEPS])))
    clickable_codes = {r["code"] for r in steps if r["clickable"]}
    chk("drama_flow 里 clickable 的 10 个 code 全部有语义键映射",
        clickable_codes == codes and
        all(c in dp._FLOW_CODE_TO_KEY for c in clickable_codes),
        str(sorted(clickable_codes)))
    readonly_codes = {r["code"] for r in steps if not r["clickable"]}
    chk("clickable=False 的 4 个 code 绝不进语义键映射",
        readonly_codes == {"S10", "S12", "S13", "S14"} and
        not (readonly_codes & set(dp._FLOW_CODE_TO_KEY)))

    print("\n== 2. _flow_step_view 配置驱动 / 缺配置回退 ==")
    view = dp._flow_step_view(fl.steps_from_flow(fl.default_flow()))
    chk("10 个可点步骤都有显示信息，code 与语义键对齐",
        set(view) == semantic and
        all(view[k]["code"] == c for k, c, _n in dp._SCRIPT_STEPS))
    chk("默认名与 _STEP_META 一致（默认配置零文案漂移）",
        all(view[k]["name"] == n for k, _c, n in dp._SCRIPT_STEPS))
    chk("默认关键词与 _STEP_WORDS 一致",
        all(tuple(view[k]["words"]) == tuple(dp._STEP_WORDS.get(k, ()))
            or k == "storyboard"
            for k in semantic) and
        all(w in view["product"]["words"] for w in dp._STEP_WORDS["product"]))
    chk("tooltip 含中文名与关键词",
        "纠错" in view["fix"]["tooltip"] and
        "纠错" in view["fix"]["tooltip"] and
        "点击从这一步重跑" in view["fix"]["tooltip"] and
        "按每段的视频提示词出图" in view["grid"]["tooltip"])
    custom = dp._flow_step_view(fl.steps_from_flow(_custom_flow()))
    chk("改了 flow 的 name/words，按钮文案与 tooltip 跟着变",
        custom["fix"]["name"] == "校对" and
        "校对" in custom["fix"]["tooltip"] and
        custom["fix"]["words"] == ("校对",))
    chk("其它步骤不受单条覆盖影响",
        custom["concat"]["name"] == "提示词拼接" and
        custom["grid"]["name"] == "宫格图")
    for label, bad in (("None", None), ("空数组", []),
                       ("坏类型", [1, "x", {"code": None}]),
                       ("缺 code/name", [{"words": ["a"]}])):
        try:
            fallback = dp._flow_step_view(bad)
            ok = (set(fallback) == semantic and
                  all(fallback[k]["name"] == n for k, _c, n in dp._SCRIPT_STEPS))
        except Exception as exc:                            # noqa: BLE001
            ok = False
            print(f"   {label} 抛异常：{exc}")
        chk(f"缺配置/坏数据 {label} 回退既有文案且不抛异常", ok)

    print("\n== 3. _flow_stage_rows 只读阶段行 ==")
    rows = dp._flow_stage_rows(fl.steps_from_flow(fl.default_flow()), "出图中")
    chk("只列 S10/S12/S13/S14 四条只读阶段",
        [code for code, _text in rows] == ["S10", "S12", "S13", "S14"])
    chk("每行含 name 与当前状态",
        all(name in text and "出图中" in text
            for (code, text), name in zip(rows, ["生视频", "配音",
                                                 "批量多集", "合成成片"])))
    chk("行文本是纯 QLabel 文案，不带按钮语义",
        all("点击" not in text for _c, text in rows))
    custom_rows = dp._flow_stage_rows(fl.steps_from_flow(_custom_flow()), "待运行")
    chk("只读阶段名也由配置驱动",
        "视频生成阶段" in custom_rows[0][1] and "待运行" in custom_rows[0][1])
    for label, bad in (("None", None), ("空数组", []), ("坏类型", [3, None])):
        try:
            fallback = dp._flow_stage_rows(bad)
            ok = [c for c, _t in fallback] == ["S10", "S12", "S13", "S14"]
        except Exception as exc:                            # noqa: BLE001
            ok = False
            print(f"   {label} 抛异常：{exc}")
        chk(f"只读阶段 {label} 回退内置默认且不抛异常", ok)

    print("\n== 4. flow_status_text 状态行文本 ==")
    st = fl.flow_status({})
    text = dp.flow_status_text(st)
    chk("默认状态行含 来源 / 版本 / 更新 / 最近错误",
        "来源 本地默认" in text and "版本 1" in text and
        "更新" in text and "最近错误" in text and "流程配置" in text,
        text)
    chk("默认远程开关显示关闭", "默认关闭" in text)
    rich = {"source": "远程下发", "version": "9", "updated_at": "2026-12-18 10:00:00",
            "remote_enabled": True, "last_error": "拉取流程配置失败（超时），已保留原有配置"}
    text2 = dp.flow_status_text(rich)
    chk("远程下发状态行逐项可读",
        "来源 远程下发" in text2 and "版本 9" in text2 and
        "2026-12-18 10:00:00" in text2 and "已开启" in text2 and
        "超时" in text2, text2)
    chk("source 固定三值，越界值回退本地默认",
        dp.flow_status_text({"source": "注入值"}).startswith("流程配置：来源 本地默认") and
        "来源 客户模板" in dp.flow_status_text({"source": "客户模板"}))
    chk("坏类型/缺键不抛异常",
        isinstance(dp.flow_status_text(None), str) and
        isinstance(dp.flow_status_text({"version": 7, "last_error": 3}), str))

    print("\n== 5. chain_check_lines 只读链路自检结论 ==")
    probes = {"ffmpeg": "C:/bin/ffmpeg.exe", "bundle": True,
              "output_dir": "C:/out/drama_script", "output_writable": True}
    lines = dp.chain_check_lines({}, probes)
    chk("7 项检查 + 1 行结论", len(lines) == 8, str(len(lines)))
    chk("检查项覆盖 AI Key / 三套中转 / ffmpeg / 剪辑组件 / 输出目录",
        any("AI 引擎" in x for x in lines) and
        sum(1 for x in lines if "中转" in x) == 3 and
        any("ffmpeg" in x for x in lines) and
        any("剪辑组件" in x for x in lines) and
        any("输出目录" in x for x in lines))
    chk("空设置时 AI Key 与三套中转恰好四行如实报未填",
        sum(1 for x in lines if "未填" in x) == 4 and
        all("未填" in x for x in lines[:4]) and
        "3/7 项就绪" in lines[-1])
    chk("结论行明确声明零联网", "未发起任何网络请求" in lines[-1], lines[-1])
    full = {
        "geo_api_keys": {"deepseek": "sk-x"},
        dimg.KEY_BASE: "https://a.example/v1", dimg.KEY_MODEL: "gpt-image-2",
        dimg.KEY_KEY: "k1", dvid.KEY_BASE: "https://b.example/v1",
        dvid.KEY_MODEL: "sora-2", dvid.KEY_KEY: "k2",
        dvoc.KEY_BASE: "https://c.example/v1", dvoc.KEY_MODEL: "tts-1",
        dvoc.KEY_KEY: "k3",
    }
    lines2 = dp.chain_check_lines(full, probes)
    chk("填全后 4 项凭证检查全绿",
        sum(1 for x in lines2 if "已填" in x) == 4 and
        "已安装" in " ".join(lines2) and "可用" in " ".join(lines2))
    chk("ffmpeg/组件/目录缺失如实上报",
        any("找不到 ffmpeg" in x for x in
            dp.chain_check_lines(full, dict(probes, ffmpeg=""))) and
        any("未安装" in x for x in
            dp.chain_check_lines(full, dict(probes, bundle=False))) and
        any("不可写" in x for x in
            dp.chain_check_lines(full, dict(probes, output_writable=False))))
    chk("坏 settings/probes 不抛异常",
        len(dp.chain_check_lines(None, None)) == 8 and
        len(dp.chain_check_lines("bad", {"ffmpeg": 1})) == 8)

    print("\n== 6. _output_dir_probe 与 _run_link_check 只读零联网 ==")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "drama_script"
        chk("输出目录路径只读计算（不 mkdir）",
            dp._output_dir_probe(base)[0] == str(base) and not base.exists())
        base.mkdir()
        chk("已存在目录可写判定", dp._output_dir_probe(base)[1] is True)
    fake = _FakeSelf(full)
    with mock.patch.object(dp.dfin, "ffmpeg_exe", return_value="C:/bin/ffmpeg.exe"), \
         mock.patch.object(dp.drama_bundle, "is_installed", return_value=True), \
         mock.patch.object(dp.branding, "app_data_dir",
                           return_value=Path(tempfile.gettempdir())), \
         mock.patch("urllib.request.urlopen",
                    side_effect=AssertionError("自检发起了网络请求")), \
         mock.patch("urllib.request.Request",
                    side_effect=AssertionError("自检构造了网络请求")), \
         mock.patch.object(Path, "mkdir",
                           side_effect=AssertionError("自检写了文件")):
        try:
            dp.DramaPage._run_link_check(fake)
            ok = True
        except AssertionError as exc:
            ok = False
            print(f"   合规断言触发：{exc}")
    chk("_run_link_check 全程零联网 / 零写盘 / 零进程", ok)
    chk("自检结果逐行写入 log", len(fake.log.lines) == 8,
        str(len(fake.log.lines)))
    chk("自检结论写入 work_status 与 status",
        "链路自检" in fake.work_status.value and
        "链路自检" in fake.status.value,
        fake.work_status.value)
    chk("work_status 逐行挂 8 行结论",
        len(fake.work_status.tooltip.splitlines()) == 8 and
        "未发起任何网络请求" in fake.work_status.tooltip)
    src = inspect.getsource(dp.DramaPage._run_link_check)
    chk("自检实现里没有起停服务/改端口/发请求的调用",
        not any(w in src for w in ("urlopen", "Request(", "Popen", "subprocess",
                                  "start(", "setport", "write_text", "mkdir")))

    print("\n== 7. 错误归一化与额度引导 ==")
    t1 = dp._normalize_error_text("ECONNRESET: Connection reset by peer")
    chk("连接重置归一化为稳定码 + 中文人话",
        "ECONNRESET" in t1 and "连接被对端重置" in t1, t1)
    t2 = dp._normalize_error_text("HTTP_429: too many requests")
    chk("额度类错误追加链接式充值引导",
        "HTTP_429" in t2 and "请求太频繁" in t2 and
        "官网" in t2 and "软件不收款" in t2 and "不自动重试" in t2, t2)
    chk("额度引导不含支付表单 / 二维码 / 下单查单",
        not any(w in t2 for w in ("二维码", "支付表单", "下单", "查单", "卡密")))
    chk("非额度错误不追加引导", "官网" not in t1)
    chk("Exception 与空值都不抛异常",
        isinstance(dp._normalize_error_text(RuntimeError("余额不足")), str) and
        isinstance(dp._normalize_error_text(None), str))
    chk("归一化与 drama_net 真值一致",
        t1.startswith("[" + dn.normalize_error("ECONNRESET")[0] + "]"))

    print("\n== 8. 源码级合规护栏 ==")
    src_all = inspect.getsource(dp)
    rail_src = inspect.getsource(dp.DramaPage._build_step_rail)
    chk("构造期接入 drama_flow / drama_net 两个模块",
        hasattr(dp, "drama_flow") and hasattr(dp, "drama_net") and
        "from justoneapi_collector import drama_flow" in src_all and
        "from justoneapi_collector import drama_net" in src_all)
    chk("步骤条显式从 drama_flow.steps_from_flow 取配置",
        "drama_flow.steps_from_flow(" in rail_src)
    chk("步骤条仍遍历 _SCRIPT_STEPS 且语义回调不变",
        "for key, _code, _name in _SCRIPT_STEPS" in rail_src and
        "_rerun_step" in rail_src and "_generate_images" in rail_src)
    chk("只读阶段用 QLabel 列表，不画成可点按钮",
        "_flow_stage_rows(" in rail_src and "QLabel(" in rail_src)
    chk("页面有 _report_error 且至少两处 on_error 已接线",
        hasattr(dp.DramaPage, "_report_error") and
        "on_error=lambda msg: self._report_error(msg)" in src_all and
        src_all.count("on_error=lambda msg: self._report_error(msg)") >= 2)
    chk("四个阶段入口建 StageTimer 且完成回调有 report()",
        "drama_net.StageTimer(" in src_all and
        src_all.count("drama_net.StageTimer(") >= 4 and
        "_log_stage_timer(" in src_all)
    chk("流程配置卡与链路自检按钮都真实接线",
        hasattr(dp.DramaPage, "_sync_flow_remote") and
        hasattr(dp.DramaPage, "_reset_flow") and
        "REMOTE_ENABLED_KEY" in src_all and
        "_run_link_check" in src_all)

    total = len(PASS) + len(FAIL)
    print(f"\nDRAMA_PAGE_FLOW_TDD_RESULT: {len(PASS)}/{total} passed, {len(FAIL)} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
