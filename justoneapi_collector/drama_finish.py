"""S14 成片桥接：把一集的分镜视频 + 配音拼成整集，登记进 DramaClip。

做两件事：
1. 用随包 ffmpeg 把 `分镜视频/第NN段.mp4` 按顺序拼成一条整集 mp4；
   有 `配音/第NN段.mp3` 的段落把配音贴上去，没有的补等长静音，
   保证每条片段都有音轨，拼接不会因为音轨缺失失败。
2. 把整集 mp4 放进一个临时素材目录，调用剪辑服务的
   project.create + project.scan_episodes，剧集就出现在「剧集与分集」里。

★ 为什么不做字幕烧录：项目约定字幕先出 SRT，烧录是可选动作。
  剪辑服务会按整集音轨重新转写并生成字幕流，配音是干净 TTS，转写结果
  通常就是台词原文。需要硬字幕时再在剪辑里选字幕预设，不在这里写死。
★ 为什么每个片段先补静音再拼：有的段有配音、有的没有，直接 concat 会
  因为「音轨数不一致」失败；先把每段规整成 h264+aac，再 -c copy 拼接，
  速度和稳定性都最好。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import drama_bundle
from . import drama_script as dsc

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


# ── ffmpeg 定位 ───────────────────────────────────────────────────────

def _candidates(name: str) -> list[Path]:
    root = Path(__file__).resolve().parents[1]
    return [
        root / "assets" / "ffmpeg" / name,
        Path(drama_bundle.resources_dir()) / "ffmpeg" / name,
    ]


def _find(name: str) -> str:
    for p in _candidates(name):
        if p.is_file():
            return str(p)
    found = shutil.which(name)
    return found or ""


def ffmpeg_exe() -> str:
    return _find("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")


def ffprobe_exe() -> str:
    return _find("ffprobe.exe" if sys.platform == "win32" else "ffprobe")


def _run(cmd: list[str], timeout: float = 900.0) -> tuple[bool, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout,
                           creationflags=_CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return False, "ffmpeg 超时"
    except Exception as exc:                               # noqa: BLE001
        return False, f"ffmpeg 启动失败：{exc}"
    if r.returncode == 0:
        return True, ""
    detail = (r.stderr or b"").decode("utf-8", "replace").strip()
    return False, (detail[-400:] or f"ffmpeg 退出码 {r.returncode}")


def probe_duration(path: Path) -> float:
    probe = ffprobe_exe()
    if not probe:
        return 0.0
    try:
        r = subprocess.run(
            [probe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, timeout=60, creationflags=_CREATE_NO_WINDOW)
        if r.returncode == 0:
            return float((r.stdout or b"0").decode("utf-8", "replace").strip())
    except Exception:                                      # noqa: BLE001
        pass
    return 0.0


def _index_of(path: Path) -> int:
    m = re.search(r"(\d+)", path.stem)
    return int(m.group(1)) if m else 0


def _sorted_media(folder: Path, suffix: str) -> list[Path]:
    if not folder.is_dir():
        return []
    files = [p for p in folder.iterdir()
             if p.is_file() and p.suffix.lower() == suffix]
    return sorted(files, key=_index_of)


def segment_videos(ep_dir: str | Path | None = None) -> list[Path]:
    d = Path(ep_dir) if ep_dir else dsc.output_dir()
    return _sorted_media(d / "分镜视频", ".mp4")


def segment_voices(ep_dir: str | Path | None = None) -> list[Path]:
    d = Path(ep_dir) if ep_dir else dsc.output_dir()
    return _sorted_media(d / "配音", ".mp3")


# ── 片段规整 / 拼接 ──────────────────────────────────────────────────

def _normalize(clip: Path, voice: Path | None, out: Path,
               log) -> tuple[bool, str]:
    ff = ffmpeg_exe()
    dur = probe_duration(clip)
    if voice is not None:
        afilter = f"[1:a]apad=whole_dur={dur:.3f}[a]" if dur > 0.2 else "[1:a]apad[a]"
        cmd = [ff, "-y", "-v", "error", "-i", str(clip), "-i", str(voice),
               "-filter_complex", afilter, "-map", "0:v:0", "-map", "[a]",
               "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
               "-shortest", "-movflags", "+faststart", str(out)]
    else:
        cmd = [ff, "-y", "-v", "error", "-i", str(clip), "-f", "lavfi",
               "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
               "-map", "0:v:0", "-map", "1:a:0",
               "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
               "-shortest", "-movflags", "+faststart", str(out)]
    ok, msg = _run(cmd)
    if ok:
        return True, ""
    log(f"第{_index_of(clip)}段直接封装失败，改为重编码重试")
    # 源片段编码不统一时 -c:v copy 会失败，退回重编码（慢一点但一定能拼）
    fallback = [c for c in cmd]
    i = fallback.index("-c:v")
    fallback[i + 1:i + 2] = ["libx264", "-preset", "veryfast", "-crf", "20",
                             "-pix_fmt", "yuv420p"]
    ok2, msg2 = _run(fallback)
    return ok2, "" if ok2 else (msg2 or msg)


def _concat(parts: list[Path], out: Path, log) -> tuple[bool, str]:
    ff = ffmpeg_exe()
    list_file = out.parent / f".concat_{int(time.time() * 1000)}.txt"
    lines = []
    for p in parts:
        p2 = str(p).replace("\\", "/").replace("'", "'\\''")
        lines.append(f"file '{p2}'")
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        cmd = [ff, "-y", "-v", "error", "-f", "concat", "-safe", "0",
               "-i", str(list_file), "-c", "copy",
               "-movflags", "+faststart", str(out)]
        ok, msg = _run(cmd)
        if ok:
            return True, ""
        log("直接拼接失败，改为统一重编码后拼接")
        cmd = [ff, "-y", "-v", "error", "-f", "concat", "-safe", "0",
               "-i", str(list_file), "-c:v", "libx264", "-preset", "veryfast",
               "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac",
               "-b:a", "128k", "-movflags", "+faststart", str(out)]
        ok2, msg2 = _run(cmd)
        return ok2, "" if ok2 else (msg2 or msg)
    finally:
        try:
            list_file.unlink(missing_ok=True)
        except OSError:
            pass


def build_episode(ep_dir: str | Path, out_path: str | Path,
                  on_log=None) -> tuple[bool, str, dict]:
    """把一集的分镜视频拼成整集 mp4，返回 (ok, 原因, 统计)。"""
    log = on_log or (lambda _m: None)
    src = Path(ep_dir)
    videos = segment_videos(src)
    if not videos:
        return False, "还没生成分镜视频，先把「生成分镜视频」跑完", {}
    if not ffmpeg_exe():
        return False, "找不到 ffmpeg：剪辑组件里应自带，或把它放进 PATH", {}

    voices = {_index_of(p): p for p in segment_voices(src)}
    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".parts_{int(time.time() * 1000)}"
    tmp.mkdir(parents=True, exist_ok=True)
    parts: list[Path] = []
    try:
        total = len(videos)
        for i, clip in enumerate(videos, 1):
            voice = voices.get(_index_of(clip))
            log(f"正在规整第{i}/{total}段"
                + ("（带配音）" if voice else "（补静音）"))
            part = tmp / f"part_{i:03d}.mp4"
            ok, msg = _normalize(clip, voice, part, log)
            if not ok:
                return False, f"第{_index_of(clip)}段处理失败：{msg}", {}
            parts.append(part)
        log(f"正在拼接整集（{len(parts)} 段）…")
        ok, msg = _concat(parts, dest, log)
        if not ok:
            return False, f"拼接失败：{msg}", {}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    duration = probe_duration(dest)
    if dest.is_file() and dest.stat().st_size <= 0:
        return False, "合成出来的文件是空的", {}
    log(f"合成完成：{len(parts)} 段 / {duration:.1f} 秒 / {dest}")
    return True, f"合成完成：{len(parts)} 段，{duration:.1f} 秒", {
        "parts": len(parts), "duration": duration,
        "voices": len(voices), "path": str(dest),
    }


# ── 登记到剪辑服务 ────────────────────────────────────────────────────

def new_staging_dir(project_name: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe = re.sub(r'[\\/:*?"<>|\s]+', "_", project_name or "AI短剧").strip("_")
    d = dsc.output_dir() / "成片导入" / f"{safe[:24] or 'AI短剧'}_{stamp}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def import_to_dramaclip(bridge, staging: str | Path, project_name: str,
                        files: list[tuple[int, str | Path]]) -> dict:
    """把已经放好的整集 mp4 登记成 DramaClip 项目；返回项目与集列表。"""
    dest = Path(staging)
    dest.mkdir(parents=True, exist_ok=True)
    for no, src in files:
        target = dest / f"第{int(no):02d}集.mp4"
        p = Path(src)
        if p.resolve() != target.resolve():
            shutil.copy2(p, target)
    project = bridge.call("project.create", {
        "name": str(project_name)[:60],
        "source_path": str(dest),
    }, timeout=60)
    pid = project.get("id") if isinstance(project, dict) else project
    episodes = bridge.call("project.scan_episodes", {"project_id": pid},
                           timeout=900)
    return {"project": project, "project_id": pid,
            "episodes": episodes or [], "staging": str(dest)}

