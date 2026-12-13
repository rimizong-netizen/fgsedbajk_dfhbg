# -*- coding: utf-8 -*-
"""控制中心页 (照 MaiDuDu「控制中心」的卡片布局重做)

    ┌──────────────────────────────────────────────────────────────┐
    │ 运行状态:  空闲          [▶ 开启自动挂机 (F1)] [⏸ 暂停]        │
    │                            游戏窗口 [游戏(怀旧服)]   刷新       │
    │                            地图路线 [野猪的领土 ▾]             │
    ├───────────────────────────────┬──────────────────────────────┤
    │ 自动行为 (双列勾选)            │ 生存与战斗参数                │
    │ ☑自动打怪      ☐自动喊话       │ 血量低于 [55] %  喝血键 [1]   │
    │ ☑自动加Buff    ☐来人报警       │ 蓝量低于 [35] %  喝蓝键 [2]   │
    │ ☑自动补血回蓝  ☐自动卖装       │ 攻击键 [ctrl]  攻击范围 [420]px│
    │ ☑自动拾取      ☑血条检测       │ 拾取键 [z]                    │
    │ ☑无怪时赶路    ☐伤害数字检测   │                              │
    │ ☐贴脸禁攻                      │                              │
    ├───────────────────────────────┴──────────────────────────────┤
    │ 任务专区:  未运行   [执行任务步骤…] [停止任务]                  │
    ├──────────────────────────────────────────────────────────────┤
    │ 关于:  版本 / 配置文件 / 运行日志路径                          │
    └──────────────────────────────────────────────────────────────┘
"""
from __future__ import annotations

import tkinter as tk

from ui import theme as T
from ui.widgets import Card, CheckSquare, FieldRow, PillButton, ScrollFrame


class CenterPageMixin:
    # 功能勾选 -> (显示名, 是否右列)
    _CENTER_CHECKS = (
        ("attack", "自动打怪", False),
        ("potion", "自动补血回蓝", False),
        ("pickup", "自动拾取", False),
        ("walk", "左走右走", False),
        ("jump", "自动跳跃", False),
        ("mob", "怪扫+转身", False),
        ("rest", "随机休息", True),
        ("travel", "无怪时赶路", True),
        ("stand_farm", "站桩打怪", True),
        ("pet", "宠物自动喂食", True),
        ("buff", "自动加Buff", True),
    )

    def _page_center(self, parent) -> None:
        """构建「控制中心」页 (parent 是 PageStack 里的一个 Frame)

        2026-11-23 重排: 卡片变多后原来会被页面底部裁掉 (自动 Buff 只露出两行),
        改成 整页 ScrollFrame + 自动行为三列 + Buff/喂食各自一行紧凑条。
        """
        sf = ScrollFrame(parent, bg=T.BG_APP)
        sf.pack(fill="both", expand=True)
        wrap = tk.Frame(sf.body, bg=T.BG_APP)
        wrap.pack(fill="both", expand=True, padx=12, pady=4)

        # ---------------- ① 运行状态 ----------------
        c1 = Card(wrap, "运行状态", pad=14)
        c1.pack(fill="x")
        row = tk.Frame(c1.body, bg=T.BG_CARD)
        row.pack(fill="x")
        left = tk.Frame(row, bg=T.BG_CARD)
        left.pack(side="left", anchor="n")
        tk.Label(left, text="状态", bg=T.BG_CARD, fg=T.TEXT_MUTED,
                 font=T.F_SM).pack(anchor="w")
        self.lbl_center_state = tk.Label(left, text="空闲", bg=T.BG_CARD,
                                         fg=T.TEXT, font=(T.FONT, 16, "bold"))
        self.lbl_center_state.pack(anchor="w", pady=(0, 6))
        btns = tk.Frame(left, bg=T.BG_CARD)
        btns.pack(anchor="w")
        self.btn_center_start = PillButton(btns, "▶  开启自动挂机（F1）",
                                           command=self._start, kind="accent",
                                           width=186, height=32,
                                           font=(T.FONT, 10, "bold"))
        self.btn_center_start.pack(side="left")
        self.btn_center_pause = PillButton(btns, "■  停止", command=self._stop,
                                           kind="danger", width=92, height=32)
        self.btn_center_pause.pack(side="left", padx=(10, 0))

        right = tk.Frame(row, bg=T.BG_CARD)
        right.pack(side="right", anchor="ne")
        FieldRow(right, "地图路线", self.v_rt_name, "", width=18).pack(anchor="w", pady=2)
        FieldRow(right, "路线来源", self.v_rt_src, "", width=24).pack(anchor="w", pady=2)
        tk.Label(right, text="路线体检 / 坐标校准 → 「地图与路线」页",
                 bg=T.BG_CARD, fg=T.TEXT_MUTED, anchor="w",
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(0, 2))
        FieldRow(right, "运行状态", self.v_state, "", width=18).pack(anchor="w", pady=2)
        # 授权状态 (P1): 一眼看到是月卡/永久/到期
        self.v_lic = tk.StringVar(value="—")
        FieldRow(right, "授权", self.v_lic, "", width=18).pack(anchor="w", pady=2)

        # ------- ② 自动行为(三列) | 生存与战斗参数 -------
        row2 = tk.Frame(wrap, bg=T.BG_APP)
        row2.pack(fill="x", pady=(8, 0))
        c2 = Card(row2, "自动行为", pad=14)
        c2.pack(side="left", fill="both", expand=True, anchor="n", padx=(0, 10))
        cols = tk.Frame(c2.body, bg=T.BG_CARD)
        cols.pack(fill="both", expand=True)
        _checks = [c for c in CenterPageMixin._CENTER_CHECKS
                   if self.feat_vars.get(c[0]) is not None]
        # 三列 (11 项 -> 4 行), 比原来的两列矮一大截, 也不再留一片空白
        _ncol = 3        # 固定三列: 构造时窗口宽度还没算出来, 自适应会永远退回两列
        _per = max(1, (len(_checks) + _ncol - 1) // _ncol)
        for ci in range(_ncol):
            col = tk.Frame(cols, bg=T.BG_CARD)
            col.grid(row=0, column=ci, sticky="nw", padx=(0, 20))
            for key, label, _rc in _checks[ci * _per:(ci + 1) * _per]:
                CheckSquare(col, label, self.feat_vars[key],
                            command=lambda k=key: self._feat_toggled(k)
                            ).pack(anchor="w", pady=3)

        # 2 列 x 4 行: 原来 8 行竖排把整页顶出屏幕 (卡片变多后必须压缩)
        c3 = Card(row2, "生存与战斗参数", pad=14, width=470)
        c3.pack(side="left", anchor="n")
        grid = tk.Frame(c3.body, bg=T.BG_CARD)
        grid.pack(fill="both", expand=True)
        for ci in range(2):
            gc = tk.Frame(grid, bg=T.BG_CARD)
            gc.grid(row=0, column=ci, sticky="nw", padx=(0, 12))
            for label, var, unit in (
                    ("血量低于", self.v_hp, "0~1"),
                    ("蓝量低于", self.v_mp, "0~1"),
                    ("药水冷却", self.v_pot_cd, "ms"),
                    ("攻击间隔", self.v_atk_iv, "ms"),
                    ("攻击范围", self.v_engage, "px"),
                    ("射击高度带", self.v_band, "px"),
                    ("最低怪数", self.v_min_mobs, "只"),
                    ("自动拾取", self.v_pk_every, "s"),
            )[ci * 4:(ci + 1) * 4]:
                FieldRow(gc, label, var, unit, width=9).pack(anchor="w", pady=1)

        # ------- ③ 自动 Buff: 全宽, 5 槽 3×2 网格 (窄窗口也不挤) -------
        c6 = Card(wrap, "自动 Buff（5 键 · 固定长按 1 秒）", pad=14)
        c6.pack(fill="x", pady=(8, 0))
        brow = tk.Frame(c6.body, bg=T.BG_CARD)
        brow.pack(fill="x")
        for n in range(5):
            grp = tk.Frame(brow, bg=T.BG_CARD)
            grp.grid(row=n // 3, column=n % 3, sticky="w",
                     padx=(0, 34), pady=2)
            tk.Label(grp, text=f"键{n + 1}", bg=T.BG_CARD, fg=T.TEXT_MUTED,
                     font=T.F_SM).pack(side="left", padx=(0, 3))
            tk.Entry(grp, textvariable=self.buff_keys[n], width=8,
                     font=T.F_BODY, bg=T.BG_INPUT, fg=T.TEXT,
                     relief="flat", insertbackground=T.TEXT).pack(side="left")
            tk.Label(grp, text="间隔", bg=T.BG_CARD, fg=T.TEXT_MUTED,
                     font=T.F_SM).pack(side="left", padx=(6, 2))
            tk.Entry(grp, textvariable=self.buff_ivs[n], width=6,
                     font=T.F_BODY, bg=T.BG_INPUT, fg=T.TEXT,
                     relief="flat", insertbackground=T.TEXT).pack(side="left")
            tk.Label(grp, text="s", bg=T.BG_CARD, fg=T.TEXT_MUTED,
                     font=T.F_SM).pack(side="left", padx=(1, 0))
        tk.Label(c6.body, text="固定长按 1 秒；按键留空 = 该键不用",
                 bg=T.BG_CARD, fg=T.TEXT_MUTED, font=T.F_CAP,
                 anchor="w").pack(fill="x", pady=(4, 0))

        # ------- ④ 宠物自动喂食: 全宽单行 -------
        c7 = Card(wrap, "宠物自动喂食", pad=14)
        c7.pack(fill="x", pady=(8, 0))
        prow = tk.Frame(c7.body, bg=T.BG_CARD)
        prow.pack(fill="x")
        for label, var, unit, w in (
                ("喂食按键", self.v_pet_key, "", 10),
                ("时长", self.v_pet_hold, "ms", 7),
                ("间隔", self.v_pet_iv, "s", 7),
        ):
            grp = tk.Frame(prow, bg=T.BG_CARD)
            grp.pack(side="left", padx=(0, 24))
            tk.Label(grp, text=label, bg=T.BG_CARD, fg=T.TEXT_MUTED,
                     font=T.F_SM).pack(side="left", padx=(0, 4))
            tk.Entry(grp, textvariable=var, width=w, font=T.F_BODY,
                     bg=T.BG_INPUT, fg=T.TEXT, relief="flat",
                     insertbackground=T.TEXT).pack(side="left")
            if unit:
                tk.Label(grp, text=unit, bg=T.BG_CARD, fg=T.TEXT_MUTED,
                         font=T.F_SM).pack(side="left", padx=(2, 0))
        tk.Label(c7.body, text="勾选后到点按一次；键位留空 = keybinds.pet",
                 bg=T.BG_CARD, fg=T.TEXT_MUTED, font=T.F_CAP,
                 anchor="w").pack(fill="x", pady=(4, 0))

        # ------- ⑤ 任务专区 | 关于 (并排) -------
        row3 = tk.Frame(wrap, bg=T.BG_APP)
        row3.pack(fill="x", pady=(8, 0))
        c4 = Card(row3, "任务专区", pad=14)
        c4.pack(side="left", fill="both", expand=True, anchor="n", padx=(0, 10))
        trow = tk.Frame(c4.body, bg=T.BG_CARD)
        trow.pack(fill="x")
        tk.Label(trow, text="任务自动化", bg=T.BG_CARD, fg=T.TEXT,
                 font=T.F_BODY).pack(side="left")
        self.lbl_center_task = tk.Label(trow, text="未运行", bg=T.BG_CARD,
                                        fg=T.TEXT_MUTED, font=T.F_SM)
        self.lbl_center_task.pack(side="left", padx=(8, 12))
        PillButton(trow, "打开任务配置", command=lambda: self._open("config/farm.yaml"),
                   kind="accent", width=128, height=28).pack(side="left")
        PillButton(trow, "实况自检", command=lambda: self._run_tool("livecheck"),
                   kind="ghost", width=96, height=28).pack(side="left", padx=8)

        c5 = Card(row3, "关于", pad=14, width=380)
        c5.pack(side="left", anchor="n")
        from ui.common import VERSION
        info = tk.Frame(c5.body, bg=T.BG_CARD)
        info.pack(fill="x")
        # 第一行: 版本 + 两个按钮; 第二行: 路径提示 (单行太长会被卡片宽度截断)
        top_line = tk.Frame(info, bg=T.BG_CARD)
        top_line.pack(fill="x")
        _ver = str(VERSION).split()[0] or "v?"     # VERSION 已带 v 前缀
        tk.Label(top_line, text=_ver, bg=T.BG_CARD, fg=T.TEXT,
                 font=T.F_SM).pack(side="left")
        PillButton(top_line, "打开日志", command=lambda: self._open("logs"),
                   kind="ghost", width=84, height=26).pack(side="right")
        PillButton(top_line, "打开配置",
                   command=lambda: self._open("config/farm.yaml"),
                   kind="ghost", width=84, height=26).pack(side="right", padx=6)
        tk.Label(info, text="farm.yaml · logs/", bg=T.BG_CARD,
                 fg=T.TEXT_MUTED, font=T.F_CAP, anchor="w").pack(
                     fill="x", pady=(2, 0))

        # 状态同步 (定时器在 app._poll_status 里覆盖)
        self._center_sync()

    # ---------------- 状态同步 ----------------
    def _center_sync(self):
        """把 loop/session 状态刷到控制中心的文字上 (由状态轮询调用)"""
        try:
            live = self._session_live()
            st = (self.session.loop.st if live and self.session.loop else None) or {}
            txt = "挂机中" if live else (str(self.v_state.get() or "空闲")
                                       if hasattr(self, "v_state") else "空闲")
            if st.get("state"):
                txt = str(st["state"])
            self.lbl_center_state.configure(
                text=txt, fg=(T.OK if live else T.TEXT))
            try:                      # 授权状态刷到控制中心
                from core.license import state as _lic_state, status_line as _lic_line
                st = _lic_state()
                if hasattr(self, "v_lic"):
                    self.v_lic.set(_lic_line(st))
                if getattr(self, "lbl_lic_state", None) is not None:
                    self.lbl_lic_state.configure(text=f"授权: {_lic_line(st)}\n{st.get('msg','')}")
            except Exception:         # noqa: BLE001
                pass
            if hasattr(self, "btn_center_start"):
                self.btn_center_start.set_enabled(not live)
                self.btn_center_pause.set_enabled(live)
        except Exception:  # noqa: BLE001
            pass
