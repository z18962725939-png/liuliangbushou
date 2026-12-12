from PySide6.QtWidgets import QApplication, QScrollArea               # noqa: E402

# ⚠️ 不要在这里 addApplicationFont 加载 msyh.ttc（2026-10-12 定位）：
#    Qt 6.11 + offscreen 平台下加载 .ttc 字体会**直接段错误**（进程 139 退出，
#    没有任何 traceback，try/except 也挡不住），表现为"探针脚本跑不出任何输出"。
#    系统已安装微软雅黑，QFont("Microsoft YaHei") 能正常取到，无需手动注册。

from gui_qt.pages._base import AppContext                             # noqa: E402
from gui_qt.theme import apply_theme                                  # noqa: E402
from gui_qt.main_window import NAV_GROUPS, _PAGE_CLASS                 # noqa: E402

# 页面清单从导航注册表派生：产品收敛 / 下线页面后这里不需要跟着改。
PAGES = [(name, _PAGE_CLASS[name]) for _g, items in NAV_GROUPS for name in items]
PAGES += [("直播监控", _PAGE_CLASS["直播监控"])]

# 常见窗口可用高度：768 笔记本约 690、默认 760、1080 屏约 980
WINDOW_H = [690, 760, 980]


def main() -> int:
    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei", 9))
