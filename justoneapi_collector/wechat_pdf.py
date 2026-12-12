# -*- coding: utf-8 -*-
"""公众号文章 → PDF（2026-12-06）。

★ 为什么用浏览器打印，而不是自己把 HTML 转 PDF
  公众号正文是微信自家的排版：内联样式、相对宽度、图片懒加载、SVG 分隔线。
  用 WeasyPrint / reportlab 这类库还原，图片和间距几乎一定走形，客户拿到的是
  「能看但不像原文」的东西。Edge / Chrome 本身就是公众号排版的渲染器，
  用它的 --print-to-pdf 打出来最接近手机/浏览器里看到的原文。

★ 为什么起独立进程、独立 user-data-dir
  客户机器上大概率已经开着 Chrome/Edge。复用默认配置目录会抢锁、可能把打印
  请求丢给正在运行的实例然后静默失败；独立临时目录可以保证「一次一个进程、
  打完就退」，也顺手避开登录态带来的个性化差异。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

_BAD_CHARS = re.compile(r'[\\/:*?"<>|\n\r\t]+')


def browser_exe() -> str:
    """找一个可以用来打印 PDF 的 Chromium 内核浏览器；找不到返回空串。"""
    try:
        from .browser_login import find_browser
        found = find_browser()
        if found:
            return found[0]
    except Exception:                                   # noqa: BLE001
        pass
    for name in ("msedge.exe", "chrome.exe"):
        p = shutil.which(name)
        if p:
            return p
    return ""


def safe_stem(text: str, max_len: int = 60) -> str:
    """文件名安全化：去掉 Windows 非法字符，压掉多余空白。"""
    s = _BAD_CHARS.sub("_", str(text or "")).strip(" ._")
    s = " ".join(s.split())
    return (s[:max_len] or "未命名文章")


def url_to_pdf(url: str, out_path, timeout: int = 120) -> Path:
    """把一个网页打印成 PDF；失败抛 RuntimeError（带可读原因）。"""
    exe = browser_exe()
    if not exe:
        raise RuntimeError("没找到 Edge 或 Chrome，无法打印 PDF")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    profile = Path(tempfile.mkdtemp(prefix="tc_pdf_"))
    cmd = [
        exe,
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        "--no-pdf-header-footer",
        "--print-to-pdf-no-header",
        f"--user-data-dir={profile}",
        # 公众号正文里的图片是异步加载的，给一段虚拟时间让它们落地再打印
        "--virtual-time-budget=8000",
        f"--print-to-pdf={out}",
        str(url),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"打印超时（>{timeout} 秒），链接可能打不开")
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    if not out.exists() or out.stat().st_size < 1024:
        tail = (proc.stderr or b"").decode("utf-8", "ignore")[-300:]
        raise RuntimeError(f"浏览器没有产出 PDF{('：' + tail) if tail else ''}")
    return out


def batch_urls_to_pdf(items, out_dir, on_progress=None, should_stop=None,
                      timeout: int = 120) -> dict:
    """批量打印。items: [(标题, 链接), ...]；返回 {ok, fail, files, errors}。

    ★ 单篇失败不中断整批 —— 客户一次导 40 篇，不能因为第 3 篇删了正文就全废。
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ok, fail, files, errors = 0, 0, [], []
    total = max(1, len(items))
    for i, (title, url) in enumerate(items, 1):
        if should_stop is not None and should_stop():
            errors.append("已手动停止")
            break
        if on_progress is not None:
            on_progress((i - 1) * 100.0 / total, f"正在打印 {i}/{len(items)}：{title}")
        stem = safe_stem(title)
        target = out / f"{stem}.pdf"
        n = 2
        while target.exists():                      # 同名不覆盖，加序号
            target = out / f"{stem}({n}).pdf"
            n += 1
        try:
            files.append(url_to_pdf(url, target, timeout=timeout))
            ok += 1
        except Exception as exc:                    # noqa: BLE001
            fail += 1
            errors.append(f"{title}：{exc}")
        # 连续起进程容易触发风控，间隔一下，也顺便让磁盘落盘
        if i < len(items):
            time.sleep(0.8)
    if on_progress is not None:
        on_progress(100, f"完成：成功 {ok} 篇，失败 {fail} 篇")
    return {"ok": ok, "fail": fail, "files": files, "errors": errors}
