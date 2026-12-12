# -*- coding: utf-8 -*-
"""四标签工作区（workspace）包。

对外只暴露 WorkspaceTabBar / WorkspaceTabs（见 tab_shell.py）。
这一层是「内容区展示壳」：不进 PAGES / NAV_GROUPS / gen_pages 生成块，
注册表仍是页面类、图标、别名、教程、hiddenimports 的唯一真相源。
"""
