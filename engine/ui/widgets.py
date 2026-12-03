# -*- coding: utf-8 -*-
"""自绘控件 (对齐 MaiDuDu 观感): 圆角卡片 / 青绿方形勾选 / pill 按钮 / 带单位输入

Tk 原生控件做不出圆角和方形勾选, 这里全部用 Canvas + theme.rounded_image 自绘:
    Card        圆角卡片 (标题青绿小粗体 + 内容区 Frame)
    CheckSquare 青绿实心方块勾选 (未选中=空心描边)
    PillButton  圆角按钮 (accent / ghost / danger)
    FieldRow    标签 + 圆角输入框 + 单位后缀
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ui import theme as T


def rr_points(x0, y0, x1, y1, r):
    """圆角矩形的多边形点列 (配合 create_polygon(..., smooth=True) 使用)"""
    r = max(1, int(min(r, (x1 - x0) // 2, (y1 - y0) // 2)))
    return [
        x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r,
        x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
        x0, y1, x0, y1 - r, x0, y0 + r, x0, y0,
    ]


class Card(tk.Frame):
    """圆角卡片: 背景是 Canvas 贴的圆角图, 内容放在 self.body 里"""

    def __init__(self, master, title="", pad=14, radius=10, autosize=True, **kw):
        super().__init__(master, bg=T.BG_APP, **kw)
        self.autosize = bool(autosize)
        # 关键: 关掉几何传播, 否则内部 Canvas 的请求高度会覆盖我们算的高度
        # (autosize=True  -> 高度由 _autosize 按内容算)
        # (autosize=False -> 高度 0, 由父容器的 grid/pack 拉伸决定)
        self.pack_propagate(False)
        self.grid_propagate(False)
        self._cv = tk.Canvas(self, bg=T.BG_APP, highlightthickness=0, bd=0)
        self._cv.pack(fill="both", expand=True)
        self.body = tk.Frame(self._cv, bg=T.BG_CARD)
        self._last_size = None
        self.body.bind("<Configure>", lambda _e: self._autosize())
        self._title = title
        self._pad = pad
        self._radius = radius
        self._win = None
        self._bg_item = None
        self._title_id = None
        self.bind("<Configure>", self._redraw)
        self.bind("<Map>", self._on_map)
        self.bind("<Map>", self._on_map)

    def _on_map(self, _e=None):
        """页面第一次显示时才布局/绘制 (换页用 grid_remove 的话之前没有 Configure)"""
        self._last_size = None
        self._autosize()
        self._redraw()

    def _autosize(self):
        """按内容算高度: 卡片不再被网格拉满整行 (避免大片死区)"""
        if not self.autosize:
            return
        try:
            need = self.body.winfo_reqheight() + self._pad * 2 + (
                18 if self._title else 0) + 4
            if abs(need - int(self.cget("height") or 0)) > 2:
                self.configure(height=need)
        except Exception:  # noqa: BLE001
            pass

    def _redraw(self, _e=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20 or h < 20 or (w, h) == self._last_size:
            return
        self._last_size = (w, h)
        cv = self._cv
        cv.delete("bg")
        cv.create_polygon(rr_points(1, 1, w - 1, h - 1, self._radius),
                          fill=T.BG_CARD, outline=T.BORDER, width=1,
                          smooth=True, splinesteps=12, tags="bg")
        top = self._pad
        if self._title:
            cv.create_text(self._pad + 2, self._pad - 4, text=self._title,
                           anchor="nw", fill=T.ACCENT, font=T.F_H1, tags="bg")
            top = self._pad + 18
        if self._win is None:
            self._win = cv.create_window(self._pad, top, anchor="nw",
                                         window=self.body)
        else:
            cv.coords(self._win, self._pad, top)
        cv.itemconfigure(self._win, width=max(20, w - 2 * self._pad),
                         height=max(20, h - top - self._pad))
        cv.tag_lower("bg")


class CheckSquare(tk.Frame):
    """青绿方形勾选 (整行可点)"""

    SIZE = 16

    def __init__(self, master, text, var: tk.BooleanVar, bg=T.BG_CARD,
                 command=None, font=None, **kw):
        super().__init__(master, bg=bg, **kw)
        self.var = var
        self._bg = bg
        self._cmd = command
        self._cv = tk.Canvas(self, width=self.SIZE, height=self.SIZE,
                             bg=bg, highlightthickness=0, bd=0)
        self._cv.pack(side="left")
        self._lb = tk.Label(self, text=text, bg=bg, fg=T.TEXT,
                            font=font or T.F_BODY, anchor="w")
        self._lb.pack(side="left", padx=(8, 0))
        self._img = None
        self._paint()
        for w in (self, self._cv, self._lb):
            w.bind("<Button-1>", self._toggle)
            w.bind("<Enter>", lambda _e: self._hover(True))
            w.bind("<Leave>", lambda _e: self._hover(False))
        try:
            self.var.trace_add("write", lambda *_a: self._paint())
        except Exception:  # noqa: BLE001
            pass

    def _paint(self):
        on = bool(self.var.get())
        self._cv.delete("all")
        if on:
            img = T.rounded_image(self.SIZE, self.SIZE, 4, T.ACCENT, "",
                                  0, bg=self._bg, master=self)
            self._cv.create_image(0, 0, anchor="nw", image=img)
            self._cv._i = img
            # 白色对勾
            self._cv.create_line(4, 8, 7, 11, 12, 4, fill=T.ACCENT_TEXT,
                                 width=2, capstyle="round", joinstyle="round")
        else:
            img = T.rounded_image(self.SIZE, self.SIZE, 4, T.BG_INPUT, T.BORDER,
                                  1, bg=self._bg, master=self)
            self._cv.create_image(0, 0, anchor="nw", image=img)
            self._cv._i = img

    def _hover(self, on: bool):
        self._lb.configure(fg=T.ACCENT if on else T.TEXT)

    def _toggle(self, _e=None):
        self.var.set(not bool(self.var.get()))
        if callable(self._cmd):
            try:
                self._cmd()
            except Exception:  # noqa: BLE001
                pass


class PillButton(tk.Canvas):
    """圆角按钮: kind = accent | ghost | danger"""

    def __init__(self, master, text, command=None, kind="ghost",
                 width=120, height=32, font=None, bg=T.BG_CARD):
        super().__init__(master, width=width, height=height, bg=bg,
                         highlightthickness=0, bd=0)
        self._text = text
        self._kind = kind
        self._bg = bg
        self._cmd = command
        self._pw, self._ph = width, height
        self._font = font or T.F_BODY
        self._enabled = True
        self._hover = False
        self._draw()
        self.bind("<Button-1>", self._click)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))

    def _colors(self):
        if not self._enabled:
            return "#1a2028", T.TEXT_DIM, "#1a2028"
        if self._kind == "accent":
            return (T.ACCENT if not self._hover else "#3ee0da",
                    T.ACCENT_TEXT, T.ACCENT)
        if self._kind == "danger":
            return ("#2a1a1a" if self._hover else T.BG_CARD, T.DANGER, "#5a2b2b")
        return (T.BG_HOVER if self._hover else "#1b2027", T.TEXT, T.BORDER)

    def _draw(self):
        self.delete("all")
        fill, fg, border = self._colors()
        self.create_polygon(rr_points(1, 1, self._pw - 1, self._ph - 1, 8),
                            fill=fill, outline=border, width=1,
                            smooth=True, splinesteps=12)
        self.create_text(self._pw // 2, self._ph // 2, text=self._text,
                         fill=fg, font=self._font)

    def _set_hover(self, on: bool):
        self._hover = on
        if self._enabled:
            self._draw()

    def _click(self, _e=None):
        if self._enabled and callable(self._cmd):
            self._cmd()

    def configure_text(self, text):
        self._text = text
        self._draw()

    def set_enabled(self, on: bool):
        self._enabled = bool(on)
        self._draw()


class FieldRow(tk.Frame):
    """一行参数: 标签 + 圆角输入框 + 单位"""

    def __init__(self, master, label, var, unit="", width=15, bg=T.BG_CARD,
                 tip=None):
        super().__init__(master, bg=bg)
        tk.Label(self, text=label, bg=bg, fg=T.TEXT, font=T.F_BODY,
                 anchor="w", width=11).pack(side="left")
        self._entry = tk.Entry(self, textvariable=var, width=width,
                               bg=T.BG_INPUT, fg=T.TEXT, relief="flat",
                               insertbackground=T.ACCENT,
                               highlightthickness=1,
                               highlightbackground=T.BORDER,
                               highlightcolor=T.ACCENT, font=T.F_NUM)
        self._entry.pack(side="left", ipady=4, padx=(4, 6))
        if unit:
            tk.Label(self, text=unit, bg=bg, fg=T.TEXT_MUTED, font=T.F_SM,
                     width=5, anchor="w").pack(side="left")
        if tip:
            try:
                from ui.common import Tip
                Tip(self._entry, tip)
            except Exception:  # noqa: BLE001
                pass

class CardHost(tk.Frame):
    """给**老页面**用的圆角卡片容器 (替代 ttk.LabelFrame)

    老页面的控件都是直接 grid 到这个容器上 (row 从 0 开始), 所以这里:
      · 第 0 行留给标题 (青绿小粗体), 子控件用 after_idle 统一下移一行
      · 背景用 Canvas 画圆角 (place 铺满 + lower 到最底层)
    这样 31 处 _lf(...) 调用一行都不用改, 整页立刻变成圆角卡片。
    """

    def __init__(self, master, title="", pad=12, radius=10, **kw):
        kw.pop("bg", None)
        super().__init__(master, bg=T.BG_APP, highlightthickness=0, bd=0, **kw)
        self._radius = int(radius)
        self._pad = int(pad)
        self._cv = tk.Canvas(self, bg=T.BG_APP, highlightthickness=0, bd=0)
        self._cv.place(x=0, y=0, relwidth=1, relheight=1)
        # 注意: Canvas.lower() 是画布图元方法(tag_lower), 要压到兄弟控件下面
        # 必须走 Tk 的窗口命令 lower <窗口路径>
        try:
            self._cv.tk.call("lower", self._cv._w)
        except Exception:  # noqa: BLE001
            pass
        self.title_lbl = tk.Label(self, text=title, bg=T.BG_CARD, fg=T.ACCENT,
                                  font=T.F_H1, anchor="w")
        if str(title).strip():
            self.title_lbl.grid(row=0, column=0, columnspan=99, sticky="w",
                                padx=self._pad, pady=(self._pad - 6, 6))
        self.bind("<Configure>", self._redraw)

    def _redraw(self, _e=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10 or h < 10 or (w, h) == getattr(self, "_last_size", None):
            return
        self._last_size = (w, h)
        cv = self._cv
        cv.delete("all")
        # 位图圆角一张 20~50ms, 14 张就是 300~700ms 冻结 -> 改纯 Tk 图元 <1ms
        cv.create_polygon(rr_points(1, 1, w - 1, h - 1, self._radius),
                          fill=T.BG_CARD, outline=T.BORDER, width=1,
                          smooth=True, splinesteps=12)

    def _on_map(self, _e=None):
        self._last_size = None
        self._redraw()

    def _shift_children(self):
        """所有 grid 子控件下移一行, 给第 0 行的标题让位"""
        shifted = 0
        for ch in self.winfo_children():
            if ch is self._cv or ch is self.title_lbl:
                continue
            try:
                gi = ch.grid_info()
                if not gi:
                    continue
                ch.grid_configure(row=int(gi["row"]) + 1)
                shifted += 1
            except Exception:  # noqa: BLE001
                pass
        return shifted


def shift_all_cardhosts(root, depth=0) -> int:
    """构建完成后同步执行: 把所有 CardHost 的 grid 子控件下移一行

    不能用 after_idle —— 冒烟测试/截图在 idle 之前就会读 grid_info, 会误判叠放。
    """
    n = 0
    try:
        children = root.winfo_children()
    except Exception:  # noqa: BLE001
        return 0
    for ch in children:
        if isinstance(ch, CardHost):
            n += ch._shift_children()
        if depth < 12:
            n += shift_all_cardhosts(ch, depth + 1)
    return n


def autosize_all_cards(root, depth=0) -> int:
    """构建完成后统一算一次卡片高度 (body 的 <Configure> 在高度为 0 时不会触发)"""
    n = 0
    try:
        children = root.winfo_children()
    except Exception:  # noqa: BLE001
        return 0
    for ch in children:
        if isinstance(ch, Card) and ch.autosize:
            ch._autosize()
            n += 1
        if depth < 12:
            n += autosize_all_cards(ch, depth + 1)
    return n


def equalize_grid_rows(grid) -> int:
    """同一行的卡片高度对齐到该行最高 (参差不齐看着乱)"""
    rows = {}
    try:
        kids = grid.winfo_children()
    except Exception:  # noqa: BLE001
        return 0
    for ch in kids:
        if not isinstance(ch, Card):
            continue
        try:
            gi = ch.grid_info()
            if not gi:
                continue
            rows.setdefault(int(gi["row"]), []).append(ch)
        except Exception:  # noqa: BLE001
            pass
    n = 0
    for _r, cards in rows.items():
        hs = []
        for c in cards:
            try:
                hs.append(int(c.cget("height") or 0))
            except Exception:  # noqa: BLE001
                hs.append(0)
        h = max(hs) if hs else 0
        if h <= 0:
            continue
        for c in cards:
            try:
                if int(c.cget("height") or 0) != h:
                    c.configure(height=h)
                    n += 1
            except Exception:  # noqa: BLE001
                pass
    return n


class ScrollFrame(tk.Frame):
    """可竖向滚动的容器 (滚动条只在内容超出时出现)

    用法:
        sf = ScrollFrame(parent, bg=T.BG_APP)
        sf.pack(fill="both", expand=True)
        # 往 sf.body 里 pack/grid 就行了
    """

    def __init__(self, master, bg=None, **kw):
        super().__init__(master, bg=bg or T.BG_APP, highlightthickness=0, bd=0, **kw)
        self._bg = bg or T.BG_APP
        self._cv = tk.Canvas(self, bg=self._bg, highlightthickness=0, bd=0)
        self._sb = ttk.Scrollbar(self, orient="vertical", command=self._cv.yview)
        self._cv.configure(yscrollcommand=self._sb.set)
        self._cv.pack(side="left", fill="both", expand=True)
        # 内层 body: 所有内容都塞这里
        self.body = tk.Frame(self._cv, bg=self._bg)
        self._win = self._cv.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body)
        self._cv.bind("<Configure>", self._on_canvas)
        # 滚轮 (只在指针在容器上时接管)
        self._cv.bind("<Enter>", lambda e: self._bind_wheel(True))
        self._cv.bind("<Leave>", lambda e: self._bind_wheel(False))
        self._need = False

    # ---- 内部 ----
    def _on_body(self, _e=None):
        try:
            self._cv.configure(scrollregion=self._cv.bbox("all"))
        except Exception:  # noqa: BLE001
            pass
        self._sync_bar()
        # 内容变少时 reqheight 要等一次 idle 才刷新, 补一次
        try:
            self.after_idle(self._sync_bar)
        except Exception:  # noqa: BLE001
            pass

    def _on_canvas(self, e=None):
        try:
            self._cv.itemconfigure(self._win, width=(e.width if e else
                                                     self._cv.winfo_width()))
        except Exception:  # noqa: BLE001
            pass
        self._sync_bar()

    def _sync_bar(self):
        """内容比视口高才显示滚动条 (避免空着一条灰杠)"""
        try:
            need = self.body.winfo_reqheight() > self._cv.winfo_height() + 2
        except Exception:  # noqa: BLE001
            need = False
        if need == self._need:
            return
        self._need = need
        if need:
            self._sb.pack(side="right", fill="y")
        else:
            self._sb.pack_forget()
            try:
                self._cv.yview_moveto(0)
            except Exception:  # noqa: BLE001
                pass

    def _bind_wheel(self, on):
        if on:
            self._cv.bind_all("<MouseWheel>", self._wheel)
        else:
            try:
                self._cv.unbind_all("<MouseWheel>")
            except Exception:  # noqa: BLE001
                pass

    def _wheel(self, e):
        if not self._need:
            return
        try:
            self._cv.yview_scroll(int(-1 * (e.delta / 120)), "units")
        except Exception:  # noqa: BLE001
            pass
