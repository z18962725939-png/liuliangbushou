# -*- coding: utf-8 -*-
"""v3 页面头（hero）：大标题 + 一行说明。

概念稿里每一页顶部都是「21px 标题 + 11.5px 灰说明」，说明那句话回答的是
「这页替我干什么」。原来 20 个页面只有冷冰冰一个标题，客户进页得先读一遍
表单才知道这页能做什么 —— 这里把说明补上，页面自己不用改布局。

为什么做成组件而不是给每个页面加一行 QLabel：
  · 20 个页面各写一遍字号/颜色，迟早有一页漏掉深色主题；
  · 标题必须继续是 objectName="H1" 的 QLabel（主题 QSS、字距、门禁都认它），
    包一层之后这些规则照旧生效，只是多了一行说明。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

# 每页一句话：说清「这页替我干什么」，不重复标题里的词。
# 工作台自己有一段会随授权/额度变化的说明（greeting），不在这里覆盖。
PAGE_SUBTITLE = {
    "选题挖掘": "找低粉高赞的爆款，今天发什么看它",
    "关键词抓取": "一个词，把这个赛道数据最好的视频抓全",
    "短视频文案仿写": "粘链接扒文案，按体裁仿写成能拍的分镜",
    "视频下载": "批量下载无水印视频，留着做素材",
    "视频号解析": "粘视频号链接，一键出作者和直链",
    "短剧解析": "拉片拆镜头，看爆款怎么起承转合",
    "短剧成片": "剧本出分镜与英文提示词，素材自动剪成竖屏成片",
    "公众号运营": "搜公众号、拉历史文章，查阅读点赞和选题",
    "小红书笔记": "搜笔记、读全文正文，导出 Markdown 做选题",
    "竞品账号体检（抖音）": "看同行最近在发什么、哪条跑起来了",
    "评论区截流": "挖同行评论区里正在问怎么买的人",
    "复盘监控": "盯账号粉丝曲线，涨跌一眼看见",
    "数据趋势": "本地历史曲线，看趋势不看单点",
    "直播监控": "挂机录直播，断流自动重连",
    "AI 可见度监测（GEO）": "看品牌在 AI 搜索里被提到几次、排第几",
    "运营周报": "把这周的数据整理成能直接发的周报",
    "音视频转文本": "口播转文字，剪辑对轴更快",
    "微信聊天整理": "合并转发一键归档成可检索的笔记",
    "设置": "登录、保存位置、解析引擎与更新都在这里",
}


def page_subtitle(title: str) -> str:
    """按标题取一句话说明；没有登记的页面不显示说明（不硬编一句空话）。"""
    return PAGE_SUBTITLE.get(str(title), "")


class PageHeader(QWidget):
    """页面 hero：H1 + 说明，右侧留一个动作位。

    ★ 2026-12-01：右侧动作位是给「使用提示」这类页级入口用的。原来每页在
      页头下面再压一条整行引导条（图标 + 长摘要 + 详细步骤 + ✕），一页就有了
      两行页头 —— 设计稿只有一行：标题 + 说明 + 底部细线，动作在右边。
    """

    def __init__(self, title: str, sub: str = "", parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(3)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(3)
        self.title_lab = QLabel(title, self)
        self.title_lab.setObjectName("H1")
        self.sub_lab = QLabel(sub or "", self)
        self.sub_lab.setObjectName("Caption")
        self.sub_lab.setWordWrap(True)
        self.sub_lab.setVisible(bool(sub))
        col.addWidget(self.title_lab)
        col.addWidget(self.sub_lab)
        row.addLayout(col, 1)

        self._actions = QHBoxLayout()
        self._actions.setContentsMargins(0, 0, 0, 0)
        self._actions.setSpacing(8)
        row.addLayout(self._actions, 0)
        outer.addLayout(row)

        # ★ 2026-11-30：设计稿的顶栏是一条「标题 + 说明 + 底部细线」。
        #   普通 QWidget 的 QSS 边框不会自己画，所以放一条 1px 的 HSep。
        from PySide6.QtWidgets import QFrame
        outer.addSpacing(10)
        self._line = QFrame(self)
        self._line.setObjectName("HSep")
        self._line.setFixedHeight(1)
        outer.addWidget(self._line)

    def add_action(self, widget):
        """在页头右侧挂一个入口（如「使用提示」），返回该控件。"""
        if widget is not None:
            self._actions.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        return widget

    def set_sub(self, text: str) -> None:
        self.sub_lab.setText(str(text))
        self.sub_lab.setVisible(bool(text))