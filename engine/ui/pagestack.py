# -*- coding: utf-8 -*-
"""PageStack: 替代 ttk.Notebook 的"无页签"页面栈 (外壳用侧栏导航)

为什么不用 Notebook:
    ttk.Notebook 的页签条在 Windows 上**藏不掉** —— 用 `style.layout("NoTabs.TNotebook",
    [("TNotebook.client", ...)])` 去改布局, Tk 8.6 仍会画出页签 (实测 reqheight 40)。
    我们的新外壳是"左侧导航 + 内容区", 页签条必须消失。

接口与 Notebook **用法子集**一致, 所以页面代码不用改:
    .add(child, text=...)      .tabs()      .select([idx])      .tab(w, "text")
    .index(w)                  .bind("<<NotebookTabChanged>>", fn)
    .pack/.grid (Frame 原生)
"""
from __future__ import annotations

import tkinter as tk

from ui import theme as T


class PageStack(tk.Frame):
    def __init__(self, master, **kw):
        kw.setdefault("bg", T.BG_APP)
        super().__init__(master, **kw)
        self._is_page_stack = True
        # 只留一页在布局里时, 若允许传播, 整块会缩成该页的请求宽度(实测 1183->697)
        self.grid_propagate(False)
        self._items = []          # [(text, widget)]
        self._show_cbs = []       # 切页回调: 懒构建页面用 (第一次显示时建控件)
        self._cur = -1
        self._on_change = []

    # ---------------- Notebook 兼容 API ----------------
    def add(self, child, text=""):
        child.grid(row=0, column=0, sticky="nsew")
        self._items.append((str(text).strip(), child))
        if self._cur < 0:
            self.select(0)          # 第一页: 显示, 其余摘掉
        else:
            child.grid_remove()     # 后面的页: 先不参与布局 (换页时才挂上去)
        # 让内容区随窗口伸缩
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        return child

    def tabs(self):
        return [str(w) for _t, w in self._items]

    def tab(self, widget, option=None, **kw):
        name = str(widget)
        for text, w in self._items:
            if str(w) == name or w is widget:
                return text if option == "text" else ""
        return ""

    def index(self, widget):
        name = str(widget)
        for i, (_t, w) in enumerate(self._items):
            if str(w) == name or w is widget:
                return i
        try:
            return int(name)
        except (TypeError, ValueError):
            return -1

    def select(self, idx=None):
        if idx is None:
            return self.tabs()[self._cur] if 0 <= self._cur < len(self._items) else ""
        try:
            i = int(idx)
        except (TypeError, ValueError):
            i = self.index(idx)
        if not (0 <= i < len(self._items)):
            return ""
        if i == self._cur:
            return self.tabs()[i]
        self._cur = i
        # 关键: 用 grid_remove 把非当前页**从布局里摘掉**, 而不是 tkraise/lower 叠着放。
        # 叠着放时每次换页 Tk 都要重绘整叠页面 —— 实测 570~630ms/次 (窗口隐藏时只要 3ms,
        # 说明全是绘制开销), 用户感受就是点一下卡一下。
        for k, (_t, w) in enumerate(self._items):
            try:
                if k == i:
                    w.grid(row=0, column=0, sticky="nsew")
                    w.tkraise()
                else:
                    w.grid_remove()
            except Exception:  # noqa: BLE001
                pass
        for fn in list(self._show_cbs):
            try:
                fn(i)
            except Exception:  # noqa: BLE001 — 懒构建失败不能让切页挂掉
                pass
        for fn in list(self._on_change):
            try:
                fn()
            except Exception:  # noqa: BLE001 — 切页回调不能把界面搞挂
                pass
        return self.tabs()[i]

    def on_show(self, fn):
        """注册"某页被显示"回调 (fn(index))"""
        self._show_cbs.append(fn)

    def bind(self, seq, func=None, add=None):  # noqa: A003
        if seq == "<<NotebookTabChanged>>" and func is not None:
            self._on_change.append(func)
            return "page-stack"
        return super().bind(seq, func, add)

    def enable_traversal(self):
        return None
