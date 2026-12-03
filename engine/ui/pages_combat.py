# -*- coding: utf-8 -*-
"""战斗参数页 v3 —— 重排布局

v2 的问题（实测）:
  · 卡片 `sticky="new"` + Card.autosize -> 同一行四张卡**底边参差**（155/151/225/124），
    矮卡下面留大片死区，看着乱。
  · 卡片高度是 `44 + 42*n + extra` 猜的，和真实内容对不上（随机行为算 262，实际 225）。
  · 分组粒度悬殊：一卡 8 项（战斗控制）对一卡 1 项（检测预设）。
  · 单位文字有 `s,s` 这种重复残留（5 处）。

v3:
  · 3 列（1183/3 ≈ 390，一行 3 张），每行卡片**等高**（按该行最高的内容统一 configure）。
  · 分组按语义均衡到 3~5 项/卡，共 9 张 + 底部保存条。
  · 单位统一：`s` / `ms` / `px` / `0~1` / `0~255` / `帧` / `关=0`。
  · `s,s` -> `s`。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ui import theme as T
from ui.widgets import Card, CheckSquare, FieldRow, PillButton, ScrollFrame

# (标题, 列, 行, 字段, 额外控件)
# 额外控件: ("check", 变量名, 文案) / ("combo", 变量名, 文案, 宽度, 取值)
CARD_DEFS = (
    # ---------------- 第 0 行: 生存 / 输出节奏 / 拟人化 ----------------
    ("喝药", 0, 0,
     (("HP 阈值", "v_hp", "0~1"),
      ("MP 阈值", "v_mp", "0~1"),
      ("同药冷却", "v_pot_cd", "ms")), ()),
    ("攻击节奏", 1, 0,
     (("攻击间隔", "v_atk_iv", "ms"),
      ("高斯抖动", "v_atk_jit", "0~1")),
     (("check", "v_attack_on_mob", "仅识别到怪物才攻击"),)),
    ("随机行为（拟人化）", 2, 0,
     (("跳跃间隔", "v_jump", "s"),
      ("走动间隔", "v_walk", "s"),
      ("走动时长", "v_walk_ms", "ms"),
      ("休息间隔", "v_break", "s"),
      ("休息时长", "v_brs", "s")), ()),

    # ---------------- 第 1 行: 战斗反应 / 攻击后续 / 血条确认 ----------------
    ("战斗反应", 0, 1,
     (("朝向锁", "v_dir_lock", "s"),
      ("反向距离", "v_rev_dist", "px"),
      ("反向时长", "v_rev_hold", "ms"),
      ("反向冷却", "v_rev_cd", "s")), ()),
    ("攻击后续", 1, 1,
     (("攻击后观察", "v_post_obs", "s"),
      ("压制导航", "v_nav_hold", "s"),
      ("受击窗口", "v_rt_hit_recent", "s"),
      ("受击停顿", "v_rt_hit_settle", "s")),
     (("check", "v_rt_mon_clear", "过渡点清怪"),)),
    ("血条观察（击杀确认）", 2, 1,
     (("血条上距", "v_ob_bar_above", "px"),
      ("血条高", "v_ob_bar_h", "px"),
      ("血条外扩", "v_ob_bar_pad", "px"),
      ("血条饱和", "v_ob_bar_sat", "0~255"),
      ("血条亮度", "v_ob_bar_val", "0~255"),
      ("填充比下限", "v_ob_bar_ratio", "0~1"),
      ("死亡确认", "v_ob_death", "帧")), ()),

    # ---------------- 第 2 行: 伤害数字 / 拾取 / 识别预设 ----------------
    ("伤害数字观察", 0, 2,
     (("伤害上距", "v_ob_dmg_above", "px"),
      ("伤害亮度", "v_ob_dmg_val", "0~255"),
      ("伤害像素比", "v_ob_dmg_ratio", "0~1"),
      ("伤害保持", "v_ob_dmg_hold", "s"),
      ("伤害外扩", "v_ob_dmg_pad", "px")), ()),
    ("自动拾取", 1, 2,
     (("点按间隔", "v_pk_every", "s"),),
     (("combo", "v_pk_mode", "模式", 8, ("tap", "hold")),
      ("check", "v_pk_rel", "有怪松手(仅hold)"))),
    ("检测预设", 2, 2,
     (("边缘复核", "v_edge_min", "关=0"),),
     (("combo", "v_preset", "预设", 10,
       ("", "balanced", "sensitive", "strict")),)),
)

N_COLS = 3


class CombatPageMixin:
    _CARD_DEFS = CARD_DEFS          # 兼容旧引用

    def _page_combat_new(self, parent) -> None:
        # 3 行等高卡片 + 保存条在 1600x950 下约 790px, 会比可视区略高 ->
        # 包一层滚动, 小窗口也不会把保存条挤没 (原来保存条被挤成 1x1)
        sf = ScrollFrame(parent, bg=T.BG_APP)
        sf.pack(fill="both", expand=True)
        wrap = tk.Frame(sf.body, bg=T.BG_APP)
        wrap.pack(fill="both", expand=True, padx=14, pady=(12, 0))

        grid = tk.Frame(wrap, bg=T.BG_APP)
        grid.pack(fill="x")
        for c in range(N_COLS):
            grid.columnconfigure(c, weight=1, uniform="cb")
        for r in range(3):
            grid.rowconfigure(r, weight=0)

        by_row = {}          # row -> [Card]
        for title, col, row, rows, extras in CARD_DEFS:
            card = Card(grid, title, pad=12, autosize=False)
            card.grid(row=row, column=col, sticky="nsew",
                      padx=(0 if col == 0 else 10, 0), pady=(0, 8))
            by_row.setdefault(row, []).append(card)
            for label, vname, unit in rows:
                var = getattr(self, vname, None)
                if var is None:
                    continue
                FieldRow(card.body, label, var, unit, width=9).pack(
                    anchor="w", pady=2)
            for ex in extras:
                if ex[0] == "check":
                    _v = getattr(self, ex[1], None)
                    if _v is not None:
                        CheckSquare(card.body, ex[2], _v).pack(
                            anchor="w", pady=(8, 0))
                elif ex[0] == "combo":
                    _v = getattr(self, ex[1], None)
                    if _v is None:
                        continue
                    r0 = tk.Frame(card.body, bg=T.BG_CARD)
                    r0.pack(anchor="w", pady=(8, 0))
                    tk.Label(r0, text=ex[2], bg=T.BG_CARD, fg=T.TEXT,
                             font=T.F_BODY, width=5, anchor="w"
                             ).pack(side="left", padx=(0, 6))
                    ttk.Combobox(r0, textvariable=_v, width=ex[3],
                                 state="readonly", values=ex[4]
                                 ).pack(side="left")

        # ---- 等高: 每行按最高的那张统一高度 (Card.autosize=False 时高度由我们给) ----
        def _equalize():
            try:
                self.root.update_idletasks()
            except Exception:  # noqa: BLE001
                pass
            for _r, cards in by_row.items():
                need = 0
                for c in cards:
                    try:
                        h = c.body.winfo_reqheight() + 12 * 2 + 18 + 4
                    except Exception:  # noqa: BLE001
                        h = 0
                    need = max(need, h)
                if need <= 0:
                    continue
                for c in cards:
                    try:
                        c.configure(height=need)
                        c._redraw()
                    except Exception:  # noqa: BLE001
                        pass

        _equalize()
        try:
            self.root.after_idle(_equalize)
        except Exception:  # noqa: BLE001
            pass

        # ---- 保存条 ----
        bar = Card(wrap, "", pad=10, autosize=False)
        bar.pack(fill="x", pady=(0, 12))
        inner = tk.Frame(bar.body, bg=T.BG_CARD)
        inner.pack(fill="x")
        PillButton(inner, "💾  保存战斗参数到 farm.yaml", command=self._save,
                   kind="accent", width=250, height=32).pack(side="left")
        tk.Label(inner, text="写回 config/farm.yaml（保留注释）",
                 bg=T.BG_CARD, fg=T.TEXT_MUTED, font=T.F_SM, justify="left",
                 wraplength=420).pack(side="left", padx=16)
        bar.configure(height=32 + 10 * 2 + 6)