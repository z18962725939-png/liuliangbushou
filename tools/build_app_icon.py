# -*- coding: utf-8 -*-
"""生成流量捕手品牌视觉资产（可重复运行，输出路径固定）。

产物：
    build/app_icon.ico       多尺寸应用图标 16/24/32/48/64/128/256
    build/app_icon.ico.legacy 原图标首次运行时自动备份（同时留一份 .legacy.ico）
    build/wizard.bmp         安装向导大图 164x314（24-bit BMP，无需 alpha 指令）
    build/wizard_small.bmp   安装向导小图 55x55

运行：C:/Python310/python.exe tools/build_app_icon.py
（Pillow 只在构建环境可用；不进 GUI venv、不进打包依赖。）
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from justoneapi_collector.branding import APP_VERSION  # noqa: E402

# 品牌色（与 gui_qt/theme.py 同口径；柠檬色已退役，不引入）
INK = (0x0A, 0x0B, 0x0E)
PANEL = (0x12, 0x14, 0x19)
BORDER = (0x24, 0x28, 0x33)
TEXT = (0xE9, 0xEC, 0xF2)
META = (0xA4, 0xAC, 0xBC)
ORANGE = (0xFF, 0x6A, 0x3D)
ORANGE_MID = (0xFF, 0x7A, 0x4C)
ORANGE_LIGHT = (0xFF, 0x8A, 0x5F)

ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)
WIZARD_SIZE = (164, 314)
WIZARD_SMALL_SIZE = (55, 55)

_FONT_BOLD = (
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/msyh.ttc",
)
_FONT_REGULAR = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
)


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (_FONT_BOLD if bold else _FONT_REGULAR):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _vgradient(width: int, height: int, top, bottom) -> Image.Image:
    strip = Image.new("RGB", (1, height))
    px = strip.load()
    for y in range(height):
        t = y / max(1, height - 1)
        px[0, y] = tuple(round(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
    return strip.resize((width, height), Image.Resampling.NEAREST)


def _flow_mark(img: Image.Image, box: tuple[int, int, int, int]) -> None:
    """在 box 内画品牌符号：三道递窄的圆角流线（漏斗 / 数据汇聚）。

    刻意不用「流」字：16px 下汉字笔画会糊成一团，抽象三条流线在
    16/24/32 仍一眼可辨，且和启动闪屏 / 向导图共用同一套形状语言。
    """
    x0, y0, x1, y1 = box
    side = min(x1 - x0, y1 - y0)
    cx = (x0 + x1) / 2
    bar_h = side * 0.105
    gap = side * 0.055
    total_h = 3 * bar_h + 2 * gap
    top = (y0 + y1 - total_h) / 2
    widths = (0.62, 0.46, 0.30)
    colors = (ORANGE_LIGHT, ORANGE_MID, ORANGE)
    d = ImageDraw.Draw(img)
    for i, (ratio, color) in enumerate(zip(widths, colors)):
        bw = side * ratio
        yy = top + i * (bar_h + gap)
        d.rounded_rectangle(
            (cx - bw / 2, yy, cx + bw / 2, yy + bar_h),
            radius=bar_h / 2,
            fill=color,
        )


def render_icon(size: int, ss: int = 4) -> Image.Image:
    """高分辨率绘制后 LANCZOS 降采样，保证小尺寸边缘干净。"""
    s = size * ss
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    radius = int(s * 0.22)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=radius, fill=INK + (255,))
    d.rounded_rectangle(
        (2, 2, s - 3, s - 3),
        radius=max(1, radius - 2),
        outline=BORDER + (255,),
        width=max(1, s // 96),
    )
    _flow_mark(img, (0, 0, s, s))
    return img.resize((size, size), Image.Resampling.LANCZOS)


def build_ico() -> list[int]:
    ico = BUILD / "app_icon.ico"
    if ico.exists():
        for legacy_name in ("app_icon.ico.legacy", "app_icon.legacy.ico"):
            legacy = BUILD / legacy_name
            if not legacy.exists():
                shutil.copy2(ico, legacy)
    ico.parent.mkdir(parents=True, exist_ok=True)
    render_icon(256).save(ico, format="ICO", sizes=[(n, n) for n in ICON_SIZES])
    return list(ICON_SIZES)


def build_wizard_images() -> None:
    # 大图：墨底 + 顶部橙渐变 + 同源符号 + 产品名/版本，纵向留白。
    w, h = WIZARD_SIZE
    big = Image.new("RGB", (w, h), INK)
    d = ImageDraw.Draw(big)
    strip = _vgradient(w, 5, ORANGE_LIGHT, ORANGE)
    big.paste(strip, (0, 0))
    mark = 92
    mx = (w - mark) // 2
    d.rounded_rectangle((mx, 74, mx + mark, 74 + mark), radius=20,
                        fill=PANEL, outline=BORDER, width=1)
    _flow_mark(big, (mx, 74, mx + mark, 74 + mark))
    d.text((w / 2, 196), "流量捕手", font=_font(26, bold=True),
           fill=TEXT, anchor="mm")
    d.text((w / 2, 226), f"v{APP_VERSION}", font=_font(13),
           fill=META, anchor="mm")
    d.line((w // 2 - 28, 246, w // 2 + 28, 246), fill=ORANGE, width=2)
    d.text((w / 2, 268), "短视频运营 · 直播监控录制", font=_font(12),
           fill=META, anchor="mm")
    big.save(BUILD / "wizard.bmp", format="BMP")

    # 小图：同源图标缩小版；24-bit RGB 无 alpha，Inno 6 无需附加指令。
    small = render_icon(WIZARD_SMALL_SIZE[0]).convert("RGB")
    small.save(BUILD / "wizard_small.bmp", format="BMP")


def main() -> None:
    BUILD.mkdir(parents=True, exist_ok=True)
    sizes = build_ico()
    build_wizard_images()
    print("图标尺寸清单: " + ", ".join(f"{n}x{n}" for n in sizes))
    print(f"向导大图: {WIZARD_SIZE[0]}x{WIZARD_SIZE[1]}  build/wizard.bmp")
    print(f"向导小图: {WIZARD_SMALL_SIZE[0]}x{WIZARD_SMALL_SIZE[1]}  build/wizard_small.bmp")
    print(f"版本取自 branding.py: v{APP_VERSION}")


if __name__ == "__main__":
    main()
