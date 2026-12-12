"""设置页（PySide6）。

包含：内容偏好、抖音/小红书/快手/TikTok 扫码登录、保存设置、软件更新、本机解析引擎。

★ 2026-12-04：授权与激活 / 采集服务 / 反馈与日志 / 匿名故障摘要 四个板块已下线。
  采集凭证随软件下发，客户不需要再看机器码、也不需要粘贴授权码。
业务逻辑复用 justoneapi_collector 的 updater / browser_login 模块。
"""
import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout, QWidget)

from ._base import (StatusLine, TwoColumn, Worker, connect_guarded, form_row,
                    guide_banner, page_title, vertical_card)

import justoneapi_collector.branding as branding
import justoneapi_collector.updater as updater
import justoneapi_collector.browser_login as bl

# 扫码登录线程与 Cookie 键名规则已抽到 gui_qt/login_gate.py —— 启动时的
# 「强制登录门」与设置页共用同一套逻辑，避免两处实现漂移（2026-10-11）。
from gui_qt.login_gate import BrowserLoginWorker as _LoginWorker  # noqa: E402
from gui_qt.login_gate import cookie_key                          # noqa: E402
from gui_qt.widgets.kit import ChoiceFlow, Segmented                   # noqa: E402


class SettingsPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._login_threads = {}
        self._app_data_dir = branding.app_data_dir()
        self._build_ui()
        # 启动时把上次已保存的登录态回显出来（旧版只在登录成功那一刻显示，
        # 重启后就变回「未登录」，客户以为登录白做了）
        self._restore_saved_logins()

    def _build_ui(self):
        root = QVBoxLayout(self)
        # ★ 2026-12-01：对齐设计稿 .view 的留白（左右 28 / 上 22），卡间距 16。
        root.setContentsMargins(28, 22, 28, 28)
        root.setSpacing(16)
        # ★ 2026-12-01：页头一行到底 —— 标题/说明左侧，「使用提示」右上角。
        self._head = page_title("设置")
        self._head.add_action(guide_banner("设置", self))
        root.addWidget(self._head)

        # ★ 2026-10-27 改版：六张卡一次全铺开 = 2200+ px，客户要改一个"保存
        #   目录"得先滚过偏好问卷、接口参数、扫码登录、机器码、反馈表单。
        #   设置是"一次只为一件事而来"的地方，按组切开（苹果系统设置就是这套
        #   二级结构），选谁显示谁。
        #   ★ 免费版的档位另给一套：它没有"接口与性能 / 授权"这两回事，
        #     摆出来只会让客户以为"得先配点什么才能用"（这是真投诉）。
        #   ★ 2026-12-04：「授权与激活」档随授权体系一起下线。
        self._group_opts = (
            [("保存位置", "save"), ("平台登录", "login"),
             ("关于这个免费版", "about"), ("更新与解析", "system")]
            if branding.APP_IS_FREE else
            [("平台登录", "login"),
             ("保存设置", "api"), ("更新与解析", "system")])
        self.group_seg = Segmented(self._group_opts, "light", self)
        self.group_seg.changed.connect(self._sync_group)
        grow = QHBoxLayout()
        grow.setContentsMargins(0, 0, 0, 0)
        grow.addWidget(self.group_seg)
        grow.addStretch()
        # 设计稿没有档位切换条：设置页就是一条分组卡片流。
        self.group_seg.setVisible(False)
        root.addLayout(grow)

        # ★ 容器一律全建、跟版本无关：免费版的档位里没有「内容偏好 / 接口」，
        #   但卡片照样要塞进某个容器。按版本裁 traced 的话一走岔就是
        #   KeyError('pref') —— 而 Qt 槽里的异常打包后是静默的，客户看到的
        #   只是"设置页是空的"。多建两个空容器的成本可以忽略。
        self._views, self._lays = {}, {}
        for key in ("pref", "save", "login", "api", "about", "system"):
            w = QWidget(self)
            lay = QVBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(14)
            w.setVisible(False)          # 由 _sync_group 打开第一档
            self._views[key] = w
            self._lays[key] = lay
        # ★ 2026-11-30：设计稿的设置页是「两列卡片栅格」——左边一张、右边一张，
        #   底部的更新/反馈/解析引擎横跨整行。原来是六张全宽卡竖着叠（每张都
        #   只有半行有内容，右半边全是空气），客户才说「跟旧版一模一样」。
        #   窄窗口自动叠成单列（TwoColumn），避免横向滚动条。
        #   免费版与付费版各有一套档位，同一格位会放两张卡 —— 只一张可见。
        # ★ 2026-12-04：「授权与激活」卡下线后重排 —— 左上「内容偏好」，
        #   右上「平台登录」；第二行左「保存设置」、右「软件更新 + 本机解析引擎」。
        #   免费版同一格位换「关于这个免费版」/「下载与保存」。
        grid_host = TwoColumn([
            (self._views["about"], 0, 0, 1), (self._views["login"], 0, 0, 1),
            (self._views["save"], 1, 0, 1), (self._views["api"], 1, 0, 1),
            (self._views["system"], 1, 1, 1),
        ], self)
        root.addWidget(grid_host, 1)
        self._grid_host = grid_host
        self._sync_group(self._group_opts[0][1])

        # ---------- 内容偏好（分步选择） ----------
        # ★ 2026-10-17 三次改版新增
        #   客户给的第三个参考是「兴趣引导页：点标签切换选中态，选够才亮下一步」。
        #   放在设置页而不是首次启动弹窗：它是**可以改的偏好**，不是一次性问卷。
        #   两个作用：① 让「内容偏好」这件事有个像样的入口（原来散落在各处）；
        #   ② 记下来之后工作台和选题页能按它推荐，不用每次从 8 个体裁里挑。
        self.pref_card, self._pref_l = vertical_card("内容偏好", self)
        self._pref_host = QWidget(self.pref_card)
        self._pref_v = QVBoxLayout(self._pref_host)
        self._pref_v.setContentsMargins(0, 0, 0, 0)
        self._pref_v.setSpacing(0)
        # ★ 2026-11-23：必须把 host 挂进卡片布局。只设 parent 不进 layout
        #   的控件是"游离子控件"，Qt 会把它挤成 0 尺寸 —— 客户看到的就是
        #   「内容偏好」整页空白，只有左上角一丝残影（真实投诉截图）。
        self._pref_l.addWidget(self._pref_host)
        # ★ 2026-12-07：客户要求「设置页的内容偏好」去掉。控件照建（工作台/选题页
        #   仍按 config 里的偏好给建议，refresh 里也还在调 _render_pref），
        #   只是不再挂进设置页布局，也不在任何档位里露出。
        self.pref_card.setVisible(False)
        self._render_pref()
        # ★ 免费版（2026-10-23）：「内容偏好」是给工作台/选题页做推荐用的，
        #   免费版这两个页面都没有。留着就是一张"选满 3 个才能下一步"的死卡
        #   —— 客户会以为不选完就用不了。直接隐藏（控件照建，refresh 里还在引用）。
        if branding.APP_IS_FREE:
            self.pref_card.setVisible(False)

        # ---------- 接口与性能 ----------
        # ★ 2026-12-01：整张「接口与性能」卡下线 —— 采集凭证跟随授权码自动下发，
        #   「数据服务 / okdata Key」与 API 地址 / 重试 / 并发这些内部参数对
        #   短视频运营毫无意义，只会让人以为还要再配一套 Key 才能用。
        #   这里只保留「保存设置」入口（它同时保存目录 / 登录 / 偏好）。
        api, al = vertical_card("保存设置", self)
        api.set_hint("保存本页的目录、登录与偏好选择")

        save_btn = QPushButton("保存设置"); save_btn.setObjectName("Primary")
        connect_guarded(save_btn.clicked, lambda *_: self._save(), on_error=lambda msg: self.fb_status.setText(msg), label="save")
        h = QHBoxLayout(); h.setSpacing(8); h.addWidget(save_btn); h.addStretch()
        al.addLayout(h)
        # ★ 2026-12-07：版本号从这张卡里去掉 —— 下方「软件更新」卡已经写明
        #   当前版本，同一屏出现两遍像两处各自维护的数字。
        info = QLabel("采集凭证已内置，无需另外填写 Key。")
        info.setObjectName("Caption")
        info.setWordWrap(True)
        al.addWidget(info)
        self._lays["api"].addWidget(api)
        # ★ 免费版（2026-10-23）：「接口与性能」里的 API 地址 / 超时 / 重试 /
        #   并发全是给付费接口用的，免费版永远不走接口 —— 摆着只会让客户以为
        #   "要先配好接口才能用"。整块隐藏，换成真正会踩坑的那一件事：保存目录。
        if branding.APP_IS_FREE:
            api.setVisible(False)
            self._lays["save"].addWidget(self._build_free_save_card())

        # ---------- 平台登录 ----------
        login, ll = vertical_card("平台扫码登录（解析/下载成功率更高）", self)
        self._login_status = {}
        self._login_btns = {}
        self._logout_btns = {}
        for plat in ("douyin", "xiaohongshu", "kuaishou", "tiktok"):
            cfg = bl.LOGIN_PLATFORMS.get(plat, {})
            row = QHBoxLayout()
            label = QLabel(cfg.get("label", plat))
            label.setFixedWidth(64)
            row.addWidget(label)
            btn = QPushButton("扫码登录")
            # ★ 2026-10-17：与「视频下载」页统一成中性胶囊 #PlatformChip。
            #   原来这里给每个平台套一套品牌色内联样式（抖音粉 / 小红书红 / 快手橙），
            #   内联写法在深色主题下盖不掉白底，而且四行彩色描边把设置页弄得像
            #   一张贴满便利贴的表单。平台靠名字就能认出来，颜色留给品牌自己用。
            btn.setObjectName("PlatformChip")
            btn.setFixedWidth(96)
            disabled = cfg.get("domestic_blocked", False)
            if disabled:
                btn.setEnabled(False)
            else:
                connect_guarded(btn.clicked, lambda *_, p=plat: self._start_login(p), on_error=lambda msg: self.fb_status.setText(msg), label="start login")
            row.addWidget(btn)
            self._login_btns[plat] = btn
            st = QLabel("未登录" if not disabled else "国内禁用")
            st.setObjectName("Meta")
            self._login_status[plat] = st
            row.addWidget(st)
            out = QPushButton("退出登录")
            out.setFixedWidth(76)
            out.setObjectName("PlatformChip")
            out.setCursor(Qt.CursorShape.PointingHandCursor)
            out.setVisible(False)          # 仅在已登录时出现
            connect_guarded(out.clicked, lambda *_, p=plat: self._logout(p), on_error=lambda msg: self.fb_status.setText(msg), label="logout")
            self._logout_btns[plat] = out
            row.addWidget(out)
            row.addStretch()
            ll.addLayout(row)
        # 强制登录开关（2026-10-11 新增）：开启后每次启动都会先要求扫码登录
        # 抖音，未登录不能进入软件。登录态能省下大量接口额度，故默认开启；
        # 客户环境实在登不上时可自行关闭，作者也能云端一键关闭（见 login_gate）。
        self.require_login_chk = QCheckBox("要求先登录抖音再使用（未登录时启动会先弹登录窗口）")
        self.require_login_chk.setChecked(
            bool(self.ctx.settings.get("require_login", True)))
        self.require_login_chk.toggled.connect(self._save_require_login)
        ll.addWidget(self.require_login_chk)

        tip = QLabel("登录成功后会自动保存，下次打开软件仍然是「已登录」，无需重复扫码。")
        tip.setObjectName("Caption")
        ll.addWidget(tip)
        self._lays["login"].addWidget(login)

        # ---------- 关于这个免费版（仅免费版） ----------
        # ★ 2026-12-04：完整版的「授权与激活」整块下线 —— 采集凭证随软件
        #   下发，客户既不用看机器码，也不用粘贴授权码。这里只保留免费版的
        #   说明卡：它回答的是"这个版本能干嘛"，不是"怎么激活"。
        if branding.APP_IS_FREE:
            lic, lic_l = vertical_card("关于这个免费版", self)
            lic_intro = QLabel(
                "这个免费版只做两件事：<b>抖音视频下载</b> 和 <b>直播录制</b>。<br>"
                "不限次数、不消耗任何接口额度，接口欠费也不影响使用。<br>"
                "需要公众号运营、小红书笔记、热榜、关键词、文案仿写、GEO 监测这些功能，<br>"
                "请下载完整版（同一台电脑可以两个都装，互不覆盖）。")
            lic_intro.setWordWrap(True)
            lic_intro.setTextFormat(Qt.TextFormat.RichText)
            lic_l.addWidget(lic_intro)
            self._lays["about"].addWidget(lic)

        # ---------- 软件更新 ----------
        up, up_l = vertical_card("软件更新", self)
        up_l.addWidget(QLabel(
            f"当前版本：v{branding.APP_VERSION}（作者发布新版本后，软件启动会自动检查并弹窗提示，"
            "点「立即更新」即自动下载安装）"))
        urow = QHBoxLayout()
        # ★ 2026-12-01：「更新地址」这行下线 —— 那是作者发布端的配置项，
        #   放在客户设置页里既容易被误改（改错就再也收不到更新），
        #   也与短视频运营无关。更新源仍由 branding.UPDATE_FEED_URL 固定下发。
        self.update_auto = QCheckBox("启动时自动检查更新")
        self.update_auto.setChecked(bool(self.ctx.get_setting("update_auto_check", True)))
        self.update_auto.toggled.connect(lambda _v: self._save_update_cfg())
        up_l.addWidget(self.update_auto)
        brow2 = QHBoxLayout()
        chk = QPushButton("🔍 立即检查更新"); connect_guarded(chk.clicked, lambda *_: self._check_update(), on_error=lambda msg: self.fb_status.setText(msg), label="check update")
        reset_btn = QPushButton("重置更新提示"); connect_guarded(reset_btn.clicked, lambda *_: self._reset_update_prompt(), on_error=lambda msg: self.fb_status.setText(msg), label="reset update prompt")
        open_dir = QPushButton("打开下载目录"); connect_guarded(open_dir.clicked, lambda *_: updater.open_containing_folder(updater.update_cache_dir()), on_error=lambda msg: self.fb_status.setText(msg), label="open containing folder")
        brow2.addWidget(chk); brow2.addWidget(reset_btn); brow2.addWidget(open_dir)
        brow2.addStretch()
        up_l.addLayout(brow2)
        self.update_status = StatusLine("")
        up_l.addWidget(self.update_status)
        self._lays["system"].addWidget(up)

        # ---------- 反馈与日志 / 匿名故障摘要（2026-12-04 下线） ----------
        # 这两张卡随「反馈与日志」「匿名故障摘要」板块一起删除。客户要日志时
        # 走侧栏常驻的「导出日志」按钮（gui_qt/widgets/log_export.py）。

        # ---------- 本机解析引擎（可选、免费；完整版 / 免费版都可见） ----------
        st = self.ctx.settings
        lp_card, lp_l = vertical_card("本机解析引擎（免费、可选） / 作者解析服务", self)
        lp_info = QLabel(
            "两种用法二选一，都不用给第三方 API 充值：\n"
            "① 本机引擎：点「一键部署」，软件自带运行环境，不用装 Python、不用联网；"
            "解析优先走本机，失败自动退回原有通道。\n"
            "② 作者解析服务：把作者给你的「服务地址 + 服务 Key」填到下面，"
            "勾「启用」再点「检查服务」即可；远程模式无需在本机部署或启停任何东西。\n"
            "仅处理自有或已获授权内容；小红书等平台触发风控时由服务端配置 Cookie。"
        )
        lp_info.setWordWrap(True)
        lp_info.setObjectName("Caption")
        lp_l.addWidget(lp_info)
        self.local_enable_chk = QCheckBox("启用本机解析引擎（默认关闭）")
        self.local_enable_chk.setChecked(bool(st.get("local_parser_enabled", False)))
        lp_l.addWidget(self.local_enable_chk)
        self.local_url_edit = QLineEdit(
            str(st.get("local_parser_base_url") or "http://127.0.0.1:8051"))
        self.local_dir_edit = QLineEdit(str(st.get("local_parser_dir") or ""))
        self.local_dir_edit.setPlaceholderText("留空 = 软件同级的 media-parser 目录")
        lp_l.addLayout(form_row("服务地址", self.local_url_edit))
        lp_l.addLayout(form_row("服务目录", self.local_dir_edit))
        self.local_key_edit = QLineEdit(str(st.get("local_parser_api_key") or ""))
        self.local_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.local_key_edit.setPlaceholderText("仅自建 SaaS 模式才需要；本机微服务模式免填")
        lp_l.addLayout(form_row("服务 Key（可选）", self.local_key_edit))
        self.local_status = QLabel("")
        self.local_status.setWordWrap(True)
        self.local_status.setObjectName("Caption")
        lp_l.addWidget(self.local_status)
        lrow = QHBoxLayout()
        for text, slot, label in (
                ("检查服务", lambda *_: self._local_check(), "检查本机解析服务"),
                ("一键部署", lambda *_: self._local_deploy(), "部署本机解析服务"),
                ("启动服务", lambda *_: self._local_start(), "启动本机解析服务"),
                ("停止服务", lambda *_: self._local_stop(), "停止本机解析服务")):
            btn = QPushButton(text)
            connect_guarded(btn.clicked, slot,
                            on_error=lambda m: self.local_status.setText(m),
                            label=label)
            lrow.addWidget(btn)
        lrow.addStretch()
        lp_l.addLayout(lrow)
        # ★ 2026-12-03：「启用」勾了就要算数 —— 之前只有点页面底部「保存」才
        #   落盘，客户勾完直接去「短剧下载」，那里读到的仍是关闭状态，
        #   提示一直亮着、解析也回退到远程（实测客户反馈）。改成勾选即保存。
        self.local_enable_chk.toggled.connect(self._on_local_enable_toggled)
        self._lays["system"].addWidget(lp_card)

        # ---------- 页面状态行 ----------
        # ★ 2026-12-04：「反馈与日志」卡下线后，保存 / 登录 / 更新 / 解析的
        #   结果与报错统一写这一行。放页面底部，任何一档都看得见。
        self.fb_status = StatusLine("", self)
        root.addWidget(self.fb_status)

        # ★ 2026-10-27：每档末尾必须垫一根弹簧。分档后单档内容常常比窗口矮，
        #   QVBoxLayout 会把多出来的高度分给「可以被拉长」的那一项 —— 实测
        #   「授权与激活」档里，机器码和激活码输入框之间被塞进一大块空白
        #   （QLabel 的垂直策略是 Preferred，会被撑高）。弹簧把余量收到最底部。
        for _lay in self._lays.values():
            _lay.addStretch(1)

        # ★ 2026-11-30：空档位容器必须藏起来。免费版/付费版各有一套档位，另一套
        #   的容器是空的，却和可见卡占同一个栅格位 —— QWidget 会拿页面底色把
        #   卡片整个盖住（实拍：设置页左列一片空白）。只剩弹簧 = 空档。
        for w in self._views.values():
            w.setVisible(w.layout().count() > 1)

    # ----------------------------------------------------------- 分组切换
    def _sync_group(self, key: str):
        # ★ 2026-11-30：设计稿的设置页是一页滚到底的分组卡片流，不是档位切换。
        #   有卡片的档位常驻显示；空档位（另一版本的那套）隐藏，否则会盖住
        #   同一栅格位上的卡片。
        for w in self._views.values():
            w.setVisible(w.layout().count() > 1)

    def apply_theme(self, mode: str):
        """主窗口切主题时广播到这里（用了 kit 自绘控件就必须实现）。"""
        self.group_seg.apply_theme(mode)

    # ----------------------------------------------------------- 内容偏好
    def _render_pref(self):
        """按是否已保存偏好，渲染「分步选择」或「一行摘要」。

        ★ 已保存时不再显示问卷：设置页是拿来改东西的，一进来就摆一整套
          问卷会让人以为没保存成功。摘要 + 一个「重选」足够。
        """
        while self._pref_v.count():
            item = self._pref_v.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        tags = list(self.ctx.settings.get("content_tags") or [])
        level = str(self.ctx.settings.get("content_level") or "")
        mode = "light"
        try:
            from PySide6.QtWidgets import QApplication
            mode = QApplication.instance().property("theme_mode") or "light"
        except Exception:                                    # noqa: BLE001
            pass

        if tags and level:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(10)
            txt = QLabel(f"你在做 {' · '.join(tags)}，每天投入 {level}。"
                         "工作台和选题页会按这个偏好给建议。")
            txt.setWordWrap(True)
            txt.setStyleSheet("color:#6B7280;font-size:12px;")
            row.addWidget(txt, 1)
            again = QPushButton("重选")
            again.setObjectName("EmptyAction")
            again.setCursor(Qt.CursorShape.PointingHandCursor)
            again.setFixedHeight(28)
            connect_guarded(again.clicked, lambda *_: self._reset_pref(), on_error=lambda msg: self.fb_status.setText(msg), label="reset pref")
            row.addWidget(again)
            self._pref_v.addLayout(row)
            return

        flow = ChoiceFlow(
            "你主要做什么内容？",
            ["口播", "剧情", "Vlog", "种草带货", "测评开箱",
             "教程干货", "情感共鸣", "访谈对话"],
            "每天能投入多少时间？",
            ["30 分钟", "1 小时", "2 小时以上"],
            need=3, mode=mode,
            step1_hint="选 3 个最常做的体裁（选满 3 个才能继续）。"
                       "选得越准，工作台和选题页给的建议越贴你的活儿。",
            step2_hint="选一个你能长期坚持的时长 —— 宁可选少一点，也别选一个"
                       "撑不过一周的量。",
        )
        flow.finished.connect(self._save_pref)
        self._pref_v.addWidget(flow)

    def _save_pref(self, data: dict):
        s = self.ctx.settings
        s["content_tags"] = list(data.get("tags") or [])
        s["content_level"] = str(data.get("level") or "")
        try:
            self.ctx.save_settings()
        except Exception:                                    # noqa: BLE001
            pass
        self._render_pref()

    def _reset_pref(self):
        s = self.ctx.settings
        s["content_tags"] = []
        s["content_level"] = ""
        try:
            self.ctx.save_settings()
        except Exception:                                    # noqa: BLE001
            pass
        self._render_pref()

    # ----------------------------------------------------- 下载与保存（免费版）
    def _build_free_save_card(self):
        """免费版的「下载与保存」卡片（2026-10-23）。

        为什么免费版要有这一块：客户 2026-10-23 的截图是
        `D:\\流量捕手\\下载` 报「写入失败：没有写入权限(代码 13)」。
        软件本身会自动改存到文档目录（这条逻辑是对的，实测 15 条全下来了），
        但客户看到「已自动改存」四个字是懵的 —— 我的文件到底在哪？怎么改回去？
        所以把这个检查搬到设置页：当场告诉他这个目录能不能写、不能写该换哪。
        """
        from justoneapi_collector.video_downloader import fallback_save_dirs

        card_w, lay = vertical_card("下载与保存", self)
        tip = QLabel("下载的视频和直播录像都存在这个目录里。"
                     "换盘、换文件夹都在这里改。")
        tip.setStyleSheet("color:#374151;")
        lay.addWidget(tip)

        row = QHBoxLayout()
        cur = str(self.ctx.settings.get("dl_save_dir") or "")
        self.free_dir_edit = QLineEdit(cur)
        self.free_dir_edit.setPlaceholderText(
            f"留空就用默认目录：{fallback_save_dirs()[0]}")
        row.addWidget(self.free_dir_edit, 1)
        pick = QPushButton("浏览...")
        connect_guarded(pick.clicked, lambda *_: self._pick_free_dir(), on_error=lambda msg: self.fb_status.setText(msg), label="pick free dir")
        row.addWidget(pick)
        lay.addLayout(row)

        self.free_dir_status = QLabel("")
        self.free_dir_status.setWordWrap(True)
        lay.addWidget(self.free_dir_status)

        save = QPushButton("保存并检查这个目录")
        save.setObjectName("Primary")
        connect_guarded(save.clicked, lambda *_: self._save_free_dir(), on_error=lambda msg: self.fb_status.setText(msg), label="save free dir")
        lay.addWidget(save)
        return card_w

    def _pick_free_dir(self):
        from PySide6.QtWidgets import QFileDialog
        start = self.free_dir_edit.text().strip()
        d = QFileDialog.getExistingDirectory(self, "选择保存目录", start)
        if d:
            self.free_dir_edit.setText(d)
            self._save_free_dir()

    def _save_free_dir(self):
        """保存目录 + **当场检查能不能写**（不做这个检查等于把坑留给客户）。"""
        from justoneapi_collector.video_downloader import (
            fallback_save_dirs, writable_problem)

        raw = self.free_dir_edit.text().strip()
        target = Path(raw) if raw else fallback_save_dirs()[0]

        # 客户手打一个不存在的路径很常见，先建出来再判断可写性
        if not target.exists():
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                self.free_dir_status.setStyleSheet(
                    "color:#c62828;font-size:12px;font-weight:600;")
                self.free_dir_status.setText(
                    f"✘ 这个目录建不出来：{exc}\n换一个位置试试，比如直接点「浏览...」"
                    f"选到「文档」下面。")
                return

        problem = writable_problem(target)
        if problem:
            alt = next((c for c in fallback_save_dirs()
                        if not writable_problem(c)), None)
            self.free_dir_status.setStyleSheet(
                "color:#c62828;font-size:12px;font-weight:600;")
            if alt is not None:
                self.free_dir_status.setText(
                    f"✘ 这个目录写不进去（{problem}）。\n"
                    f"下载时会自动改存到 {alt}，但建议你现在就换过去 —— "
                    f"点上面的「浏览...」选这个位置即可。")
            else:
                self.free_dir_status.setText(
                    f"✘ 这个目录写不进去（{problem}），备用目录也不可写。"
                    f"请换一个盘试试。")
            return

        self.ctx.settings["dl_save_dir"] = str(target)
        try:
            self.ctx.save_settings()
        except Exception:                              # noqa: BLE001
            pass
        # 下载器已经在跑的话，立刻让它用新目录（不用重启软件）
        dl = getattr(self.ctx, "downloader", None)
        if dl is not None:
            try:
                dl.save_dir = target
                dl.last_save_dir_used = target
            except Exception:                          # noqa: BLE001
                pass
        self.free_dir_status.setStyleSheet(
            "color:#2e7d32;font-size:12px;font-weight:600;")
        self.free_dir_status.setText(f"✔ 已保存。这个目录能正常写入：{target}")

    # ----------------------------------------------------------- 接口与性能
    def _save(self):
        s = self.ctx.settings
        # 注意：这里【刻意不碰】s["token"]。
        # 接口凭证由授权码内嵌提供，界面已不再让客户填写；
        # 但本机配置文件里若已存有 Token（作者自用 / 历史用户），必须原样保留，
        # 否则一保存就把联网能力弄丢了。
        # 本机解析引擎：和采集通道完全隔离，只写自己的四个键
        s["local_parser_enabled"] = self.local_enable_chk.isChecked()
        s["local_parser_base_url"] = self.local_url_edit.text().strip() or "http://127.0.0.1:8051"
        s["local_parser_api_key"] = self.local_key_edit.text().strip()
        s["local_parser_dir"] = self.local_dir_edit.text().strip()

        # 落盘到本机 config.json —— 否则重启后 Token 丢失（旧版行为，必须保留）
        self.ctx.save_settings()

        # 用最新配置重建客户端与下载器：保存完即可直接解析 / 下载
        if self.ctx.connect_real_client():
            self.ctx.ensure_downloader()
            self.fb_status.setText("设置已保存，可以直接解析 / 下载")
            self.fb_status.mark("ok")
        else:
            self.fb_status.setText(
                "设置已保存；采集服务这次没连上（多半是网络或代理拦了），"
                "解析与下载不受影响，稍后重启软件会再自动接入")
            self.fb_status.mark("warn")

    # ----------------------------------------------------------- 本机解析引擎
    def _on_local_enable_toggled(self, checked: bool) -> None:
        """勾选 / 取消勾选立刻写盘，不让客户再去找「保存」按钮。

        ★ 2026-12-03：客户勾了「启用本机解析引擎」后直接去短剧下载页，
          由于没点底部保存，config.json 里仍是 false：页面提示「未启用」、
          解析回退远程后报「不是解析服务能认的格式」。开关必须即时生效。
        """
        s = self.ctx.settings
        s["local_parser_enabled"] = bool(checked)
        s["local_parser_base_url"] = (
            self.local_url_edit.text().strip() or "http://127.0.0.1:8051")
        s["local_parser_api_key"] = self.local_key_edit.text().strip()
        s["local_parser_dir"] = self.local_dir_edit.text().strip()
        try:
            self.ctx.save_settings()
        except Exception as exc:                       # noqa: BLE001
            self.local_status.setText(f"本机解析引擎开关保存失败：{exc}")
            return
        self.local_status.setText(
            "已启用本机解析引擎（设置已保存）" if checked
            else "已停用本机解析引擎（设置已保存）")
        # ★ 2026-12-05：勾上「启用」就顺手把服务拉起来，不让客户再找「启动服务」；
        #   停止服务仍要客户自己点（关闭开关只代表"不用它"，不替他杀进程）。
        if checked:
            try:
                from justoneapi_collector import local_media_parser as lmp
                if lmp.is_local(self.local_url_edit.text().strip() or lmp.DEFAULT_BASE_URL):
                    self._local_start()
            except Exception:                          # noqa: BLE001
                pass

    def _local_check(self):
        self._local_run("check")

    def _local_deploy(self):
        self._local_run("deploy")

    def _local_start(self):
        self._local_run("start")

    def _local_stop(self):
        self._local_run("stop")

    def _local_run(self, action: str):
        """部署 / 探活 / 启停都丢 Worker：pip 与端口等待都会卡住主线程。"""
        from justoneapi_collector import local_media_parser as lmp

        url = self.local_url_edit.text().strip() or lmp.DEFAULT_BASE_URL
        directory = self.local_dir_edit.text().strip()
        # 连作者自建的远程服务时，本机不需要部署 / 启动 / 停止任何进程，
        # 也不能让客户误点「一键部署」在本机白白解压 33MB 再起一个服务。
        if action in ("deploy", "start", "stop") and not lmp.is_local(url):
            self.local_status.setText(
                "当前填的是远程服务地址（作者解析服务）：本机无需部署或启停。"
                "请填对「服务地址 + 服务 Key」，勾「启用」，点「检查服务」确认连通即可。")
            return
        self._local_action = action
        self.local_status.setText("正在处理，请稍候…")

        def run(worker):
            if action == "check":
                return lmp.health(url)
            if action == "start":
                if directory:
                    lmp.save_config(service_dir=directory)
                return lmp.start_service(url, directory)
            if action == "stop":
                return lmp.stop_service()
            # deploy：进度实时上屏，失败给人话，不弹英文 traceback
            def progress(pct, msg):
                worker.emit_progress(float(pct), str(msg))
            ok, msg = lmp.ensure_deployed(directory, progress=progress)
            if ok:
                lmp.save_config(service_dir=str(lmp.service_dir() if not directory else directory))
            return ok, msg

        w = Worker(run)
        connect_guarded(w.progress, self._on_local_progress,
                        on_error=lambda m: None, label="部署进度")
        connect_guarded(w.done, self._on_local_done,
                        on_error=lambda m: self.local_status.setText(m),
                        label="本机解析引擎")
        connect_guarded(w.error, lambda m: self.local_status.setText(f"失败：{m}"),
                        on_error=lambda m: None, label="本机解析引擎失败")
        w.start()

    def _on_local_progress(self, pct, msg):
        self.local_status.setText(f"{int(float(pct))}%  {msg}")

    def _on_local_done(self, result):
        ok, msg = result if isinstance(result, tuple) else (bool(result), str(result))
        action = getattr(self, "_local_action", "")
        if action == "check":
            try:
                from justoneapi_collector import local_media_parser as lmp
                u = self.local_url_edit.text().strip() or lmp.DEFAULT_BASE_URL
                mode = lmp.mode_label(u)
            except Exception:                               # noqa: BLE001
                mode = "解析服务"
            self.local_status.setText(
                f"{mode} · " + (("服务正常：" if ok else "未就绪：") + msg))
            return
        self.local_status.setText(("完成：" if ok else "失败：") + msg)
        if action == "deploy" and ok:
            try:
                from justoneapi_collector import local_media_parser as lmp
                path = self.local_dir_edit.text().strip() or str(lmp.service_dir())
                self.local_dir_edit.setText(path)
                self.local_status.setText("部署完成，点「启动服务」后勾上「启用本机解析引擎」即可")
            except Exception:                               # noqa: BLE001
                pass

    # ----------------------------------------------------------- 平台登录
    def _start_login(self, platform):
        if platform in self._login_threads and self._login_threads[platform].isRunning():
            return
        thread = _LoginWorker(platform, self._app_data_dir)
        thread.status.connect(lambda m, p=platform: self._login_status[p].setText(m))
        thread.done.connect(lambda ok, header, p=platform: self._on_login_done(p, ok, header))
        thread.start()
        self._login_threads[platform] = thread
        self._login_status[platform].setText("等待扫码…（已打开浏览器，扫码后本行会自动变成「已登录」）")

    def _on_login_done(self, platform, ok, header):
        if ok and header:
            self._save_cookie(platform, header)
            self._inject_cookie(platform, header)
            self._mark_logged_in(platform, "")
        elif ok:
            # 状态是 logged_in 但没读到 Cookie：不能假装成功，否则用户以为登录了
            self._login_status[platform].setText("登录成功但未读到 Cookie，请重新扫码")
        else:
            self._login_status[platform].setText(f"未登录（{header}）")

    def _mark_logged_in(self, platform, ts=""):
        label = f"已登录（{ts}）" if ts else "已登录"
        self._login_status[platform].setText(label)
        self._login_status[platform].setStyleSheet("color:#2E7D32;font-size:12px;font-weight:600;")
        self._logout_btns[platform].setVisible(True)
        btn = self._login_btns.get(platform)
        if btn is not None and btn.isEnabled():
            btn.setText("重新登录")

    def _save_cookie(self, platform, header):
        """登录成功后把 Cookie 落盘到 config.json，下次启动自动恢复。"""
        self.ctx.settings[cookie_key(platform)] = header
        self.ctx.settings[f"{platform}_cookie_ts"] = time.strftime("%m-%d %H:%M")
        self.ctx.save_settings()

    def _inject_cookie(self, platform, header):
        """把 Cookie 注入下载器 / 直播监控（缺失时才试着补建下载器）。"""
        if self.ctx.downloader is None:
            try:
                self.ctx.ensure_downloader()
            except Exception:  # noqa: BLE001
                pass
        if self.ctx.downloader is not None:
            try:
                self.ctx.downloader.set_cookie_for(platform, header)
            except Exception:  # noqa: BLE001
                pass
        if platform == "douyin" and self.ctx.daemon is not None:
            try:
                self.ctx.daemon.set_douyin_cookie(header)
            except Exception:  # noqa: BLE001
                pass

    def _restore_saved_logins(self):
        """启动时把上次保存的登录态回显并注入（旧版重启就变回「未登录」）。"""
        for plat in self._login_status:
            ck = str(self.ctx.settings.get(cookie_key(plat)) or "").strip()
            if not ck:
                continue
            ts = str(self.ctx.settings.get(f"{plat}_cookie_ts") or "").strip()
            self._mark_logged_in(plat, ts)
            self._inject_cookie(plat, ck)

    def _save_require_login(self, _checked=False):
        """「要求先登录抖音再使用」开关：立即落盘，下次启动生效。"""
        self.ctx.settings["require_login"] = bool(self.require_login_chk.isChecked())
        self.ctx.save_settings()

    def _recheck_login_gate(self):
        """退出抖音登录后：若开着强制登录，立刻重新要求扫码。"""
        try:
            from gui_qt.login_gate import ensure_login, is_logged_in, require_login_enabled
            if not require_login_enabled(self.ctx) or is_logged_in(self.ctx.settings):
                return
            ensure_login(self, self.ctx, force=True)
            self._restore_saved_logins()
        except Exception:                     # noqa: BLE001
            pass

    def _logout(self, platform):
        self.ctx.settings.pop(cookie_key(platform), None)
        self.ctx.settings.pop(f"{platform}_cookie_ts", None)
        self.ctx.save_settings()
        self._login_status[platform].setText("未登录")
        self._login_status[platform].setStyleSheet("color:#6B7280;font-size:12px;")
        self._logout_btns[platform].setVisible(False)
        # 下载器里也清掉，避免继续带着旧 Cookie 发请求
        if self.ctx.downloader is not None:
            try:
                self.ctx.downloader.set_cookie_for(platform, "")
            except Exception:  # noqa: BLE001
                pass
        # 开着强制登录时，退出抖音登录就等于丢掉免费通道 —— 立刻再要一次登录
        if platform == "douyin":
            QTimer.singleShot(300, self._recheck_login_gate)

    # ----------------------------------------------------------- 更新
    def _save_update_cfg(self):
        """把「启动时自动检查」落盘。

        ★ 2026-12-04 修：这里原来还写 self.update_url —— 那一行输入框已在
          2026-12-01 下线，于是每次切换开关 / 点检查更新都抛
          AttributeError: 'SettingsPage' object has no attribute 'update_url'。
          更新源固定由 branding.UPDATE_FEED_URL 下发，界面不再保存地址。
        """
        self.ctx.settings["update_auto_check"] = self.update_auto.isChecked()
        self.ctx.save_settings()

    def _reset_update_prompt(self):
        """清除「跳过此版本」记录 —— 之前跳过过新版本的用户点这里可恢复提示。"""
        updater.clear_skipped(self.ctx.settings)
        self.ctx.save_settings()
        self.update_status.setText("已重置：下次检查会重新提示新版本")
        self.update_status.mark("ok")

    def _check_update(self):
        # 无论是否激活都允许检查更新：授权过期/未激活的用户同样需要修 bug
        self._save_update_cfg()
        self.update_status.setText("正在检查更新，请稍候…")
        self.update_status.mark("idle")
        try:
            from gui_qt.update_flow import maybe_check_update
        except Exception as e:  # noqa: BLE001
            self.update_status.setText(f"更新模块加载失败：{e}")
            self.update_status.mark("error")
            return
        maybe_check_update(self, self.ctx, manual=True,
                           on_message=lambda t: self.update_status.setText(t))

