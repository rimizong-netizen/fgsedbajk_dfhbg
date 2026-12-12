# -*- coding: utf-8 -*-
"""UI Mixin: pages (从 ui/app.py 拆出)"""
import cv2

from ui.common import (APP_TITLE, FEATURE_KEYS, FEATURE_LABELS, JOB_LABELS,
                       filedialog,
                       RT_HINTS, RT_TOOLS, Tip, messagebox, os, threading, time,
                       tk, ttk)


class PagesMixin:
    # ---------------- 外壳: 左侧导航 -> 页签 ----------------
    # 侧栏 7 项  <->  现有 8 个页签 (页签顺序见 _build):
    #   0 运行 / 1 运行预览 / 2 地图诊断 / 3 战斗 / 4 感知 / 5 路线 / 6 怪物识别 / 7 设置
    NAV_TO_TAB = (8, 9, 1, 5, 2, 10, 11, 13, 12, 15, 14)

    def _warmup_pages(self):
        """把每个页面都显示一次并完成布局 (启动时付掉, 之后换页不再卡)

        实测首次显示: 控制中心 1147ms / 怪物模板 576ms / 地图路径规划 319ms,
        而点按钮本身只要 1.5ms —— 卡的是 Tk 的"首次整树布局"。
        """
        try:
            tabs = list(self.nb.tabs())
            if not tabs:
                return
            cur = self.nb.select()
            t0 = time.monotonic()
            for t in tabs:
                try:
                    self.nb.select(t)
                    self.root.update_idletasks()
                except Exception:  # noqa: BLE001
                    pass
            if cur:
                try:
                    self.nb.select(cur)
                except Exception:  # noqa: BLE001
                    pass
            self.root.update_idletasks()
            print(f"[ui] 页面预热 {len(tabs)} 页, "
                  f"{(time.monotonic() - t0) * 1000:.0f} ms")
        except Exception as e:  # noqa: BLE001
            print(f"[ui] 页面预热失败(忽略): {e!r}")

    def _finalize_layout(self):
        """卡片自适应 / 行内等高 / CardHost 让位 / 旧控件深色化 (可重复调用)"""
        try:
            self.root.update_idletasks()
        except Exception:  # noqa: BLE001
            pass
        try:
            from ui.widgets import autosize_all_cards, equalize_grid_rows, shift_all_cardhosts
            n_card = autosize_all_cards(self.root)
            n_eq = 0
            for g in self._all_grid_frames():
                n_eq += equalize_grid_rows(g)
            n_sh = shift_all_cardhosts(self.root)
            print(f"[ui] 布局收尾: 卡片 {n_card} 张自适应, {n_eq} 张等高, {n_sh} 个控件让位")
        except Exception as e:  # noqa: BLE001
            print(f"[ui] 布局收尾失败(忽略): {e!r}")
        try:
            from ui import theme as _tm
            _tm.darken_widgets(self.root)
        except Exception:  # noqa: BLE001
            pass

    def _all_grid_frames(self):
        """遍历控件树, 返回所有直接包含 Card 的 grid 容器"""
        from ui.widgets import Card
        out = []

        def walk(w, d=0):
            try:
                kids = w.winfo_children()
            except Exception:  # noqa: BLE001
                return
            if any(isinstance(c, Card) for c in kids):
                out.append(w)
            if d < 12:
                for c in kids:
                    walk(c, d + 1)

        walk(self.root)
        return out

    def _defer(self, frame, builder, *args) -> None:
        """登记一个页面的构建函数: 第一次显示时才真正建控件"""
        self._pending_pages[id(frame)] = (frame, builder, args)

    def _ensure_page(self, idx: int) -> None:
        """某个页面第一次被显示 -> 建它的控件 (启动只建首屏)"""
        try:
            frame = self.nb._items[idx][1]
        except Exception:  # noqa: BLE001
            return
        job = self._pending_pages.pop(id(frame), None)
        if job is None:
            return
        _f, builder, args = job
        try:
            builder(_f, *args)
        except Exception as e:  # noqa: BLE001 — 单页建失败不能拖垮整个界面
            print(f"[ui] 页面「{self.nb.tab(_f, 'text')}」构建失败: {e!r}")
            import traceback
            traceback.print_exc()
            return
        # 新页面的卡片要补一次自适应/等高 (Card 自己也会在 <Map> 时算)
        try:
            self.root.after_idle(self._finalize_layout)
        except Exception:  # noqa: BLE001
            pass

    # 导航名 -> 页面标题 (两边叫法不一样: 导航"地图路径规划" = 页面"路线")
    NAV_PAGES = ("控制中心", "挂机状态监视", "运行预览", "路线", "地图诊断",
                  "怪物模板", "战斗参数", "高级参数",
                  "UM 桥接", "过测谎", "挂机运行日志", "设置")
    NAV_NAMES = ("控制中心", "挂机状态监视", "游戏画面预览", "路线编辑(平台/绳索)",
                  "地图诊断", "怪物模板", "战斗参数", "高级参数",
                  "UM 桥接", "过测谎", "挂机运行日志", "设置")

    def _page_index(self, title: str):
        """按页面标题找下标 (页面是懒构建的, 只能靠标题对)"""
        try:
            for k, (t, _w) in enumerate(self.nb._items):
                if str(t).strip() == str(title).strip():
                    return k
        except Exception:  # noqa: BLE001
            pass
        return None

    def _nav_index(self, i: int):
        """导航第 i 项 -> 页面下标 (先按页面名, 再退回旧的索引表)"""
        try:
            if 0 <= i < len(self.NAV_PAGES):
                k = self._page_index(self.NAV_PAGES[i])
                if k is not None:
                    return k
            tabs = list(self.NAV_TO_TAB)
            return tabs[i] if 0 <= i < len(tabs) else None
        except Exception:  # noqa: BLE001
            return None

    def _ensure_named_page(self, nav_name: str) -> bool:
        """只构建页面, 不切换 (预览等后台功能要用到某页控件时调用)"""
        try:
            i = self.NAV_NAMES.index(str(nav_name).strip())
        except ValueError:
            return False
        k = self._nav_index(i)
        if k is None:
            return False
        self._ensure_page(k)
        return True

    def _goto_page(self, name: str) -> bool:
        """按**导航名或页面名**切页 (索引会变, 名字不会)

        导航名 (地图路径规划) 与页面名 (路线) 不一定一致, 两种都认。
        """
        try:
            nm = str(name).strip()
            if nm in self.NAV_NAMES:
                self._nav_go(self.NAV_NAMES.index(nm))
                return True
            for k, (t, _w) in enumerate(self.nb._items):
                if str(t).strip() == nm:
                    self.nb.select(k)
                    return True
        except Exception:  # noqa: BLE001
            pass
        return False

    def _nav_go(self, i: int) -> None:
        """左侧导航点击 -> 切换到对应页签 (并同步状态栏提示)"""
        try:
            idx = self._nav_index(i)
            if idx is not None and idx < len(self.nb.tabs()):
                self.nb.select(idx)
            # 日志 Text 已搬进「挂机运行日志」页的卡片, 旧容器永远隐藏
            try:
                _lb = getattr(self, "_log_box", None)
                if _lb is not None:
                    _lb.pack_forget()
            except Exception:  # noqa: BLE001
                pass
            sh = getattr(self, "shell", None)
            _nm = (self.NAV_NAMES[i] if 0 <= i < len(self.NAV_NAMES) else "")
            if sh is not None and _nm:
                sh.set_status(left=f"当前页: {_nm}")
        except Exception:  # noqa: BLE001 — 切页失败不该影响挂机
            pass

    def _build(self):
        self._scrollables = []                 # 可滚 canvas 登记表 (滚轮用, 见 _on_wheel)
        # 外壳化: 用无页签的 PageStack (Notebook 的页签条在 Windows 上藏不掉)
        from ui.pagestack import PageStack
        self.nb = PageStack(getattr(self, "body", None) or self.root)
        self._pending_pages = {}      # id(frame) -> (builder, args)
        self.nb.on_show(self._ensure_page)
        self._defer(self._tab_frame("  运行预览  "),
                    self._tab_live)   # 实时画面(怪框/名牌/攻击距离)
        # 地图诊断: 小地图 + 路线 + 黄点叠加 (排查"人在哪条平台/黄点漂移")
        self._mv_tab = self._tab_frame("  地图诊断  ")
        # 卡片版诊断页 (自带 Card + 新画布/信息面板, 属性名与旧页一致)
        self._defer(self._mv_tab, self._tab_mapview_cards)
        self._defer(self._tab_frame("  路线  "),
                    self._tab_route)  # 路线=宽编辑器, 不套纵向滚动
        # 控制中心 (新外壳首页, 卡片式布局) —— 追加在最后, 导航第 0 项指向它
        _center = tk.Frame(self.nb, bg="#0e1013")
        self.nb.add(_center, text="控制中心")
        self._defer(_center, self._page_center)
        # 挂机状态监视 (卡片 + 进度条)
        _mon = tk.Frame(self.nb, bg="#0e1013")
        self.nb.add(_mon, text="挂机状态监视")
        self._defer(_mon, self._page_monitor)
        # 怪物模板 (照麦嘟嘟版式)
        _mt = tk.Frame(self.nb, bg="#0e1013")
        self.nb.add(_mt, text="怪物模板")
        self._defer(_mt, self._page_mob_tpl)
        # 战斗参数 (卡片式)
        _cb = tk.Frame(self.nb, bg="#0e1013")
        self.nb.add(_cb, text="战斗参数")
        self._defer(_cb, self._page_combat_new)
        # 测谎代打 (LKVM 共享内存 + 真假图形跟随)
        _mg = tk.Frame(self.nb, bg="#0e1013")
        self.nb.add(_mg, text="UM 桥接")
        self._defer(_mg, self._page_mini)
        # 过测谎 (内置: YOLO11s + KMBOX 跟随, 不依赖 UM)
        _lie = tk.Frame(self.nb, bg="#0e1013")
        self.nb.add(_lie, text="过测谎")
        self._defer(_lie, self._page_lie)
        # 挂机运行日志 (日志正文搬进来)
        self._log_page = tk.Frame(self.nb, bg="#0e1013")
        self.nb.add(self._log_page, text="挂机运行日志")
        # 「自动化」「诊断」两页已并入「运行」页 (见 _tab_run)

        # 底部(页脚/日志/状态)先用 side="bottom" 预留空间, 再让页签填充剩余 ->
        # 页签内容变高时不会把日志挤出窗口 (曾出现"看不到日志界面")
        foot = ttk.Frame(getattr(self, "body", None) or self.root)
        foot.pack(side="bottom", fill="x", padx=12, pady=(0, 6))
        ttk.Label(foot, foreground="#777", font=("Microsoft YaHei UI", 8),
                  text="启动前: 游戏窗口保持焦点、手离开键鼠 ｜ 参数保存到 config/farm.yaml (注释保留) ｜ "
                       "运行中开关在「运行」页即时生效").pack(side="left")

        box = ttk.Frame(getattr(self, "body", None) or self.root)
        self._log_box = box
        box.pack(side="bottom", fill="x", padx=8, pady=(2, 2))
        self.log = tk.Text(box, height=5, state="disabled", wrap="none",
                           font=("Consolas", 9), background="#101010", foreground="#d8d8d8")
        self.log.tag_configure("err", foreground="#ff6b6b")
        self.log.tag_configure("head", foreground="#7bd88f")
        ysb = ttk.Scrollbar(box, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=ysb.set)
        self.log.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")
        # 日志页要等 self.log 存在后再构建 (里面会新建 Text 并接管 self.log)
        self._defer(self._log_page, self._page_log_new)
        # 高级参数 (感知, 卡片式)
        _adv = tk.Frame(self.nb, bg="#0e1013")
        self.nb.add(_adv, text="高级参数")
        self._defer(_adv, self._page_adv)
        # 设置 (卡片式)
        _st = tk.Frame(self.nb, bg="#0e1013")
        self.nb.add(_st, text="设置")
        self._defer(_st, self._page_settings_new)

        # 旧页面自动深色化: 经典 tk 控件(Entry/Radiobutton/Canvas)里残留的
        # 白底/系统灰统一刷深 (路线页/诊断页尤其明显)
        # 布局收尾: 等 Tk 算完尺寸 -> 卡片自适应 -> 行内等高 -> 圆角卡片标题让位 -> 深色化
        # 布局收尾 (自适应/等高/深色化) 要 update_idletasks, 实测 690ms:
        # 排进 idle 队列, 让窗口先画出来再收尾, 启动观感从"卡一下才出窗"变成"立刻出窗"
        try:
            self.root.after_idle(self._finalize_layout)
            # 有些控件要等窗口真正映射后才有需求尺寸, 150ms 后再补一次
            self.root.after(150, self._finalize_layout)
        except Exception:  # noqa: BLE001
            self._finalize_layout()

        # 注意: 这两个必须挂在 body 里。挂 root 上时 pack 会先把 body 的横向空间
        # 切走一块 (实测内容区从 1183 缩到 697, 卡片都被压窄)
        _host = getattr(self, "body", None) or self.root
        ttk.Separator(_host, orient="horizontal").pack(
            side="bottom", fill="x", padx=8, pady=(3, 0))

        st = ttk.Frame(_host)
        st.pack(side="bottom", fill="x", padx=12, pady=(3, 0))
        ttk.Label(st, text="状态:").pack(side="left")
        ttk.Label(st, textvariable=self.v_state, font=("Microsoft YaHei UI", 10, "bold")
                  ).pack(side="left", padx=(4, 12))
        ttk.Label(st, textvariable=self.v_stat, foreground="#333").pack(side="left")
        ttk.Label(st, textvariable=self.v_cnt, foreground="#555",
                  font=("Consolas", 9)).pack(side="right")

        # 页签最后打包 (填满底部预留后的剩余空间)
        self.nb.pack(side="top", fill="both", expand=True, padx=0, pady=0)
        # 启动后显示的必须是导航第 0 项对应的页 (控制中心), 否则会出现
        # "导航高亮控制中心, 内容区却是旧的运行页" —— 换页改成 grid_remove 后尤其明显
        try:
            if getattr(self, "shell", None) is not None:
                self.shell.select(0)
        except Exception:  # noqa: BLE001
            pass
        # 全局滚轮: 所有登记的 canvas (各页 + 怪物模板列表 + 路线编辑器) 都能滚
        self.root.bind_all("<MouseWheel>", self._on_wheel)

    def _tab_frame(self, title):
        outer = ttk.Frame(self.nb)
        self.nb.add(outer, text=title)
        return outer

    def _page(self, title):
        """建页签 + **纵向可滚动**容器: 内容超高也不会被裁掉 (解决"挤得看不见")"""
        outer = ttk.Frame(self.nb)
        self.nb.add(outer, text=title)
        outer.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        cv = tk.Canvas(outer, highlightthickness=0)
        self._wheelable(cv)                # 滚轮可滚 (见 _on_wheel)
        sb = ttk.Scrollbar(outer, orient="vertical", command=cv.yview)
        body = ttk.Frame(cv)
        win = cv.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>",
                  lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win, width=e.width))
        cv.configure(yscrollcommand=sb.set)
        cv.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        return body

    def _lf(self, parent, text, row, col, sticky="nsew"):
        # 圆角卡片 (替代 ttk.LabelFrame): 标题占第 0 行, 子控件自动下移一行
        from ui.widgets import CardHost
        fr = CardHost(parent, text)
        fr.grid(row=row, column=col, padx=8, pady=6, sticky=sticky)
        parent.columnconfigure(col, weight=1)
        parent.rowconfigure(row, weight=1)
        return fr

    @staticmethod
    def _row(parent, r, label, var, width=9, tip=None):
        """一行 = 标签 + 输入框 (输入框紧跟在标签右边, 不被长提示挤走)。
        tip=悬停注释 (鼠标停在标签或输入框上弹出, 写这个参数的"实际影响":
        往大调会怎样 / 往小调会怎样)"""
        lb = ttk.Label(parent, text=label, anchor="w")
        lb.grid(row=r, column=0, sticky="w", pady=3)
        en = ttk.Entry(parent, textvariable=var, width=width)
        en.grid(row=r, column=1, sticky="w", padx=(6, 0))
        if tip:
            Tip(lb, tip)
            Tip(en, tip)

    # ---- 滚轮支持 (所有"能下拉"的页/列表) ----
    def _wheelable(self, cv):
        """把 canvas 登记进全局滚轮表 (在 _build 里统一 bind_all)。

        为什么不给每个子控件单独绑: 子控件是"建页之后"才创建的, 逐个递归绑又要在
        每次动态加控件时重绑。全局绑一次 + 按鼠标位置往上找 canvas 最省事、最全。
        """
        if not hasattr(self, "_scrollables"):
            self._scrollables = []
        self._scrollables.append(cv)
        return cv

    def _on_wheel(self, ev):
        """滚轮: 从鼠标下的控件往上找最近登记的 canvas -> 滚它。

        - Shift+滚轮 = 横向滚 (路线编辑器那种宽图)
        - 原生就会滚的控件 (Treeview/Listbox/Text/下拉/Spinbox) 直接放过, 交给它们
          自己的绑定, 免得"列表滚一格 + 页面也滚一格"双重滚动。
        """
        _native = ("Treeview", "Listbox", "Text", "TCombobox", "TSpinbox",
                   "Spinbox", "Scrollbar")
        _step = -int(ev.delta / 120) or (-1 if ev.delta > 0 else 1)
        w = ev.widget
        while w is not None:
            if w in getattr(self, "_scrollables", ()):
                try:
                    if ev.state & 0x0001:            # Shift -> 横向
                        w.xview_scroll(_step, "units")
                    else:
                        w.yview_scroll(_step, "units")
                except Exception:  # noqa: BLE001
                    pass
                return "break"
            try:
                if w.winfo_class() in _native:
                    return None
            except Exception:  # noqa: BLE001
                return None
            w = getattr(w, "master", None)
        return None

    # ---- 页1 运行 ----
    def _tab_live(self, fr):
        fr.rowconfigure(2, weight=1)
        fr.columnconfigure(0, weight=1)
        # 第 1 行: 主操作 (打开/关闭预览 + 帧率) —— 单独一行且最左, 窗口再窄也挤不掉
        bar = ttk.Frame(fr)
        bar.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 2))
        self.btn_pv_on = ttk.Button(bar, text="▶ 打开预览", command=self._pv_open, width=11)
        self.btn_pv_on.pack(side="left")
        self.btn_pv_off = ttk.Button(bar, text="■ 关闭预览",
                                     command=self._pv_close, state="disabled", width=11)
        self.btn_pv_off.pack(side="left", padx=6)
        ttk.Label(bar, text="FPS").pack(side="left", padx=(12, 0))
        ttk.Combobox(bar, textvariable=self.v_pv_fps, width=4, state="readonly",
                     values=("5", "10", "15", "20", "30", "50", "60")).pack(side="left")
        Tip(self.btn_pv_on, "打开预览: 未挂机时自带采集+识别; 挂机中复用挂机会话画面(零重复算力)。\n"
                            "关闭预览能省 CPU: 大窗/10Hz 实测约 30% 单核 (关掉后要截底图/框选\n"
                            "时程序会自动临时开预览, 不用手动开)。")
        Tip(self.btn_pv_off, "关闭预览 -> 不再渲染画面, 省 CPU。\n"
                             "挂机本身不受影响 (挂机有自己的采集链)。")
        # 第 2 行: 叠加显示与模板操作 (次要功能, 单独一行 -> 不会把主操作挤掉)
        bar2 = ttk.Frame(fr)
        bar2.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 4))
        ttk.Label(bar2, text="叠加:").pack(side="left")
        ttk.Checkbutton(bar2, text="怪框", variable=self.v_ov_mob).pack(side="left", padx=(4, 0))
        ttk.Checkbutton(bar2, text="名牌", variable=self.v_ov_name).pack(side="left", padx=6)
        ttk.Checkbutton(bar2, text="锚点", variable=self.v_ov_anchor).pack(side="left")
        ttk.Checkbutton(bar2, text="ROI", variable=self.v_ov_roi).pack(side="left", padx=6)
        self.pv_canvas = tk.Canvas(fr, bg="#181818", highlightthickness=0,
                                   width=960, height=560)
        self.pv_canvas.grid(row=2, column=0, padx=8, pady=(0, 8), sticky="nsew")
        self._pv_msg("正在自动捕获游戏窗口…")

    # ---- 页2 战斗 ----
    def _route_check(self):
        """一键路线实机自检 (零注入): 底图/尺寸/黄点/吸附/站桩可达性 -> 结果进日志"""
        if self._session_live():
            messagebox.showwarning(APP_TITLE, "先停止挂机再检查路线")
            return
        if self.preview_on:
            self._pv_close()                 # 释放采集卡
            self._append("[route] 已关预览以释放采集卡\n", "head")
        self._append("[route] 开始检查路线 (实机, 零注入)…\n", "head")

        def _go():
            try:
                import sys as _sys
                import tools.routecheck as rc
                _sys.argv = ["routecheck", "8"]
                rc.FAILS.clear()
                rc.main()
            except SystemExit:
                pass
            except Exception as e:  # noqa: BLE001
                print(f"FAIL: routecheck: {e!r}")

        threading.Thread(target=_go, daemon=True, name="routecheck").start()

    def _tab_route(self, fr):
        # 只有第 1 栏(编辑画布)可伸缩; 给它一个下限, 否则右侧四栏会把它压到 300 多
        fr.columnconfigure(1, weight=1, minsize=560)
        fr.rowconfigure(0, weight=1)

        # 左: 绘制工具
        f1 = ttk.LabelFrame(fr, text="绘制工具", padding=8)
        f1.grid(row=0, column=0, sticky="nsw", padx=6, pady=5)

        # ★ 显眼入口：平台/绳索从官方图导入（不必手绘）
        _imp = tk.Frame(f1)
        _imp.pack(fill="x", pady=(0, 6))
        ttk.Button(_imp, text="① 从官方图导入平台/绳索",
                   command=self._rt_import_official).pack(fill="x")
        ttk.Label(f1, text="① 导入平台/绳索 → ② 手动画连接/起跳/下跳/绳梯/站桩 → ③ 保存",
                  wraplength=170, foreground="#666").pack(anchor="w", pady=(0, 4))
        self.v_rt_tool = tk.StringVar(value="选择")
        for name in RT_TOOLS:
            ttk.Radiobutton(f1, text=name, value=name, variable=self.v_rt_tool,
                            command=self._rt_tool_changed).pack(anchor="w", pady=1)
        ttk.Separator(f1).pack(fill="x", pady=5)
        for text, cmd in (("删除选中", self._rt_del_sel), ("撤销", self._rt_undo_fn),
                          ("清空路线", self._rt_clear)):
            ttk.Button(f1, text=text, command=cmd).pack(fill="x", pady=2)
        ttk.Separator(f1).pack(fill="x", pady=5)
        ttk.Label(f1, text="微调选中 (1px; Shift=5px)").pack(anchor="w")
        _nf = ttk.Frame(f1)
        _nf.pack(fill="x")
        for _t, _dx, _dy in (("←", -1, 0), ("↑", 0, -1), ("↓", 0, 1), ("→", 1, 0)):
            ttk.Button(_nf, text=_t, width=3,
                       command=lambda dx=_dx, dy=_dy: self._rt_nudge(dx, dy)
                       ).pack(side="left")
        _rf = ttk.Frame(f1)
        _rf.pack(fill="x", pady=(2, 0))
        for _t, _w, _d in (("左端-", "left", -1), ("左端+", "left", 1),
                           ("右端-", "right", -1), ("右端+", "right", 1)):
            ttk.Button(_rf, text=_t, width=5,
                       command=lambda w=_w, d=_d: self._rt_resize(w, d)
                       ).pack(side="left")
        ttk.Separator(f1).pack(fill="x", pady=5)
        ttk.Label(f1, text="吸附距离 (端点贴平台)").pack(anchor="w")
        e1 = ttk.Entry(f1, textvariable=self.v_rt_snap, width=6)
        e1.pack(anchor="w")
        ttk.Label(f1, text="连接容差 (平走高差)").pack(anchor="w")
        e2 = ttk.Entry(f1, textvariable=self.v_rt_tol, width=6)
        e2.pack(anchor="w")
        for e in (e1, e2):
            e.bind("<FocusOut>", lambda _e: self._rt_apply_opts())
            e.bind("<Return>", lambda _e: self._rt_apply_opts())
        self.v_rt_hint = tk.StringVar(value=RT_HINTS["选择"])
        ttk.Label(f1, textvariable=self.v_rt_hint, foreground="#777", wraplength=150,
                  justify="left").pack(anchor="w", pady=(8, 0))

        # 中: 编辑画布 (滚动 + 缩放)
        f2 = ttk.LabelFrame(fr, text="路线编辑 (底图像素坐标)", padding=8)
        f2.grid(row=0, column=1, sticky="nsew", padx=6, pady=5)
        f2.rowconfigure(1, weight=1)
        f2.columnconfigure(0, weight=1)
        zb = ttk.Frame(f2)
        zb.grid(row=0, column=0, sticky="ew")
        ttk.Button(zb, text="缩小", width=6, command=lambda: self._rt_zoom(0.5)).pack(side="left")
        ttk.Button(zb, text="适应", width=6, command=self._rt_zoom_fit).pack(side="left", padx=3)
        ttk.Button(zb, text="放大", width=6, command=lambda: self._rt_zoom(2.0)).pack(side="left")
        self.v_rt_zoom = tk.StringVar(value="—")
        ttk.Label(zb, textvariable=self.v_rt_zoom).pack(side="right")
        cvs = ttk.Frame(f2)
        cvs.grid(row=1, column=0, sticky="nsew")
        cvs.rowconfigure(0, weight=1)
        cvs.columnconfigure(0, weight=1)
        self.rt_cv = tk.Canvas(cvs, bg="#141414", highlightthickness=0,
                               width=540, height=420)
        self._wheelable(self.rt_cv)        # 路线编辑器: 滚轮平移 (Shift=横向)
        xsb = ttk.Scrollbar(cvs, orient="horizontal", command=self.rt_cv.xview)
        ysb = ttk.Scrollbar(cvs, orient="vertical", command=self.rt_cv.yview)
        self.rt_cv.configure(xscrollcommand=xsb.set, yscrollcommand=ysb.set)
        self.rt_cv.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        xsb.grid(row=1, column=0, sticky="ew")
        self.v_rt_counts = tk.StringVar(value="平台0  绳梯0  站桩0  连接0  起跳0  下跳0  传送门0  瞬移0")
        ttk.Label(f2, textvariable=self.v_rt_counts, foreground="#333",
                  font=("Consolas", 9)).grid(row=2, column=0, sticky="w", pady=(4, 0))
        self.rt_cv.bind("<ButtonPress-1>", self._rt_press)
        self.rt_cv.bind("<B1-Motion>", self._rt_motion)
        self.rt_cv.bind("<ButtonRelease-1>", self._rt_release)
        self.rt_cv.bind("<ButtonPress-3>", self._rt_press3)
        self.rt_cv.bind("<Delete>", lambda _e: self._rt_del_sel())
        # 方向键微调选中元素 (Shift=5px): 先用「选择」点中, 点一下画布让它拿焦点
        for _k, _dx, _dy in (("<Left>", -1, 0), ("<Right>", 1, 0),
                             ("<Up>", 0, -1), ("<Down>", 0, 1)):
            self.rt_cv.bind(_k, lambda e, dx=_dx, dy=_dy:
                            self._rt_nudge(dx, dy, big=bool(e.state & 0x1)))
        self.nb.bind("<<NotebookTabChanged>>", self._rt_tab_changed, add="+")

        # 右: 两栏并成 Notebook (并排会把中间编辑画布挤到 367px)
        right = ttk.Notebook(fr)
        right.grid(row=0, column=2, sticky="nse", padx=6, pady=5)
        # 地图库 / 底图 / 保存 / 整体偏移 / 寻路测试
        f3 = ttk.Frame(right, padding=8)
        right.add(f3, text="地图库 / 底图")
        ttk.Label(f3, text="① 地图库 (routes/*.json)", foreground="#555").pack(anchor="w")
        self.cb_rt_lib = ttk.Combobox(f3, textvariable=self.v_rt_name,
                                      state="readonly", width=18)
        self.cb_rt_lib.pack(fill="x", pady=2)
        self.cb_rt_lib.bind("<<ComboboxSelected>>", self._rt_lib_selected)
        self.v_rt_lib_q = tk.StringVar(value="")
        _se = ttk.Entry(f3, textvariable=self.v_rt_lib_q)
        _se.pack(fill="x", pady=(2, 0))
        _se.bind("<KeyRelease>", lambda e: self._rt_lib_refresh())
        ttk.Label(f3, text="↑搜索 (输入过滤上方列表)",
                  foreground="#777").pack(anchor="w")
        lrow1 = ttk.Frame(f3)
        lrow1.pack(fill="x", pady=2)
        ttk.Button(lrow1, text="新建", command=self._rt_lib_new).pack(
            side="left", expand=True, fill="x")
        ttk.Button(lrow1, text="重命名", command=self._rt_lib_rename).pack(
            side="left", expand=True, fill="x", padx=4)
        lrow2 = ttk.Frame(f3)
        lrow2.pack(fill="x", pady=2)
        ttk.Button(lrow2, text="删除", command=self._rt_lib_delete).pack(
            side="left", expand=True, fill="x")
        ttk.Button(lrow2, text="导入地图…", command=self._rt_lib_import).pack(
            side="left", expand=True, fill="x", padx=4)
        ttk.Separator(f3).pack(fill="x", pady=4)
        ttk.Label(f3, text="② 底图 (小地图)", foreground="#555").pack(anchor="w")
        ttk.Button(f3, text="重新从官方图导入(等价左栏①)",
                   command=self._rt_import_official).pack(fill="x", pady=2)
        ttk.Button(f3, text="按 ROI 截取",
                   command=self._rt_from_preview).pack(fill="x", pady=2)
        ttk.Button(f3, text="手动框选截取…",
                   command=self._rt_crop_minimap).pack(fill="x", pady=2)
        ttk.Button(f3, text="打开底图图片…",
                   command=self._rt_open_image).pack(fill="x", pady=2)
        ttk.Button(f3, text="恢复默认 (清手动底图/校准)",
                   command=self._rt_reset_base).pack(fill="x", pady=2)
        self.v_rt_base = tk.StringVar(value="未设置 (可无底图直接画)")
        ttk.Label(f3, textvariable=self.v_rt_base, foreground="#777",
                  wraplength=170).pack(anchor="w", pady=(2, 6))
        ttk.Separator(f3).pack(fill="x", pady=4)
        ttk.Label(f3, text="③ 保存 / 整体偏移", foreground="#555").pack(anchor="w")
        ttk.Button(f3, text="保存 (含底图, 写回 route.file)",
                   command=self._rt_save).pack(fill="x", pady=2)
        ttk.Button(f3, text="检查路线 (实机自检, 零注入)",
                   command=self._route_check).pack(fill="x", pady=2)
        off = ttk.Frame(f3)
        off.pack(fill="x", pady=2)
        ttk.Label(off, text="偏移").pack(side="left")
        self.v_rt_dx = tk.StringVar(value="0")
        self.v_rt_dy = tk.StringVar(value="0")
        ttk.Entry(off, textvariable=self.v_rt_dx, width=5).pack(side="left", padx=2)
        ttk.Entry(off, textvariable=self.v_rt_dy, width=5).pack(side="left", padx=2)
        ttk.Button(off, text="应用", width=5, command=self._rt_offset).pack(side="left")
        cal = ttk.Frame(f3)
        cal.pack(fill="x", pady=2)
        ttk.Label(cal, text="校准 sx").pack(side="left")
        self.v_rt_sx = tk.StringVar(value="1")
        ttk.Entry(cal, textvariable=self.v_rt_sx, width=4).pack(side="left", padx=1)
        ttk.Label(cal, text="sy").pack(side="left")
        self.v_rt_sy = tk.StringVar(value="1")
        ttk.Entry(cal, textvariable=self.v_rt_sy, width=4).pack(side="left", padx=1)
        cal2 = ttk.Frame(f3)
        cal2.pack(fill="x", pady=2)
        ttk.Label(cal2, text="ox").pack(side="left")
        self.v_rt_cx = tk.StringVar(value="0")
        ttk.Entry(cal2, textvariable=self.v_rt_cx, width=4).pack(side="left", padx=1)
        ttk.Label(cal2, text="oy").pack(side="left")
        self.v_rt_cy = tk.StringVar(value="0")
        ttk.Entry(cal2, textvariable=self.v_rt_cy, width=4).pack(side="left", padx=1)
        ttk.Button(cal2, text="应用校准", width=8,
                   command=self._rt_calib).pack(side="left")
        ttk.Separator(f3).pack(fill="x", pady=4)
        ttk.Label(f3, text="④ 寻路测试 (「选择」平台 → 起点/终点)",
                  foreground="#555", wraplength=170).pack(anchor="w")
        r3 = ttk.Frame(f3)
        r3.pack(fill="x", pady=2)
        ttk.Button(r3, text="起点", width=5, command=self._rt_set_start).pack(side="left")
        ttk.Button(r3, text="终点", width=5, command=self._rt_set_goal).pack(side="left", padx=4)
        ttk.Button(r3, text="寻路", width=5, command=self._rt_test_route).pack(side="left")
        self.v_rt_stat = tk.StringVar(value="-")
        ttk.Label(f3, textvariable=self.v_rt_stat, foreground="#333",
                  wraplength=170, justify="left").pack(anchor="w", pady=(6, 0))
        # 右2: 导航调参 (M7a)
        f4 = ttk.Frame(right, padding=8)
        right.add(f4, text="导航参数")
        for i, (lbl, var) in enumerate((
                ("段式爆发 ms", self.v_rt_burst),
                ("起跳保持 ms (=跳远)", self.v_rt_air),
                ("弧线宽限 s", self.v_rt_airg),
                ("到达容差 px", self.v_rt_tolp),
                ("单步超时 s", self.v_rt_step_to),
                ("单步重试", self.v_rt_retries),
                ("边失败上限", self.v_rt_edgef),
                ("边惩罚成本", self.v_rt_pen),
                ("传送门键", self.v_rt_portal),
                ("瞬移技能键", self.v_rt_tpkey))):
            self._row(f4, i, lbl, var, 10)
        ttk.Checkbutton(f4, text="走路卡死解卡跳 (关=只重按方向不乱跳)",
                        variable=self.v_rt_stuck).grid(
            row=10, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(f4, foreground="#777", wraplength=180, justify="left", text=(
            "走/落/跳/梯/门/瞬移 的执行参数\n"
            "起跳保持越长跳越远; 到达容差含黄点噪声")).grid(
            row=11, column=0, columnspan=2, sticky="w", pady=(4, 0))

        # 启动: 先刷新地图库, 再按 farm.yaml route.file 自动载入
        # (延后到窗口落定, 保证缩放按真实尺寸)
        fname = str((self.cfg.get("route") or {}).get("file") or "")
        self.root.after(300, lambda: self._rt_lib_boot(fname))
        self._rt_counts()

    # ---- 页 怪物识别 (新: 唯一库 mob/_frames + MIMI 引擎) ----
    MOB2_MAX_ROWS = 40          # 一屏最多列 40 只 (864 只全列会建上千控件 -> 界面卡死)

    def _mob2_apply_live(self, why=""):
        """把库里的改动(新截图/新增删的怪)热更新到运行中的检测器

        不调这个 -> 预览/挂机用的还是启动时那份模板, 表现就是"截图之后不生效"。
        """
        ok = False
        try:
            ok = bool(self._reload_mob())
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 热更新检测器失败({why}): {e!r}\n", "err")
            return
        if not ok:
            self._append(f"[mob] 热更新被拒({why}): 参数不合法, 仍是旧检测器\n",
                         "err")
            return
        try:
            _d = getattr(self, "preview_det", None)
            _n = int(getattr(_d, "count", 0) or 0)
            _live = "挂机中" if self._session_live() else "预览"
            self._append(f"[mob] 已按新模板重建检测器({why}): {_n} 张模板, "
                         f"{_live}立即生效\n", "head")
        except Exception:  # noqa: BLE001
            pass

    def _mob2_lib(self):
        try:
            from vision import moblib
            return moblib.lib_dir(self.cfg)
        except Exception:  # noqa: BLE001
            return ""

    def _mob2_frames(self, mid):
        """库里这只怪有多少帧可用 (和检测器同一套筛选: 不含 die, 已去重)"""
        _dn, _files = self._mob2_dir_files(mid) if hasattr(self, "_mob2_cache") \
            else ("", None)
        if _files is not None:
            # 只数**参与识别**的 (取消勾选的写进 _off.json)
            off = self._mob2_read_off(os.path.dirname(_files[0])) if _files else set()
            return sum(1 for f in _files
                       if os.path.basename(f) not in off), _dn
        import os as _os
        lib = self._mob2_lib()
        if not lib:
            return 0, ""
        try:
            from vision.mimi_mob import MimiMobDetector
            ds = [x for x in _os.listdir(lib)
                  if _os.path.isdir(_os.path.join(lib, x)) and not x.startswith("_")
                  and MimiMobDetector.dir_match(str(mid), x)]
        except Exception:  # noqa: BLE001
            ds = []
        if not ds:
            return 0, ""
        n = len([f for f in _os.listdir(_os.path.join(lib, ds[0]))
                 if f.lower().endswith(".png")])
        return n, ds[0]

    def _mob2_cur_map(self):
        try:
            return str(self._cur_map() or "")
        except Exception:  # noqa: BLE001
            return ""

    def _mob2_del(self, mid):
        """从本图怪清单里移除一只"""
        try:
            from vision import moblib
            lib = self._mob2_lib()
            sel = [s for s in moblib.get_selection(lib)
                   if not (str(s) == str(mid) or str(s).startswith(str(mid) + "_"))]
            try:
                moblib.set_selection_for_map(lib, self._mob2_cur_map(), sel)
            except Exception:  # noqa: BLE001
                moblib.set_selection(lib, sel)
            # 关键: 落**黑名单** _selection_off.json —— 否则任何一次
            # 按攻略库重建/换图/热更新 都会从攻略库把它 union 回来(用户实测)
            try:
                moblib.off_add(lib, str(mid))
            except Exception:  # noqa: BLE001
                pass
            # 手动补怪表里也要删, 否则按图重建清单会把这只又装回来
            try:
                from vision.mapmobs import remove_extra
                for _k in (self._mob2_cur_map(), str(mid)):
                    if _k:
                        remove_extra(str(_k), str(mid), self.cfg)
            except Exception:  # noqa: BLE001
                pass
            self._append(f"[mob] 移除 {mid} (本图清单剩 {len(sel)} 种)\n", "head")
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 移除失败: {e}\n", "err")
        self._mob2_apply_live("移除本图怪")
        self._mob2_refresh()

    def _mob2_add(self, mid):
        """把一只怪加进本图怪清单 (手动补 -> 换图也带着)"""
        try:
            from vision import moblib
            moblib.add_to_selection(self.cfg, mid)
            self._append(f"[mob] 加入本图清单: {mid}\n", "head")
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 加入失败: {e}\n", "err")
        self._mob2_apply_live("加入本图怪")
        self._mob2_refresh()

    def _mob2_rebuild(self):
        """按攻略库重建本图清单 (手动加的保留)"""
        try:
            from vision import moblib
            lib = self._mob2_lib()
            cur = self._mob2_cur_map()
            moblib.ensure_selection(self.cfg, self._mob_map_name() or cur,
                                verbose=False)
            self._append(f"[mob] 按攻略库重建清单: 地图={cur or '(未选)'} "
                         f"-> {len(moblib.get_selection(lib))} 种\n", "head")
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 重建失败: {e}\n", "err")
        self._mob2_refresh()

    def _mob2_test(self):
        """▶ 试认当前画面: 跑**本图清单**里每只怪的模板, 报命中数/最高分"""
        try:
            from vision import moblib
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 试认失败: {e}\n", "err")
            return
        lib = self._mob2_lib()
        if not lib:
            self._append("[mob] 试认: 找不到 mob/_frames\n", "err")
            return
        sel = moblib.get_selection(lib)
        if not sel:
            self._append("[mob] 试认: 本图清单是空的 -> 先「按攻略库重建清单」"
                         "或右边「＋加入本图」\n", "err")
            return
        if not self._pv_ensure_live("试认怪物"):
            return
        frame = self._pv_live_frame()
        if frame is None:
            self._append("[mob] 试认: 没取到画面\n", "err")
            return
        # 把"试认实际用的画面"存下来 -> 结果对不上时能直接查画面本身
        try:
            from core.imgio import imwrite_u
            imwrite_u(os.path.join("frames", "test_last.png"), frame)
            self._append(f"[mob] 试认用的画面已存: frames/test_last.png "
                         f"({frame.shape[1]}x{frame.shape[0]})\n", "head")
        except Exception:  # noqa: BLE001
            pass
        self._append(f"[mob] 试认 (库={os.path.basename(lib)}, 清单 {len(sel)} 种) "
                     f"画面 {frame.shape[1]}x{frame.shape[0]}:\n", "head")
        # **小地图过滤** (MIMI 经验: 小地图标记会被当怪 -> 小地图/岩石/木桩误检的主源)
        _ex = []
        try:
            for _lv in (True, False):
                _r = self._roi_rect_px("minimap", _lv)
                if _r:
                    _ex = [tuple(int(v) for v in _r)]
                    break
        except Exception:  # noqa: BLE001
            _ex = []
        if _ex:
            self._append(f"     小地图过滤区: {_ex[0]}\n", "head")
        _made = []
        for mid in sel[:12]:
            try:
                det = moblib.make_detector(self.cfg, verbose=False, only=mid,
                                           exclude=_ex)
            except Exception as e:  # noqa: BLE001
                self._append(f"   {mid}: 造检测器失败 {e}\n", "err")
                continue
            _made.append(det)          # 用完统一 close (每个检测器 16 个线程)
            if not det:
                self._append(f"   {mid}: **找不到可加载的帧** "
                             f"(检查目录编号/名字和 PNG 是否可读)\n", "err")
                continue
            t0 = time.time()
            hits = det.detect(frame)
            ms = (time.time() - t0) * 1000
            mx = max([h["conf"] for h in hits], default=0.0)
            _tag = "ok" if hits else "err"
            self._append(f"   {det.loaded_dirs[0][0] if det.loaded_dirs else mid}: "
                         f"{det.count} 帧 -> 命中 {len(hits)} 处, 最高分 {mx:.3f}, "
                         f"{ms:.0f}ms"
                         + ("" if hits else "  (0 处可能是画面里没有这只怪，或模板不像)")
                         + "\n", _tag)
            # 诊断: MIMI 是单段匹配，不再伪造“粗筛/细复核”两段分数。
            try:
                pr = det.probe(frame, max_tpl=3)
                for _nm, _src, _score, _thr, _pos in pr:
                    self._append(f"        {_src}: 最高分 {_score:.3f} / 阈值 {_thr:.3f}"
                                 + (f" @{_pos}" if _pos else "")
                                 + ("  [过阈值]" if _score >= _thr else "  [低于阈值]")
                                 + f"  ({_nm})\n", "ok" if _score >= _thr else "err")
            except Exception as _e:  # noqa: BLE001
                self._append(f"        (诊断失败: {_e})\n", "err")
        # 试认造的检测器每个带 16 个线程的池 -> 用完必须 close, 否则点一次泄漏 ~192 线程
        for _d in _made:
            try:
                if _d is not None:
                    _d.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            _mo = self.cfg.get("mob") or {}
            _thr = float(_mo.get("detect_conf") or _mo.get("mimi_threshold") or 0.50)
        except Exception:  # noqa: BLE001
            _thr = 0.50
        self._append(f"   (是否命中按每只怪实际阈值判断; 默认 mimi_threshold={_thr:.2f}; "
                     f"0 命中可能是画面里没有这只怪，也可能模板不像)\n", "head")

    def _mob2_refresh(self):
        """刷新左栏(本图清单) + 右栏(帧库搜索)"""
        import os as _os
        # 页面没建过时(比如按钮还没显示)直接返回, 免得 Tk 把异常吞进 stderr
        if not hasattr(self, "mob2_map_frame") \
                or not hasattr(self, "mob2_lib_frame"):
            return
        try:
            from vision import moblib
        except Exception:  # noqa: BLE001
            return
        lib = self._mob2_lib()
        cur = self._mob2_cur_map()
        self.v_mob2_map.set(
            f"当前地图: {cur or '(未选路线)'}\n"
            f"帧库: {lib or '**找不到 mob/_frames**'}")
        # ---- 左: 本图怪清单 ----
        for w in self.mob2_map_frame.winfo_children():
            w.destroy()
        sel = moblib.get_selection(lib) if lib else []
        if not sel:
            ttk.Label(self.mob2_map_frame, foreground="#c00", wraplength=280,
                      justify="left", text=(
                          "清单是空的 ->\n"
                          "① 点「按攻略库重建清单」\n"
                          "② 或右边搜索 ->「＋加入本图」")).grid(
                row=0, column=0, sticky="w", pady=4)
        for i, mid in enumerate(sel):
            n, dn = self._mob2_frames(mid)
            _col = "#0a0" if n >= 4 else ("#e80" if n else "#c00")
            row = ttk.Frame(self.mob2_map_frame)
            row.grid(row=i, column=0, sticky="ew", pady=1)
            # 勾选框 = 是否参与识别 (取消 = 从本图清单移除)
            _v = tk.BooleanVar(value=True)
            ttk.Checkbutton(row, variable=_v,
                            command=lambda m=mid, v=_v: (
                                None if v.get() else self._mob2_del(m))
                            ).pack(side="left")
            ttk.Label(row, text=str(dn or mid), foreground=_col, width=24,
                      anchor="w").pack(side="left")
            _cnt = ttk.Label(row, text=f"{n} 帧", foreground=_col, width=6)
            _cnt.pack(side="left")
            if not hasattr(self, "_mob2_row_of_dir"):
                self._mob2_row_of_dir = {}
            if dn:
                self._mob2_row_of_dir[str(os.path.join(self._mob2_lib(), dn))] = (mid, _cnt)
            ttk.Button(row, text="👁", width=3,
                       command=lambda m=mid: self._mob2_select(m)
                       ).pack(side="left", padx=2)
            ttk.Button(row, text="✂", width=3,
                       command=lambda m=mid: (self._mob2_select(m),
                                              self._mob2_crop_tpl())
                       ).pack(side="left", padx=2)
            ttk.Button(row, text="移除", width=5,
                       command=lambda m=mid: self._mob2_del(m)).pack(side="left", padx=3)
        # ---- 右: 帧库搜索 ----
        for w in self.mob2_lib_frame.winfo_children():
            w.destroy()
        q = str(self.v_mob2_q.get()).strip().lower()
        ds = []
        if lib:
            try:
                ds = sorted(d for d in _os.listdir(lib)
                            if _os.path.isdir(_os.path.join(lib, d))
                            and not d.startswith("_"))
            except Exception:  # noqa: BLE001
                ds = []
        if q:
            ds = [d for d in ds if q in d.lower()]
        self.v_mob2_info.set(
            f"帧库共 {len(ds)} 只"
            + (f" (含关键字 {q!r})" if q else " —— 全部")
            + "; 目录名 = <怪物编号>_<名字>"
            + (f" · **只列前 {self.MOB2_MAX_ROWS} 只, 用搜索缩小范围**"
               if len(ds) > self.MOB2_MAX_ROWS else ""))
        for i, d in enumerate(ds[:self.MOB2_MAX_ROWS]):
            n, _ = self._mob2_frames(d)
            inlist = any(str(s) == str(d.split("_", 1)[0])
                         or str(s) == d or str(s).startswith(str(d.split("_", 1)[0]) + "_")
                         for s in sel)
            row = ttk.Frame(self.mob2_lib_frame)
            row.grid(row=i, column=0, sticky="ew", pady=0)
            _col = "#0a0" if n >= 4 else ("#e80" if n else "#888")
            ttk.Label(row, text=d, foreground=_col, width=30,
                      anchor="w").pack(side="left")
            ttk.Label(row, text=f"{n}帧", foreground=_col, width=6).pack(side="left")
            ttk.Button(row, text="👁", width=3,
                       command=lambda d=d: self._mob2_select(d.split("_", 1)[0])
                       ).pack(side="left", padx=2)
            if inlist:
                ttk.Label(row, text="✔ 已在清单", foreground="#0a0",
                          width=10).pack(side="left")
            else:
                ttk.Button(row, text="＋加入本图", width=10,
                           command=lambda m=d.split("_", 1)[0]: self._mob2_add(m)
                           ).pack(side="left", padx=3)

    def _mob2_search(self):
        self._mob2_refresh()

    # ---------------- 怪物页: 搜索/预览/手动加特征图 ----------------
    def _mob2_miss(self, why):
        self._mob2_cache = None
        self._mob2_cells = {}
        self._mob2_row_of_dir = {}
        self._mob2_refresh()
        self.v_mob2_info.set(str(why))

    def _mob2_clear_q(self):
        self.v_mob2_q.set("")
        self._mob2_cache = None
        self._mob2_refresh()

    def _mob2_dir_files(self, mid):
        """-> (目录名, [png 绝对路径]); 带缓存 (搜索/刷新不再逐行 listdir)"""
        import os as _os
        lib = self._mob2_lib()
        if not lib:
            return "", []
        if getattr(self, "_mob2_cache", None) is None:
            self._mob2_cache = {}
        key = str(mid)
        hit = self._mob2_cache.get(key)
        if hit is not None:
            return hit
        try:
            from vision.mimi_mob import MimiMobDetector
            dirs = [x for x in _os.listdir(lib)
                    if _os.path.isdir(_os.path.join(lib, x)) and not x.startswith("_")
                    and MimiMobDetector.dir_match(key, x)]
        except Exception:  # noqa: BLE001
            dirs = []
        if not dirs:
            out = ("", [])
        else:
            d = sorted(dirs)[0]
            dp = _os.path.join(lib, d)
            try:
                files = sorted(_os.path.join(dp, f) for f in _os.listdir(dp)
                               if f.lower().endswith((".png", ".bmp")))
            except OSError:
                files = []
            out = (d, files)
        self._mob2_cache[key] = out
        return out

    # ---------- 参与识别的勾选 (mob/_frames/<怪>/_off.json) ----------
    @staticmethod
    def _mob2_read_off(dirpath):
        """该怪目录里"不参与识别"的文件名集合"""
        import json
        try:
            with open(os.path.join(dirpath, "_off.json"), encoding="utf-8") as f:
                return set(json.load(f) or [])
        except Exception:  # noqa: BLE001
            return set()

    @staticmethod
    def _mob2_write_off(dirpath, off):
        import json
        try:
            p = os.path.join(dirpath, "_off.json")
            if not off:
                if os.path.isfile(p):
                    os.remove(p)          # 全勾选 -> 不留文件
                return True
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                json.dump(sorted(off), f, ensure_ascii=False, indent=1)
            os.replace(tmp, p)
            return True
        except Exception:  # noqa: BLE001
            return False

    def _mob2_del_file(self, path):
        """删除一张模板图 (截图截坏的/不要的)"""
        import os as _os
        base = _os.path.basename(str(path))
        try:
            from tkinter import messagebox as _mb
            if not _mb.askyesno("删除模板", f"删除这张模板？\n\n{base}"):
                return
        except Exception:  # noqa: BLE001
            pass
        try:
            _os.remove(str(path))
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 删除失败 {base}: {e!r}\n", "err")
            return
        self._mob2_cache = None
        self._append(f"[mob] 已删除模板 {base}\n", "head")
        self._mob2_apply_live("删除模板")
        try:
            self._mob2_preview()
            self._mob2_refresh()
        except Exception:  # noqa: BLE001
            pass

    def _mob2_toggle(self, path, on=None, var=None):
        """勾选/取消一张图 (参不参与识别)。on=None -> 取反"""
        import os as _os
        d = _os.path.dirname(str(path))
        name = _os.path.basename(str(path))
        off = self._mob2_read_off(d)
        cur_on = name not in off
        new_on = (not cur_on) if on is None else bool(on)
        if new_on == cur_on:
            return
        if new_on:
            off.discard(name)
        else:
            off.add(name)
        if var is not None:
            try:
                var.set(new_on)
            except Exception:  # noqa: BLE001
                pass
        if not self._mob2_write_off(d, off):
            self.v_mob2_pv.set("写入 _off.json 失败 (只读?)")
            return
        self._mob2_cache = None
        # 只更新这一格的观感 + 该怪的帧数标签, **不重建整页**
        # (以前每次勾选都 _mob2_refresh() 重建左右两栏 -> 点一下卡一次)
        cell = (getattr(self, "_mob2_cells", None) or {}).get(str(path))
        if cell is not None:
            box, nlbl, _v = cell
            try:
                box.configure(bg="#22d3ce" if new_on else "#2b333d",
                              highlightbackground="#bbb")
                nlbl.configure(fg=("#06c" if name.lower().startswith("manual_")
                                   else "#666") if new_on else "#999")
            except Exception:  # noqa: BLE001
                pass
        self._mob2_update_counts(d)

    def _mob2_update_counts(self, dirpath):
        """勾选变化后只刷新该怪在左栏的帧数标签 (不重建列表)"""
        hit = (getattr(self, "_mob2_row_of_dir", None) or {}).get(str(dirpath))
        if not hit:
            return
        mid, lbl = hit
        try:
            n, _dn = self._mob2_frames(mid)
            lbl.configure(text=f"{n} 帧",
                          foreground="#0a0" if n >= 4 else ("#e80" if n else "#c00"))
        except Exception:  # noqa: BLE001
            pass

    def _mob2_select(self, mid):
        """点 👁: 选中并预览这只怪的帧图"""
        self._mob2_sel = mid
        self._mob2_preview()

    def _mob2_preview(self, mid=None):
        mid = self._mob2_sel if mid is None else mid
        self._mob2_sel = mid
        # 刚存过裁片/刚建了目录时, 目录缓存可能是旧的 -> 预览会显示"没有图片"
        self._mob2_cache = None
        for w in self.mob2_pv_frame.winfo_children():
            w.destroy()
        self._mob2_thumbs = []
        self._mob2_cells = {}
        if not mid:
            self.v_mob2_pv.set("未选中 —— 点左栏的 👁")
            return
        dn, files = self._mob2_dir_files(mid)
        if not files:
            self.v_mob2_pv.set(f"{dn or mid}: 还没有帧图/特征图")
            ttk.Label(self.mob2_pv_frame, foreground="#c00",
                      text="没有图片。点「＋加特征图」从文件里添加。").grid(
                row=0, column=0, sticky="w", pady=4)
            return
        _n_manual = sum(1 for f in files
                        if os.path.basename(f).lower().startswith("manual_"))
        off = self._mob2_read_off(os.path.dirname(files[0]))
        _n_on = sum(1 for f in files if os.path.basename(f) not in off)
        try:
            _mir = "开" if bool((self.cfg.get("mob") or {}).get("flip", True)) \
                else "关"
        except Exception:  # noqa: BLE001
            _mir = "?"
        self.v_mob2_pv.set(f"{dn}  ({_n_on}/{len(files)} 参与识别, "
                           f"手动 {_n_manual}, 镜像={_mir})")
        per = 4
        for i, f in enumerate(files[:24]):
            ph = self._mob2_thumb(f)
            if ph is None:
                continue
            self._mob2_thumbs.append(ph)
            base = os.path.basename(f)
            _on = base not in off
            _man = base.lower().startswith("manual_")
            cell = ttk.Frame(self.mob2_pv_frame)
            cell.grid(row=i // per, column=i % per, padx=2, pady=2)
            # 固定 76x76 的画布: 各格尺寸一致, 最后一排不会被裁/挡
            box = tk.Canvas(cell, width=76, height=76, highlightthickness=1,
                            highlightbackground="#bbb",
                            bg="#22d3ce" if _on else "#2b333d")
            box.pack()
            box.create_image(38, 38, image=ph, anchor="center")
            box.bind("<Button-1>", lambda _e, p=f: self._mob2_toggle(p))
            _v = tk.BooleanVar(value=_on)
            _cb = ttk.Checkbutton(cell, variable=_v, text="参与",
                                  command=lambda p=f, v=_v: self._mob2_toggle(
                                      p, v.get(), var=v))
            _cb.pack(anchor="w", pady=(1, 0))
            _row = ttk.Frame(cell)
            _row.pack(anchor="w")
            _nlbl = tk.Label(_row, text=base[:12],
                             fg=("#06c" if _man else "#666") if _on else "#999",
                             font=("Consolas", 7), width=11, anchor="w")
            _nlbl.pack(side="left")
            ttk.Button(_row, text="✕", width=2,
                       command=lambda p=f: self._mob2_del_file(p)
                       ).pack(side="left")
            self._mob2_cells[str(f)] = (box, _nlbl, _v)

    def _mob2_thumb(self, path, px=64):
        """读一张图 -> 缩略 PhotoImage (透明底铺白, 和识别时的灰底一致)"""
        import numpy as np
        try:
            img = cv2.imdecode(np.fromfile(path, dtype=np.uint8),
                               cv2.IMREAD_UNCHANGED)
        except Exception:  # noqa: BLE001
            return None
        if img is None:
            return None
        try:
            if img.ndim == 3 and img.shape[2] == 4:
                a = (img[:, :, 3:4].astype(np.float32) / 255.0)
                img = (img[:, :, :3].astype(np.float32) * a
                       + 255.0 * (1.0 - a)).astype(np.uint8)
            elif img.ndim == 2:
                img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
            h, w = img.shape[:2]
            s = float(px) / float(max(h, w, 1))
            img = cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))),
                             interpolation=cv2.INTER_AREA)
            cv2.copyMakeBorder(img, 0, 0, 0, 0, cv2.BORDER_CONSTANT)
            ok, buf = cv2.imencode(".ppm", img)
            if not ok:
                return None
            return tk.PhotoImage(master=self.nb, data=buf.tobytes(), format="PPM")
        except Exception:  # noqa: BLE001
            return None

    def _mob2_check_scale(self):
        """用当前画面给选中怪的模板试不同缩放系数 -> 报最佳 k 与分数"""
        import numpy as np
        mid = self._mob2_sel
        if not mid:
            self._append("[mob] 先点 👁 选一只怪, 再测缩放\n", "err")
            return
        fr = self._roi_frame()
        if fr is None:
            self._append("[mob] 没有实时画面 (先开预览或挂机)\n", "err")
            return
        dn, files = self._mob2_dir_files(mid)
        if not files:
            self._append(f"[mob] {dn or mid} 没有模板图\n", "err")
            return
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY) if fr.ndim == 3 else fr
        h, w = g.shape[:2]
        roi = g[int(h * 0.22):int(h * 0.95), :]        # 去掉顶部 UI/小地图
        scores = {}
        for f in files[:4]:
            t = cv2.imdecode(np.fromfile(f, dtype=np.uint8),
                             cv2.IMREAD_GRAYSCALE)
            if t is None:
                continue
            for k10 in range(8, 21, 2):                 # 0.8 ~ 2.0
                k = k10 / 10.0
                tt = cv2.resize(t, None, fx=k, fy=k,
                                interpolation=cv2.INTER_CUBIC)
                if tt.shape[0] >= roi.shape[0] or tt.shape[1] >= roi.shape[1]:
                    continue
                r = cv2.matchTemplate(roi, tt, cv2.TM_CCOEFF_NORMED)
                _mn, mx, _ml, _xl = cv2.minMaxLoc(r)
                if mx > scores.get(k, 0.0):
                    scores[k] = float(mx)
        if not scores:
            self._append("[mob] 模板太小/画面太小, 无法测缩放\n", "err")
            return
        best_k = max(scores, key=lambda k: scores[k])
        cur = 0.0
        try:
            cur = float(((self.cfg.get("mob") or {}).get("mimi_lib_scale")
                         or 0.0))
        except (TypeError, ValueError):
            cur = 0.0
        detail = " ".join(f"{k:.1f}:{scores[k]:.2f}" for k in sorted(scores))
        self._append(
            f"[mob] 模板缩放自检 {dn} (取前 {min(4, len(files))} 张): "
            f"最佳 k={best_k:.1f} (score {scores[best_k]:.2f}) "
            f"当前 mimi_lib_scale={cur:.2f}\n    {detail}\n", "head")
        if cur and abs(best_k - cur) >= 0.2:
            self._append(
                f"[mob] 建议: 把 mob.mimi_lib_scale 改成 {best_k:.1f} "
                f"再点「重载模板/参数」(当前 {cur:.2f} 与最佳差得多)\n", "err")
        elif best_k == 1.0:
            self._append("[mob] 结论: 这批模板是 1:1 截图, 不需要缩放\n", "head")
        else:
            self._append(
                f"[mob] 结论: 模板约为画面的 1/{best_k:.2f}, 需要放大 "
                f"{best_k:.1f}x (当前 {cur:.2f} "
                f"{'已合适' if cur and abs(best_k - cur) < 0.2 else '需调整'})\n",
                "head")

    def _mob2_open_dir(self):
        mid = self._mob2_sel
        dn, _files = self._mob2_dir_files(mid) if mid else ("", [])
        lib = self._mob2_lib()
        if not lib:
            self.v_mob2_pv.set("找不到 mob/_frames")
            return
        target = os.path.join(lib, dn) if dn else lib
        try:
            os.startfile(target)           # noqa: S606 — Windows 资源管理器
        except Exception as e:  # noqa: BLE001
            self.v_mob2_pv.set(f"打开失败: {e!r}")

    def _mob2_new_dir(self):
        """用右栏搜索框里的名字新建怪目录 (攻略库里没有的怪也能加)"""
        import os as _os
        name = str(self.v_mob2_q.get() or "").strip()
        if not name:
            self._append("[mob] 新建怪目录: 先在右栏搜索框里输入怪名\n", "err")
            return
        try:
            from vision import moblib
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 新建失败: {e!r}\n", "err")
            return
        lib = self._mob2_lib()
        if not lib:
            self._append("[mob] 新建失败: 找不到截图库\n", "err")
            return
        # 目录用 <编号>_<名字>: 编号能从攻略库查到就补上,
        # 这样清单里存编号/名字都能反查到同一个目录, 列表也能显示名字
        _code = ""
        try:
            from vision.mapmobs import mob_id_by_name
            _code = mob_id_by_name(name)
        except Exception:  # noqa: BLE001
            _code = ""
        dirname = (f"{_code}_{name}" if _code else name)
        d = _os.path.join(lib, dirname)
        try:
            _os.makedirs(d, exist_ok=True)
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 建目录失败: {e!r}\n", "err")
            return
        try:
            moblib.add_to_selection(self.cfg, dirname, verbose=False)
        except Exception:  # noqa: BLE001
            pass
        self._mob2_cache = None
        self._mob2_apply_live(f"新建目录 {name}")
        self._append(f"[mob] 已新建怪目录 {dirname} 并加入本图清单 —— "
                     f"到 ② 里点它这行的 ✂ 截一张图\n", "head")
        try:
            self._mob2_select(name)
        except Exception:  # noqa: BLE001
            pass
        self._mob2_refresh()

    def _mob2_seed_from_guide(self):
        """按攻略库给本图建"空的怪目录"并加入清单 (新库=纯自截图时的入口)"""
        import os as _os
        try:
            from vision import moblib
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 建清单失败: {e!r}\n", "err")
            return
        lib = self._mob2_lib()
        cur = self._mob2_cur_map() or self._mob_map_name()
        if not lib or not cur:
            self._append("[mob] 建清单: 先选一张地图\n", "err")
            return
        # 注意: select_for_map 会**按库里已存在的目录过滤**, 新库是空的 -> 永远返回空。
        # 建清单阶段要的是"攻略库里这张图有哪些怪", 所以直接读 DB。
        names = []
        try:
            import json as _json
            import io as _io
            _db = _json.load(_io.open("vision/templates/map_mobs.json",
                                     encoding="utf-8"))
            _ids = (_db.get("by_name") or {}).get(str(cur)) or []
            _maps = _db.get("maps") or {}
            _seen = []
            for _mid in _ids[:1]:
                _m = _maps.get(str(_mid)) or {}
                for _x in (_m.get("mobs") or []):
                    _nm = str(_x.get("name") or "").strip()
                    _id = str(_x.get("id") or "").strip()
                    if not _nm:
                        continue
                    _lab = (str(int(_id)).zfill(7) + "_" + _nm) if _id.isdigit() else _nm
                    if _lab not in _seen:
                        _seen.append(_lab)
            names = _seen
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 攻略库查询失败: {e!r}\n", "err")
        if not names:
            self._append(f"[mob] 攻略库没有「{cur}」的怪名 —— 用右栏搜索手工建\n",
                         "err")
        made = 0
        for nm in names:
            d = _os.path.join(lib, str(nm))
            if not _os.path.isdir(d):
                try:
                    _os.makedirs(d, exist_ok=True)
                    made += 1
                except Exception:  # noqa: BLE001
                    continue
            try:
                moblib.add_to_selection(self.cfg, str(nm), verbose=False)
            except Exception:  # noqa: BLE001
                pass
        try:
            from vision import moblib as _ml
            _ml.set_selection_for_map(self._mob2_lib(),
                                      self._mob2_cur_map(),
                                      _ml.get_selection(self._mob2_lib()))
        except Exception:  # noqa: BLE001
            pass
        self._mob2_cache = None
        self._mob2_apply_live("按攻略库建清单")
        self._append(f"[mob] 已按攻略库给「{cur}」建好 {len(names)} 只怪的目录 "
                     f"(新建 {made} 个) —— 现在到 ② 里逐只点 ✂ 截图\n", "head")
        self._mob2_refresh()

    def _mob2_autothr(self):
        """按当前画面给"本图清单"里每只怪算阈值 -> 写 <库>/_thresholds.json

        阈值 = 最高分 × 0.92 (夹在 0.30~0.92);
        最高分 < 0.40 判为"模板与画面不匹配", 只告警不硬给 (否则满屏误报)。
        """
        try:
            from vision import moblib
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 自动定阈值失败: {e!r}\n", "err")
            return
        lib = self._mob2_lib()
        if not lib:
            self._append("[mob] 自动定阈值: 找不到怪物库\n", "err")
            return
        frame = None
        try:
            frame = self._pv_live_frame()
        except Exception:  # noqa: BLE001
            frame = None
        if frame is None:
            try:
                from core.imgio import imread_u
                frame = imread_u(os.path.join("frames", "test_last.png"))
            except Exception:  # noqa: BLE001
                frame = None
        if frame is None:
            self._append("[mob] 自动定阈值: 没有可用画面 (先开预览/点一次试认)\n",
                         "err")
            return
        sel = moblib.get_selection(lib) or []
        if not sel:
            self._append("[mob] 自动定阈值: 本图清单是空的\n", "err")
            return
        self._append(f"[mob] 自动定阈值: 画面 {frame.shape[1]}x{frame.shape[0]}, "
                     f"清单 {len(sel)} 种\n", "head")
        ok_n, low = 0, []
        for mid in sel[:16]:
            det = None
            try:
                det = moblib.make_detector(self.cfg, verbose=False, only=mid,
                                           exclude=None)
                if not det:
                    self._append(f"   {mid}: 没有可加载的帧\n", "err")
                    continue
                best, src = 0.0, ""
                pr = det.probe(frame, max_tpl=max(1, int(getattr(det, "count", 8))))
                for _nm, _s, _sc, _thr, _pos in (pr or []):
                    if float(_sc) > best:
                        best, src = float(_sc), str(_s)
                dname = str(det.loaded_dirs[0][0]) if det.loaded_dirs else str(mid)
            except Exception as e:  # noqa: BLE001
                self._append(f"   {mid}: 探测失败 {e!r}\n", "err")
                continue
            finally:
                if det is not None:
                    det.close()
            if best < 0.40:
                low.append((mid, best))
                self._append(f"   {mid}: 最高分 {best:.3f} ({src}) -> 模板与画面"
                             f"不匹配, 不给阈值; 用 ✂ 从当前画面补模板\n", "err")
                continue
            thr = max(0.30, min(0.92, round(best * 0.92, 2)))
            moblib.save_threshold(lib, dname, thr)
            ok_n += 1
            self._append(f"   {mid}: 最高分 {best:.3f} -> 阈值 {thr:.2f}  ({dname})\n",
                         "ok")
        self._append(f"[mob] 自动定阈值完成: 写好 {ok_n} 只, 模板不匹配 {len(low)} 只"
                     f"（已存 _thresholds.json，立即生效）\n", "head" if ok_n else "err")
        try:
            self._reload_mob()
        except Exception:  # noqa: BLE001
            pass

    def _mobtpl_expand(self, frame, crop, dp, dn, seq, limit=6):
        """用一张裁片在画面里找同类位置, 各裁一张存进同目录 (灰度 CCOEFF)"""
        import os as _os
        if not limit or frame is None or crop is None:
            return []
        try:
            import cv2
            from core.imgio import imwrite_u
        except Exception:  # noqa: BLE001
            return []
        g = frame if frame.ndim == 2 else cv2.cvtColor(frame[:, :, :3],
                                                     cv2.COLOR_BGR2GRAY)
        out = []
        seen = []
        try:
            # 原裁片位置也当作"已占", 免得重复存同一只
            seen.append((self._pv_geom or (0, 0))[:2])
        except Exception:  # noqa: BLE001
            pass
        _seen_sig = set()
        try:
            import hashlib as _hl
            import numpy as _npx
            for _f in [x for x in _os.listdir(dp)
                       if x.lower().endswith((".bmp", ".png"))]:
                try:
                    _b = open(_os.path.join(dp, _f), "rb").read()
                    _im = cv2.imdecode(_npx.frombuffer(_b, _npx.uint8),
                                       cv2.IMREAD_COLOR)
                    if _im is not None:
                        _seen_sig.add(_hl.sha1(_im.tobytes()).hexdigest())
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass
        tried = [(1.0, 0.86), (0.92, 0.86), (1.08, 0.86)]
        for k, conf in tried:
            t = crop if abs(k - 1.0) < 1e-6 else cv2.resize(
                crop, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
            gt = cv2.cvtColor(t[:, :, :3], cv2.COLOR_BGR2GRAY)
            if gt.shape[0] >= g.shape[0] or gt.shape[1] >= g.shape[1]:
                continue
            res = cv2.matchTemplate(g, gt, cv2.TM_CCOEFF_NORMED)
            for _ in range(max(1, limit)):
                _mn, _mx, _mnl, _mxl = cv2.minMaxLoc(res)
                if _mx < conf:
                    break
                x, y = _mxl
                w, h = gt.shape[1], gt.shape[0]
                res[max(0, y - h // 2):y + h // 2 + 1,
                    max(0, x - w // 2):x + w // 2 + 1] = -1.0
                if any(abs(x - sx) < w * 0.6 and abs(y - sy) < h * 0.6
                       for sx, sy in seen):
                    continue
                seen.append((x, y))
                # 自检: 这张也必须在画面里精确自匹配 (防止把石头存成模板)
                _pc = frame[y:y + h, x:x + w]
                _sc = float(_mx)      # 这一档的最高分就是它自己的匹配分
                # 内容去重: 同一张图存两遍会被检测器当"重复"丢掉, 白白浪费槽位
                try:
                    import hashlib as _hl
                    _sig = _hl.sha1(_pc.tobytes()).hexdigest()
                    if _sig in _seen_sig:
                        continue
                    _seen_sig.add(_sig)
                except Exception:  # noqa: BLE001
                    pass
                if _pc.size == 0 or _sc < 0.90:
                    continue
                seq += 1
                p = _os.path.join(dp, f"crop{seq:02d}.bmp")
                imwrite_u(p, _pc)
                out.append(p)
                if len(out) >= limit:
                    return out
        return out

    def _mob2_crop_tpl(self):
        try:
            return self._mob2_crop_tpl_inner()
        except Exception as e:  # noqa: BLE001
            import traceback
            tb = traceback.format_exc().strip().splitlines()[-1]
            self._append(f"[mob] 框选加模板异常: {e!r} ({tb})\n", "err")
            return None

    def _mob2_crop_tpl_inner(self):
        """从**当前画面**框选一块 -> 存成选中那只怪的模板帧

        用途: 攻略库/旧模板和本客户端渲染不一致时 (实测 石膏犬 最高只有 0.73,
        野猪能到 0.889), 直接用真实画面补模板 —— 比调阈值有用。
        """
        import os as _os
        # 缺状态属性 -> 直接 AttributeError, Tk 会把异常吞进 stderr(打包后看不见)
        # 补一次状态(幂等), 再往下走
        try:
            if getattr(self, "_mob2_cache", None) is None:
                self._mob2_state_init(getattr(self, "mob2_map_frame", self.root))
        except Exception:  # noqa: BLE001
            pass
        mid = getattr(self, "_mob2_sel", None)
        _lib = self._mob2_lib()
        # 没选中 -> 自动挑一只: 清单第一只, 其次右栏搜索框里的名字
        if not mid and _lib:
            try:
                from vision import moblib as _ml
                _sel = _ml.get_selection(_lib) or []
                if _sel:
                    mid = str(_sel[0])
            except Exception:  # noqa: BLE001
                pass
        if not mid:
            _q = str(getattr(self, "v_mob2_q", None).get() if getattr(
                self, "v_mob2_q", None) else "").strip()
            if _q:
                mid = _q
        if not mid:
            try:
                from tkinter import messagebox as _mb
                _mb.showwarning(
                    "框选加模板",
                    "还没有选中要往哪只怪里存模板。\n\n"
                    "先在「② 本图怪清单」点一只怪（或用 ✂ 那一行），\n"
                    "或者在右栏搜索框里输入怪名 + 「＋ 建目录」。")
            except Exception:  # noqa: BLE001
                pass
            self._append("[mob] 框选模板: 没有选中的怪（已弹提示）\n", "err")
            return
        # 目录不在就建一个（新名字也能直接存）
        try:
            if _lib and not _os.path.isdir(_os.path.join(_lib, str(mid))):
                _os.makedirs(_os.path.join(_lib, str(mid)), exist_ok=True)
        except Exception:  # noqa: BLE001
            pass
        frame = None
        try:
            frame = self._pv_live_frame()
        except Exception:  # noqa: BLE001
            frame = None
        if frame is None:
            try:
                from core.imgio import imread_u
                frame = imread_u(_os.path.join("frames", "test_last.png"))
            except Exception:  # noqa: BLE001
                frame = None
        if frame is None:
            try:
                from tkinter import messagebox as _mb
                _mb.showwarning("框选加模板",
                                "没有可用画面。\n\n先打开预览（或点一次「试认」）。")
            except Exception:  # noqa: BLE001
                pass
            self._append("[mob] 框选模板: 没有可用画面（已弹提示）\n", "err")
            return
        try:
            import cv2
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 框选模板失败: {e!r}\n", "err")
            return
        win = "框选怪物模板 — 拖框圈住**整只**怪, 回车确认 (ESC 取消)"
        # 1920x1080 直接给 selectROI 会显示不全/坐标错位 (实测裁出来的是怪的一只眼睛):
        # 先缩到 1280 宽显示, 选完再按比例换算回原图坐标
        try:
            _disp_w = 1280
            _k = frame.shape[1] / float(_disp_w)
            _disp = cv2.resize(frame, (_disp_w, int(frame.shape[0] / _k)),
                               interpolation=cv2.INTER_AREA)
            r = cv2.selectROI(win, _disp, showCrosshair=True, fromCenter=False)
            cv2.destroyWindow(win)
            r = [int(round(v * _k)) for v in r]
            self._append(f"[mob] 框选换算: 显示 {_disp.shape[1]}x{_disp.shape[0]} "
                         f"-> 原图 x{_k:.2f}\n", "head")
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 框选窗口出错: {e!r}\n", "err")
            return
        x, y, w, h = (int(v) for v in r)
        if w < 6 or h < 6:
            self._append("[mob] 框选模板: 取消了 (框太小或按了 ESC)\n", "head")
            return
        crop = frame[y:y + h, x:x + w]
        # 尺度: 裁片是 1920 画面原生像素, **原样存**, 再给它单独记 _scales.json=1.0。
        # 检测器里 模板px×scale×k 与 画面px×scale 就同尺度 -> 框正好框住整只怪。
        # (以前按 1/lib_scale 缩, 结果框只有半个怪 = 用户说的"框不对")
        dn, files = self._mob2_dir_files(mid)
        if not dn:
            self._append(f"[mob] 框选模板: 找不到 {mid} 的目录\n", "err")
            return
        dp = _os.path.join(self._mob2_lib(), dn)
        n = len(files) + 1
        p = _os.path.join(dp, f"crop{n:02d}.bmp")
        # 自检: 这张裁片必须在**同一张画面**里能精确自匹配 (1:1 灰度 CCOEFF)
        _self = 0.0
        try:
            _g = cv2.cvtColor(frame[:, :, :3], cv2.COLOR_BGR2GRAY)
            _gt = cv2.cvtColor(crop[:, :, :3], cv2.COLOR_BGR2GRAY)
            if _gt.shape[0] < _g.shape[0] and _gt.shape[1] < _g.shape[1]:
                _res = cv2.matchTemplate(_g, _gt, cv2.TM_CCOEFF_NORMED)
                _self = float(_res.max())
        except Exception:  # noqa: BLE001
            _self = 0.0
        if _self and _self < 0.90:
            self._append(f"[mob] 这张裁片自匹配只有 {_self:.2f} (<0.90) -> 位置/尺寸不对"
                         f"（多半是把窗口缩放当成了原图），已丢弃。"
                         f"请重新框: 在弹窗里把**整只怪**圈住, 别只圈一部分\n", "err")
            return
        try:
            from core.imgio import imwrite_u
            imwrite_u(p, crop)
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 保存模板失败: {e!r}\n", "err")
            return
        try:
            from vision import moblib as _ml
            _ml.save_scale(self._mob2_lib(), dn, 1.0)
            self._append(f"[mob] {dn} 的库尺度已记为 1.00 (画面原生裁片)"
                         f" -> 框会正好框住整只怪\n", "head")
        except Exception:  # noqa: BLE001
            pass
        # ---- 自动扩展: 用这张裁片在画面里再找同类, 各存一张 ----
        try:
            _made = self._mobtpl_expand(frame, crop, dp, dn, n,
                                       int(self.cfg.get("mob", {}).get(
                                           "mimi_expand_max", 6) or 0))
            if _made:
                self._append(f"[mob] 自动扩展: {dn} 又存了 {len(_made)} 张同类模板"
                             f"（同屏同类，可直接用）\n", "head")
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 自动扩展失败(不影响已存的这张): {e!r}\n", "err")
        self._mob2_apply_live(f"新增 {dn} 模板")   # 立即用新模板识别
        self._mob2_cache = None              # 目录文件列表已变, 清缓存
        self._append(f"[mob] 已存入模板: {dn}/crop{n:02d}.bmp "
                     f"({w}x{h} @({x},{y})) — 建议再框 2~3 张不同姿态, "
                     f"然后点「试认」看分数是否上 0.85\n", "head")
        self._mob2_refresh()

    def _mob2_add_features(self):
        """给选中的怪手动加模板图 (多选 PNG, 去重后复制进它的目录)"""
        import hashlib
        import shutil
        mid = self._mob2_sel
        if not mid:
            self.v_mob2_pv.set("先在左栏点 👁 选一只怪")
            return
        dn, files = self._mob2_dir_files(mid)
        lib = self._mob2_lib()
        if not dn or not lib:
            self.v_mob2_pv.set("这只怪还没有目录: 先「＋加入本图」再试")
            return
        picks = filedialog.askopenfilenames(
            title=f"给 {dn} 添加特征图 (可多选)",
            filetypes=[("图片 (PNG/BMP)", "*.png *.bmp"),
                       ("PNG", "*.png"), ("BMP", "*.bmp"),
                       ("所有文件", "*.*")])
        if not picks:
            return
        dpath = os.path.join(lib, dn)

        def _md5(p):
            try:
                with open(p, "rb") as f:
                    return hashlib.md5(f.read()).hexdigest()
            except OSError:
                return ""

        have = {_md5(p) for p in files if _md5(p)}
        n_add = n_dup = n_bad = 0
        for src in picks:
            if not str(src).lower().endswith((".png", ".bmp")):
                n_bad += 1
                continue
            h = _md5(src)
            if h and h in have:
                n_dup += 1
                continue
            base = os.path.basename(str(src))
            name = base if base.lower().startswith("manual_") else "manual_" + base
            dst = os.path.join(dpath, name)
            i = 1
            while os.path.exists(dst):
                i += 1
                dst = os.path.join(dpath, f"manual_{i}_{base}")
            try:
                shutil.copy2(src, dst)
                have.add(h)
                n_add += 1
            except Exception:  # noqa: BLE001
                n_bad += 1
        self._mob2_cache = None                # 帧数变了 -> 缓存作废
        self._mob2_refresh()
        self._mob2_preview(mid)
        msg = f"已加 {n_add} 张"
        if n_dup:
            msg += f", 跳过重复 {n_dup}"
        if n_bad:
            msg += f", 失败/非PNG {n_bad}"
        self.v_mob2_pv.set(f"{dn}: {msg} (重开挂机生效)")

