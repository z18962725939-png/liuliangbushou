# -*- coding: utf-8 -*-
"""短剧流程配置下发 / 网络容错 TDD 回归（脚本式 chk 断言，非 pytest）。

依据 `流量捕手1.31_编码规约_MattPocockSkills.md` §2，动手前钉死的 seam 清单：

  seam 1 · `default_flow()` 的结构与 S01..S14 全步骤覆盖
  seam 2 · `validate_flow()` 白名单 + 可执行语义拒绝 + 权重/轮询边界
  seam 3 · `load_flow()` 合并优先级与「客户模板永远不被远程覆盖」
  seam 4 · `refresh_remote()` 默认关闭零联网、失败不破坏缓存
  seam 5 · 三个只读提取器的缺键回退
  seam 6 · `candidate_urls()` 两套候选去重与 /v1 后缀
  seam 7 · `normalize_error()` / `clean_error()` / `is_quota_error()` 边界
  seam 8 · `StageTimer` 计时与报告格式

独立真值：S01..S14、6 条 PROMPT_SPECS、4 个 PROMPT_SCHEME、_P_* 比例、
POLL_INTERVAL/MAX_WAIT 来自既有 drama_page.py / drama_script.py /
drama_batch.py / drama_video.py，不引用实现里的私有常量作为期望值。

运行：C:/Python310/python.exe tests/_test_drama_flow.py
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from justoneapi_collector import drama_flow as fl      # noqa: E402
from justoneapi_collector import drama_net as dn         # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def chk(name: str, cond: bool, extra: str = "") -> None:
    """按工程既有 _test_*.py 约定记录一条断言。"""
    (PASS if cond else FAIL).append(name)
    line = f"{'OK ' if cond else 'XX '} {name}"
    if extra:
        line += f"  — {extra}"
    print(line)


def _cn(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", str(text or "")))


class _Resp:
    """伪 urlopen 响应：支持 with ... as r: r.read()。"""

    def __init__(self, payload: bytes):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, n: int = -1) -> bytes:
        return self.payload if n is None or n < 0 else self.payload[:n]


class _Opener:
    def __init__(self, payload: bytes):
        self.payload = payload
        self.calls: list[tuple] = []

    def open(self, req, timeout=None):
        self.calls.append((req.full_url, timeout))
        return _Resp(self.payload)


def _fake_opener(payload: bytes):
    op = _Opener(payload)
    return mock.patch.object(fl._urlrequest, "build_opener", return_value=op), op


def _write_cache(tmp: Path, data: bytes) -> Path:
    p = tmp / "drama_flow" / "flow.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def main() -> int:
    # ── seam 1：default_flow 的结构 ───────────────────────────────────
    print("\n== 1. default_flow 内置默认 ==")
    f = fl.default_flow()
    chk("DEFAULTS_VERSION 为字符串 1",
        isinstance(fl.DEFAULTS_VERSION, str) and fl.DEFAULTS_VERSION == "1")
    chk("五个固定顶层键",
        set(f) == {"steps", "prompt_schemes", "prompt_specs", "stage_weights", "poll"},
        str(sorted(f)))
    codes = [s["code"] for s in f["steps"]]
    chk("steps 完整覆盖 S01..S14",
        codes == [f"S{i:02d}" for i in range(1, 15)], str(codes))
    keys = [s["key"] for s in f["steps"]]
    chk("steps key 唯一且以 S 开头",
        len(set(keys)) == 14 and all(k.startswith("S") for k in keys))
    chk("每条步骤含 key/code/name/words/clickable",
        all(set(s) >= {"key", "code", "name", "words", "clickable"} and
            isinstance(s["name"], str) and s["name"] and
            isinstance(s["clickable"], bool) and
            isinstance(s["words"], (list, tuple)) and
            all(isinstance(w, str) and w for w in s["words"])
            for s in f["steps"]))
    by_code = {s["code"]: s for s in f["steps"]}
    chk("仅 S01–S09/S11 可点，S10/S12/S13/S14 只作阶段元数据",
        all(by_code[c]["clickable"] is True for c in
            ["S01", "S02", "S03", "S04", "S05", "S06", "S07", "S08",
             "S09", "S11"]) and
        all(by_code[c]["clickable"] is False for c in
            ["S10", "S12", "S13", "S14"]))
    chk("words 沿用 _STEP_WORDS 关键词",
        ("纠错",) == tuple(f["steps"][0]["words"]) and
        ("拼接", "导出") == tuple(f["steps"][10]["words"]))
    chk("S10/S12/S13/S14 补齐生视频/配音/批量/合成",
        all(any(k in by_code[c]["name"] for k in
                ("生视频", "配音", "批量", "合成")) for c in
            ("S10", "S12", "S13", "S14")),
        str({c: by_code[c]["name"] for c in ("S10", "S12", "S13", "S14")}))
    chk("prompt_specs 6 条",
        len(f["prompt_specs"]) == 6 and
        set(f["prompt_specs"]) == {"fix", "polish", "product", "storyboard",
                                  "assets", "video"})
    chk("spec 字段齐全且 $ 占位符文案原样",
        all(set(v) >= {"key", "code", "name", "system", "user"}
            for v in f["prompt_specs"].values()) and
        "$text" in f["prompt_specs"]["fix"]["user"] and
        "$seg_text" in f["prompt_specs"]["storyboard"]["user"] and
        "vertical 9:16" in f["prompt_specs"]["video"]["user"])
    chk("prompt_schemes 4 个且 hint 原样",
        len(f["prompt_schemes"]) == 4 and
        set(f["prompt_schemes"]) == {"default", "cinematic", "keep_all", "fast"} and
        f["prompt_schemes"]["default"]["hint"] == "" and
        "画面优先" in f["prompt_schemes"]["cinematic"]["hint"])
    chk("stage_weights 五阶段比例",
        f["stage_weights"]["story"] == [0.02, 0.30] and
        f["stage_weights"]["voice"] == [0.88, 0.99])
    chk("poll 取 POLL_INTERVAL/MAX_WAIT 与终态集合",
        f["poll"]["interval"] == 5.0 and f["poll"]["max_wait"] == 900.0 and
        "succeeded" in f["poll"]["ok_states"] and
        "failed" in f["poll"]["fail_states"])
    f["steps"][0]["name"] = "被改"
    chk("default_flow 每次返回独立深副本",
        fl.default_flow()["steps"][0]["name"] != "被改")

    # ── seam 2：validate_flow 白名单 ───────────────────────────────────
    print("\n== 2. validate_flow 白名单 ==")
    ok, why = fl.validate_flow(fl.default_flow())
    chk("接受合法默认规则", ok is True and isinstance(why, str))
    for bad_key in ("code", "exec", "script", "python", "eval", "import", "remote_url"):
        b = fl.default_flow()
        b[bad_key] = "x"
        ok, why = fl.validate_flow(b)
        chk(f"拒收顶层多余字段 {bad_key}", ok is False and _cn(why))
    b = fl.default_flow()
    b["eval"] = "x"
    ok, why = fl.validate_flow(b)
    chk("可执行字段名给出可执行语义原因", ok is False and "可执行" in why)
    b = fl.default_flow()
    b["prompt_specs"]["fix"]["system"] = "import os; os.system('calc')"
    ok, why = fl.validate_flow(b)
    chk("拒收值里的可执行内容", ok is False and "可执行" in why)
    b = fl.default_flow()
    b["poll"]["fail_states"] = ["eval('rm')"]
    ok, why = fl.validate_flow(b)
    chk("拒收字符串值里的可执行内容", ok is False and _cn(why))
    b = fl.default_flow()
    b["prompt_specs"]["fix"]["run"] = "1"
    chk("拒收嵌套多余键", fl.validate_flow(b)[0] is False)
    # 合规硬约束：下发数据不得出现 url / key / endpoint / enabled / switch /
    # override 这类覆写与外发语义键（只查键名，不看模板正文里的普通词）。
    for section, obj in (
        ("steps 条目", None), ("poll", "poll"),
        ("stage_weights", "stage_weights"),
        ("prompt_schemes 条目", "scheme"), ("prompt_specs 条目", "spec"),
    ):
        for bad_key in ("base_url", "api_key", "endpoint", "enabled",
                        "switch", "override"):
            b = fl.default_flow()
            if obj is None:
                b["steps"][0][bad_key] = "x"
            elif obj == "scheme":
                b["prompt_schemes"]["default"][bad_key] = "x"
            elif obj == "spec":
                b["prompt_specs"]["fix"][bad_key] = "x"
            else:
                b[obj][bad_key] = "x"
            ok, why = fl.validate_flow(b)
            chk(f"拒收 {section} 的 {bad_key} 语义键", ok is False and _cn(why))
    b = fl.default_flow()
    b["drama_flow_remote_enabled"] = True
    chk("下发数据不能覆写远程开关", fl.validate_flow(b)[0] is False)
    b = fl.default_flow()
    b["prompt_specs"]["product"]["user"] = "把 api key 写进 $product 的台词里"
    chk("模板正文含普通英文词不误判", fl.validate_flow(b)[0] is True)
    b = fl.default_flow()
    b["steps"][1]["key"] = b["steps"][0]["key"]
    ok, why = fl.validate_flow(b)
    chk("拒收重复步骤 key", ok is False and "唯一" in why)
    b = fl.default_flow()
    b["steps"][0]["key"] = "not_a_step"
    chk("拒收不以 S 开头的步骤 key", fl.validate_flow(b)[0] is False)
    b = fl.default_flow()
    b["stage_weights"]["image"] = [0.45, -0.1]
    ok, why = fl.validate_flow(b)
    chk("拒收负权重", ok is False and ("负" in why or "非负" in why))
    b = fl.default_flow()
    b["poll"]["interval"] = 0
    ok, why = fl.validate_flow(b)
    chk("拒收零轮询间隔", ok is False and _cn(why))
    b = fl.default_flow()
    b["poll"]["max_wait"] = -1
    chk("拒收负轮询上限", fl.validate_flow(b)[0] is False)
    chk("非 dict / None 输入不抛异常", fl.validate_flow([])[0] is False
        and fl.validate_flow(None)[0] is False)
    chk("prompt_specs 里原本的 code 子键不被误判",
        fl.validate_flow({"prompt_specs": fl.default_flow()["prompt_specs"]})[0] is True)

    # ── seam 3：load_flow 合并优先级 ───────────────────────────────────
    print("\n== 3. load_flow 合并优先级 ==")
    with mock.patch.object(fl.branding, "app_data_dir",
                           return_value=Path(ROOT / "_tmp_drama_flow_t1")):
        tmp = ROOT / "_tmp_drama_flow_t1"
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
        chk("无缓存回退默认", fl.load_flow({}) == fl.default_flow())
        _write_cache(tmp, b"{not json")
        chk("坏 JSON 缓存回退默认且不抛", fl.load_flow({}) == fl.default_flow())
        bad = fl.default_flow()
        bad["exec"] = "x"
        _write_cache(tmp, json.dumps(bad, ensure_ascii=False).encode("utf-8"))
        chk("不合规缓存回退默认", fl.load_flow({}) == fl.default_flow())
        good = fl.default_flow()
        good["steps"][0]["name"] = "远程纠错名"
        cache = _write_cache(tmp, json.dumps(good, ensure_ascii=False).encode("utf-8"))
        loaded = fl.load_flow({})
        chk("合规缓存优先生效", loaded["steps"][0]["name"] == "远程纠错名")
        customer = {"drama_prompts": {"fix": {"system": "客户SYS", "user": "客户USR"}},
                    "drama_prompt_scheme": "keep_all",
                    "drama_asset_refs": [{"名称": "客户资产"}]}
        good["prompt_specs"]["fix"]["system"] = "远程SYS"
        good["prompt_schemes"]["keep_all"]["hint"] = "远程改写方案"
        _write_cache(tmp, json.dumps(good, ensure_ascii=False).encode("utf-8"))
        merged = fl.load_flow(customer)
        chk("客户模板不被远程覆盖",
            merged["prompt_specs"]["fix"]["system"] == "客户SYS" and
            merged["prompt_specs"]["fix"]["user"] == "客户USR")
        chk("客户方案 hint 不被远程改写",
            merged["prompt_schemes"]["keep_all"]["hint"] ==
            fl.default_flow()["prompt_schemes"]["keep_all"]["hint"])
        chk("load_flow 不改写客户 settings",
            customer["drama_prompts"]["fix"]["system"] == "客户SYS" and
            set(customer) == {"drama_prompts", "drama_prompt_scheme",
                              "drama_asset_refs"})
        chk("缓存文件未被 load_flow 改动", cache.exists())
        customer_bad = {"drama_prompts": "不是字典", "drama_prompt_scheme": None}
        chk("坏客户数据仍不抛异常", set(fl.load_flow(customer_bad)) ==
            {"steps", "prompt_schemes", "prompt_specs", "stage_weights", "poll"})
        shutil.rmtree(tmp, ignore_errors=True)
        chk("无缓存且 settings=None 回退默认", fl.load_flow(None) == fl.default_flow())
    with mock.patch.object(fl.branding, "app_data_dir",
                           side_effect=OSError("APPDATA 不可读")):
        chk("app_data_dir 异常时静默回退默认", fl.load_flow({}) == fl.default_flow())

    print("\n== 3b. flow_status ==")
    s = fl.flow_status({})
    chk("默认状态五个字段",
        set(s) == {"source", "version", "updated_at", "remote_enabled", "last_error"})
    chk("默认 source/开关/版本",
        s["source"] == "本地默认" and s["remote_enabled"] is False and
        s["version"] == "1" and s["updated_at"] == "" and s["last_error"] == "")
    s = fl.flow_status({"drama_flow_remote_enabled": True,
                        "drama_flow_updated_at": "2026-12-18 10:00:00",
                        "drama_flow_version": "1"})
    chk("成功下发后 source=远程下发", s["source"] == "远程下发" and
        s["remote_enabled"] is True and s["updated_at"] == "2026-12-18 10:00:00")
    s = fl.flow_status({"drama_prompts": {"fix": {"system": "客户"}},
                        "drama_flow_remote_enabled": True,
                        "drama_flow_updated_at": "2026-12-18 10:00:00"})
    chk("有客户模板时 source=客户模板", s["source"] == "客户模板")
    chk("开关只认真值 True",
        fl.flow_status({"drama_flow_remote_enabled": 1})["remote_enabled"] is False)
    chk("last_error 透传",
        fl.flow_status({"drama_flow_last_error": "断网"})["last_error"] == "断网")

    # ── seam 4：refresh_remote 零联网与失败保护 ──────────────────────────
    print("\n== 4. refresh_remote ==")
    import shutil
    tmp = ROOT / "_tmp_drama_flow_t2"
    shutil.rmtree(tmp, ignore_errors=True)
    with mock.patch.object(fl.branding, "app_data_dir", return_value=tmp):
        with mock.patch.object(fl._urlrequest, "build_opener",
                               side_effect=AssertionError("不应联网")), \
             mock.patch.object(fl._urlrequest, "urlopen",
                               side_effect=AssertionError("不应联网")):
            ok, why, data = fl.refresh_remote({})
            chk("默认关闭零联网", ok is False and data is None and _cn(why)
                and "未开启" in why)
            ok, why, data = fl.refresh_remote({"drama_flow_remote_enabled": False})
            chk("显式 False 零联网", ok is False and data is None)
            ok, why, data = fl.refresh_remote({"drama_flow_remote_enabled": 1})
            chk("非真值不算开启，零联网", ok is False and data is None)

        seeded = fl.default_flow()
        seeded["steps"][0]["name"] = "已缓存规则"
        seed_bytes = json.dumps(seeded, ensure_ascii=False).encode("utf-8")
        cache = _write_cache(tmp, seed_bytes)

        st = {"drama_flow_remote_enabled": True}
        with mock.patch.object(fl._urlrequest, "build_opener",
                               side_effect=OSError("offline")):
            ok, why, data = fl.refresh_remote(st, base_url="https://x.test/feed/version.json")
            chk("开启但断网返回 False", ok is False and data is None and _cn(why))
            chk("断网写入 last_error", bool(st.get("drama_flow_last_error")))
        chk("断网不破坏缓存", cache.read_bytes() == seed_bytes)

        p, op = _fake_opener(b"not json at all")
        with p:
            ok, why, data = fl.refresh_remote(st, base_url="https://x.test/feed/version.json")
        chk("坏 JSON 返回 False 且中文原因", ok is False and data is None and _cn(why))
        chk("坏 JSON 未发起第二次网络行为以外的写入", cache.read_bytes() == seed_bytes)

        malicious = fl.default_flow()
        malicious["exec"] = "x"
        p, op = _fake_opener(json.dumps(malicious, ensure_ascii=False).encode("utf-8"))
        with p:
            ok, why, data = fl.refresh_remote(st, base_url="https://x.test/feed/version.json")
        chk("恶意字段下发被拒", ok is False and data is None and _cn(why))
        chk("恶意字段不破坏缓存", cache.read_bytes() == seed_bytes)

        malicious2 = fl.default_flow()
        malicious2["prompt_specs"]["fix"]["system"] = "import os; os.system('x')"
        p, op = _fake_opener(json.dumps(malicious2, ensure_ascii=False).encode("utf-8"))
        with p:
            ok, why, data = fl.refresh_remote(st, base_url="https://x.test/feed/version.json")
        chk("值里可执行内容被拒", ok is False and data is None)
        chk("可执行内容不破坏缓存", cache.read_bytes() == seed_bytes)

        fresh = fl.default_flow()
        fresh["steps"][0]["name"] = "新下发规则"
        p, op = _fake_opener(json.dumps(fresh, ensure_ascii=False).encode("utf-8"))
        with p:
            ok, why, data = fl.refresh_remote(st, base_url="https://x.test/feed/drama_flow.json")
        chk("合规下发成功", ok is True and isinstance(data, dict) and _cn(why))
        chk("同源目录拼 drama_flow.json",
            op.calls and op.calls[0][0] == "https://x.test/feed/drama_flow.json")
        chk("超时严格传入", op.calls and op.calls[0][1] == 5.0)
        chk("成功写缓存", json.loads(cache.read_text(encoding="utf-8"))["steps"][0]["name"]
            == "新下发规则")
        chk("成功更新 settings 三个键",
            st.get("drama_flow_version") == "1" and
            bool(st.get("drama_flow_updated_at")) and
            st.get("drama_flow_last_error") == "")
        chk("下发后 load_flow 拿到新规则",
            fl.load_flow({})["steps"][0]["name"] == "新下发规则")
        chk("下发后 flow_status=远程下发",
            fl.flow_status(st)["source"] == "远程下发")

        p, op = _fake_opener(b"")
        with p:
            ok, why, data = fl.refresh_remote(st, base_url=None, timeout=1.0)
        chk("默认使用 UPDATE_FEED_URL 同源目录",
            op.calls and op.calls[0][0].endswith("/drama_flow.json") and
            fl.branding.UPDATE_FEED_URL.rsplit("/", 1)[0] in op.calls[0][0])
        chk("空响应返回 False", ok is False and data is None)
        shutil.rmtree(tmp, ignore_errors=True)

    # ── seam 5：只读提取器 ─────────────────────────────────────────────
    print("\n== 5. 三个只读提取器 ==")
    d = fl.default_flow()
    chk("steps_from_flow 正常提取", fl.steps_from_flow(d) == d["steps"])
    chk("prompt_specs_from_flow 正常提取",
        fl.prompt_specs_from_flow(d) == d["prompt_specs"])
    chk("prompt_schemes_from_flow 正常提取",
        fl.prompt_schemes_from_flow(d) == d["prompt_schemes"])
    chk("缺键回退默认 steps", fl.steps_from_flow({}) == d["steps"])
    chk("缺键回退默认 specs", fl.prompt_specs_from_flow({"steps": []}) == d["prompt_specs"])
    chk("坏类型回退默认 schemes",
        fl.prompt_schemes_from_flow({"prompt_schemes": 3}) == d["prompt_schemes"])
    chk("None 输入不抛异常", fl.steps_from_flow(None) == d["steps"])
    got = fl.steps_from_flow(d)
    got[0]["name"] = "改了副本"
    chk("提取器返回深副本", d["steps"][0]["name"] != "改了副本")

    # ── seam 6：candidate_urls ─────────────────────────────────────────
    print("\n== 6. candidate_urls ==")
    chk("base 为空返回空列表", dn.candidate_urls("", "images/generations") == []
        and dn.candidate_urls(None, "/x") == [])
    chk("path 为空返回空列表", dn.candidate_urls("https://x.test", "") == [])
    chk("两套候选直拼优先且去前导斜杠",
        dn.candidate_urls(" https://x.test/ ", "/images/generations") ==
        ["https://x.test/images/generations",
         "https://x.test/v1/images/generations"])
    chk("base 已以 /v1 结尾只出一份",
        dn.candidate_urls("https://x.test/v1", "/audio/speech") ==
        ["https://x.test/v1/audio/speech"])
    chk("base 以 /v2 结尾也只出一份",
        dn.candidate_urls("https://x.test/v2/", "videos") ==
        ["https://x.test/v2/videos"])
    chk("候选去重",
        len(dn.candidate_urls("https://x.test", "v1/images")) ==
        len(set(dn.candidate_urls("https://x.test", "v1/images"))))
    chk("不引入自建 DNS 常量",
        all(x not in dn.candidate_urls("https://x.test", "x") for x in
            ("223.5.5.5", "119.29.29.29")))

    # ── seam 7：错误归一化 ─────────────────────────────────────────────
    print("\n== 7. 错误归一化 ==")
    chk("ERROR_MAP 必需映射齐全",
        dn.ERROR_MAP.get("ERR_CONNECTION_RESET") == "ECONNRESET" and
        dn.ERROR_MAP.get("ECONNRESET") == "ECONNRESET" and
        dn.ERROR_MAP.get("ETIMEDOUT") == "ETIMEDOUT" and
        dn.ERROR_MAP.get("ERR_CONNECTION_REFUSED") == "ECONNREFUSED" and
        dn.ERROR_MAP.get("CERTIFICATE_VERIFY_FAILED") == "SSL_VERIFY_FAILED")
    code, msg = dn.normalize_error("ERR_CONNECTION_RESET")
    chk("ERR_CONNECTION_RESET 归一化为 ECONNRESET", code == "ECONNRESET" and _cn(msg))
    code, msg = dn.normalize_error(Exception("timed out"))
    chk("Exception('timed out') 归一化为 ETIMEDOUT", code == "ETIMEDOUT" and _cn(msg)
        and "超时" in msg)
    code, msg = dn.normalize_error("SSL: CERTIFICATE_VERIFY_FAILED")
    chk("证书错误归一化为 SSL_VERIFY_FAILED", code == "SSL_VERIFY_FAILED" and _cn(msg))
    code, msg = dn.normalize_error("Connection refused")
    chk("连接拒绝归一化为 ECONNREFUSED", code == "ECONNREFUSED" and _cn(msg))
    code, msg = dn.normalize_error("HTTP 429 Too Many Requests")
    chk("429 归一化且中文", code == "HTTP_429" and _cn(msg))
    code, msg = dn.normalize_error(None)
    chk("None 归一化为稳定码且中文", isinstance(code, str) and code and _cn(msg))
    chk("normalize_error 返回二元组", isinstance(dn.normalize_error("x"), tuple)
        and len(dn.normalize_error("x")) == 2)
    cleaned = dn.clean_error("\x1b[31mTraceback (most recent call last):\x1b[0m\n"
                             "httpx.ConnectTimeout: timed out")
    chk("clean_error 去掉 ANSI 且翻译成中文", "\x1b" not in cleaned and _cn(cleaned)
        and "Traceback" not in cleaned)
    chk("clean_error 截断到 200 字", len(dn.clean_error("x" * 500)) <= 200)
    chk("clean_error 空串也有人话", _cn(dn.clean_error("")))
    for text in ("401", "HTTP_403", "429", "余额不足", "额度", "quota",
                 "insufficient_balance", "insufficient_quota", "invalid api key"):
        chk(f"is_quota_error 命中 {text}", dn.is_quota_error(text) is True)
    for text in ("ETIMEDOUT", "ECONNRESET", "连接被重置", "", None, "超时"):
        chk(f"is_quota_error 不误判 {text!r}", dn.is_quota_error(text) is False)

    # ── seam 8：StageTimer ─────────────────────────────────────────────
    print("\n== 8. StageTimer ==")
    t = dn.StageTimer("出图")
    time.sleep(0.01)
    t.mark_first_byte()
    elapsed = t.elapsed_ms()
    chk("elapsed_ms 单调递增且为毫秒量级", elapsed >= 5.0 and t.elapsed_ms() >= elapsed)
    rep = t.report()
    chk("report 形如 出图 首字节 312ms / 总 1240ms",
        bool(re.fullmatch(r"出图 首字节 \d+ms / 总 \d+ms", rep)), rep)
    t2 = dn.StageTimer("生视频")
    chk("未标首字节也有同格式报告",
        bool(re.fullmatch(r"生视频 首字节 \d+ms / 总 \d+ms", t2.report())))

    total = len(PASS) + len(FAIL)
    print(f"\nDRAMA_FLOW_TDD_RESULT: {len(PASS)}/{total} passed, {len(FAIL)} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
