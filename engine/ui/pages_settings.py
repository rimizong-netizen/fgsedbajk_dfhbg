# -*- coding: utf-8 -*-
"""设置页 v3 —— 与「战斗参数」「高级参数」同一套布局语言

v2 的问题（实测）:
  · Card.autosize=True + sticky="new" -> 行内底边参差、下方死区
  · 卡片高度靠猜: `48 + 42*len(rows) + extra`
  · 单位有脏数据: 「恢复延迟」写成 `s,s`（它其实是**区间** a,b 两个值）
  · 底部「设备信息 + 保存」用 pack(side=left) 硬拼, 窄窗口下挤成一条
  · 页面本身不能滚: 内容超过可视区就把「关于」和保存按钮顶出屏幕

v3:
  · 3 列 × 3 行, 行内**等高**（按该行最高内容统一 configure）, 整页可滚
  · 单位统一: ms / s / 次 / fps / 连续 / 0~1 / 逗号分隔
  · 「恢复延迟」改成「恢复延迟区间」, 单位 `s, s`（与 params.py 的 resume_delay_s 对得上）
  · 设备信息 / 保存 / 关于 各占一张卡, 不再硬拼
"""
from __future__ import annotations

import tkinter as tk

from ui import theme as T
from ui.widgets import Card, CheckSquare, FieldRow, PillButton, ScrollFrame

N_COLS = 3


class SettingsPageMixin:
    # (标题, 列, 行, 字段[(标签, 变量名, 单位)], 额外)
    # 额外: ("check", 变量, 文案) / ("hint", 文案)
    _SETTING_CARDS = (
        ("识别调度", 0, 0,
         (("识别周期", "v_update_ms", "ms"),
          ("读数 EMA", "v_ema", "0~1")),
         (("hint", "识别独立于预览，不占识别预算"),)),

        ("门禁安全（防误注入）", 1, 0,
         (("坏帧→暂停", "v_gate_bad", "连续"),
          ("好帧→恢复", "v_gate_good", "连续"),
          ("最低采集 fps", "v_min_fps", "fps"),
          ("帧陈旧", "v_stale", "s"),
          ("ACK 失败上限", "v_ack", "次"),
          ("恢复延迟区间", "v_resume", "s, s")),
         (("hint", "画面丢失 / 门禁失配 → 立即停手"),)),

        ("Buff 定时施放", 2, 0,
         (("技能键", "v_bf_keys", "逗号"),
          ("各自冷却", "v_bf_cd", "s,逗号"),
          ("默认冷却", "v_bf_def", "s")),
         (("hint", "键名对应 keybinds；留空 = 不施放"),)),

        ("看门狗（原地卡死破解）", 0, 1,
         (("位移阈值", "v_wd_range", "px"),
          ("超时", "v_wd_to", "s")),
         (("check", "v_wd_en", "启用"),
          ("hint", "位移 < 阈值且持续超时 → 随机跳 / 走"),)),
    )

    def _page_settings_new(self, parent) -> None:
        sf = ScrollFrame(parent, bg=T.BG_APP)
        sf.pack(fill="both", expand=True)
        wrap = tk.Frame(sf.body, bg=T.BG_APP)
        wrap.pack(fill="both", expand=True, padx=14, pady=12)

        grid = tk.Frame(wrap, bg=T.BG_APP)
        grid.pack(fill="x")
        for c in range(N_COLS):
            grid.columnconfigure(c, weight=1, uniform="sb")

        by_row = {}
        for title, col, row, fields, extras in self._SETTING_CARDS:
            card = Card(grid, title, pad=12, autosize=False)
            card.grid(row=row, column=col, sticky="nsew",
                      padx=(0 if col == 0 else 10, 0), pady=(0, 8))
            by_row.setdefault(row, []).append(card)
            for ex in extras:
                if ex[0] == "check":
                    _v = getattr(self, ex[1], None)
                    if _v is not None:
                        CheckSquare(card.body, ex[2], _v).pack(
                            anchor="w", pady=(4, 4))
            for label, vname, unit in fields:
                var = getattr(self, vname, None)
                if var is None:
                    continue
                FieldRow(card.body, label, var, unit, width=10).pack(
                    anchor="w", pady=2)
            for ex in extras:
                if ex[0] == "hint":
                    tk.Label(card.body, text=ex[1], bg=T.BG_CARD,
                             fg=T.TEXT_MUTED, font=T.F_CAP, justify="left",
                             wraplength=280).pack(anchor="w", pady=(8, 0))

        # ---- 第 2 行: 设备信息 / 保存 ----
        dev = Card(grid, "设备信息（只读）", pad=12, autosize=False)
        dev.grid(row=1, column=1, sticky="nsew", padx=(10, 0), pady=(0, 8))
        by_row.setdefault(1, []).append(dev)
        try:
            info = self._devinfo()
        except Exception:  # noqa: BLE001
            info = "—"
        self.txt_dev = tk.Text(dev.body, height=6, bg=T.BG_CARD,
                               fg=T.TEXT_MUTED, relief="flat",
                               highlightthickness=0, font=("Consolas", 9),
                               state="disabled", wrap="word")
        self.txt_dev.pack(fill="both", expand=True, pady=(2, 6))
        self._dev_put(info)
        PillButton(dev.body, "打开 device.yaml",
                   command=lambda: self._open("config/device.yaml"),
                   kind="ghost", width=150, height=26).pack(anchor="w")

        act = Card(grid, "保存 / 重载", pad=12, autosize=False)
        act.grid(row=1, column=2, sticky="nsew", padx=(10, 0), pady=(0, 8))
        by_row.setdefault(1, []).append(act)
        PillButton(act.body, "💾  保存识别/安全参数", command=self._save,
                   kind="accent", width=220, height=32).pack(anchor="w", pady=(2, 0))
        PillButton(act.body, "重载模板/参数", command=self._reload_mob,
                   kind="ghost", width=220, height=30).pack(anchor="w", pady=(10, 0))
        tk.Label(act.body, text="保存写回 config/farm.yaml（注释保留）",
                 bg=T.BG_CARD, fg=T.TEXT_MUTED, font=T.F_CAP, justify="left",
                 wraplength=240).pack(anchor="w", pady=(10, 0))

        # ---- 等高 ----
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

        # ---- 授权 / 卡密 (P1) ----
        lic = Card(wrap, "授权 / 卡密", pad=12)
        lic.pack(fill="x", pady=(2, 8))
        self.lbl_lic_state = tk.Label(lic.body, text="授权: —", bg=T.BG_CARD,
                                      fg=T.TEXT, font=T.F_SM, justify="left",
                                      wraplength=240)
        self.lbl_lic_state.pack(anchor="w", pady=(0, 6))
        _lrow = tk.Frame(lic.body, bg=T.BG_CARD)
        _lrow.pack(anchor="w")
        PillButton(_lrow, "🔑  输入卡密激活", command=self._license_dialog,
                   kind="accent", width=170, height=30).pack(side="left")
        PillButton(_lrow, "🔁  换绑本机（仅 1 次）", command=self._license_rebind,
                   kind="ghost", width=170, height=30).pack(side="left", padx=(10, 0))
        PillButton(_lrow, "刷新状态", command=self._license_refresh,
                   kind="ghost", width=96, height=30).pack(side="left", padx=(10, 0))
        # 卡片 autosize 给 body 留的高度略小于内容, 补 14px 垫片 -> 按钮不被裁
        tk.Frame(lic.body, height=14, bg=T.BG_CARD).pack(fill="x")

        # ---- 第 3 行: 关于 / 快捷键 (整行通栏) ----
        about = Card(wrap, "关于 / 快捷键", pad=12, autosize=False)
        about.pack(fill="x", pady=(2, 12))
        _ver = "v0.10 (路线地图库)"
        try:
            from ui.common import VERSION as _V
            _ver = f"v{_V}"
        except Exception:  # noqa: BLE001
            pass
        rows = [
            ("版本", _ver),
            ("引擎", "双机：A 端采集卡(HDMI) + KMBox Net 物理注入；"
                     "识别 = MIMI 模板(边缘/颜色/连续帧)，YOLO 可关"),
            ("参考", "麦嘟嘟(MaiDuDu) 界面与检测思路；"
                     "GameAutoDS 的喝药状态机 / 血条辅助 / 颜色纯度"),
            ("F1", "开始 / 停止挂机"),
            ("F5", "保存参数（等同本页「保存」）"),
            ("预览", "挂机中也能看：预览页直接读会话帧，不抢采集卡"),
            ("看护", "会话异常结束后自动重启（supervisor.auto_restart，默认已关）"),
        ]
        g = tk.Frame(about.body, bg=T.BG_CARD)
        g.pack(fill="x")
        g.grid_columnconfigure(0, weight=0, minsize=64)
        g.grid_columnconfigure(1, weight=1)
        for i, (k, v) in enumerate(rows):
            tk.Label(g, text=k, bg=T.BG_CARD, fg=T.TEXT_MUTED, font=T.F_CAP,
                     anchor="w").grid(row=i, column=0, sticky="w", pady=2)
            tk.Label(g, text=v, bg=T.BG_CARD, fg=T.TEXT, font=T.F_CAP,
                     anchor="w", justify="left", wraplength=900).grid(
                row=i, column=1, sticky="w", pady=2)
        # 三行一起做等高 (about 也必须等 update_idletasks 之后再量, 否则只有 37px)
        def _equalize_all():
            try:
                self.root.update_idletasks()
            except Exception:  # noqa: BLE001
                pass
            _equalize()
            try:
                about.configure(height=about.body.winfo_reqheight() + 12 * 2 + 18 + 4)
                about._redraw()
            except Exception:  # noqa: BLE001
                pass

        _equalize_all()
        try:
            self.root.after_idle(_equalize_all)
        except Exception:  # noqa: BLE001
            pass

    def _dev_put(self, text):
        try:
            self.txt_dev.configure(state="normal")
            self.txt_dev.delete("1.0", "end")
            self.txt_dev.insert("1.0", text)
            self.txt_dev.configure(state="disabled")
        except Exception:  # noqa: BLE001
            pass