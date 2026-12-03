# -*- coding: utf-8 -*-
"""UI 主题 (对齐 MaiDuDu run.exe 的深色风格)

取色与排版参考他们的界面:
    应用底   #0e1013      侧栏     #12161b      卡片     #171b21
    输入框   #12161b      边框     #262c35      分隔线   #1e242c
    正文     #d8dee7      次要文字 #8b95a3
    主色(青绿) #22d3ce    主色暗   #17a8a4      危险     #ff5f5f

字体: 微软雅黑 — 品牌 20 粗 / 区块标题 12 粗(青绿) / 正文 13 / 说明 11
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

# ---------------- 调色板 ----------------
BG_APP = "#0e1013"
BG_SIDEBAR = "#12161b"
BG_CARD = "#171b21"
BG_INPUT = "#111519"
BG_HOVER = "#1d232b"
BG_ACTIVE = "#16302f"
BORDER = "#262c35"
BORDER_SOFT = "#1e242c"
TEXT = "#d8dee7"
TEXT_MUTED = "#8b95a3"
TEXT_DIM = "#5f6b7a"
ACCENT = "#22d3ce"
ACCENT_DIM = "#17a8a4"
ACCENT_TEXT = "#06211f"
DANGER = "#ff5f5f"
OK = "#37d67a"
WARN = "#ffb454"
GRID = "#1a1f26"

FONT = "Microsoft YaHei UI"
F_BRAND = (FONT, 15, "bold")
F_SUB = (FONT, 9)
F_H1 = (FONT, 12, "bold")        # 区块标题
F_BODY = (FONT, 10)
F_SM = (FONT, 9)
F_CAP = (FONT, 8)
F_NUM = ("Consolas", 10)

_INSTALLED = False


def apply_theme(root: tk.Misc) -> None:
    """把整个 app 切成深色主题 (ttk + 经典控件)"""
    global _INSTALLED
    st = ttk.Style(root)
    try:
        st.theme_use("clam")          # clam 最能被改色
    except Exception:  # noqa: BLE001
        pass

    root.configure(bg=BG_APP)
    # 经典控件 (Canvas/Text/Listbox/Menu/Scale)
    root.option_add("*Font", F_BODY)
    root.option_add("*Background", BG_CARD)
    root.option_add("*Foreground", TEXT)
    root.option_add("*selectBackground", ACCENT_DIM)
    root.option_add("*selectForeground", "#ffffff")
    root.option_add("*Text*insertBackground", ACCENT)
    root.option_add("*Menu*Background", BG_CARD)
    root.option_add("*Menu*Foreground", TEXT)
    root.option_add("*Menu*activeBackground", ACCENT_DIM)

    # ---- 容器 ----
    st.configure(".", background=BG_APP, foreground=TEXT, font=F_BODY,
                 borderwidth=0, focuscolor=BG_APP)
    for name in ("TFrame", "TLabelframe", "TNotebook", "TPanedwindow"):
        st.configure(name, background=BG_APP, borderwidth=0)
    st.configure("TLabel", background=BG_APP, foreground=TEXT)
    st.configure("Muted.TLabel", background=BG_APP, foreground=TEXT_MUTED,
                 font=F_SM)
    st.configure("H1.TLabel", background=BG_APP, foreground=ACCENT, font=F_H1)
    st.configure("Brand.TLabel", background=BG_SIDEBAR, foreground=TEXT,
                 font=F_BRAND)
    st.configure("Sub.TLabel", background=BG_SIDEBAR, foreground=TEXT_MUTED,
                 font=F_SUB)

    # ---- 卡片 (LabelFrame) ----
    st.configure("TLabelframe", background=BG_CARD, bordercolor=BORDER,
                 lightcolor=BORDER, darkcolor=BORDER,
                 relief="solid", borderwidth=1, padding=10)
    st.configure("TLabelframe.Label", background=BG_CARD, foreground=ACCENT,
                 font=F_H1)
    st.configure("Card.TFrame", background=BG_CARD)
    st.configure("Card.TLabel", background=BG_CARD, foreground=TEXT)
    st.configure("CardMuted.TLabel", background=BG_CARD, foreground=TEXT_MUTED,
                 font=F_SM)

    # ---- 按钮 ----
    st.configure("TButton", background=BG_HOVER, foreground=TEXT,
                 bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                 focusthickness=0, relief="flat", borderwidth=0,
                 padding=(10, 5), font=F_BODY)
    # clam 的 Button.border 会用 lightcolor/darkcolor 画内斜角, 在深色底上
    # 就是四个小三角(用户说的"准心")。这里直接换成扁平 layout: padding + label。
    try:
        for _bs in ("TButton", "Accent.TButton", "Danger.TButton", "Ghost.TButton"):
            st.layout(_bs, [("Button.padding", {"sticky": "nswe", "children": [
                ("Button.label", {"sticky": "nswe"})]})])
    except Exception:  # noqa: BLE001
        pass
    st.map("TButton",
           background=[("disabled", "#151a20"), ("pressed", ACCENT_DIM),
                       ("active", "#242b34")],
           foreground=[("disabled", TEXT_DIM)])
    st.configure("Accent.TButton", background=ACCENT, foreground=ACCENT_TEXT,
                 bordercolor=ACCENT, font=(FONT, 10, "bold"))
    st.map("Accent.TButton",
           background=[("disabled", "#1b3a39"), ("active", "#3ee0da"),
                       ("pressed", ACCENT_DIM)],
           foreground=[("disabled", "#5a7a78")])
    st.configure("Danger.TButton", background=BG_HOVER, foreground=DANGER,
                 bordercolor="#5a2b2b")
    st.map("Danger.TButton",
           background=[("active", "#2a1a1a")], foreground=[("active", "#ff8080")])
    st.configure("Ghost.TButton", background=BG_APP, foreground=TEXT_MUTED,
                 bordercolor=BORDER_SOFT)
    st.map("Ghost.TButton", background=[("active", BG_HOVER)],
           foreground=[("active", TEXT)])

    # ---- 输入 ----
    st.configure("TEntry", fieldbackground=BG_INPUT, foreground=TEXT,
                 bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                 insertcolor=ACCENT, padding=(6, 4), relief="flat")
    st.map("TEntry", bordercolor=[("focus", ACCENT)],
           fieldbackground=[("disabled", "#0d1114")])
    st.configure("TCombobox", fieldbackground=BG_INPUT, background=BG_INPUT,
                 foreground=TEXT, arrowcolor=TEXT_MUTED, bordercolor=BORDER,
                 lightcolor=BORDER, darkcolor=BORDER, padding=(6, 4))
    st.map("TCombobox", fieldbackground=[("readonly", BG_INPUT)],
           foreground=[("readonly", TEXT)])
    root.option_add("*TCombobox*Listbox.background", BG_CARD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT_DIM)

    # ---- 勾选 ----
    st.configure("TCheckbutton", background=BG_CARD, foreground=TEXT,
                 focusthickness=0, font=F_BODY)
    st.map("TCheckbutton",
           background=[("active", BG_CARD)],
           foreground=[("disabled", TEXT_DIM)])
    # 单选/复选指示器: clam 默认是白底, 在深色界面上很扎眼
    for _cs in ("TCheckbutton", "TRadiobutton", "App.TCheckbutton"):
        st.configure(_cs, indicatorbackground=BG_INPUT,
                     indicatorforeground=ACCENT, upperbordercolor=BORDER,
                     lowerbordercolor=BORDER, indicatorsize=11)
        st.map(_cs, indicatorbackground=[("selected", ACCENT),
                                         ("active", BG_HOVER)])
    st.configure("TRadiobutton", background=BG_CARD, foreground=TEXT,
                 focusthickness=0, font=F_BODY, padding=(2, 3))
    st.map("TRadiobutton", background=[("active", BG_CARD)])
    st.configure("App.TCheckbutton", background=BG_APP)
    st.map("App.TCheckbutton", background=[("active", BG_APP)])

    # ---- 页签 (外壳用侧栏导航, 页签条隐藏) ----
    st.configure("TNotebook", background=BG_APP, bordercolor=BG_APP,
                 tabmargins=(0, 0, 0, 0))
    st.configure("TNotebook.Tab", background=BG_SIDEBAR, foreground=TEXT_MUTED,
                 padding=(12, 6))
    st.map("TNotebook.Tab", background=[("selected", BG_APP)],
           foreground=[("selected", ACCENT)])
    # 隐藏页签条 (只留 client 区) —— 导航交给左侧栏
    try:
        # 关键: 元素名必须是 "TNotebook.client" (继承自基础样式), 写成
        # "NoTabs.TNotebook.client" 不会报错但**页签条仍然显示** (踩过)
        st.layout("NoTabs.TNotebook", [("TNotebook.client", {"sticky": "nswe"})])
        st.configure("NoTabs.TNotebook", background=BG_APP, borderwidth=0,
                     tabmargins=(0, 0, 0, 0))
    except Exception:  # noqa: BLE001
        pass

    # ---- 滚动条 / 表格 / 分隔 ----
    st.configure("TScrollbar", background=BG_HOVER, troughcolor=BG_APP,
                 bordercolor=BG_APP, arrowcolor=TEXT_MUTED, relief="flat")
    st.map("TScrollbar", background=[("active", "#2b333d")])
    st.configure("Treeview", background=BG_CARD, fieldbackground=BG_CARD,
                 foreground=TEXT, bordercolor=BORDER, rowheight=22)
    st.configure("Treeview.Heading", background=BG_HOVER, foreground=TEXT_MUTED,
                 relief="flat")
    st.map("Treeview", background=[("selected", ACCENT_DIM)],
           foreground=[("selected", "#06211f")])
    st.configure("TSeparator", background=BORDER_SOFT)
    st.configure("TSpinbox", fieldbackground=BG_INPUT, background=BG_INPUT,
                 foreground=TEXT, arrowcolor=TEXT_MUTED, bordercolor=BORDER,
                 lightcolor=BORDER, darkcolor=BORDER)
    st.configure("TProgressbar", background=ACCENT, troughcolor=BG_CARD,
                 bordercolor=BG_CARD)
    _INSTALLED = True


def _hex_bgr(c):
    c = c.lstrip("#")
    r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    return (b, g, r)


def _rr(img, x0, y0, x1, y1, r, color):
    """在 img 上画一个圆角实心矩形 (x1/y1 含端点)"""
    import cv2
    r = max(0, int(r))
    if r <= 0:
        cv2.rectangle(img, (x0, y0), (x1, y1), color, -1)
        return
    cv2.rectangle(img, (x0 + r, y0), (x1 - r, y1), color, -1)
    cv2.rectangle(img, (x0, y0 + r), (x1, y1 - r), color, -1)
    for cx, cy in ((x0 + r, y0 + r), (x1 - r, y0 + r),
                   (x0 + r, y1 - r), (x1 - r, y1 - r)):
        cv2.circle(img, (int(cx), int(cy)), int(r), color, -1)


def rounded_image(w: int, h: int, radius: int, fill: str,
                  border: str = "", border_w: int = 1,
                  bg: str = BG_APP, master=None) -> "tk.PhotoImage":
    """生成抗锯齿圆角矩形 (Tk 不能直接画圆角, 用 PhotoImage 贴)。

    边框做法: 先铺满边框色的圆角块, 再叠一块内缩 border_w 的填充色圆角块。
    这样是一个完整的环, 不会像"rect+rect+4 圆"那样在缩略后只剩四个角。
    """
    key = (w, h, radius, fill, border, border_w)
    cache = _cache_for(master)
    if key in cache:
        return cache[key]
    w, h = max(1, int(w)), max(1, int(h))
    try:
        import base64

        import cv2
        import numpy as np
        S = 4
        W, H, R = w * S, h * S, max(0, int(radius)) * S
        img = np.zeros((H, W, 4), np.uint8)
        bw = max(0, int(border_w)) * S
        if border and bw > 0:
            _rr(img, 0, 0, W - 1, H - 1, R, _hex_bgr(border) + (255,))
            _rr(img, bw, bw, W - 1 - bw, H - 1 - bw, max(0, R - bw),
                _hex_bgr(fill) + (255,))
        else:
            _rr(img, 0, 0, W - 1, H - 1, R, _hex_bgr(fill) + (255,))
        small = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".png", small)
        if not ok:
            raise RuntimeError("png encode failed")
        photo = tk.PhotoImage(master=master,
                              data=base64.b64encode(buf.tobytes()))
        cache[key] = photo
        return photo
    except Exception:  # noqa: BLE001 — 生成失败就退回纯色块
        try:
            cache.pop(key, None)
        except Exception:  # noqa: BLE001
            pass
        img = tk.PhotoImage(master=master, width=w, height=h)
        img.put(fill, to=(0, 0, w, h))
        cache[key] = img
        return img


_IMG_CACHE = {}          # 兼容旧引用; 实际缓存按 Tk 根分开 (见 _cache_for_root)


def _cache_for(master=None) -> dict:
    """缓存绑定到**控件自己的 Tk 解释器**。

    不能用 tk._default_root: 同时存在两个 Tk 根时 (app + 测试窗口),
    第二个根里的控件会拿到第一个根的 PhotoImage -> "image pyimage1 doesn't exist"。

    注意: 不能把缓存挂到 tkapp 属性上 (`_tkinter.tkapp` 是 C 类型, 没有 __dict__,
    赋值会抛 AttributeError, 于是全部回退到全局缓存 —— 那正是跨解释器串图的根因)。
    这里用 id(tkapp) 分区, 并把 tkapp 本身一起存着, 防止 id 被回收后复用。
    """
    if master is None:
        master = getattr(tk, "_default_root", None)
    tkapp = getattr(master, "tk", None)
    key = id(tkapp) if tkapp is not None else 0
    ent = _IMG_CACHE.get(key)
    if ent is None or ent[0] is not tkapp:
        ent = (tkapp, {})
        _IMG_CACHE[key] = ent
    return ent[1]


def _png_b64(im) -> bytes:
    import base64
    import io
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue())

# ---------------- 旧页面自动深色化 ----------------
_CLASSIC_INPUT = ("Entry", "Spinbox", "Text", "Listbox")
_CLASSIC_LABEL = ("Label", "Radiobutton", "Checkbutton", "Frame",
                  "Labelframe", "Button", "Menubutton", "Scale", "Toplevel")


def _lum(color) -> float:
    """粗略亮度 0~1; 解析失败返回 -1 (当作不用管)"""
    try:
        c = str(color).lstrip("#")
        if len(c) == 3:
            c = "".join(ch * 2 for ch in c)
        if len(c) != 6:
            return -1.0
        r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
        return (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    except Exception:  # noqa: BLE001
        return -1.0


def darken_widgets(root, depth=0) -> int:
    """把所有**经典 tk 控件**里的浅色(白底/系统灰)刷成深色。

    旧页面(路线/诊断等)里混着 tk.Entry / Radiobutton, 它们不跟随 ttk 主题,
    在深色界面里会白得扎眼。这里按亮度判断, 只改浅色, 深色/自定义色不动。
    返回改了多少个控件。
    """
    n = 0
    try:
        children = root.winfo_children()
    except Exception:  # noqa: BLE001
        return 0
    for ch in children:
        try:
            cls = ch.winfo_class()
        except Exception:  # noqa: BLE001
            continue
        if cls in _CLASSIC_INPUT:
            try:
                if _lum(ch.cget("bg")) > 0.55:
                    ch.configure(bg=BG_INPUT, fg=TEXT, relief="flat",
                                 highlightthickness=int(bool(ch.cget("highlightthickness"))),
                                 highlightbackground=BORDER, highlightcolor=ACCENT)
                    try:
                        ch.configure(insertbackground=ACCENT)
                    except Exception:  # noqa: BLE001
                        pass
                    n += 1
            except Exception:  # noqa: BLE001
                pass
        elif cls in _CLASSIC_LABEL:
            try:
                if _lum(ch.cget("bg")) > 0.55:
                    ch.configure(bg=BG_CARD, fg=TEXT)
                    n += 1
                if cls in ("Radiobutton", "Checkbutton"):
                    ch.configure(activebackground=BG_CARD, activeforeground=ACCENT,
                                 selectcolor=BG_INPUT, highlightthickness=0)
            except Exception:  # noqa: BLE001
                pass
        elif cls == "Canvas":
            try:
                if _lum(ch.cget("bg")) > 0.55:
                    ch.configure(bg=BG_APP, highlightthickness=0)
                    n += 1
            except Exception:  # noqa: BLE001
                pass
        if depth < 12:
            n += darken_widgets(ch, depth + 1)
    return n
