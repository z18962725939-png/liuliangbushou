# gui_qt/shell —— v3 外壳（P1）

独立组件层，不依赖 `main_window` / `page_registry` / `licensing`。
目的是先把"新外壳"做成可组装的零件，再决定怎么替换现有导航。

## 跑起来

```
D:\tcvenv\Scripts\python.exe gui_qt\shell\demo.py
set THEME=light && ... demo.py
set SHOT=D:\out.png && ... demo.py     # 离屏截图
```

## 组件

| 文件 | 内容 |
|---|---|
| `shell.py` | token（深/浅）、`build_qss()`、`TitleBar`、`Rail`、`Inspector`、`JobRow` |
| `demo.py` | 用 mock 数据组装一屏，验证壳的比例与配色 |

## 接进产品（下一步，需要单独一轮）

1. `main_window._build_ui()`：把左侧现有 `NAV_GROUPS` 控件替换为 `Rail`，信号接到现有 `switch_to(page_key)`；
2. 内容区：现有 `QStackedWidget` 原样放进 `main` 区域，不动页面类；
3. 右侧 `Inspector`：先挂"当前页上下文"，页面通过信号把 `(标题, 状态, 指标, 日志)` 推给它；
4. 主题：`theme.py` 读取 `tokens()` 生成 QSS，替换 `light.qss` / `dark.qss` 的加载入口；
5. 标题栏：先保留系统边框，`TitleBar` 作为内容区顶部条；无边框拖拽放 P2（涉及 Windows 命中测试）。

## 会牵动的门禁（必须同步）

- `_validate_page_registry.py`（32 项）：导航清单/图标/顺序的生成块；
- `_validate_free_nav.py`（28 项）：免费版三入口常驻；
- `_validate_ux.py`（47 项）：UX 期望；
- `_validate_window_sizing.py`（33 项）：最大宽 1040 的约束；
- `_validate_ui_copy.py`（25 项）：话术与诊断分支。

替换导航属于"动单一真相源"，建议先让 `gen_pages.py` 的标记块指向新的导航结构，再跑全量门禁。

## 已知限制

- Qt 没有 CSS 阴影/毛玻璃，层次靠 1px 线与亮度阶梯；
- 图标目前用文字，正式版换 SVG；
- 动效未接（`QPropertyAnimation` 放在 P2）。
