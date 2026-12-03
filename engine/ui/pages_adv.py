# -*- coding: utf-8 -*-
"""高级参数页 v3 —— 与战斗参数页同一套布局语言

v2 的问题（实测）:
  · 卡片 `Card.autosize=True` + `sticky="new"` -> 行内**底边参差**，矮卡下面大片死区。
  · 「其它参数」一张卡里塞了 **55 项**（而且其中一半在上面的卡片或战斗参数页已经有了）
    -> 这张卡单独 1061px 高，整页 1738px，滚到底要滚 4 屏，全是重复项。
  · 单位混用 `0-255` / `0=关` / `0/1` / 空。

v3:
  · 3 列 × 4 行，行内卡片**等高**（按该行最高的内容统一高度）。
  · 「其它参数」按语义拆成 5 张卡（感知补充 / 节奏补充 / 技能 / 自动卖装 / 任务自动化），
    并**去掉与上面卡片、与战斗参数页重复的项**。
  · 单位统一：`s / ms / px / 0~1 / 0~255 / 帧 / 只 / Hz / 关=0 / 开=1`。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ui import theme as T
from ui.widgets import Card, CheckSquare, FieldRow, PillButton, ScrollFrame

N_COLS = 3




# ---- 旧「其它参数」清单: v3 已按语义拆进 5 张卡, 此常量仅供 tools/orphan_params.py 参考 ----
# 删页后失去控件的参数: (变量名, 中文标签, 单位)
# 只列**可调**的; 纯展示类 (汇总/EMA/门禁分/地图别名) 不列, 它们由程序自己刷新
ORPHAN_ROWS = (
    # ---- 战斗/走位 ----
    ("v_atk_jit", "攻击间隔抖动", "0~1"),
    ("v_dir_lock", "朝向锁时长", "s"),
    ("v_turn_gap", "转身最小间隔", "s"),
    ("v_nav_hold", "攻击后压制导航", "s"),
    ("v_post_obs", "攻击后观察窗口", "s"),
    ("v_resume", "受击后恢复延迟", ""),
    ("v_rev_dist", "反向退步距离", "px"),
    ("v_rev_hold", "反向退步按住", "ms"),
    ("v_rev_cd", "反向退步冷却", "s"),
    # ---- 拟人/节奏 ----
    ("v_jump", "跳跃间隔", "s"),
    ("v_walk", "走动间隔", "s"),
    ("v_walk_ms", "走动时长", "ms"),
    ("v_break", "休息间隔", "s"),
    # ---- 感知/扫描 ----
    ("v_scan_hz", "怪物扫描频率", "Hz"),
    ("v_offx", "名牌偏移 X", "px"),
    ("v_offy", "名牌偏移 Y", "px"),
    # ---- 赶路技能 ----
    ("v_travel_keys", "赶路技能键", ""),
    ("v_travel_gap", "赶路技能间隔", "s"),
    # ---- 看门狗 ----
    ("v_wd_range", "判卡位移阈值", "px"),
    ("v_wd_to", "判卡超时", "s"),
    # ---- BUFF ----
    ("v_bf_keys", "BUFF 技能键", ""),
    ("v_bf_cd", "BUFF 冷却", "s"),
    ("v_bf_def", "BUFF 默认冷却", "s"),
    # ---- 自动卖装 ----
    ("v_as_en", "卖装总开关", "0/1"),
    ("v_as_btn", "卖装按钮键", ""),
    ("v_as_item", "卖装物品坐标", ""),
    ("v_as_iv", "卖装间隔", "s"),
    # ---- 观察者 (伤害数字/怪物血条) ----
    ("v_ob_death", "死亡确认帧数", "帧"),
    ("v_ob_dmg_ratio", "伤害数字占比", ""),
    ("v_ob_dmg_val", "伤害数字亮度", ""),
    ("v_ob_dmg_hold", "伤害数字保持", "s"),
    ("v_ob_bar_ratio", "怪物血条占比", ""),
    ("v_ob_bar_val", "怪物血条亮度", ""),
    ("v_ob_bar_sat", "怪物血条饱和度", ""),
    # ---- 重登 ----
    ("v_rl_srv", "重登 大区", ""),
    ("v_rl_chan", "重登 频道", ""),
    ("v_rl_char", "重登 角色", ""),
    ("v_rl_rec", "重登 记录", ""),
    ("v_rl_step_wait", "重登 每步等待", "s"),
    # ---- 任务点击 ----
    ("v_tk_en", "任务自动化", "0/1"),
    ("v_tk_btn", "任务 按钮键", ""),
    ("v_tk_dlg", "任务 对话框特征", ""),
    ("v_tk_npc", "任务 NPC 文字", ""),
    ("v_tk_cd", "任务 冷却", "s"),
    ("v_tk_front", "任务 前台确认", "0/1"),
    # ---- 路线命中/角色点 ----
    ("v_rt_en", "路线命中判定", "0/1"),
    ("v_rt_hit_recent", "命中判定窗口", "s"),
    ("v_rt_hit_settle", "命中判定延迟", "s"),
    ("v_rp_lo", "角色点 HSV 下限", ""),
    ("v_rp_hi", "角色点 HSV 上限", ""),
    ("v_rp_min", "角色点最小面积", "px"),
    ("v_rp_max", "角色点最大面积", "px"),
    ("v_rp_tol", "角色点容差", "px"),
    ("v_rp_cf", "角色点确认帧", "帧"),
)


class AdvPageMixin:
    """3 列等高卡片 + 滚动"""

    # ---------------- 卡片定义 ----------------
    # (标题, 列, 行, 字段[(标签, 变量名, 单位)], 额外控件)
    # 额外控件: ("check", 变量, 文案) / ("combo", 变量, 文案, 宽, 取值) / ("btn", 文案, 命令, 宽, kind)
    #           ("text", 变量, 说明) / ("row", [ ("btn",...) , ... ])
    _ADV_CARDS = (
        # -------- 行 0: 识别 / 门禁 / 定位 --------
        ("怪物感知", 0, 0,
         (("匹配相似度", "v_det_conf", "0~1"),
          ("颜色校验", "v_color", "关=0"),
          ("连续确认帧", "v_confirm_frames", "帧"),
          ("扫描频率", "v_scan_hz", "Hz"),
          ("最低怪数", "v_min_mobs", "只"),
          ("攻击范围", "v_engage", "px")),
         (("check", "v_mob_en", "启用怪扫+自动转身"),
          ("check", "v_flip", "镜像模板"),
          ("check", "v_face_first", "打之前先转身（怪在身后也先转身）"))),

        ("地图身份门禁（小地图匹配）", 1, 0,
         (("阈值", "v_map_thr", "0~1"),),
         (("check", "v_map_en", "启用门禁"),
          ("check", "v_map_enf", "不匹配时中止（否则只暂停）"),
          ("row", (("btn", "▶ 从当前画面设为模板", "_seed_map_gate", 176, "ghost"),)),
          ("text", "v_map_state", ""))),

        ("角色定位（名牌 + 黄点）", 2, 0,
         (("名牌阈值", "v_pl_conf", "0~1"),
          ("黄点容差", "v_rp_tol", "px"),
          ("黄点亮度下限", "v_rp_lo", "0~255"),
          ("黄点亮度上限", "v_rp_hi", "0~255"),
          ("角色点确认帧", "v_rp_cf", "帧")),
         (("check", "v_pl_en", "启用名牌定位"),
          ("check", "v_rp_en", "启用黄点检测"),
          ("row", (("btn", "框选角色名字", "_pick_toggle", 116, "ghost"),
                   ("btn", "框选角色灯泡", "_pick_bulb_toggle", 116, "ghost"))))),

        # -------- 行 1: 掉线 / 标定 / 锚点 --------
        ("掉线自动登录", 0, 1,
         (("大区", "v_rl_srv", ""),
          ("频道", "v_rl_chan", ""),
          ("角色", "v_rl_char", ""),
          ("每步等待", "v_rl_step_wait", "s")),
         (("check", "v_rl_on", "启用自动登录"),
          ("row", (("btn", "截取掉线对话框", "_pick_disconnect", 128, "ghost"),
                   ("btn", "截取连接按钮", "_pick_connect_btn", 122, "ghost"))),
          ("row", (("btn", "测试掉线识别", "_test_disconnect", 122, "ghost"),
                   ("btn", "立即登录", "_login_now", 100, "danger"))))),

        ("ROI 标定 / 模板", 1, 1,
         (),
         (("text", None, "标定时弹 1:1 大图，拖框"),
          ("row", (("btn", "▶ 框选标定", "_roi_calibrate", 116, "accent"),
                   ("btn", "保存当前画面", "_save_now_frame", 122, "ghost"))),
          ("row", (("btn", "重载模板/参数", "_reload_mob", 160, "ghost"),)))),

        ("角色锚点 / 职业", 2, 1,
         (),
         (("text", "v_anchor", ""),
          ("combo", "v_job", "职业", 12, "JOB"),
          ("row", (("btn", "打开模板目录", "_open_templates", 150, "ghost"),)))),

        # -------- 行 2: 感知补充 / 节奏补充 / 技能 --------
        ("感知补充", 0, 2,
         (("名牌偏移 X", "v_offx", "px"),
          ("名牌偏移 Y", "v_offy", "px"),
          ("角色点最小面积", "v_rp_min", "px"),
          ("角色点最大面积", "v_rp_max", "px"),
          ("判卡位移阈值", "v_wd_range", "px"),
          ("判卡超时", "v_wd_to", "s")), ()),

        ("节奏补充", 1, 2,
         (("转身最小间隔", "v_turn_gap", "s"),
          ("恢复延迟区间", "v_resume", "s, s"),
          ("路线命中判定", "v_rt_en", "开=1"),
          ("重登记录", "v_rl_rec", "")), ()),

        ("技能", 2, 2,
         (("赶路技能键", "v_travel_keys", ""),
          ("赶路技能间隔", "v_travel_gap", "s"),
          ("BUFF 技能键", "v_bf_keys", ""),
          ("BUFF 冷却", "v_bf_cd", "s"),
          ("BUFF 默认冷却", "v_bf_def", "s")), ()),

        # -------- 行 3: 卖装 / 任务 --------
        ("自动卖装", 0, 3,
         (("卖装总开关", "v_as_en", "开=1"),
          ("卖装按钮键", "v_as_btn", ""),
          ("卖装物品坐标", "v_as_item", ""),
          ("卖装间隔", "v_as_iv", "s")), ()),

        ("任务自动化", 1, 3,
         (("任务自动化", "v_tk_en", "开=1"),
          ("任务按钮键", "v_tk_btn", ""),
          ("任务对话框特征", "v_tk_dlg", ""),
          ("任务 NPC 文字", "v_tk_npc", ""),
          ("任务冷却", "v_tk_cd", "s"),
          ("任务前台确认", "v_tk_front", "开=1")), ()),
    )

    def _page_adv(self, parent) -> None:
        sf = ScrollFrame(parent, bg=T.BG_APP)
        sf.pack(fill="both", expand=True)
        wrap = tk.Frame(sf.body, bg=T.BG_APP)
        wrap.pack(fill="both", expand=True, padx=14, pady=12)

        grid = tk.Frame(wrap, bg=T.BG_APP)
        grid.pack(fill="x")
        for c in range(N_COLS):
            grid.columnconfigure(c, weight=1, uniform="adv")

        by_row = {}
        for title, col, row, fields, extras in self._ADV_CARDS:
            card = Card(grid, title, pad=12, autosize=False)
            card.grid(row=row, column=col, sticky="nsew",
                      padx=(0 if col == 0 else 10, 0), pady=(0, 8))
            by_row.setdefault(row, []).append(card)
            for label, vname, unit in fields:
                var = getattr(self, vname, None)
                if var is None:
                    continue
                FieldRow(card.body, label, var, unit, width=9).pack(
                    anchor="w", pady=2)
            for ex in extras:
                self._adv_extra(card, ex)

        # ---- 等高: 每行按最高内容统一高度 ----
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

        # ---- 底部: 去地图诊断 ----
        bar = Card(wrap, "", pad=10, autosize=False)
        bar.pack(fill="x", pady=(0, 12))
        inner = tk.Frame(bar.body, bg=T.BG_CARD)
        inner.pack(fill="x")
        PillButton(inner, "打开「地图诊断」（画面框选 / 小地图标定）",
                   command=lambda: self._goto_page("地图诊断"),
                   kind="ghost", width=300, height=30).pack(side="left")
        tk.Label(inner, text="低频/进阶参数，日常战斗在「战斗参数」",
                 bg=T.BG_CARD, fg=T.TEXT_MUTED, font=T.F_SM).pack(
            side="left", padx=16)
        bar.configure(height=30 + 10 * 2 + 6)

    # ------------------------------------------------------------------
    def _adv_extra(self, card, ex) -> None:
        """往卡片里塞一个额外控件 (勾选 / 下拉 / 按钮行 / 说明文本)"""
        kind = ex[0]
        if kind == "check":
            _v = getattr(self, ex[1], None)
            if _v is not None:
                CheckSquare(card.body, ex[2], _v).pack(anchor="w", pady=(6, 0))
            return
        if kind == "text":
            v = getattr(self, ex[1], None) if ex[1] else None
            try:
                if v is not None:
                    tk.Label(card.body, textvariable=v, bg=T.BG_CARD,
                             fg=T.TEXT, font=("Consolas", 9), justify="left",
                             wraplength=270, anchor="w").pack(
                        anchor="w", pady=(2, 0))
                else:
                    tk.Label(card.body, text=ex[2] or "", bg=T.BG_CARD,
                             fg=T.TEXT_MUTED, font=T.F_SM, justify="left",
                             wraplength=270, anchor="w").pack(
                        anchor="w", pady=(2, 0))
            except Exception:  # noqa: BLE001
                pass
            return
        if kind == "combo":
            v = getattr(self, ex[1], None)
            if v is None:
                return
            try:
                r = tk.Frame(card.body, bg=T.BG_CARD)
                r.pack(anchor="w", pady=(8, 0))
                tk.Label(r, text=ex[2], bg=T.BG_CARD, fg=T.TEXT,
                         font=T.F_BODY, width=5, anchor="w").pack(
                    side="left", padx=(0, 6))
                values = ex[4]
                if values == "JOB":
                    from ui.common import JOB_LABELS
                    values = tuple(JOB_LABELS.values())
                ttk.Combobox(r, textvariable=v, width=ex[3],
                             state="readonly", values=values).pack(side="left")
            except Exception:  # noqa: BLE001
                pass
            return
        if kind == "row":
            r = tk.Frame(card.body, bg=T.BG_CARD)
            r.pack(anchor="w", pady=(6, 0))
            for b in ex[1]:
                kind_b, text, what, w, style = b
                cmd = self._adv_cmd(what)
                if cmd is None:
                    continue
                try:
                    PillButton(r, text, command=cmd, kind=style, width=w,
                               height=28).pack(side="left", padx=(0, 6))
                except Exception:  # noqa: BLE001
                    pass

    def _adv_cmd(self, what):
        """按钮名 -> 回调 (避免在数据结构里塞 lambda 影响可读性)"""
        if what == "_open_templates":
            return lambda: self._open("vision/templates")
        return getattr(self, what, None)