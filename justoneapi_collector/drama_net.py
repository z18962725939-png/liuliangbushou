# -*- coding: utf-8 -*-
"""短剧生成「网络容错 / 错误归一化」——纯标准库、零 Qt、零外联。

边界（合规硬约束）：
  · `candidate_urls` 只把**用户自己填的单一 base** 补成直拼与 /v1 两套候选，
    对齐 geo_monitor.py 的 _endpoint_urls 范式；不接受跨主机列表、不内置
    任何中转或兜底域名、不做自建解析、不做代理切换、不做无限重试。
  · 错误归一化只做「稳定错误码 + 中文人话」，不做任何请求；额度类错误
    （401/403/429/余额/额度）宁可保守判成不可重试，避免反复撞客户额度，
    与 drama_script.py 的 _retryable 语义一致。
  · StageTimer 只在本进程内存计时，不打印、不写文件、不发送任何数据。

Deep Module：对外只有 candidate_urls / clean_error / ERROR_MAP /
normalize_error / is_quota_error / StageTimer 六个小接口。
"""
from __future__ import annotations

import re
import time

# 稳定错误码映射：长 token 放前面，避免短 token 抢先命中。
ERROR_MAP: dict = {
    "ERR_CONNECTION_RESET": "ECONNRESET",
    "ECONNRESET": "ECONNRESET",
    "ERR_CONNECTION_REFUSED": "ECONNREFUSED",
    "ECONNREFUSED": "ECONNREFUSED",
    "CERTIFICATE_VERIFY_FAILED": "SSL_VERIFY_FAILED",
    "SSL_VERIFY_FAILED": "SSL_VERIFY_FAILED",
    "ETIMEDOUT": "ETIMEDOUT",
    "CONNECTTIMEOUT": "ETIMEDOUT",
    "READTIMEOUT": "ETIMEDOUT",
    "HTTP_401": "HTTP_401",
    "HTTP_403": "HTTP_403",
    "HTTP_429": "HTTP_429",
    "INSUFFICIENT_BALANCE": "INSUFFICIENT_BALANCE",
    "QUOTA_EXCEEDED": "QUOTA_EXCEEDED",
}

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_VERSION_SUFFIX_RE = re.compile(r"/v\d+$", re.I)

# 有序：越具体越靠前。命中即给出对应中文人话，不把英文栈原样上屏。
_TRANSLATIONS = (
    (r"(?i)insufficient[_ ]?balance|balance[_ ]?not[_ ]?enough|余额不足|欠费|余额不够",
     "账户余额不足，请充值后再试"),
    (r"(?i)insufficient[_ ]?quota|quota[_ ]?exceeded|quota|额度|配额",
     "接口额度已用尽，请检查套餐额度"),
    (r"(?i)429|too many requests|rate[_ ]?limit|请求太频繁|限流",
     "请求太频繁被限流（429），稍后再试"),
    (r"(?i)401|unauthorized|invalid[_ ]?api[_ ]?key|key\s*无效|鉴权失败",
     "接口 Key 无效或未授权（401），请检查填写的 Key"),
    (r"(?i)403|forbidden|没有权限|无权限",
     "没有访问权限（403），请检查账号权限"),
    (r"(?i)certificate[_ ]?verify[_ ]?failed|sslv3|ssl\s*error|ssl:|ssl\b|证书",
     "SSL 证书校验失败，请检查接口地址与系统时间"),
    (r"(?i)err_connection_reset|econnreset|connection reset by peer|connection reset|连接被重置",
     "连接被对端重置，请稍后重试"),
    (r"(?i)err_connection_refused|econnrefused|connection refused|连接被拒绝",
     "连接被拒绝，请检查接口地址与端口"),
    (r"(?i)etimedout|readtimeout|connecttimeout|timed out|timeout|time out|超时|超时错误",
     "请求超时，请检查网络或稍后重试"),
    (r"(?i)name or service not known|temporary failure in name resolution|"
     r"getaddrinfo|nodename nor servname|域名解析失败",
     "域名解析失败，请检查网络与接口地址"),
)

_CODE_RULES = (
    (r"(?i)insufficient[_ ]?balance|余额不足|欠费", "INSUFFICIENT_BALANCE"),
    (r"(?i)insufficient[_ ]?quota|quota|额度", "QUOTA_EXCEEDED"),
    (r"(?i)429|too many requests|rate[_ ]?limit", "HTTP_429"),
    (r"(?i)401|unauthorized|invalid[_ ]?api[_ ]?key", "HTTP_401"),
    (r"(?i)403|forbidden", "HTTP_403"),
    (r"(?i)certificate|ssl", "SSL_VERIFY_FAILED"),
    (r"(?i)err_connection_reset|econnreset|connection reset", "ECONNRESET"),
    (r"(?i)err_connection_refused|econnrefused|connection refused", "ECONNREFUSED"),
    (r"(?i)etimedout|readtimeout|connecttimeout|timed out|timeout", "ETIMEDOUT"),
    (r"(?i)name or service not known|getaddrinfo", "NAME_RESOLUTION_FAILED"),
)

_QUOTA_TOKENS = (
    "401", "403", "429", "余额不足", "余额不够", "欠费", "额度", "配额",
    "quota", "insufficient_balance", "insufficient balance",
    "insufficient_quota", "insufficient quota", "invalid api key",
    "invalid_api_key", "unauthorized", "forbidden", "未配置", "没有 key",
    "模型不存在", "not found",
)


def candidate_urls(base: str, path: str) -> list[str]:
    """用户自填的单一 base 补出直拼与 /v1 两套候选并去重。

    与 geo_monitor._endpoint_urls 同形态：根地址补 /v1，已带 /vN 后缀
    的只留直拼一条（否则会拼成 /v1/v1）。base 或 path 为空返回 []。
    """
    root = str(base or "").strip().rstrip("/")
    tail = str(path or "").strip().lstrip("/")
    if not root or not tail:
        return []
    if _VERSION_SUFFIX_RE.search(root):
        return [root + "/" + tail]
    out: list[str] = []
    for url in (root + "/" + tail, root + "/v1/" + tail):
        if url not in out:
            out.append(url)
    return out


def clean_error(text: str) -> str:
    """去掉 ANSI 与英文栈行、翻译成中文人话、截断到 200 字。"""
    raw = _ANSI_RE.sub("", str(text or ""))
    lines = []
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped.startswith("Traceback (most recent call last)"):
            continue
        if re.match(r'^File "[^"]+", line \d+', stripped):
            continue
        lines.append(line)
    flat = re.sub(r"\s+", " ", " ".join(lines)).strip()
    flat = re.sub(r"(?i)^(httpx|urllib\.error|aiohttp|requests)\.[\w.]+"
                  r"(?:error|exception)?:?\s*", "", flat)
    for pattern, zh in _TRANSLATIONS:
        if re.search(pattern, flat):
            return zh[:200]
    if not flat:
        return "未知网络错误"
    if not _CJK_RE.search(flat):
        flat = "网络请求失败：" + flat
    return flat[:200]


def normalize_error(exc_or_text) -> tuple[str, str]:
    """传 Exception 或 str 都行，返回 (稳定错误码, 中文人话)。"""
    if isinstance(exc_or_text, BaseException):
        text = f"{type(exc_or_text).__name__}: {exc_or_text}"
    else:
        text = str(exc_or_text or "")
    upper = text.upper()
    for token, code in ERROR_MAP.items():
        if token.upper() in upper:
            return code, clean_error(text)
    for pattern, code in _CODE_RULES:
        if re.search(pattern, text):
            return code, clean_error(text)
    return "UNKNOWN_ERROR", clean_error(text)


def is_quota_error(code_or_text) -> bool:
    """额度 / 鉴权类错误保守判真，让上层不重试、不白吃客户额度。

    401/403 也可能是 Key 无效，宁可保守返回 True，对齐
    drama_script.py 的 _retryable 语义。
    """
    text = str(code_or_text or "").strip().lower()
    if not text:
        return False
    return any(token in text for token in _QUOTA_TOKENS)


class StageTimer:
    """阶段计时：只在内存里算毫秒，不打印、不写文件、不发送任何数据。"""

    def __init__(self, name: str):
        self.name = str(name or "阶段")
        self._start = time.perf_counter()
        self._first_byte_ms: float | None = None

    def mark_first_byte(self) -> float:
        """标记首字节到达，返回毫秒数（重复标记以第一次为准）。"""
        if self._first_byte_ms is None:
            self._first_byte_ms = self.elapsed_ms()
        return self._first_byte_ms

    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self._start) * 1000.0

    def report(self) -> str:
        """形如「出图 首字节 312ms / 总 1240ms」。"""
        first = self._first_byte_ms if self._first_byte_ms is not None \
            else self.elapsed_ms()
        return f"{self.name} 首字节 {first:.0f}ms / 总 {self.elapsed_ms():.0f}ms"
