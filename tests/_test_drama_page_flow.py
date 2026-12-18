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


class _Btn:
    def __init__(self):
        self.enabled = True

    def setEnabled(self, on):
        self.enabled = bool(on)


class _Combo:
    def __init__(self, key):
        self.key = key

    def currentData(self):
        return self.key


class _Sig:
    def __init__(self):
        self.slots: list = []

    def connect(self, slot):
        self.slots.append(slot)


class _FakeWorker:
    """只截获 job，不真起 QThread：验证接线与浅拷贝，不联网。"""
    last = None

    def __init__(self, fn, *args, **kwargs):
        self.fn = fn
        self.done = _Sig()
        self.error = _Sig()
        self.started = False
        _FakeWorker.last = self

    def start(self):
        self.started = True


class _FakeSelf:
    def __init__(self, settings=None):
        self.ctx = _Ctx(settings or {})
        self.log = _Log()
        self.status = _Text()
        self.work_status = _Text()
        self._work_status_text = "待运行"
        self._mode = "dark"
        self.flow_sync_btn = _Btn()
        self.refreshed = 0
        self.errors: list[str] = []

    def _set_work_status(self, text, tone="idle"):
        self._work_status_text = text
        self.work_status.setText(str(text))

    def _refresh_flow_status(self):
        self.refreshed += 1

    def _report_error(self, msg):
        self.errors.append(str(msg))

    def _on_flow_sync_done(self, ret):
        dp.DramaPage._on_flow_sync_done(self, ret)

    def _on_flow_sync_error(self, msg):
        dp.DramaPage._on_flow_sync_error(self, msg)


class _FakePrompts:
    """只够跑 `_run_prompts`，不构造 QWidget。"""
    def __init__(self, flow, overrides=None, scheme="default"):
        self._flow = flow
        self._overrides = overrides or {}
        self.scheme_box = _Combo(scheme)

    def _prompt_overrides(self):
        return self._overrides

    def _current_scheme(self):
        return dp.DramaPage._current_scheme(self)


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
    chk("7 项检查 + 3 行候选地址 + 1 行结论（11 行）",
        len(lines) == 11 and sum(1 for x in lines if "候选（只读" in x) == 3,
        str(len(lines)))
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
        len(dp.chain_check_lines(None, None)) == 11 and
        len(dp.chain_check_lines("bad", {"ffmpeg": 1})) == 11)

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
    chk("自检结果逐行写入 log", len(fake.log.lines) == 11,
        str(len(fake.log.lines)))
    chk("自检结论写入 work_status 与 status",
        "链路自检" in fake.work_status.value and
        "链路自检" in fake.status.value,
        fake.work_status.value)
    chk("work_status 逐行挂 11 行结论",
        len(fake.work_status.tooltip.splitlines()) == 11 and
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

    print("\n== 9. P1-A 后台同步：Worker / 浅拷贝 / 主线程零联网 ==")
    sync_src = inspect.getsource(dp.DramaPage._sync_flow_remote)
    chk("主线程不再直接调 refresh_remote(self.ctx.settings)",
        "refresh_remote(self.ctx.settings)" not in sync_src)
    chk("用 Worker(job) 且传 settings 浅拷贝",
        "Worker(job)" in sync_src and "dict(self.ctx.settings)" in sync_src)
    chk("w.done / w.error 都走 connect_guarded",
        "connect_guarded(w.done" in sync_src and
        "connect_guarded(w.error" in sync_src and
        "_on_flow_sync_done" in sync_src)
    chk("发起前置灰按钮，防重入",
        "setEnabled(False)" in sync_src)
    chk("开关未开的零请求早退逻辑仍在",
        "REMOTE_ENABLED_KEY" in sync_src and
        "远程下发未开启（默认关闭），未发起任何网络请求" in sync_src)

    def _fake_refresh(snap):
        # 模拟核心层 fail()/成功分支的 in-place 写入
        snap["drama_flow_version"] = "1"
        snap["drama_flow_updated_at"] = "2026-12-18 14:00:00"
        snap["drama_flow_last_error"] = "拉取流程配置失败（超时），已保留原有配置"
        return False, "拉取流程配置失败（超时），已保留原有配置", None

    fake2 = _FakeSelf({"drama_flow_remote_enabled": True})
    _FakeWorker.last = None
    with mock.patch.object(dp, "Worker", _FakeWorker), \
         mock.patch.object(dp.drama_flow, "refresh_remote", side_effect=_fake_refresh) as rf, \
         mock.patch("urllib.request.urlopen",
                    side_effect=AssertionError("GUI 线程发起了网络请求")):
        dp.DramaPage._sync_flow_remote(fake2)
        w = _FakeWorker.last
        chk("点同步只起 Worker，GUI 线程零联网",
            w is not None and w.started and fake2.flow_sync_btn.enabled is False)
        ret = w.fn(w)
        arg = rf.call_args[0][0]
        chk("refresh_remote 收到的是 settings 浅拷贝",
            isinstance(arg, dict) and arg is not fake2.ctx.settings and
            arg.get("drama_flow_remote_enabled") is True)
        chk("后台 in-place 写入没污染主线程 settings",
            "drama_flow_version" not in fake2.ctx.settings and
            "drama_flow_last_error" not in fake2.ctx.settings)
    chk("job 返回 ok/reason/三个状态键",
        isinstance(ret, tuple) and len(ret) == 3 and
        ret[0] is False and "超时" in ret[1] and
        set(ret[2]) == {"drama_flow_version", "drama_flow_updated_at",
                        "drama_flow_last_error"})
    w.done.slots[0](ret)
    chk("done 回调在主线程合并状态键、落盘、刷新并恢复按钮",
        fake2.ctx.settings.get("drama_flow_updated_at") == "2026-12-18 14:00:00" and
        fake2.ctx.saved >= 1 and fake2.refreshed == 1 and
        fake2.flow_sync_btn.enabled is True and "超时" in fake2.status.value)
    fake2.flow_sync_btn.setEnabled(False)
    w.error.slots[0]("TypeError: boom")
    chk("error 回调恢复按钮并归一化报错",
        fake2.flow_sync_btn.enabled is True and fake2.errors and
        "TypeError" in fake2.errors[0])
    off = _FakeSelf({})
    _FakeWorker.last = None
    with mock.patch.object(dp, "Worker", _FakeWorker), \
         mock.patch.object(dp.drama_flow, "refresh_remote",
                           side_effect=AssertionError("开关未开却发了请求")):
        dp.DramaPage._sync_flow_remote(off)
    chk("开关默认关闭时不起 Worker、不发请求",
        _FakeWorker.last is None and
        "未发起任何网络请求" in off.status.value)

    print("\n== 10. P1-B 三个死接口的生产消费 ==")
    chk("candidate_urls 有真实调用点（只读自检结论行）",
        "drama_net.candidate_urls(" in inspect.getsource(dp.chain_check_lines))
    chk("_RELAY_SPECS 带与端点一致的相对路径",
        [r[2] for r in dp._RELAY_SPECS] ==
        ["images/generations", "videos", "audio/speech"])
    cand = [x for x in lines2 if "候选（只读" in x]
    chk("三套中转各一行候选地址结论",
        len(cand) == 3 and all("a.example" in x or "b.example" in x or
                              "c.example" in x for x in cand))
    root = dict(full, **{dimg.KEY_BASE: "https://my-gw.example"})
    root_lines = [x for x in dp.chain_check_lines(root, probes)
                  if "候选（只读" in x]
    chk("根地址补出直拼与 /v1 两套候选",
        "https://my-gw.example/images/generations" in root_lines[0] and
        "https://my-gw.example/v1/images/generations" in root_lines[0] and
        "2 条" in root_lines[0], root_lines[0])
    chk("候选行不写死域名、不上屏 Key、不发请求",
        all("justoneapi.com" not in x and "socialdatax" not in x and
            "sk-x" not in x and "k1" not in x for x in cand) and
        "未发起任何网络请求" in dp.chain_check_lines(full, probes)[-1])
    empty_cand = [x for x in dp.chain_check_lines({}, probes)
                  if "候选（只读" in x]
    chk("base 为空给未配置结论，不造地址不请求",
        len(empty_cand) == 3 and
        all("未配置" in x and "不会发起请求" in x for x in empty_cand))
    chk("prompt_specs_from_flow / prompt_schemes_from_flow 都有真实调用点",
        "drama_flow.prompt_specs_from_flow(" in src_all and
        "drama_flow.prompt_schemes_from_flow(" in src_all and
        "prompt_specs_from_flow(" in inspect.getsource(dp.DramaPage._run_prompts) and
        "prompt_schemes_from_flow(" in inspect.getsource(dp.DramaPage._build_script_view))
    chk("模板/方案条数在流程配置卡可见",
        dp.flow_counts_text(fl.default_flow()) == "模板 6 条 / 方案 4 套" and
        "flow_counts_text(" in inspect.getsource(dp.DramaPage._build_flow_config_card))
    base_prompts = dp.DramaPage._run_prompts(_FakePrompts(fl.default_flow()))
    chk("默认流程下模板基底与内置 PROMPT_DEFAULTS 一致",
        base_prompts["fix"]["user"] == dp.dsc.PROMPT_DEFAULTS["fix"]["user"] and
        len(base_prompts) == len(dp.dsc.PROMPT_DEFAULTS))
    custom_specs = fl.default_flow()
    custom_specs["prompt_specs"]["fix"]["user"] = "【配置驱动】$text"
    custom_specs["prompt_schemes"]["cinematic"]["hint"] = "远程注入的方案要求"
    chk("模板基底改为配置驱动，客户 drama_prompts 仍最高优先",
        "【配置驱动】" in dp.DramaPage._run_prompts(_FakePrompts(custom_specs))["fix"]["user"] and
        "客户最高优先" in dp.DramaPage._run_prompts(
            _FakePrompts(custom_specs, {"fix": {"user": "【客户最高优先】"}}))["fix"]["user"])
    scheme_prompts = dp.DramaPage._run_prompts(
        _FakePrompts(custom_specs, scheme="cinematic"))
    chk("scheme hint 仍取内置版本，远程缓存的 hint 不参与生成",
        "【创作方案】" in scheme_prompts["polish"]["system"] and
        "远程注入的方案要求" not in scheme_prompts["polish"]["system"] and
        dp.dsc.scheme_hint("cinematic") in scheme_prompts["polish"]["system"])

    print("\n== 11. P2-1 阶段计时早退不留陈旧 timer ==")
    chk("_log_stage_timer 用 pop 且核对阶段名",
        ".pop(name, None)" in inspect.getsource(dp.DramaPage._log_stage_timer) and
        "timer.name == name" in inspect.getsource(dp.DramaPage._log_stage_timer))
    for name in ("_run_script", "_generate_images", "_generate_videos",
                 "_generate_voice"):
        body = inspect.getsource(getattr(dp.DramaPage, name))
        chk(f"{name} 的 StageTimer 建在 require_feature 之后",
            "require_feature(" in body and "drama_net.StageTimer(" in body and
            body.index("drama_net.StageTimer(") > body.index("require_feature("))

    total = len(PASS) + len(FAIL)
    print(f"\nDRAMA_PAGE_FLOW_TDD_RESULT: {len(PASS)}/{total} passed, {len(FAIL)} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
