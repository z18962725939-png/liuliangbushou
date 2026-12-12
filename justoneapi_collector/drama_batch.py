"""S13 批量多集：一次排队跑完多集 分镜 → 出图 → 生视频 → 配音。

为什么按「集」串行、每集单独一个目录：
  · 一次只跑一集，任意时刻只占一路中转并发，费用和失败面都可控；
  · 每集的图 / 视频 / 配音 / 字幕放在自己的文件夹里，不会互相覆盖；
  · 某一集失败只记一条，后面的集继续跑，不用整批重来。

★ 这里不碰任何界面控件：所有回调都是普通函数，由页面包成 Worker 信号。
  QPixmap 一个都没有，图片拼接走 dimg（QImage）。
"""
from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from . import drama_image as dimg
from . import drama_script as dsc
from . import drama_video as dvid
from . import drama_voice as dvoc

TEXT_EXTS = (".txt", ".md", ".docx")
MANIFEST_NAME = "批量结果.json"
SOURCE_COPY = "原文.txt"

# 一集内部四个阶段占本集进度的比例（分镜最轻、生视频最重）
_P_STORY = (0.02, 0.30)
_P_FIRST = (0.30, 0.45)
_P_IMAGE = (0.45, 0.58)
_P_VIDEO = (0.58, 0.88)
_P_VOICE = (0.88, 0.99)


@dataclass
class Episode:
    index: int
    title: str
    source: str
    path: str = ""


# ── 读文件 / 排顺序 ───────────────────────────────────────────────────

def _read_docx(path: Path) -> str:
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(path) as z:
        data = z.read("word/document.xml")
    root = ET.fromstring(data)
    lines: list[str] = []
    for p in root.findall(".//w:p", ns):
        text = "".join(t.text or "" for t in p.findall(".//w:t", ns)).strip()
        if text:
            lines.append(text)
    return "\n".join(lines)


def read_script_file(path: str | Path) -> str:
    """读 txt / md / docx。编码按 utf-8 → gbk 依次试，都不是就替换坏字节。"""
    p = Path(path)
    if p.suffix.lower() == ".docx":
        return _read_docx(p)
    data = p.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gbk", "utf-16"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def natural_key(name: str) -> list:
    """文件名里的数字按数值排：第2集排在第10集前面。"""
    parts = re.split(r"(\d+)", str(name or ""))
    return [int(x) if x.isdigit() else x.lower() for x in parts]


def collect_files(folder: str | Path) -> list[Path]:
    """列出一个文件夹里的剧本文件（不递归），按文件名自然排序。"""
    p = Path(folder)
    if not p.is_dir():
        return []
    files = [f for f in p.iterdir()
             if f.is_file() and f.suffix.lower() in TEXT_EXTS]
    files.sort(key=lambda f: natural_key(f.name))
    return files


def _title_of(path: Path) -> str:
    name = path.stem.strip()
    cleaned = re.sub(r"^(第\s*\d+\s*[集话回]|ep?\s*\d+)[\s_\-—.、]*", "",
                     name, flags=re.I)
    return (cleaned or name or "未命名").strip()


def load_episodes(paths) -> list[Episode]:
    """把文件 / 文件夹清单展开成有顺序的集列表；空文件跳过。"""
    files: list[Path] = []
    seen: set[str] = set()
    for raw in paths or []:
        p = Path(str(raw))
        candidates = collect_files(p) if p.is_dir() else [p]
        for f in candidates:
            if not f.is_file() or f.suffix.lower() not in TEXT_EXTS:
                continue
            key = str(f.resolve()).lower()
            if key in seen:
                continue
            seen.add(key)
            files.append(f)
    files.sort(key=lambda f: natural_key(f.name))

    episodes: list[Episode] = []
    for f in files:
        try:
            text = read_script_file(f)
        except Exception:                                  # noqa: BLE001
            continue
        if not text.strip():
            continue
        episodes.append(Episode(index=len(episodes) + 1, title=_title_of(f),
                                source=text, path=str(f)))
    return episodes


# ── 目录 ──────────────────────────────────────────────────────────────

def batch_root() -> Path:
    """整批一个时间戳目录，避免两次批量互相覆盖。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    root = dsc.output_dir() / f"批量_{stamp}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_name(text: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", str(text or "")).strip("_")
    return cleaned[:24] or "未命名"


def episode_dir(root: Path, index: int, title: str) -> Path:
    d = Path(root) / f"第{int(index):02d}集_{_safe_name(title)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write_json(path: Path, payload: dict) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    try:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    except OSError:
        try:
            path.write_text(text, encoding="utf-8")
        except OSError:
            pass


def list_batches(limit: int = 50) -> list[dict]:
    """扫描本机批量目录，优先读 批量结果.json；旧目录按文件夹推算。"""
    base = dsc.output_dir()
    if not base.is_dir():
        return []
    try:
        dirs = [p for p in base.iterdir()
                if p.is_dir() and p.name.startswith("批量_")]
    except OSError:
        return []
    dirs.sort(key=lambda p: p.name, reverse=True)
    out: list[dict] = []
    for p in dirs[:max(1, int(limit))]:
        rec = None
        mf = p / MANIFEST_NAME
        if mf.is_file():
            try:
                data = json.loads(mf.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    rec = dict(data)
            except Exception:                              # noqa: BLE001
                rec = None
        if rec is None:
            try:
                eps = [d for d in p.iterdir()
                       if d.is_dir() and d.name.startswith("第") and "集" in d.name]
                created = datetime.fromtimestamp(
                    p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            except OSError:
                eps, created = [], ""
            rec = {"version": 0, "created": created, "finished": "",
                   "total": len(eps), "done": len(eps), "ok": None,
                   "failed": None, "stopped": False, "stages": {},
                   "items": [], "legacy": True}
        rec["root"] = str(p)
        rec["name"] = p.name
        rec.setdefault("legacy", False)
        out.append(rec)
    return out


# ── 单集内部的小阶段 ──────────────────────────────────────────────────

def _image_prompt(card, cfg, asset_ref) -> str:
    prompt = dimg.build_prompt(card.video_prompt or card.video_body, cfg.style)
    if not prompt or asset_ref is None:
        return prompt
    try:
        ref = asset_ref(card)
    except Exception:                                      # noqa: BLE001
        ref = ""
    return f"{prompt}, {ref}" if ref else prompt


def _run_images(result, edir: Path, cfg, asset_ref, *, should_stop, stage,
                log, item):
    idir = edir / "分镜图"
    idir.mkdir(parents=True, exist_ok=True)
    cards = list(result.segments)
    made: list[tuple[int, Path]] = []
    for i, card in enumerate(cards):
        if should_stop and should_stop():
            return True
        stage(_P_IMAGE[0] + (_P_IMAGE[1] - _P_IMAGE[0]) * i / max(1, len(cards)),
              f"正在出图 第{i + 1}/{len(cards)} 段…")
        prompt = _image_prompt(card, cfg, asset_ref)
        if not prompt:
            item["errors"].append(f"第{i + 1}段没有提示词，跳过出图")
            continue
        path = idir / f"第{i + 1:02d}段.png"
        if path.is_file():
            made.append((i + 1, path))
            continue
        ok, msg, data = dimg.generate(prompt, cfg)
        if ok:
            ok, msg = dimg.save_png(data, path)
        if ok:
            made.append((i + 1, path))
            item["images"] += 1
        else:
            item["errors"].append(f"第{i + 1}段出图：{msg}")
            log(f"第{i + 1}段出图失败：{msg}")
    for start in range(0, len(made), dimg.GRID_COLS * dimg.GRID_ROWS):
        chunk = made[start:start + dimg.GRID_COLS * dimg.GRID_ROWS]
        gp = idir / f"宫格_第{chunk[0][0]:02d}-{chunk[-1][0]:02d}段.png"
        ok, msg = dimg.compose_grid(chunk, gp)
        if not ok:
            item["errors"].append(f"拼宫格图失败：{msg}")
            log(f"拼宫格图失败：{msg}")
    return False


def _run_first_frames(result, edir: Path, cfg, asset_ref, *, should_stop,
                      stage, log, item):
    """按段生成单张首帧（不拼宫格），供图生视频。"""
    fdir = edir / "首帧"
    fdir.mkdir(parents=True, exist_ok=True)
    cards = list(result.segments)
    for i, card in enumerate(cards):
        if should_stop and should_stop():
            return True
        stage(_P_FIRST[0] + (_P_FIRST[1] - _P_FIRST[0]) * i / max(1, len(cards)),
              f"正在生成首帧 第{i + 1}/{len(cards)} 段…")
        prompt = _image_prompt(card, cfg, asset_ref)
        if not prompt:
            item["errors"].append(f"第{i + 1}段没有提示词，跳过首帧")
            continue
        prompt = f"{prompt}, {dimg.FIRST_FRAME_SUFFIX}"
        path = fdir / f"第{i + 1:02d}段.png"
        if path.is_file():
            continue
        ok, msg, data = dimg.generate(prompt, cfg)
        if ok:
            ok, msg = dimg.save_png(data, path)
        if ok:
            item["first"] += 1
        else:
            item["errors"].append(f"第{i + 1}段首帧：{msg}")
            log(f"第{i + 1}段首帧失败：{msg}")
    return False


def _run_videos(result, edir: Path, cfg, *, should_stop, stage, log, item,
                use_first=False):
    vdir = edir / "分镜视频"
    vdir.mkdir(parents=True, exist_ok=True)
    cards = list(result.segments)
    for i, card in enumerate(cards):
        if should_stop and should_stop():
            return True
        prompt = card.video_prompt or card.video_body
        if not prompt:
            item["errors"].append(f"第{i + 1}段没有视频提示词，跳过")
            continue
        path = vdir / f"第{i + 1:02d}段.mp4"
        if path.is_file():
            continue
        span = _P_VIDEO[1] - _P_VIDEO[0]
        stage(_P_VIDEO[0] + span * i / max(1, len(cards)),
              f"正在生视频 第{i + 1}/{len(cards)} 段…")

        def on_stage(msg, elapsed=0.0, _i=i):
            frac = min(0.9, float(elapsed or 0) / 300.0)
            stage(_P_VIDEO[0] + span * ((_i + frac) / max(1, len(cards))),
                  f"第{_i + 1}段：{msg}")

        image = edir / "首帧" / f"第{i + 1:02d}段.png"
        ok, msg, data = dvid.run(
            prompt, cfg, should_stop=should_stop, on_stage=on_stage,
            image_path=image if (use_first and image.is_file()) else None)
        if ok:
            ok, msg = dvid.save_video(data, path)
        if ok:
            item["videos"] += 1
        else:
            item["errors"].append(f"第{i + 1}段生视频：{msg}")
            log(f"第{i + 1}段生视频失败：{msg}")
        if should_stop and should_stop():
            return True
    return False


def _run_voice(result, edir: Path, cfg, *, should_stop, stage, log, item,
               cast=None):
    adir = edir / "配音"
    adir.mkdir(parents=True, exist_ok=True)
    cards = list(result.segments)
    for i, card in enumerate(cards):
        if should_stop and should_stop():
            return True
        lines = dvoc.dialogue_lines(card)
        text = "\n".join(t for _s, t in lines)
        if not text:
            dvoc.clear_voice_meta(i + 1, adir)
            continue
        path = adir / f"第{i + 1:02d}段.mp3"
        if path.is_file():
            continue
        span = _P_VOICE[1] - _P_VOICE[0]
        stage(_P_VOICE[0] + span * i / max(1, len(cards)),
              f"正在配音 第{i + 1}/{len(cards)} 段…")
        if cast:
            ok, msg, data, meta = dvoc.synthesize_segment(lines, cfg, cast)
        else:
            ok, msg, data = dvoc.synthesize(text, cfg)
            meta = {}
        if ok:
            ok, msg = dvoc.write_audio(data, path)
        if ok:
            if meta:
                dvoc.write_voice_meta(i + 1, meta, adir)
            else:
                dvoc.clear_voice_meta(i + 1, adir)
            item["voices"] += 1
        else:
            item["errors"].append(f"第{i + 1}段配音：{msg}")
            log(f"第{i + 1}段配音失败：{msg}")
    if not dvoc.build_srt(result).strip():
        return False
    ok, msg, count = dvoc.write_srt(result, edir / "字幕.srt")
    if ok:
        item["srt"] = msg
        item["srt_count"] = count
    else:
        item["errors"].append(f"字幕：{msg}")
        log(f"字幕导出失败：{msg}")
    return False


def _export_text(result, edir: Path, log):
    try:
        dsc.export_markdown(result, edir / "分镜稿.md")
    except Exception as exc:                               # noqa: BLE001
        log(f"导出 Markdown 失败：{exc}")
    try:
        dsc.export_excel(result, edir / "分镜稿.xlsx")
    except ImportError:
        log("没装 openpyxl，这一集跳过 Excel（Markdown 已导出）")
    except Exception as exc:                               # noqa: BLE001
        log(f"导出 Excel 失败：{exc}")


# ── 对外流程 ──────────────────────────────────────────────────────────

def run_batch(episodes, *, pipeline, cfg_image=None, cfg_video=None,
              cfg_voice=None, do_images=True, do_videos=True, do_voice=True,
              do_first=False, asset_ref=None, should_stop=None, on_progress=None,
              on_log=None, voice_cast=None) -> dict:
    """串行跑完所有集；返回汇总结果。

    pipeline(source, on_progress) -> DramaScriptResult
        由页面注入，内部已经绑好引擎、提示词、段数等参数。
    on_progress(百分比, 文案) / on_log(一行文字) 都发生在工作线程里。
    """
    total = max(1, len(episodes))
    log = on_log or (lambda _msg: None)
    prog = on_progress or (lambda _pct, _msg: None)

    root = batch_root()
    log(f"[批量] 共 {len(episodes)} 集，输出目录：{root}")

    items: list[dict] = []
    ok_count = 0
    failed = 0
    stopped = False
    created = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    stages = {"images": bool(do_images and cfg_image is not None),
              "first": bool(do_first and cfg_image is not None),
              "videos": bool(do_videos and cfg_video is not None),
              "voice": bool(do_voice and cfg_voice is not None)}

    def flush_manifest(finished: str = "") -> None:
        _write_json(root / MANIFEST_NAME, {
            "version": 1, "created": created, "finished": finished,
            "total": len(episodes), "done": len(items), "ok": ok_count,
            "failed": failed, "stopped": stopped, "stages": stages,
            "items": items})

    flush_manifest()

    for pos, ep in enumerate(episodes):
        if items:
            flush_manifest()          # 每完成一集就落盘，进程被杀也能看到进度
        if should_stop and should_stop():
            stopped = True
            break
        base = pos * 100.0 / total
        share = 100.0 / total

        def stage(frac, msg, _base=base, _share=share):
            pct = min(99.0, _base + _share * max(0.0, min(1.0, float(frac))))
            prog(pct, msg)

        title = f"第{pos + 1}集《{ep.title}》"
        edir = episode_dir(root, pos + 1, ep.title)
        try:
            (edir / SOURCE_COPY).write_text(ep.source, encoding="utf-8")
        except OSError:
            pass
        item = {"index": pos + 1, "title": ep.title, "dir": str(edir),
                "segments": 0, "images": 0, "first": 0, "videos": 0,
                "voices": 0,
                "srt": "", "srt_count": 0, "errors": [], "ok": False}
        log(f"[批量] {title} 开始")
        stage(0.01, f"{title}：开始生成分镜…")

        try:
            result = pipeline(
                ep.source,
                lambda done, total_, text: stage(
                    _P_STORY[0] + (_P_STORY[1] - _P_STORY[0])
                    * (done / total_ if total_ else 0), text))
        except Exception as exc:                           # noqa: BLE001
            item["errors"].append(
                f"分镜流水线异常：{type(exc).__name__}: {exc}")
            log(f"[批量] {title} 分镜失败：{item['errors'][-1]}")
            failed += 1
            items.append(item)
            continue

        for line in getattr(result, "logs", None) or []:
            log(f"[{title}] {line}")
        for line in getattr(result, "errors", None) or []:
            item["errors"].append(str(line))

        if getattr(result, "stopped", False) or (should_stop and should_stop()):
            stopped = True
            item["errors"].append("已停止")
            items.append(item)
            break
        if not result.segments:
            why = item["errors"][0] if item["errors"] else "没有生成出分镜"
            item["errors"].append("没有生成出分镜")
            log(f"[批量] {title} 没有分镜，跳过：{why}")
            failed += 1
            items.append(item)
            continue

        item["segments"] = len(result.segments)
        _export_text(result, edir, lambda m: log(f"[{title}] {m}"))
        stage(_P_STORY[1], f"{title}：分镜完成（{len(result.segments)} 段）")

        if do_first and cfg_image is not None:
            if _run_first_frames(result, edir, cfg_image, asset_ref,
                                 should_stop=should_stop, stage=stage,
                                 log=lambda m: log(f"[{title}] {m}"),
                                 item=item):
                stopped = True
                items.append(item)
                break
            stage(_P_FIRST[1],
                  f"{title}：首帧完成（新增 {item['first']} 张）")

        if do_images and cfg_image is not None:
            if _run_images(result, edir, cfg_image, asset_ref,
                           should_stop=should_stop, stage=stage, log=lambda m: log(
                               f"[{title}] {m}"), item=item):
                stopped = True
                items.append(item)
                break
            stage(_P_IMAGE[1],
                  f"{title}：出图完成（新增 {item['images']} 张）")

        if do_videos and cfg_video is not None:
            if _run_videos(result, edir, cfg_video, should_stop=should_stop,
                           stage=stage, log=lambda m: log(f"[{title}] {m}"),
                           item=item, use_first=do_first):
                stopped = True
                items.append(item)
                break
            stage(_P_VIDEO[1],
                  f"{title}：生视频完成（新增 {item['videos']} 段）")

        if do_voice and cfg_voice is not None:
            if _run_voice(result, edir, cfg_voice, should_stop=should_stop,
                          stage=stage, log=lambda m: log(f"[{title}] {m}"),
                          item=item, cast=voice_cast):
                stopped = True
                items.append(item)
                break
            stage(_P_VOICE[1],
                  f"{title}：配音完成（新增 {item['voices']} 段）")

        item["ok"] = True
        ok_count += 1
        items.append(item)
        stage(1.0, f"{title}：完成")
        log(f"[批量] {title} 完成：{item['segments']} 段 / "
            f"图 {item['images']} / 首帧 {item['first']} / "
            f"视频 {item['videos']} / 配音 {item['voices']}"
            + (f" / 字幕 {item['srt_count']} 条" if item["srt"] else ""))

    if stopped:
        prog(min(99.0, (len(items) / total) * 100.0),
             f"批量已停止：完成 {ok_count} 集，失败 {failed} 集")
    else:
        prog(100.0, f"批量完成：成功 {ok_count} 集，失败 {failed} 集")
    log(f"[批量] 结束：成功 {ok_count} / 失败 {failed} / 停止 {int(stopped)}；"
        f"输出目录 {root}")
    flush_manifest(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    return {"root": str(root), "total": len(episodes), "done": len(items),
            "ok": ok_count, "failed": failed, "stopped": stopped,
            "items": items}
