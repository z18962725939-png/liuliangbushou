"""S08 分镜生图：OpenAI 兼容中转的 /images/generations + 本地 3×3 宫格拼接。

只做两件事：
1. 把每段分镜的英文视频提示词发给图片模型，拿回一张竖屏图；
2. 每 9 张拼一张带段号的宫格图，方便挑图，也方便下游图生视频参考。

★ 为什么不用 Pillow：打包 spec 里把 PIL 列进了 excludes（见
  justoneapi_collector.spec），拼图统一走 QImage + QPainter，跟界面同一套依赖。
  QImage 可以在工作线程里用；QPixmap 不行，所以这里一个 QPixmap 都不碰。
"""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from pathlib import Path

# 设置键（写进本机配置，跟文本引擎的 custom_base_url 分开放）
KEY_BASE = "drama_image_base_url"
KEY_MODEL = "drama_image_model"
KEY_KEY = "drama_image_key"
KEY_SIZE = "drama_image_size"
KEY_STYLE = "drama_image_style"

# 竖屏短剧默认尺寸；中转基本都认 1024x1536 / 1024x1024 / 1536x1024
DEFAULT_SIZE = "1024x1536"
SIZE_PRESETS = ("1024x1536", "1024x1024", "1536x1024")

GRID_COLS = 3
GRID_ROWS = 3
CELL_W, CELL_H = 360, 640
GAP = 8


@dataclass
class ImageConfig:
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    size: str = DEFAULT_SIZE
    style: str = ""
    timeout: float = 180.0


def config_from_settings(settings: dict | None) -> ImageConfig:
    s = settings or {}
    size = str(s.get(KEY_SIZE) or "").strip() or DEFAULT_SIZE
    if not re.fullmatch(r"\d{2,5}x\d{2,5}", size):
        size = DEFAULT_SIZE
    return ImageConfig(
        base_url=str(s.get(KEY_BASE) or "").strip(),
        model=str(s.get(KEY_MODEL) or "").strip(),
        api_key=str(s.get(KEY_KEY) or "").strip(),
        size=size,
        style=str(s.get(KEY_STYLE) or "").strip(),
    )


def engine_problem(cfg: ImageConfig) -> str:
    """返回还差什么；空字符串表示可以开跑。"""
    if not cfg.base_url:
        return ("还没填生图接口地址。\n\n"
                "在左栏「生图（中转）」里填中转给的地址，例如 "
                "https://api.xxx.com/v1")
    if not cfg.model:
        return ("还没填生图模型名。\n\n"
                "填中转文档里 model 那一栏的值，例如 seedream-4.0 / gpt-image-1")
    if not cfg.api_key:
        from .geo_monitor import is_local_url
        if not is_local_url(cfg.base_url):
            return "还没填生图接口 Key。中转的 Key 一般跟文本 Key 不是同一条。"
    return ""


def image_urls(base: str) -> list[str]:
    """把用户填的地址拼成 /images/generations。

    填地址的习惯很不统一：有人填根、有人填到 /v1、也有人把整条
    地址粘进来。三种都得认，否则「填对了却报 404」会被当成软件坏了。
    """
    base = (base or "").strip().rstrip("/")
    if not base:
        return []
    if base.lower().endswith("/images/generations"):
        return [base]
    urls = [base + "/images/generations"]
    if not re.search(r"/v\d+$", base, flags=re.I):
        urls.append(base + "/v1/images/generations")
    return urls


def build_prompt(video_prompt: str, style: str = "") -> str:
    core = (video_prompt or "").strip()
    style = (style or "").strip()
    if not core:
        return ""
    return f"{style}, {core}" if style else core


def output_dir() -> Path:
    from . import drama_script
    d = drama_script.output_dir() / "分镜图"
    d.mkdir(parents=True, exist_ok=True)
    return d


def segment_image_path(index: int) -> Path:
    return output_dir() / f"第{int(index):02d}段.png"


def grid_image_path(first: int, last: int) -> Path:
    return output_dir() / f"宫格_第{int(first):02d}-{int(last):02d}段.png"


FIRST_FRAME_SUFFIX = ("single cinematic first frame, one continuous scene, "
                      "no panel borders, no text, no watermark")


def first_frame_dir() -> Path:
    from . import drama_script
    d = drama_script.output_dir() / "首帧"
    d.mkdir(parents=True, exist_ok=True)
    return d


def first_frame_path(index: int) -> Path:
    return first_frame_dir() / f"第{int(index):02d}段.png"


def generate(prompt: str, cfg: ImageConfig) -> tuple[bool, str, bytes]:
    """调一次生图，成功返回 (True, 'ok', 图片字节)。"""
    from . import geo_monitor as gm
    problem = engine_problem(cfg)
    if problem:
        return False, problem, b""
    if not (prompt or "").strip():
        return False, "这一段的视频提示词是空的，没法出图", b""

    body = {"model": cfg.model, "prompt": prompt, "n": 1, "size": cfg.size}
    last = ""
    for url in image_urls(cfg.base_url):
        ok, raw = gm._post_json(url, body, cfg.api_key,
                                timeout=cfg.timeout, retries=1)
        if not ok:
            last = raw
            if "404" in raw:
                continue                       # 地址形态不对，试下一条
            return False, raw, b""
        try:
            data = json.loads(raw)
        except Exception:                      # noqa: BLE001
            return False, f"接口返回的不是 JSON：{str(raw)[:160]}", b""
        if not isinstance(data, dict):
            return False, "接口返回格式不认识（不是对象）", b""
        err = data.get("error")
        if err:
            msg = err.get("message") if isinstance(err, dict) else str(err)
            return False, f"接口报错：{str(msg)[:200]}", b""

        items = data.get("data") or []
        if not items:
            return False, "接口没返回图片（data 是空的）", b""
        item = items[0] if isinstance(items[0], dict) else {}
        b64 = item.get("b64_json") or item.get("b64") or ""
        if b64:
            try:
                return True, "ok", base64.b64decode(b64)
            except Exception as exc:           # noqa: BLE001
                return False, f"图片 base64 解不开：{exc}", b""
        link = item.get("url") or item.get("image_url") or ""
        if link:
            return _download(link, cfg.timeout)
        return False, "接口返回里既没有 b64_json 也没有 url", b""
    return False, last or "请求失败", b""


def _download(url: str, timeout: float) -> tuple[bool, str, bytes]:
    import httpx
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as c:
            r = c.get(url)
            r.raise_for_status()
            return True, "ok", r.content
    except Exception as exc:                   # noqa: BLE001
        return False, f"图片下载失败：{exc}", b""


def save_png(data: bytes, path: Path) -> tuple[bool, str]:
    """统一转 PNG 落盘：中转给的可能是 webp/jpg，扩展名不统一会坑下游。"""
    from PySide6.QtGui import QImage
    if not data:
        return False, "图片是空的"
    img = QImage.fromData(data)
    if img.isNull():
        return False, "返回的不是可识别的图片（可能是错误页）"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not img.save(str(path), "PNG"):
        return False, f"写不进文件：{path}"
    return True, str(path)


def compose_grid(items: list[tuple[int, Path]], out_path: Path,
                 cols: int = GRID_COLS) -> tuple[bool, str]:
    """把 (段号, 图片路径) 拼成一张宫格图。

    段号只用来在图上标字；空位保持底色，不拿别人的图去填。
    """
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter

    if not items:
        return False, "没有可拼的图"
    rows = (len(items) + cols - 1) // cols
    width = cols * CELL_W + (cols + 1) * GAP
    height = rows * CELL_H + (rows + 1) * GAP
    canvas = QImage(width, height, QImage.Format.Format_RGB32)
    canvas.fill(QColor("#0A0B0E"))

    p = QPainter(canvas)
    font = QFont()
    font.setPixelSize(18)
    font.setBold(True)
    p.setFont(font)
    try:
        for i, (index, path) in enumerate(items):
            r, c = divmod(i, cols)
            x = GAP + c * (CELL_W + GAP)
            y = GAP + r * (CELL_H + GAP)
            img = QImage(str(path))
            if not img.isNull():
                scaled = img.scaled(
                    CELL_W, CELL_H,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation)
                sx = max(0, (scaled.width() - CELL_W) // 2)
                sy = max(0, (scaled.height() - CELL_H) // 2)
                p.drawImage(QRect(x, y, CELL_W, CELL_H),
                            scaled, QRect(sx, sy, CELL_W, CELL_H))
            chip = QRect(x + 8, y + 8, 86, 30)
            p.fillRect(chip, QColor(10, 11, 14, 190))
            p.setPen(QColor("#FF6A3D"))
            p.drawText(chip.adjusted(8, 0, 0, 0),
                       int(Qt.AlignmentFlag.AlignVCenter
                           | Qt.AlignmentFlag.AlignLeft),
                       f"第{int(index):02d}段")
    finally:
        p.end()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if not canvas.save(str(out_path), "PNG"):
        return False, f"写不进文件：{out_path}"
    return True, str(out_path)
