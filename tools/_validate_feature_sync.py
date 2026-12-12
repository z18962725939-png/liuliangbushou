"""功能位一致性自检（2026-10-12 立）。

【为什么要有这个脚本】
客户在发卡工具里发现「关键词抓取」没有勾选框。根因不是发卡工具漏同步 ——
发卡工具的勾选框是【遍历 licensing.FEATURES 自动生成】的（license_keygen.py），
真正的原因是「关键词抓取」「评论区截流」上线时忘了往 licensing.FEATURES 登记。

所以「新功能上线要记得同步发卡工具」这件事，机器能替人守住。检查四件事：
  1. 导航里每个页面（除设置），是否都登记了功能位
  2. 登记的功能位，是否都在 licensing.FEATURES 里（不在 → 发卡工具里看不到）
  3. 每个功能位是否都定了「老授权码兼容策略」（没定 → 补登记会误伤老客户）
  4. 独立付费模块（deny 策略）是否真有门禁（没门禁 → 假开关，收钱的功能谁都能用）

跑法：C:/Python310/python.exe tools/_validate_feature_sync.py
"""
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from justoneapi_collector import licensing                      # noqa: E402
from gui_qt import page_registry as registry                    # noqa: E402

# ---------------------------------------------------------------------------
# 导航页面 → (功能位, 页面模块文件名)
# ★ 新增页面必须在这里登记一行，否则本脚本会报「未登记的功能位」。
# ---------------------------------------------------------------------------
# >>> PAGE-REGISTRY BEGIN feature_sync >>>
PAGE_FEATURE: dict[str, tuple[str, str]] = {
    "文案仿写": ("script", "script_page"),
    "视频下载": ("download", "video_download_page"),
    "短剧成片": ("drama", "drama_page"),
    "评论区截流": ("comment", "comment_page"),
    "直播监控": ("live", "live_page"),
    "音视频转文本": ("transcribe", "transcribe_page"),
    "公众号运营": ("wechat_mp", "wechat_mp_page"),
}

PAGE_FEATURE_EXTRA: dict[str, str] = {
    "export": "各页面的「导出」按钮共用，无独立页面",
    "collect": "历史授权位：对应页面已下线，保留兼容已发授权码",
    "batch": "历史授权位：对应页面已下线，保留兼容已发授权码",
    "live": "历史授权位：对应页面已下线，保留兼容已发授权码",
    "transcribe": "历史授权位：对应页面已下线，保留兼容已发授权码",
    "report": "历史授权位：对应页面已下线，保留兼容已发授权码",
    "geo": "历史授权位：对应页面已下线，保留兼容已发授权码",
    "drama_parse": "历史授权位：对应页面已下线，保留兼容已发授权码",
    "wechat_chat": "历史授权位：对应页面已下线，保留兼容已发授权码",
    "xhs_notes": "历史授权位：对应页面已下线，保留兼容已发授权码",
    "analyze": "历史授权位：对应页面已下线，保留兼容已发授权码",
    "keyword": "历史授权位：对应页面已下线，保留兼容已发授权码",
}

NAV_NO_FEATURE: set[str] = {
    "工作台",
    "视频号解析",
    "短剧下载",
}
# >>> PAGE-REGISTRY END feature_sync <<<
PASSED: list[str] = []
FAILED: list[str] = []

def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASSED.append(name)
        print(f"  [OK]   {name}")
    else:
        FAILED.append(f"{name} :: {detail}")
        print(f"  [FAIL] {name} :: {detail}")

def nav_pages() -> list[str]:
    """从 main_window.py 里读出导航结构（用 AST，不启动界面）。"""
    src = (ROOT / "gui_qt" / "main_window.py").read_text(encoding="utf-8")
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "NAV_GROUPS":
                    groups = ast.literal_eval(node.value)
                    return [p for _g, items in groups for p in items]
    raise RuntimeError("没在 main_window.py 里找到 NAV_GROUPS")

print("1) 导航页面 ↔ 功能位登记")
pages = nav_pages()
check("导航结构读取成功", bool(pages), str(pages))

ui_pages = [p for p in pages if p != "设置" and p not in NAV_NO_FEATURE]
missing = [p for p in ui_pages if p not in PAGE_FEATURE]
check("导航里每个页面都登记了功能位", not missing,
      f"这些页面没登记：{missing}（新页面上线请补进本脚本 PAGE_FEATURE）")

# ★ 2026-11-30：「登记表里没有已下线的页面」的判据从「在不在完整版导航」
#   改成「在不在页面注册表」。原因：直播监控这类页面完整版已下线、
#   但免费版仍在卖（group=None、只有 free_group），它照样有页面类和功能位，
#   登记表里保留它是**对的**；真正该报的是注册表里已经不存在的页。
_registered = {p.name for p in registry.PAGES}
stale = [p for p in PAGE_FEATURE if p not in _registered]
check("登记表里没有已下线的页面", not stale,
      f"这些页面在页面注册表里已不存在：{stale}（跑 tools/gen_pages.py 同步）")

print()
print("2) 功能位 ↔ licensing.FEATURES（决定发卡工具能不能勾选）")
used = {feat for feat, _mod in PAGE_FEATURE.values()}
undeclared = sorted(f for f in used if f not in licensing.FEATURES)
check("用到的功能位都已在 licensing.FEATURES 注册", not undeclared,
      f"这些位没注册，发卡工具里不会出现勾选框：{undeclared}")

covered = set(used) | set(PAGE_FEATURE_EXTRA)
uncovered = sorted(set(licensing.FEATURES) - covered)
check("FEATURES 里每个位都有页面或被登记为例外", not uncovered,
      f"这些位没有对应页面：{uncovered}（若属跨页面能力，补进 PAGE_FEATURE_EXTRA）")

print()
print("3) 老授权码兼容策略（防止补登记把已售出的功能收回）")
base = set(getattr(licensing, "BASE_FEATURES", ()))
no_policy = sorted(k for k in licensing.FEATURES
                   if k not in base and k not in licensing.FEATURE_BACKFILL)
check("后来新增的功能位都定了 auto / deny 策略", not no_policy,
      f"这些位没定策略：{no_policy}（在 licensing.FEATURE_BACKFILL 里补，"
      "否则加门禁会把已发码的老客户挡在外面）")

bad_base = sorted(k for k in base if k not in licensing.FEATURES)
check("BASE_FEATURES 里的键都在 FEATURES 里", not bad_base, f"脏键：{bad_base}")

bad_policy = sorted(k for k, v in licensing.FEATURE_BACKFILL.items() if v not in ("auto", "deny"))
check("策略取值只有 auto / deny", not bad_policy, f"异常取值：{bad_policy}")

unknown_key = sorted(k for k in licensing.FEATURE_BACKFILL if k not in licensing.FEATURES)
check("策略表里没有脏键", not unknown_key, f"这些键不在 FEATURES 里：{unknown_key}")

print()
print("4) 独立付费模块必须有真门禁（否则是假开关）")
deny_keys = [k for k, v in licensing.FEATURE_BACKFILL.items() if v == "deny"]
check("存在独立付费模块时才有本项检查", True, str(deny_keys))
pages_dir = ROOT / "gui_qt" / "pages"
# ★ 2026-11-30 产品收敛：deny 位里「页面已下线」的那些（如 geo）在界面里
#   本来就不该再有落点 —— 它们只作为历史功能位留在 FEATURES 里兼容老码，
#   不是假开关。这类位跳过，其余 deny 位仍按「必须有 licensing.check」查。
_offline = set(registry.HISTORICAL_FEATURES)
for key in deny_keys:
    if key in _offline:
        print(f"  · 跳过「{key}」：对应页面已下线，界面里没有落点（历史授权位）")
        continue
    hits = []
    for py in pages_dir.glob("*.py"):
        if re.search(rf'licensing\.check\(\s*["\']{key}["\']', py.read_text(encoding="utf-8")):
            hits.append(py.name)
    check(f"功能位「{key}」在界面里有 licensing.check 门禁", bool(hits),
          "没有任何页面调用 licensing.check，等于这个位不生效（假开关）")

print()
print("5) 发卡工具确实是「自动跟随 FEATURES」")
keygen = (ROOT / "tools" / "license_keygen.py").read_text(encoding="utf-8")
check("发卡工具遍历 licensing.FEATURES 生成勾选框",
      bool(re.search(r"licensing\.FEATURES\.items\(\)", keygen)),
      "没找到遍历逻辑，说明勾选框被写死了，需要手工维护")
check("发卡工具未硬编码功能位清单",
      not re.search(r"数据采集.*批量采集.*视频下载", keygen),
      "发现硬编码的功能位文字，一旦写死就会漏同步")

print()
print("=" * 62)
print(f"通过 {len(PASSED)} 项，失败 {len(FAILED)} 项")
if FAILED:
    print("\n未通过明细：")
    for f in FAILED:
        print("  ✗", f)
    sys.exit(1)
print("全部通过：新功能位与发卡工具已同步。")
