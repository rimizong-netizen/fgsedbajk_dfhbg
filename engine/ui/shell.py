# -*- coding: utf-8 -*-
"""外壳: 左侧导航 + 顶部品牌栏 + 底部状态栏 (对齐 MaiDuDu run.exe 的布局)

    ┌────────────────────────────────────────────────────────────┐
    │ 品牌标题 / 副标题                        [地图] [状态]      │  topbar 56px
    ├──────────┬─────────────────────────────────────────────────┤
    │ 导航     │  内容区 (各页面)                                 │
    │ 控制中心 │                                                  │
    │ 状态监视 │                                                  │
    │ ...      │                                                  │
    ├──────────┴─────────────────────────────────────────────────┤
    │ 状态栏: 地图 / 版本 / 提示                                   │ 25px
    └────────────────────────────────────────────────────────────┘

用法 (在 KingsmanUI.__init__ 里):
    self.shell = Shell(self.root, items=[(图标, 标题), ...])
    self.body = self.shell.body        # 页面都往 body 里 pack
    self.shell.on_nav = lambda i: self.nb.select(i)
"""
from __future__ import annotations

import tkinter as tk

from ui import theme as T

NAV_W = 196          # 侧栏宽
TOP_H = 58           # 顶部栏高
BAR_H = 26           # 底部状态栏高


class NavItem(tk.Frame):
    """侧栏一项: 图标 + 标题, 选中态=青绿文字+暗青底"""

    def __init__(self, master, icon, title, on_click):
        super().__init__(master, bg=T.BG_SIDEBAR, height=34)
        self.pack_propagate(False)
        self.selected = False
        self._on_click = on_click
        self._ic = tk.Label(self, text=icon, bg=T.BG_SIDEBAR, fg=T.TEXT_MUTED,
                            font=(T.FONT, 10), width=3, anchor="center")
        self._ic.pack(side="left", padx=(10, 0))
        self._tx = tk.Label(self, text=title, bg=T.BG_SIDEBAR, fg=T.TEXT_MUTED,
                            font=(T.FONT, 10), anchor="w")
        self._tx.pack(side="left", fill="x", expand=True)
        for w in (self, self._ic, self._tx):
            w.bind("<Button-1>", self._click)
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)

    def _click(self, _e=None):
        self._on_click(self)

    def _enter(self, _e=None):
        if not self.selected:
            for w in (self, self._ic, self._tx):
                w.configure(bg=T.BG_HOVER)

    def _leave(self, _e=None):
        if not self.selected:
            for w in (self, self._ic, self._tx):
                w.configure(bg=T.BG_SIDEBAR)

    def set_selected(self, on: bool):
        self.selected = bool(on)
        bg = T.BG_ACTIVE if on else T.BG_SIDEBAR
        fg = T.ACCENT if on else T.TEXT_MUTED
        for w in (self, self._ic, self._tx):
            w.configure(bg=bg)
        self._ic.configure(fg=fg)
        self._tx.configure(fg=fg)


class Shell:
    def __init__(self, root, items, title="Kingsman 挂机助手",
                 subtitle="游戏·国服怀旧 · 双机采集方案"):
        self.root = root
        self.on_nav = None
        root.configure(bg=T.BG_APP)

        # ---- 顶部品牌栏 ----
        top = tk.Frame(root, bg=T.BG_SIDEBAR, height=TOP_H)
        top.pack(side="top", fill="x")
        top.pack_propagate(False)
        tk.Label(top, text=title, bg=T.BG_SIDEBAR, fg=T.TEXT,
                 font=T.F_BRAND).pack(side="left", padx=(18, 8), pady=(9, 0))
        tk.Label(top, text=subtitle, bg=T.BG_SIDEBAR, fg=T.TEXT_MUTED,
                 font=T.F_SUB).pack(side="left", padx=(0, 0), pady=(14, 0))
        # 右侧: 地图 chip + 状态 chip
        self.chip_map = tk.Label(top, text="—", bg=T.BG_HOVER, fg=T.TEXT_MUTED,
                                 font=(T.FONT, 10), padx=10, pady=4)
        self.chip_map.pack(side="right", padx=(0, 10), pady=14)
        self.chip_state = tk.Label(top, text="空闲", bg=T.BG_HOVER,
                                   fg=T.TEXT, font=(T.FONT, 10), padx=14, pady=4)
        self.chip_state.pack(side="right", padx=(0, 8), pady=14)
        tk.Frame(root, bg=T.BORDER_SOFT, height=1).pack(side="top", fill="x")

        # ---- 底部状态栏 ----
        bar = tk.Frame(root, bg=T.BG_SIDEBAR, height=BAR_H)
        bar.pack(side="bottom", fill="x")
        bar.pack_propagate(False)
        self.label_left = tk.Label(bar, text="就绪", bg=T.BG_SIDEBAR,
                                   fg=T.TEXT_MUTED, font=T.F_CAP, anchor="w")
        self.label_left.pack(side="left", padx=12)
        self.label_right = tk.Label(bar, text="", bg=T.BG_SIDEBAR,
                                    fg=T.TEXT_MUTED, font=T.F_CAP, anchor="e")
        self.label_right.pack(side="right", padx=12)

        # ---- 侧栏 ----
        side = tk.Frame(root, bg=T.BG_SIDEBAR, width=NAV_W)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Label(side, text="导航", bg=T.BG_SIDEBAR, fg=T.TEXT_MUTED,
                 font=T.F_CAP).pack(anchor="w", padx=16, pady=(12, 6))
        self.nav_items = []
        for icon, name in items:
            it = NavItem(side, icon, name, self._select)
            it.pack(fill="x", padx=8, pady=1)
            self.nav_items.append(it)
        tk.Frame(root, bg=T.BORDER_SOFT, width=1).pack(side="left", fill="y")

        # ---- 内容区 ----
        self.body = tk.Frame(root, bg=T.BG_APP)
        self.body.pack(side="left", fill="both", expand=True)
        if self.nav_items:
            self.nav_items[0].set_selected(True)
            self._cur = 0

    # ---------------- 对外 ----------------
    def _select(self, item):
        try:
            i = self.nav_items.index(item)
        except ValueError:
            return
        self.select(i)

    def select(self, i: int):
        if not (0 <= i < len(self.nav_items)):
            return
        for k, it in enumerate(self.nav_items):
            it.set_selected(k == i)
        self._cur = i
        if callable(self.on_nav):
            self.on_nav(i)

    def set_state(self, text: str, color: str = None):
        self.chip_state.configure(text=text,
                                  fg=color or T.TEXT)

    def set_map(self, text: str):
        self.chip_map.configure(text=text or "—")

    def set_status(self, left: str = None, right: str = None):
        if left is not None:
            self.label_left.configure(text=left)
        if right is not None:
            self.label_right.configure(text=right)
