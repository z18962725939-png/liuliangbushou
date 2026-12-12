# -*- coding: utf-8 -*-
"""「未连接采集服务」诊断的离线自测。

★ 2026-12-04：授权 / 激活体系下线 —— 采集凭证随软件内置下发。
  诊断不再区分「试用 / 过期 / 未激活」，只剩两种真实原因：
    ① 安装包没带凭证（坏包，提示重装）；
    ② 凭证在、本机没把客户端建起来（网络 / 代理，提示排查网络）。
  任何情况下都不许再让客户「去设置粘贴授权码 / 点立即激活」——
  那个板块已经不存在了，照着做只会找不到入口。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from justoneapi_collector import branding, licensing      # noqa: E402
from gui_qt.pages._base import connection_diagnosis       # noqa: E402

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, cond: bool, extra: str = "") -> bool:
    (PASSED if cond else FAILED).append(name)
    print(f"  {'✔' if cond else '✘'} {name}" + (f"   [{extra}]" if extra else ""))
    return cond


_ORIG_STATUS = licensing.status


def _fake_status(**over) -> None:
    base = {"state": "licensed", "label": "", "licensed": True, "days_left": None,
            "customer": "", "expires_at": 0, "machine_id": "AAAA-BBBB-CCCC-DDDD",
            "features": [], "embedded_token": "", "tamper": 0, "trial_start": 0.0,
            "message": "", "daily_quota": -1, "plan": "不限量"}
    base.update(over)
    licensing.status = lambda *a, **k: dict(base)


def main() -> int:
    print("1) 凭证在、客户端没建起来（网络 / 代理）")
    _fake_status(embedded_token="tok-123456")
    title, detail = connection_diagnosis()
    check("标题点明采集服务未连接", "未连接" in title, title)
    check("给出可操作方向（网络 / 代理 / 重启）",
          "上网" in detail and "代理" in detail and "重启" in detail)
    check("★ 不再让客户去粘贴授权码 / 激活",
          "粘贴授权码" not in detail and "立即激活" not in detail
          and "授权与激活" not in detail)
    check("带上联系方式", (branding.APP_CONTACT or "") in detail or not branding.APP_CONTACT)

    print("2) 安装包没带采集凭证（坏包）")
    _fake_status(embedded_token="")
    title, detail = connection_diagnosis()
    check("标题点明凭证缺失", "凭证" in title, title)
    check("引导重新下载安装最新版本", "重新下载" in detail and "安装" in detail)
    check("不把责任推给客户", "授权码" not in detail and "激活" not in detail)

    print("3) 健壮性：授权模块异常时也不崩")
    licensing.status = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        title, detail = connection_diagnosis()
        check("异常时给出兜底文案", bool(title) and bool(detail), title)
    except Exception as e:                                   # noqa: BLE001
        check("异常时给出兜底文案", False, repr(e))
    licensing.status = _ORIG_STATUS

    print("\n" + "=" * 60)
    print(f"通过 {len(PASSED)} 项，失败 {len(FAILED)} 项")
    if FAILED:
        for f in FAILED:
            print("  ✗ " + f)
        return 1
    print("采集诊断自测全部通过 ✔")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
