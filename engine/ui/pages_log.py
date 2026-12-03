# -*- coding: utf-8 -*-
"""挂机运行日志页 (独立成页): 左=日志正文, 右=筛选/操作

    ┌ 运行日志 ──────────────────────────────┬ 操作 ────────────┐
    │ [log Text, 自动滚动]                    │ [导出日志…]      │
    │                                         │ [打开 logs]      │
    │                                         │ [清屏]           │
    │                                         │ ☑ 自动滚动       │
    └─────────────────────────────────────────┴──────────────────┘

复用旧的 self.log (Text) —— 把它**搬进**这个页面, 旧页底部的日志框就不再需要。
"""
from __future__ import annotations

import tkinter as tk

from ui import theme as T
from ui.widgets import Card, CheckSquare, PillButton


class LogPageMixin:
    def _page_log_new(self, parent) -> None:
        wrap = tk.Frame(parent, bg=T.BG_APP)
        wrap.pack(fill="both", expand=True, padx=14, pady=12)

        row = tk.Frame(wrap, bg=T.BG_APP)
        row.pack(fill="both", expand=True)
        main = Card(row, "运行日志", pad=12, autosize=False)
        main.pack(side="left", fill="both", expand=True, padx=(0, 10))

        # Tk 不能给控件换父容器 -> 在这里**新建**一个 Text, 把历史内容搬过来,
        # 之后 self.log 指向新控件 (日志泵/导出/清屏都跟着走)。
        new = tk.Text(main.body, height=20, bg=T.BG_APP, fg=T.TEXT,
                      relief="flat", highlightthickness=0, bd=0,
                      insertbackground=T.ACCENT, wrap="none",
                      font=("Consolas", 10), state="disabled")
        new.tag_configure("err", foreground="#ff6b6b")
        new.tag_configure("head", foreground="#7bd88f")
        new.pack(fill="both", expand=True)
        old = getattr(self, "log", None)
        if old is not None and old is not new:
            try:
                txt = old.get("1.0", "end-1c")
                if txt.strip():
                    new.configure(state="normal")
                    new.insert("1.0", txt)
                    new.configure(state="disabled")
            except Exception:  # noqa: BLE001
                pass
        self.log = new

        side = Card(row, "操作", pad=12, autosize=False, width=250)
        side.configure(width=230)
        side.pack(side="left", fill="y", anchor="n")
        side.pack_propagate(False)
        PillButton(side.body, "导出日志…", command=self._export_log,
                   kind="ghost", width=180, height=30).pack(anchor="w", pady=4)
        PillButton(side.body, "打开 logs 目录", command=lambda: self._open("logs"),
                   kind="ghost", width=180, height=30).pack(anchor="w", pady=4)
        PillButton(side.body, "清屏", command=self._log_clear,
                   kind="danger", width=180, height=30).pack(anchor="w", pady=4)
        if not hasattr(self, "v_log_autoscroll"):
            self.v_log_autoscroll = tk.BooleanVar(value=True)
        CheckSquare(side.body, "自动滚动到底部", self.v_log_autoscroll).pack(
            anchor="w", pady=(12, 0))
        tk.Label(side.body, text="日志同时写入 logs/ 目录\n(按天分文件)",
                 bg=T.BG_CARD, fg=T.TEXT_MUTED, font=T.F_CAP,
                 justify="left").pack(anchor="w", pady=(10, 0))

    # 清屏 (Text 是 disabled 状态, 要临时解锁)
    def _log_clear(self):
        try:
            w = getattr(self, "log", None)
            if w is None:
                return
            w.configure(state="normal")
            w.delete("1.0", "end")
            w.configure(state="disabled")
        except Exception:  # noqa: BLE001
            pass
