"""S12 配音与字幕：OpenAI 兼容中转的 /audio/speech + 本地 SRT 字幕。

只做两件事：
1. 把每段分镜的台词合成一条 mp3，存成 `配音/第NN段.mp3`；
2. 按配音真实时长（没有配音时按段落时长）分摊时间轴，导出 `字幕.srt`。

★ 为什么字幕不烧进视频：烧录要 ffmpeg 重编码，整套剪辑组件 590MB，
  而大部分客户只是要一份能拖进剪映的字幕文件。先给 SRT，需要烧录再走
  剪辑链路，不让「只是想配个音」的客户先下 590MB。
★ 为什么按段合成：一段失败只影响这一段，重跑也只重跑这一段，跟 S08/S10
  的行为保持一致。
"""
from __future__ import annotations

import json
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

KEY_BASE = "drama_voice_base_url"
KEY_MODEL = "drama_voice_model"
KEY_KEY = "drama_voice_key"
KEY_VOICE = "drama_voice_voice"
KEY_SPEED = "drama_voice_speed"
CAST_KEY = "drama_voice_cast"

DEFAULT_MODEL = "tts-1"
DEFAULT_VOICE = "alloy"
DEFAULT_SPEED = 1.0

MODELS = ("tts-1", "tts-1-hd", "gpt-4o-mini-tts")
VOICES = (
    ("alloy · 中性", "alloy"),
    ("echo · 男声", "echo"),
    ("fable · 叙述", "fable"),
    ("onyx · 低沉男声", "onyx"),
    ("nova · 女声", "nova"),
    ("shimmer · 明亮女声", "shimmer"),
)
SPEEDS = (
    ("0.8 倍", 0.8),
    ("0.9 倍", 0.9),
    ("1.0 倍", 1.0),
    ("1.1 倍", 1.1),
    ("1.2 倍", 1.2),
)


@dataclass
class VoiceConfig:
    base_url: str = ""
    model: str = DEFAULT_MODEL
    api_key: str = ""
    voice: str = DEFAULT_VOICE
    speed: float = DEFAULT_SPEED
    timeout: float = 120.0


def config_from_settings(settings: dict | None) -> VoiceConfig:
    s = settings or {}
    try:
        speed = float(s.get(KEY_SPEED) or DEFAULT_SPEED)
    except (TypeError, ValueError):
        speed = DEFAULT_SPEED
    if not 0.5 <= speed <= 2.0:
        speed = DEFAULT_SPEED
    return VoiceConfig(
        base_url=str(s.get(KEY_BASE) or "").strip(),
        model=str(s.get(KEY_MODEL) or "").strip() or DEFAULT_MODEL,
        api_key=str(s.get(KEY_KEY) or "").strip(),
        voice=str(s.get(KEY_VOICE) or "").strip() or DEFAULT_VOICE,
        speed=speed,
    )


def engine_problem(cfg: VoiceConfig) -> str:
    if not cfg.base_url:
        return ("还没填配音接口地址。\n\n"
                "在左栏「配音（中转）」里填中转给的地址，例如 "
                "https://api.xxx.com/v1")
    if not cfg.model:
        return ("还没填配音模型名。\n\n"
                "填中转文档里 model 那一栏的值，例如 tts-1 / gpt-4o-mini-tts")
    if not cfg.api_key:
        from .geo_monitor import is_local_url
        if not is_local_url(cfg.base_url):
            return "还没填配音接口 Key。中转的 Key 一般跟文本 Key 不是同一条。"
    return ""


def speech_urls(base: str) -> list[str]:
    """把用户填的地址拼成 /audio/speech，根 / /v1 / 整条地址三种都认。"""
    base = (base or "").strip().rstrip("/")
    if not base:
        return []
    if base.lower().endswith("/audio/speech"):
        return [base]
    urls = [base + "/audio/speech"]
    if not re.search(r"/v\d+$", base, flags=re.I):
        urls.append(base + "/v1/audio/speech")
    return urls


def _root() -> Path:
    from . import drama_script
    return drama_script.output_dir()


def output_dir() -> Path:
    d = _root() / "配音"
    d.mkdir(parents=True, exist_ok=True)
    return d


def segment_audio_path(index: int) -> Path:
    return output_dir() / f"第{int(index):02d}段.mp3"


def subtitle_path() -> Path:
    return _root() / "字幕.srt"


def segment_text(card) -> str:
    """一段分镜里所有台词拼成待合成文本；没有台词返回空串。"""
    lines: list[str] = []
    for line in getattr(card, "dialogue", None) or []:
        text = str(getattr(line, "text", "") or "").strip()
        if text:
            lines.append(text)
    return "\n".join(lines)


# ── 角色音色 ──────────────────────────────────────────────────────────

def cast_from_settings(settings: dict | None) -> dict[str, dict]:
    """读角色音色表：{角色: {voice, speed}}；坏数据直接忽略。"""
    raw = (settings or {}).get(CAST_KEY)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:                                  # noqa: BLE001
            raw = None
    if not isinstance(raw, dict):
        return {}
    clean: dict[str, dict] = {}
    for name, item in raw.items():
        name = str(name or "").strip()
        if not name or not isinstance(item, dict):
            continue
        voice = str(item.get("voice") or "").strip()
        if not voice:
            continue
        try:
            speed = float(item.get("speed") or DEFAULT_SPEED)
        except (TypeError, ValueError):
            speed = DEFAULT_SPEED
        clean[name] = {"voice": voice,
                       "speed": max(0.5, min(2.0, speed))}
    return clean


def result_speakers(result) -> list[str]:
    """按出场顺序列出所有说话人（去重、跳过空名字）。"""
    seen: list[str] = []
    for card in getattr(result, "segments", None) or []:
        for line in getattr(card, "dialogue", None) or []:
            name = str(getattr(line, "speaker", "") or "").strip()
            if name and name not in seen:
                seen.append(name)
    return seen


def dialogue_lines(card) -> list[tuple[str, str]]:
    """一段分镜里的 (说话人, 台词)，跳过空台词。"""
    out: list[tuple[str, str]] = []
    for line in getattr(card, "dialogue", None) or []:
        text = str(getattr(line, "text", "") or "").strip()
        if text:
            out.append((str(getattr(line, "speaker", "") or "").strip(), text))
    return out


def voice_for(cfg: VoiceConfig, cast: dict[str, dict], speaker: str) -> VoiceConfig:
    """取这个角色的音色；没分配就沿用面板里的默认值。"""
    item = (cast or {}).get(str(speaker or "").strip())
    if not item:
        return cfg
    return VoiceConfig(base_url=cfg.base_url, model=cfg.model,
                       api_key=cfg.api_key,
                       voice=str(item.get("voice") or cfg.voice),
                       speed=float(item.get("speed") or cfg.speed),
                       timeout=cfg.timeout)


def voice_meta_path(index: int, voice_dir: str | Path | None = None) -> Path:
    base = Path(voice_dir) if voice_dir else output_dir()
    return base / f"第{int(index):02d}段.json"


def read_voice_meta(index: int,
                    voice_dir: str | Path | None = None) -> dict | None:
    try:
        return json.loads(voice_meta_path(index, voice_dir)
                          .read_text(encoding="utf-8"))
    except Exception:                                      # noqa: BLE001
        return None


def write_voice_meta(index: int, meta: dict,
                     voice_dir: str | Path | None = None) -> None:
    try:
        voice_meta_path(index, voice_dir).write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def clear_voice_meta(index: int,
                     voice_dir: str | Path | None = None) -> None:
    try:
        voice_meta_path(index, voice_dir).unlink(missing_ok=True)
    except OSError:
        pass


def _concat_mp3(parts: list[Path], out: Path) -> tuple[bool, str]:
    """把逐句配音按顺序拼成一段 mp3（重编码，避免采样率不一致）。"""
    try:
        from .drama_finish import ffmpeg_exe
        ff = ffmpeg_exe()
    except Exception:                                      # noqa: BLE001
        ff = ""
    if not ff:
        return False, "多角色配音需要 ffmpeg：先装剪辑组件，或把 ffmpeg 放进 PATH"
    inputs: list[str] = []
    for p in parts:
        inputs += ["-i", str(p)]
    n = len(parts)
    chain = "".join(f"[{i}:a]" for i in range(n)) + \
        f"concat=n={n}:v=0:a=1[out]"
    cmd = [ff, "-y", "-v", "error", *inputs, "-filter_complex", chain,
           "-map", "[out]", "-c:a", "libmp3lame", "-q:a", "4", str(out)]
    try:
        r = subprocess.run(
            cmd, capture_output=True, timeout=300,
            creationflags=0x08000000 if sys.platform == "win32" else 0)
    except Exception as exc:                               # noqa: BLE001
        return False, f"多角色配音拼接失败：{exc}"
    if r.returncode != 0:
        detail = (r.stderr or b"").decode("utf-8", "replace").strip()
        return False, f"多角色配音拼接失败：{detail[-200:] or r.returncode}"
    return True, ""


def synthesize_segment(lines: list[tuple[str, str]], cfg: VoiceConfig,
                       cast: dict[str, dict]) -> tuple[bool, str, bytes, dict]:
    """合成一段：没配角色音色就整段一次合成；配了就逐句合成再拼。

    返回 (ok, 原因, mp3 字节, 逐句时间表)。时间表会写成旁车 JSON，
    供字幕按每句真实时长排版。
    """
    if not cast:
        text = "\n".join(t for _s, t in lines)
        ok, msg, data = synthesize(text, cfg)
        return ok, msg, data, {}
    if not lines:
        return False, "这一段没有台词", b"", {}
    work = Path(tempfile.mkdtemp(prefix="tts_lines_"))
    try:
        parts: list[Path] = []
        meta_lines: list[dict] = []
        cursor = 0.0
        for i, (speaker, text) in enumerate(lines, 1):
            line_cfg = voice_for(cfg, cast, speaker)
            ok, msg, data = synthesize(text, line_cfg)
            if not ok:
                return False, f"{speaker or '旁白'}：{msg}", b"", {}
            part = work / f"line_{i:02d}.mp3"
            try:
                part.write_bytes(data)
            except OSError as exc:
                return False, f"写临时配音失败：{exc}", b"", {}
            dur = _audio_seconds_path(part)
            parts.append(part)
            meta_lines.append({"speaker": speaker, "text": text,
                               "start": round(cursor, 3),
                               "duration": round(dur, 3)})
            cursor += dur
        if len(parts) == 1:
            data = parts[0].read_bytes()
        else:
            merged = work / "segment.mp3"
            ok, msg = _concat_mp3(parts, merged)
            if not ok:
                return False, msg, b"", {}
            data = merged.read_bytes()
        return True, "ok", data, {"lines": meta_lines,
                                  "total": round(cursor, 3)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ── HTTP ──────────────────────────────────────────────────────────────

def synthesize(text: str, cfg: VoiceConfig) -> tuple[bool, str, bytes]:
    """调一次 /audio/speech，成功返回 (True, 'ok', mp3 字节)。"""
    problem = engine_problem(cfg)
    if problem:
        return False, problem, b""
    body = {
        "model": cfg.model,
        "input": text,
        "voice": cfg.voice,
        "speed": cfg.speed,
        "response_format": "mp3",
    }
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    ctx = ssl.create_default_context()
    last = ""
    for url in speech_urls(cfg.base_url):
        req = urllib.request.Request(
            url, data=payload, method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {cfg.api_key}",
                "Accept": "audio/mpeg, application/octet-stream",
            })
        try:
            with urllib.request.urlopen(req, timeout=cfg.timeout,
                                        context=ctx) as r:
                data = r.read()
                ctype = str(r.headers.get("Content-Type") or "").lower()
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", errors="replace")[:200]
            except Exception:                              # noqa: BLE001
                detail = ""
            if e.code == 401:
                return False, "接口 Key 无效或已失效（401）", b""
            if e.code == 402:
                return False, "账户余额不足，请充值（402）", b""
            if e.code == 403:
                from .geo_monitor import insufficient_quota
                if insufficient_quota(detail):
                    return False, "账户余额不足，请充值（403）", b""
                return False, f"接口返回 403：{detail or e.reason}", b""
            if e.code == 429:
                return False, "调用太频繁被限流（429），稍后再试", b""
            last = f"接口返回 {e.code}：{detail or e.reason}"
            if e.code == 404:
                continue
            return False, last, b""
        except urllib.error.URLError as e:
            return False, f"连不上接口：{e.reason}（检查网络 / 代理 / Key）", b""
        except Exception as exc:                           # noqa: BLE001
            return False, f"请求异常：{exc}", b""

        if "json" in ctype or "html" in ctype:
            text_head = data[:200].decode("utf-8", errors="replace")
            return False, f"接口返回的不是音频：{text_head}", b""
        if not data:
            return False, "接口返回的音频是空的", b""
        if data[:1] in (b"{", b"<"):
            text_head = data[:200].decode("utf-8", errors="replace")
            return False, f"接口返回的不是音频：{text_head}", b""
        return True, "ok", data
    return False, last or "配音失败", b""


def write_audio(data: bytes, path: Path) -> tuple[bool, str]:
    if not data:
        return False, "音频是空的"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_bytes(data)
    except OSError as exc:
        return False, f"写不进文件：{exc}"
    return True, str(path)


# ── SRT 字幕 ──────────────────────────────────────────────────────────

def _srt_time(seconds: float) -> str:
    ms = int(round(max(0.0, float(seconds or 0)) * 1000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _chars(text: str) -> int:
    return len(re.sub(r"\s+", "", str(text or "")))


def _audio_seconds_path(path: Path) -> float:
    if not path.is_file():
        return 0.0
    try:
        from .drama_finish import probe_duration
        return max(0.0, float(probe_duration(path) or 0.0))
    except Exception:                                      # noqa: BLE001
        return 0.0


def _audio_seconds(index: int,
                   voice_dir: str | Path | None = None) -> float:
    """读这一段的配音真实时长；没有配音 / 没有 ffprobe 时返回 0。"""
    base = Path(voice_dir) if voice_dir else output_dir()
    return _audio_seconds_path(base / f"第{int(index):02d}段.mp3")


def build_srt(result, voice_dir: str | Path | None = None) -> str:
    """按配音真实时长（有配音）或段落时长（没配音）分摊时间轴。

    ★ 有 `配音/第NN段.mp3` 时以 mp3 的实际时长为准，不再按字数猜；
      但不会超过这一段的视频时长——成片里配音会被裁到段长。
    ★ 没配音的段退回按字数估算，只导字幕也能用。
    ★ 台词多、配音短时按比例压缩，保证每句都能分到时间，不漏行。
    """
    blocks: list[str] = []
    no = 0
    default_span = max(1, int(getattr(result, "segment_seconds", 10) or 10))
    for i, card in enumerate(getattr(result, "segments", None) or [], 1):
        lines = [str(getattr(d, "text", "") or "").strip()
                 for d in (getattr(card, "dialogue", None) or [])]
        lines = [x for x in lines if x]
        if not lines:
            continue
        index = int(getattr(card, "index", i) or i)
        start = float(getattr(card, "start", 0) or 0)
        end = float(getattr(card, "end", 0) or 0)
        if end <= start:
            end = start + default_span
        seg_span = end - start
        meta = read_voice_meta(index, voice_dir)
        meta_lines = meta.get("lines") if isinstance(meta, dict) else None
        if (isinstance(meta_lines, list) and meta_lines
                and [str(x.get("text") or "").strip() for x in meta_lines]
                == lines):
            durs = [max(0.0, float(x.get("duration") or 0))
                    for x in meta_lines]
            total_d = sum(durs)
            if total_d > 0:
                scale = min(1.0, seg_span / total_d)
                cursor = start
                for text, dur in zip(lines, durs):
                    stop = min(end, cursor + dur * scale)
                    if stop <= cursor:
                        continue
                    no += 1
                    blocks.append(
                        f"{no}\n{_srt_time(cursor)} --> {_srt_time(stop)}\n"
                        f"{text}\n")
                    cursor = stop
                continue
        audio = _audio_seconds(index, voice_dir)
        speech = min(audio, seg_span) if audio > 0 else seg_span
        if speech <= 0.05:
            speech = seg_span

        weights = [max(1, _chars(x)) for x in lines]
        total = float(sum(weights))
        cursor = start
        left = speech
        left_w = total
        count = len(lines)
        for j, (text, weight) in enumerate(zip(lines, weights)):
            if j == count - 1:
                span = left
            else:
                remain = count - j
                span = (left * weight / left_w) if left_w else left
                span = max(span, min(0.6, left / remain))
                span = min(span, max(0.05, left - 0.05 * (remain - 1)))
            span = max(0.05, span)
            stop = min(start + speech, cursor + span)
            if stop <= cursor:
                stop = min(start + speech, cursor + 0.05)
            if stop <= cursor:
                break
            no += 1
            blocks.append(f"{no}\n{_srt_time(cursor)} --> {_srt_time(stop)}\n"
                          f"{text}\n")
            cursor = stop
            left = max(0.0, start + speech - cursor)
            left_w = max(1.0, left_w - weight)
            if left <= 0.01:
                break
    return "\n".join(blocks)


def write_srt(result, path: str | Path | None = None) -> tuple[bool, str, int]:
    """把字幕写到 path（默认 `字幕.srt`），返回 (ok, 路径或原因, 条数)。"""
    target = Path(path) if path else subtitle_path()
    text = build_srt(result, target.parent / "配音")
    count = sum(1 for line in text.splitlines() if line.strip().isdigit())
    if not text.strip():
        return False, "这份分镜没有台词，导不出字幕", 0
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.write_text(text, encoding="utf-8")
    except OSError as exc:
        return False, f"写不进文件：{exc}", 0
    return True, str(target), count
