# -*- coding: utf-8 -*-
"""地图诊断页 v2: 直接在**同一页**里创建卡片 + 画布/信息面板

教训: Tk 不允许跨父容器搬控件 —— `grid(in_=...)` / `pack(in_=...)` 只能挂到
      **当前父控件的子孙**上, 跨页面会报 "can't put ... inside ..."。
      所以这里不搬控件, 而是在本页新建同名属性 (mv_cv / mv_txt / mv_img_id),
      让 mapview 的定时器 (_mv_tick -> _mv_draw) 直接画到新画布上。
"""
from __future__ import annotations

import tkinter as tk

from ui import theme as T
from ui.widgets import Card, CheckSquare, PillButton


class MapDiagPageMixin:
    def _tab_mapview_cards(self, fr) -> None:
        """替代旧的 _tab_mapview: 卡片式布局, 属性名保持一致"""
        fr.rowconfigure(0, weight=1)
        fr.columnconfigure(0, weight=1)

        wrap = tk.Frame(fr, bg=T.BG_APP)
        wrap.grid(row=0, column=0, sticky="nsew", padx=14, pady=12)

        # ---- 工具卡 ----
        bar = Card(wrap, "工具", pad=12)
        bar.pack(fill="x")
        row = tk.Frame(bar.body, bg=T.BG_CARD)
        row.pack(fill="x")
        # 2026-11-23: 这里原来**重新创建**了同名变量, 于是 mapview 工具栏上的
        # 同名勾选和新变量脱钩 ("点了没反应")。改成复用已存在的那个。
        if not hasattr(self, "v_mv_live"):
            self.v_mv_live = tk.BooleanVar(value=True)
        CheckSquare(row, "跟随挂机 (实时)", self.v_mv_live).pack(side="left",
                                                              padx=(0, 20))
        if not hasattr(self, "v_mv_labels"):
            self.v_mv_labels = tk.BooleanVar(value=True)
        CheckSquare(row, "标注 id", self.v_mv_labels).pack(side="left",
                                                          padx=(0, 20))
        PillButton(row, "重载路线", command=self._mv_reload, kind="ghost",
                   width=110, height=28).pack(side="left")
        self.lbl_mv = tk.Label(row, text="—", bg=T.BG_CARD, fg=T.TEXT_MUTED,
                               font=T.F_SM)
        self.lbl_mv.pack(side="left", padx=14)
        tk.Label(bar.body,
                 text="绿=平台 青=绳梯 黄=起跳\n橙=下跳 红点=角色 品红=当前步目标",
                 justify="left",
                 bg=T.BG_CARD, fg=T.TEXT_MUTED, font=T.F_CAP).pack(
            anchor="w", pady=(8, 0))

        # ---- 画布 + 信息面板 ----
        body = tk.Frame(wrap, bg=T.BG_APP)
        body.pack(fill="both", expand=True, pady=(10, 0))
        lc = Card(body, "小地图 + 路线 + 黄点", pad=12, autosize=False)
        lc.pack(side="left", fill="both", expand=True, padx=(0, 10))
        self.mv_cv = tk.Canvas(lc.body, highlightthickness=0, bg=T.BG_APP, bd=0)
        self.mv_cv.pack(fill="both", expand=True)
        self.mv_photo = None
        self.mv_img_id = self.mv_cv.create_image(0, 0, anchor="nw")

        rc = Card(body, "元素 / 坐标", pad=12, autosize=False)
        rc.configure(width=430)
        rc.pack(side="left", fill="y")
        self.mv_txt = tk.Text(rc.body, width=46, height=22, wrap="none",
                              font=("Consolas", 9), bg=T.BG_CARD, fg=T.TEXT,
                              insertbackground=T.ACCENT, relief="flat",
                              highlightthickness=0)
        self.mv_txt.pack(fill="both", expand=True)

        # ---- 状态初始化 + 启动刷新 ----
        self._mv_key = None
        self._mv_rm = None
        self._mv_base = None
        self._mv_after = None
        self._mv_err_n = 0
        try:
            self._mv_tick(force=True)
        except Exception as e:  # noqa: BLE001
            print(f"[ui] 诊断页启动失败: {e!r}")
