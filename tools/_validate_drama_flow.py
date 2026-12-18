# -*- coding: utf-8 -*-
"""门禁：短剧流程配置下发 / 网络容错核心层（独立，不挂 release_all.py）。

只读检查，不改任何文件：
  1. drama_flow.py 存在且公开 API / 签名齐全
  2. 远程下发默认关闭（源码字面量 + refresh_remote 显式开关判断）
  3. 源码不含动态执行（eval/exec/compile/__import__/importlib）
  4. 源码不含报告里「不借鉴」的自建解析常量与第三方中转域名
  5. drama_net.candidate_urls 不引入解析逻辑 / 代理切换 / 跨主机候选
  6. S10/S12/S13/S14 只作阶段元数据（clickable=False）
  7. validate_flow 拒收 url / key / endpoint / enabled 等覆写语义键
  8. 无统计发送或自动外联逻辑；既有合规声明未被破坏

跑法：C:/Python310/python.exe tools/_validate_drama_flow.py
"""
from __future__ import annotations

import ast
import inspect
import json
import os
import re
import sys
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [OK ] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


from justoneapi_collector import drama_flow as fl      # noqa: E402
from justoneapi_collector import drama_net as dn       # noqa: E402

FLOW_PATH = os.path.join(ROOT, "justoneapi_collector", "drama_flow.py")
NET_PATH = os.path.join(ROOT, "justoneapi_collector", "drama_net.py")
src_flow = open(FLOW_PATH, encoding="utf-8").read()
src_net = open(NET_PATH, encoding="utf-8").read()

BANNED = (
    "223.5.5.5", "119.29.29.29",
    "api.chenxingai.vip", "api-bc.wtzw.com", "api-ks.wtzw.com",
    "www.cxysb.com", "chenxingaigc.oss-cn-hangzhou.aliyuncs.com",
)

print("\n== 1. 公开 API 与签名 ==")
API = {
    "default_flow": [],
    "validate_flow": ["data"],
    "load_flow": ["settings"],
    "flow_status": ["settings"],
    "refresh_remote": ["settings", "base_url", "timeout"],
    "steps_from_flow": ["flow"],
    "prompt_specs_from_flow": ["flow"],
    "prompt_schemes_from_flow": ["flow"],
}
check("drama_flow.py 存在", os.path.isfile(FLOW_PATH))
check("drama_net.py 存在", os.path.isfile(NET_PATH))
check("DEFAULTS_VERSION = '1'", fl.DEFAULTS_VERSION == "1")
for fn_name, params in API.items():
    fn = getattr(fl, fn_name, None)
    got = list(inspect.signature(fn).parameters) if callable(fn) else None
    check(f"公开 API {fn_name} 签名固定", got == params, f"得到 {got}")
check("ERROR_MAP 是 dict 且含 5 条必需映射",
      isinstance(dn.ERROR_MAP, dict) and
      dn.ERROR_MAP.get("ERR_CONNECTION_RESET") == "ECONNRESET" and
      dn.ERROR_MAP.get("ECONNRESET") == "ECONNRESET" and
      dn.ERROR_MAP.get("ETIMEDOUT") == "ETIMEDOUT" and
      dn.ERROR_MAP.get("ERR_CONNECTION_REFUSED") == "ECONNREFUSED" and
      dn.ERROR_MAP.get("CERTIFICATE_VERIFY_FAILED") == "SSL_VERIFY_FAILED")
check("StageTimer 可用", hasattr(dn, "StageTimer"))

print("\n== 2. 远程下发默认关闭 ==")
check("源码字面量 DEFAULT_REMOTE_ENABLED = False",
      re.search(r"DEFAULT_REMOTE_ENABLED\s*:\s*bool\s*=\s*False", src_flow) is not None)
rf_src = inspect.getsource(fl.refresh_remote)
check("refresh_remote 有显式开关判断",
      "REMOTE_ENABLED_KEY" in rf_src and "is not True" in rf_src)
check("默认状态下 flow_status 开关为 False",
      fl.flow_status({})["remote_enabled"] is False)
check("同源地址取自 branding.UPDATE_FEED_URL",
      "branding.UPDATE_FEED_URL" in inspect.getsource(fl._remote_url))
check("源码不写死任何 http(s) 域名",
      "https://" not in src_flow and "http://" not in src_flow and
      "https://" not in src_net and "http://" not in src_net)
check("单次请求、严格超时、不自动重试",
      rf_src.count("opener.open(") == 1 and "timeout=float(timeout" in rf_src and
      "retry" not in rf_src.lower())
try:
    with mock.patch.object(fl._urlrequest, "build_opener",
                           side_effect=AssertionError("不应联网")), \
         mock.patch.object(fl._urlrequest, "urlopen",
                           side_effect=AssertionError("不应联网")):
        ok, why, data = fl.refresh_remote({})
    check("默认关闭零联网", ok is False and data is None)
except AssertionError as exc:
    check("默认关闭零联网", False, str(exc))

print("\n== 3. 无动态执行 ==")
for label, src in (("drama_flow.py", src_flow), ("drama_net.py", src_net)):
    check(f"{label} 无 eval/exec/compile 调用字面量",
          re.search(r"(?<![\w.])(eval|exec|compile)\s*\(", src) is None)
    check(f"{label} 无 __import__ / importlib 字面量",
          "__import__" not in src and "importlib" not in src)
    tree = ast.parse(src)
    calls = [n.func.id for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id in ("eval", "exec", "compile", "__import__")]
    imports = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import)
              for a in n.names] + \
             [n.module or "" for n in ast.walk(tree)
              if isinstance(n, ast.ImportFrom)]
    check(f"{label} AST 无动态执行节点",
          not calls and "importlib" not in imports, f"calls={calls}")
check("缓存只写 JSON 数据文件且原子替换",
      "_CACHE_FILE = \"flow.json\"" in src_flow and
      "tmp.replace(path)" in src_flow)

print("\n== 4. 不借鉴项：自建解析常量与第三方中转域名 ==")
for label, src in (("drama_flow.py", src_flow), ("drama_net.py", src_net)):
    for token in BANNED:
        check(f"{label} 不含 {token}", token not in src)
check("drama_flow 不切系统代理",
      "ProxyHandler({})" in src_flow and "HTTPS_PROXY" not in src_flow)
check("drama_net 不做解析/代理切换",
      not re.search(r"getaddrinfo\s*\(|ProxyHandler|socket\b|urlopen\s*\(",
                    src_net))

print("\n== 5. candidate_urls 没有解析逻辑 ==")
cu = inspect.getsource(dn.candidate_urls)
check("candidate_urls 无解析/代理/网络调用",
      not any(w in cu for w in ("socket", "getaddrinfo", "ProxyHandler",
                              "urlopen", "build_opener", "223.", "119.")))
check("candidate_urls 直拼优先 + /v1 两套",
      dn.candidate_urls("https://x.test", "/images/generations") ==
      ["https://x.test/images/generations",
       "https://x.test/v1/images/generations"])
check("base 已带 /v1 只出一份",
      dn.candidate_urls("https://x.test/v1", "audio/speech") ==
      ["https://x.test/v1/audio/speech"])
check("drama_net.py 不 import 任何网络请求模块",
      not re.search(r"^\s*(from|import)\s+(urllib|httpx|requests|aiohttp)\b",
                    src_net, flags=re.M))

print("\n== 6. 步骤条配置驱动：只给既有步骤可点 ==")
flow = fl.default_flow()
by_code = {s["code"]: s for s in flow["steps"]}
check("S01..S14 全覆盖", [s["code"] for s in flow["steps"]] ==
      [f"S{i:02d}" for i in range(1, 15)])
check("S10/S12/S13/S14 clickable 均为 False",
      all(by_code.get(c, {}).get("clickable") is False
          for c in ("S10", "S12", "S13", "S14")))
check("可点步骤恰为 S01–S09 / S11 共 10 条",
      sorted(c for c, s in by_code.items() if s["clickable"] is True) ==
      sorted([f"S{i:02d}" for i in range(1, 10)] + ["S11"]))
check("steps_from_flow 原样返回 clickable",
      fl.steps_from_flow(flow) == flow["steps"])

print("\n== 7. validate_flow 白名单收紧 ==")
check("合法默认通过校验", fl.validate_flow(flow)[0] is True)
check("拒收顶层多余键", fl.validate_flow({**flow, "extra": 1})[0] is False)
for bad_key in ("url", "base_url", "api_key", "endpoint", "enabled",
                "switch", "override", "drama_flow_remote_enabled"):
    b = fl.default_flow()
    b["poll"][bad_key] = "x" if bad_key != "drama_flow_remote_enabled" else True
    if bad_key == "drama_flow_remote_enabled":
        b = {**fl.default_flow(), bad_key: True}
    ok, why = fl.validate_flow(b)
    check(f"拒收 {bad_key} 覆写语义键", ok is False and
          bool(re.search(r"[\u4e00-\u9fff]", why)))
for bad_key in ("base_url", "api_key", "endpoint", "enabled"):
    b = fl.default_flow()
    b["steps"][0][bad_key] = "x"
    check(f"拒收 steps 条目的 {bad_key} 键",
          fl.validate_flow(b)[0] is False)
b = fl.default_flow()
b["prompt_specs"]["fix"]["system"] = "import os; os.system('x')"
check("拒收值里的可执行内容", fl.validate_flow(b)[0] is False)
b = fl.default_flow()
b["prompt_specs"]["product"]["user"] = "把 api key 写进 $product 的台词里"
check("模板正文普通英文词不误判", fl.validate_flow(b)[0] is True)
check("prompt_specs 原本的 code 子键不被误判",
      fl.validate_flow({"prompt_specs": flow["prompt_specs"]})[0] is True)

print("\n== 8. 无统计发送 / 合规声明未被破坏 ==")
for label, src in (("drama_flow.py", src_flow), ("drama_net.py", src_net)):
    check(f"{label} 无统计发送或自动外联逻辑",
          not any(w in src for w in ("telemetry", "usage_report", "打点",
                                     "自动上报", "EVENT_FIELDS")))
check("drama_flow 唯一外联点是刷新时的单次 GET",
      src_flow.count("_urlrequest.Request(") == 1 and
      src_flow.count("build_opener(") == 1)
check("规则 JSON 仅作数据，不写成 Python 文件",
      "绝不执行" in src_flow and "仅作数据不执行" in src_flow)
hongguo = open(os.path.join(ROOT, "justoneapi_collector",
                           "hongguo_config.py"), encoding="utf-8").read()
check("既有合规声明：非官方", "非官方" in hongguo)
check("既有合规声明：仅供个人学习", "仅供个人学习" in hongguo)
check("既有合规声明：版权 / 授权",
      "版权" in hongguo and "授权" in hongguo)
hg_gate = open(os.path.join(ROOT, "tools", "_validate_hongguo_config.py"),
               encoding="utf-8").read()
check("合规门禁断言仍在（只读）",
      'check("合规声明含非官方"' in hg_gate and
      'check("未伪造签名实现"' in hg_gate)
check("本门禁未挂入 release_all.py",
      "_validate_drama_flow" not in open(os.path.join(ROOT, "tools",
                                                     "release_all.py"),
                                        encoding="utf-8").read())
check("缓存与下发的 JSON 可解析",
      isinstance(json.loads(json.dumps(fl.default_flow(), ensure_ascii=False)), dict))

print(f"\n结果：{PASS} 通过 / {FAIL} 失败  →  {PASS}/{PASS + FAIL}")
sys.exit(1 if FAIL else 0)
