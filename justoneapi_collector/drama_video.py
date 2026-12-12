"""S10 分镜生视频：OpenAI 兼容中转的 /videos（Sora 格式）+ 轮询 + 下载。

只做三件事：
1. 把每段的英文视频提示词提交成一条视频任务；
2. 轮询任务状态，成功就下载成片；
3. 按段落盘成 `分镜视频/第NN段.mp4`，失败只影响这一段。

★ 为什么不做「整集一次生成」：一段失败就得整集重跑，成本不可控；按段生成
  还能单独重跑某一段，跟 S08 分镜图的行为保持一致。
★ 接口形状以 New API 的「OpenAI 视频格式」为准：
    POST /v1/videos（multipart/form-data：prompt / model / seconds / size）
    GET  /v1/videos/{id}
    GET  /v1/videos/{id}/content
  seconds 是字符串；返回里可能没有 url，完成时要走 content 下载。
★ 不同中转返回的字段名不统一（id / task_id，status / state，
  url / video_url），所以解析全部走「按键名找第一个值」，找不到就明确报错。
"""
from __future__ import annotations

import json
import re
import ssl
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path

KEY_BASE = "drama_video_base_url"
KEY_MODEL = "drama_video_model"
KEY_KEY = "drama_video_key"
KEY_SIZE = "drama_video_size"
KEY_DURATION = "drama_video_duration"
KEY_AUDIO = "drama_video_audio"
KEY_FIRST = "drama_video_use_first_frame"

DEFAULT_SIZE = "720x1280"
SIZE_PRESETS = (
    ("9:16 竖屏 · 720p", "720x1280"),
    ("9:16 竖屏 · 1080p", "1080x1920"),
    ("16:9 横屏 · 720p", "1280x720"),
)
DURATIONS = (5, 10)

POLL_INTERVAL = 5.0
MAX_WAIT = 900.0          # 单段最多等 15 分钟
_OK_STATES = {"succeeded", "success", "completed", "complete", "done",
              "finished", "ready"}
_FAIL_STATES = {"failed", "failure", "error", "cancelled", "canceled",
                "rejected", "expired"}


@dataclass
class VideoConfig:
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    size: str = DEFAULT_SIZE
    duration: int = 5
    audio: bool = False
    timeout: float = 120.0


def config_from_settings(settings: dict | None) -> VideoConfig:
    s = settings or {}
    size = str(s.get(KEY_SIZE) or "").strip() or DEFAULT_SIZE
    if not re.fullmatch(r"\d{2,5}x\d{2,5}", size):
        size = DEFAULT_SIZE
    try:
        duration = int(s.get(KEY_DURATION) or 5)
    except (TypeError, ValueError):
        duration = 5
    if duration not in DURATIONS:
        duration = 5
    return VideoConfig(
        base_url=str(s.get(KEY_BASE) or "").strip(),
        model=str(s.get(KEY_MODEL) or "").strip(),
        api_key=str(s.get(KEY_KEY) or "").strip(),
        size=size,
        duration=duration,
        audio=bool(s.get(KEY_AUDIO)),
    )


def engine_problem(cfg: VideoConfig) -> str:
    if not cfg.base_url:
        return ("还没填生视频接口地址。\n\n"
                "在左栏「生视频（中转）」里填中转给的地址，例如 "
                "https://api.xxx.com/v1")
    if not cfg.model:
        return ("还没填生视频模型名。\n\n"
                "填中转文档里 model 那一栏的值，例如 sora-2 / kling-2.1")
    if not cfg.api_key:
        from .geo_monitor import is_local_url
        if not is_local_url(cfg.base_url):
            return "还没填生视频接口 Key。中转的 Key 一般跟文本 Key 不是同一条。"
    return ""


def _root(base: str) -> str:
    base = (base or "").strip().rstrip("/")
    for tail in ("/videos/generations", "/video/generations", "/videos",
                 "/images/generations"):
        if base.lower().endswith(tail):
            base = base[:-len(tail)]
    return base


def submit_urls(base: str) -> list[str]:
    root = _root(base)
    if not root:
        return []
    urls = [root + "/videos"]
    if not re.search(r"/v\d+$", root, flags=re.I):
        urls.append(root + "/v1/videos")
    return urls


def poll_urls(base: str, task_id: str) -> list[str]:
    root = _root(base)
    if not root or not task_id:
        return []
    urls = [f"{root}/videos/{task_id}"]
    if not re.search(r"/v\d+$", root, flags=re.I):
        urls.append(f"{root}/v1/videos/{task_id}")
    return urls


def content_urls(base: str, task_id: str) -> list[str]:
    root = _root(base)
    if not root or not task_id:
        return []
    urls = [f"{root}/videos/{task_id}/content"]
    if not re.search(r"/v\d+$", root, flags=re.I):
        urls.append(f"{root}/v1/videos/{task_id}/content")
    return urls


def output_dir() -> Path:
    from . import drama_script
    d = drama_script.output_dir() / "分镜视频"
    d.mkdir(parents=True, exist_ok=True)
    return d


def segment_video_path(index: int) -> Path:
    return output_dir() / f"第{int(index):02d}段.mp4"


# ── HTTP ──────────────────────────────────────────────────────────────

def _error_reply(e: urllib.error.HTTPError) -> str:
    """把 HTTP 错误翻成客户看得懂的一句话。"""
    try:
        detail = e.read().decode("utf-8", errors="replace")[:200]
    except Exception:                                      # noqa: BLE001
        detail = ""
    if e.code == 401:
        return "接口 Key 无效或已失效（401）"
    if e.code == 402:
        return "账户余额不足，请充值（402）"
    if e.code == 403:
        from .geo_monitor import insufficient_quota
        if insufficient_quota(detail):
            return "账户余额不足，请充值（403）"
        return f"接口返回 403：{detail or e.reason}"
    if e.code == 429:
        return "调用太频繁被限流（429），稍后再试"
    return f"接口返回 {e.code}：{detail or e.reason}"


def _request(url: str, method: str, cfg: VideoConfig,
             body: dict | None = None) -> tuple[bool, str]:
    ctx = ssl.create_default_context()
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {cfg.api_key}",
            "Accept": "application/json",
        })
    try:
        with urllib.request.urlopen(req, timeout=cfg.timeout, context=ctx) as r:
            return True, r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return False, _error_reply(e)
    except urllib.error.URLError as e:
        return False, f"连不上接口：{e.reason}（检查网络 / 代理 / Key）"
    except Exception as exc:                               # noqa: BLE001
        return False, f"请求异常：{exc}"


def _post_form(url: str, fields: dict[str, str],
               cfg: VideoConfig,
               image_path: str | Path | None = None) -> tuple[bool, str]:
    """New API 的 OpenAI 视频格式收 multipart/form-data，不是 JSON。

    有首帧图时按文档加 `input_reference` 文件字段，走图生视频。
    """
    boundary = "----TrafficCatcher" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append((f"--{boundary}\r\n"
                       f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                       f"{value}\r\n").encode("utf-8"))
    if image_path:
        p = Path(image_path)
        if p.is_file():
            mime = ("image/jpeg" if p.suffix.lower() in (".jpg", ".jpeg")
                    else "image/png")
            chunks.append((f"--{boundary}\r\n"
                           f'Content-Disposition: form-data; '
                           f'name="input_reference"; filename="{p.name}"\r\n'
                           f"Content-Type: {mime}\r\n\r\n").encode("utf-8"))
            chunks.append(p.read_bytes())
            chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    data = b"".join(chunks)
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Authorization": f"Bearer {cfg.api_key}",
            "Accept": "application/json",
        })
    try:
        with urllib.request.urlopen(req, timeout=cfg.timeout,
                                    context=ssl.create_default_context()) as r:
            return True, r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return False, _error_reply(e)
    except urllib.error.URLError as e:
        return False, f"连不上接口：{e.reason}（检查网络 / 代理 / Key）"
    except Exception as exc:                               # noqa: BLE001
        return False, f"请求异常：{exc}"


def _first_value(obj, keys: tuple[str, ...]):
    """在返回 JSON 里按字段名找第一个非空值（含 data / output 嵌套）。"""
    if isinstance(obj, dict):
        for key in keys:
            val = obj.get(key)
            if val not in (None, "", [], {}):
                return val
        for val in obj.values():
            found = _first_value(val, keys)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _first_value(item, keys)
            if found is not None:
                return found
    return None


def _task_id(data: dict) -> str:
    val = _first_value(data, ("task_id", "taskId", "request_id", "id"))
    return str(val or "").strip()


def _status(data: dict) -> str:
    val = _first_value(data, ("status", "state", "task_status", "taskStatus"))
    return str(val or "").strip().lower()


def _video_url(data: dict) -> str:
    val = _first_value(data, ("video_url", "videoUrl", "output_url", "url"))
    return str(val or "").strip()


def _error_text(data: dict) -> str:
    val = _first_value(data, ("fail_reason", "message", "msg", "error"))
    if isinstance(val, dict):
        val = val.get("message") or val.get("msg") or val
    return str(val or "").strip()[:200]


# ── 对外流程 ──────────────────────────────────────────────────────────

def submit(prompt: str, cfg: VideoConfig,
           image_path: str | Path | None = None) -> tuple[bool, str, str]:
    """提交一条视频任务，返回 (ok, 原因, task_id)。"""
    if not (prompt or "").strip():
        return False, "这一段的视频提示词是空的，没法生成", ""
    fields = {
        "prompt": prompt.strip(),
        "model": cfg.model,
        "seconds": str(int(cfg.duration)),
        "size": cfg.size,
    }
    if cfg.audio:
        fields["metadata"] = json.dumps({"audio": True})
    last = ""
    for url in submit_urls(cfg.base_url):
        ok, raw = _post_form(url, fields, cfg, image_path)
        if not ok:
            last = raw
            if "404" in raw:
                continue
            return False, raw, ""
        try:
            data = json.loads(raw)
        except Exception:                                  # noqa: BLE001
            return False, f"接口返回的不是 JSON：{str(raw)[:160]}", ""
        if not isinstance(data, dict):
            return False, "接口返回格式不认识（不是对象）", ""
        err = data.get("error")
        if err:
            msg = err.get("message") if isinstance(err, dict) else str(err)
            return False, f"接口报错：{str(msg)[:200]}", ""
        task_id = _task_id(data)
        if task_id:
            return True, "ok", task_id
        last = "接口没有返回任务 id"
    return False, last or "提交失败", ""


def fetch(task_id: str, cfg: VideoConfig) -> tuple[bool, str, dict]:
    """轮询一次，返回 (ok, 原因, {state,url,error})。"""
    last = ""
    for url in poll_urls(cfg.base_url, task_id):
        ok, raw = _request(url, "GET", cfg)
        if not ok:
            last = raw
            if "404" in raw:
                continue
            return False, raw, {}
        try:
            data = json.loads(raw)
        except Exception:                                  # noqa: BLE001
            return False, f"轮询返回的不是 JSON：{str(raw)[:160]}", {}
        if not isinstance(data, dict):
            return False, "轮询返回格式不认识（不是对象）", {}
        state = _status(data)
        url = _video_url(data)
        return True, "ok", {
            "state": state,
            "url": url,
            "error": _error_text(data),
            "ok": state in _OK_STATES or bool(url),
            "failed": state in _FAIL_STATES,
        }
    return False, last or "轮询失败", {}


def download(url: str, cfg: VideoConfig,
             auth: bool = False) -> tuple[bool, str, bytes]:
    headers = {"Authorization": f"Bearer {cfg.api_key}"} if auth else {}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=cfg.timeout,
                                    context=ssl.create_default_context()) as r:
            data = r.read()
    except urllib.error.HTTPError as e:
        return False, f"下载成片失败：接口返回 {e.code}", b""
    except Exception as exc:                               # noqa: BLE001
        return False, f"下载成片失败：{exc}", b""
    if not data:
        return False, "下载到的视频是空的", b""
    if data[:1] == b"<":
        return False, "下载到的不是视频（像是错误页）", b""
    return True, "ok", data


def download_content(task_id: str, cfg: VideoConfig) -> tuple[bool, str, bytes]:
    """按 New API 文档走 /videos/{id}/content 拿成片（需要带 Key）。"""
    last = ""
    for url in content_urls(cfg.base_url, task_id):
        ok, msg, data = download(url, cfg, auth=True)
        if ok:
            return True, "ok", data
        last = msg
        if "404" in msg:
            continue
        return False, msg, b""
    return False, last or "下载成片失败", b""


def save_video(data: bytes, path: Path) -> tuple[bool, str]:
    if not data:
        return False, "视频是空的"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_bytes(data)
    except OSError as exc:
        return False, f"写不进文件：{exc}"
    return True, str(path)


def run(prompt: str, cfg: VideoConfig, should_stop=None,
        on_stage=None,
        image_path: str | Path | None = None) -> tuple[bool, str, bytes]:
    """提交 + 轮询 + 下载，供 Worker 调用。"""
    problem = engine_problem(cfg)
    if problem:
        return False, problem, b""
    ok, msg, task_id = submit(prompt, cfg, image_path)
    if not ok:
        return False, msg, b""
    if on_stage:
        on_stage(f"任务已提交（{task_id[:12]}），等待生成…", 0.0)
    deadline = time.time() + MAX_WAIT
    started = time.time()
    while True:
        if should_stop and should_stop():
            return False, "已停止（远端任务可能还在跑，费用以中转账单为准）", b""
        if time.time() > deadline:
            return False, f"等待超时（{int(MAX_WAIT / 60)} 分钟）：{task_id}", b""
        time.sleep(POLL_INTERVAL)
        ok, msg, info = fetch(task_id, cfg)
        if not ok:
            return False, msg, b""
        if info.get("failed"):
            return False, info.get("error") or "任务失败（接口没给原因）", b""
        if info.get("ok"):
            url = info.get("url") or ""
            if on_stage:
                on_stage("生成完成，正在下载…", time.time() - started)
            if url:
                return download(url, cfg)
            return download_content(task_id, cfg)
        if on_stage:
            waited = time.time() - started
            on_stage(f"排队 / 生成中（{int(waited)} 秒）", waited)
