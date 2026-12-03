# -*- coding: utf-8 -*-
"""挂机状态监视页 (照 MaiDuDu「挂机状态监视」重做, 卡片 + 进度条)

    ┌ 运行状态 ────────────────────────────────────────────────┐
    │ ● 挂机中          HP [████████░░] 78%    MP [███░░░] 35% │
    │ 门禁 ✓ 0.93      fps 29.7      圈速 5.1 圈/秒             │
    ├ 判定指标 ─────────────────┬ 计数器 ──────────────────────┤
    │ 状态 / 锚点 / 最近按键     │ kill / attack / pot / pick …  │
    └───────────────────────────┴──────────────────────────────┘
"""
from __future__ import annotations

import tkinter as tk

from ui import theme as T
from ui.widgets import Card, ScrollFrame


class _Bar(tk.Canvas):
    """细进度条 (青绿填充)"""

    def __init__(self, master, w=240, h=14, bg=T.BG_CARD):
        super().__init__(master, width=w, height=h, bg=bg,
                         highlightthickness=0, bd=0)
        self._bw, self._bh = w, h
        self._pct = 0.0
        self._draw()

    def set(self, pct: float):
        self._pct = max(0.0, min(1.0, float(pct or 0.0)))
        self._draw()

    def _draw(self):
        from ui.widgets import rr_points
        self.delete("all")
        self.create_polygon(rr_points(0, 0, self._bw - 1, self._bh - 1, 6),
                            fill="#1b2129", outline="", smooth=True,
                            splinesteps=8)
        fw = int(self._bw * self._pct)
        if fw > 6:
            col = T.ACCENT if self._pct > 0.35 else T.DANGER
            self.create_polygon(rr_points(0, 0, fw, self._bh - 1, 6),
                                fill=col, outline="", smooth=True,
                                splinesteps=8)


class MonitorPageMixin:
    def _page_monitor(self, parent) -> None:
        # 加了统计三卡之后内容变高 -> 整页放进 ScrollFrame
        sf = ScrollFrame(parent, bg=T.BG_APP)
        sf.pack(fill="both", expand=True)
        wrap = tk.Frame(sf.body, bg=T.BG_APP)
        wrap.pack(fill="both", expand=True, padx=14, pady=12)

        # ---------------- ① 运行状态 ----------------
        c1 = Card(wrap, "运行状态", pad=14)
        c1.pack(fill="x")
        top = tk.Frame(c1.body, bg=T.BG_CARD)
        top.pack(fill="x")
        self.lbl_mon_state = tk.Label(top, text="空闲", bg=T.BG_CARD,
                                      fg=T.TEXT, font=(T.FONT, 16, "bold"))
        self.lbl_mon_state.pack(side="left", padx=(0, 24))

        hp_box = tk.Frame(top, bg=T.BG_CARD)
        hp_box.pack(side="left", padx=(0, 24))
        tk.Label(hp_box, text="HP", bg=T.BG_CARD, fg=T.TEXT_MUTED,
                 font=T.F_SM).pack(side="left", padx=(0, 6))
        self.bar_hp = _Bar(hp_box, 220, 14)
        self.bar_hp.pack(side="left")
        self.lbl_hp = tk.Label(hp_box, text="—", bg=T.BG_CARD, fg=T.TEXT,
                               font=T.F_SM, width=8, anchor="w")
        self.lbl_hp.pack(side="left", padx=(8, 0))

        mp_box = tk.Frame(top, bg=T.BG_CARD)
        mp_box.pack(side="left")
        tk.Label(mp_box, text="MP", bg=T.BG_CARD, fg=T.TEXT_MUTED,
                 font=T.F_SM).pack(side="left", padx=(0, 6))
        self.bar_mp = _Bar(mp_box, 180, 14)
        self.bar_mp.pack(side="left")
        self.lbl_mp = tk.Label(mp_box, text="—", bg=T.BG_CARD, fg=T.TEXT,
                               font=T.F_SM, width=8, anchor="w")
        self.lbl_mp.pack(side="left", padx=(8, 0))

        mid = tk.Frame(c1.body, bg=T.BG_CARD)
        mid.pack(fill="x", pady=(12, 0))
        self.lbl_mon_line = tk.Label(mid, text="门禁 —    fps —    圈速 —",
                                     bg=T.BG_CARD, fg=T.TEXT_MUTED, font=T.F_BODY)
        self.lbl_mon_line.pack(side="left")

        # ---------------- ② 判定指标 + 计数器 ----------------
        row = tk.Frame(wrap, bg=T.BG_APP)
        row.pack(fill="both", expand=True, pady=(10, 0))
        c2 = Card(row, "判定指标", pad=14, autosize=False)
        c2.pack(side="left", fill="both", expand=True, padx=(0, 10))
        self.txt_mon = tk.Text(c2.body, height=12, bg=T.BG_CARD, fg=T.TEXT,
                               relief="flat", highlightthickness=0,
                               font=T.F_BODY, state="disabled", wrap="word")
        self.txt_mon.pack(fill="both", expand=True)

        c3 = Card(row, "计数器", pad=14, autosize=False, width=360)
        c3.pack(side="left", fill="both")
        self.txt_cnt = tk.Text(c3.body, height=12, width=30, bg=T.BG_CARD,
                               fg=T.TEXT, relief="flat", highlightthickness=0,
                               font=T.F_BODY, state="disabled", wrap="word")
        self.txt_cnt.pack(fill="both", expand=True)

        # ---------------- ③④⑤ 统计: 等级/经验 · 金币 · 消耗 + 按图排行 ----
        stats_wrap = tk.Frame(wrap, bg=T.BG_APP)
        stats_wrap.pack(fill="x", pady=(10, 0))
        try:
            self._stats_build_cards(stats_wrap)
        except Exception as e:  # noqa: BLE001
            self._append(f"[stats] 统计卡片构建失败: {e!r}\n", "err")

        self._mon_last = None
        # 占位文字: 未启动时也有内容, 不至于看成空白卡片
        self._put(self.txt_mon,
                  "状态      空闲\n\n锚点      —\n\n地图门禁  —\n\n最近按键  —\n")
        self._put(self.txt_cnt, "启动挂机后这里显示 kill / attack / pot / pick 等计数器")

    # ---------------- 同步 ----------------
    def _monitor_sync(self):
        """由状态轮询调用: 把 loop 的实时状态刷到监视页"""
        try:
            live = self._session_live()
            st = {}
            if live and getattr(self.session, "loop", None) is not None:
                st = self.session.loop.st or {}
            name = str(st.get("state") or ("挂机中" if live else "空闲"))
            self.lbl_mon_state.configure(text=name,
                                         fg=(T.OK if live else T.TEXT))
            hp = st.get("hp")
            mp = st.get("mp")
            # 挂机没跑时也要显示: 用开机读数器(共享采集)的 HP/MP
            if not isinstance(hp, (int, float)) or not isinstance(mp, (int, float)):
                try:
                    lr = getattr(self, "_lr", None)
                    if lr is None:
                        lr = self._live_reader()
                    sn = lr.snapshot() if lr is not None else {}
                    if not isinstance(hp, (int, float)) and isinstance(
                            sn.get("hp"), (int, float)):
                        hp = sn["hp"]
                    if not isinstance(mp, (int, float)) and isinstance(
                            sn.get("mp"), (int, float)):
                        mp = sn["mp"]
                except Exception:                  # noqa: BLE001
                    pass
            self.bar_hp.set(hp if isinstance(hp, (int, float)) else 0.0)
            self.bar_mp.set(mp if isinstance(mp, (int, float)) else 0.0)
            self.lbl_hp.configure(text=f"{hp * 100:.0f}%" if isinstance(hp, (int, float)) else "—")
            self.lbl_mp.configure(text=f"{mp * 100:.0f}%" if isinstance(mp, (int, float)) else "—")
            fps = ""
            loop = getattr(self.session, "loop", None) if live else None
            if loop is not None and getattr(loop, "cap", None) is not None:
                fps = f"{loop.cap.fps_ema:.1f}"
            gate = st.get("map")
            gate_s = ("✓" if (gate is not None and self.map_gate is not None
                              and gate >= self.map_gate.thr) else "✗") if gate is not None else "—"
            line = (f"门禁 {gate_s} {gate:.2f}" if isinstance(gate, (int, float))
                    else "门禁 —") + f"    fps {fps or '—'}"
            try:
                line += f"    圈速 {self.v_loop_hz.get() if hasattr(self, 'v_loop_hz') else '—'}"
            except Exception:  # noqa: BLE001
                pass
            self.lbl_mon_line.configure(text=line)
            body = (f"状态      {name}\n\n"
                    f"锚点      {st.get('conf', 0):.3f}\n\n"
                    f"地图门禁  {gate if gate is not None else '—'}\n\n"
                    f"最近按键  {self.v_lastkey.get() if hasattr(self, 'v_lastkey') else '—'}\n")
            self._put(self.txt_mon, body)
            self._put(self.txt_cnt, "  ".join(
                f"{k} = {v}" for k, v in
                (self.session.loop.stats.items() if loop is not None else [])
            ) or "—")
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _put(widget, text):
        # 内容没变就别重写 (每 100ms 无条件 delete+insert 是白烧)
        try:
            if widget.get("1.0", "end-1c") == text:
                return
        except Exception:  # noqa: BLE001
            pass
        try:
            widget.configure(state="normal")
            widget.delete("1.0", "end")
            widget.insert("1.0", text)
            widget.configure(state="disabled")
        except Exception:  # noqa: BLE001
            pass
