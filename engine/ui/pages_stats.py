# -*- coding: utf-8 -*-
"""数据统计模块 (挂在「挂机状态监视」页): 等级/经验 · 金币 · 消耗

口径对齐枫记 https://fj.need.run: 每小时 + 覆盖率 + 观测状态

数据全部来自挂机会话的 loop.stats_snapshot(), 不额外采集;
没在挂机时显示"未开始", 不会清零上一次的会话记录(上次记录在 logs/stats_sessions.jsonl)。
"""
import os
import tkinter as tk
from tkinter import ttk

from ui import theme as T
from ui.widgets import Card, PillButton


def _fmt(sec):
    if sec is None:
        return "-"
    sec = int(max(0, sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    if h:
        return f"{h}h{m:02d}m"
    if m:
        return f"{m}m{s:02d}s"
    return f"{s}s"


class StatsPageMixin:
    # ------------------------------------------------------------------ 页面
    def _stats_build_cards(self, wrap) -> None:
        """在「挂机状态监视」页里铺 等级/金币/消耗 三张卡 + 按图排行"""

        # ---------------- ① 等级 / 经验 ----------------
        r1 = tk.Frame(wrap, bg=T.BG_APP)
        r1.pack(fill="x")
        c1 = Card(r1, "① 等级与经验", pad=12)
        c1.pack(side="left", fill="both", expand=True, padx=(0, 10))
        self.v_st_level = tk.StringVar(value="-")
        self.v_st_exp = tk.StringVar(value="-")
        self.v_st_expv = tk.StringVar(value="-")
        self.v_st_exp_h = tk.StringVar(value="-")
        self.v_st_eta = tk.StringVar(value="-")
        self.v_st_ups = tk.StringVar(value="-")
        for lbl, var, unit in (("当前等级", self.v_st_level, "视觉读取"),
                               ("经验条", self.v_st_exp, "0~100%"),
                               ("经验值", self.v_st_expv, "点"),
                               ("经验速度", self.v_st_exp_h, "/小时"),
                               ("预计升级", self.v_st_eta, ""),
                               ("本次升级", self.v_st_ups, "次")):
            self._st_row(c1.body, lbl, var, unit)

        # ---------------- ② 金币 ----------------
        c2 = Card(r1, "② 金币收益", pad=12)
        c2.pack(side="left", fill="both", expand=True, padx=(0, 10))
        # 2026-11-25 按要求: 金币栏只要「当前金币」「金币速度」两项
        # (拾取次数/估算金币/拾取均值 全部删除)
        self.v_st_pick = tk.StringVar(value="-")     # 保留变量: 别的页面还在用
        self.v_st_meso = tk.StringVar(value="-")
        self.v_st_meso_h = tk.StringVar(value="-")
        self.v_st_unit = tk.StringVar(
            value=str(((self.cfg.get("stats") or {}).get("meso_per_pickup", 0))))
        self.v_st_gold = tk.StringVar(value="-")
        for lbl, var, unit in (("当前金币", self.v_st_gold, ""),
                               ("金币速度", self.v_st_meso_h, "/小时")):
            self._st_row(c2.body, lbl, var, unit)

        # ---------------- ③ 消耗 ----------------
        c3 = Card(r1, "③ 消耗统计", pad=12)
        c3.pack(side="left", fill="both", expand=True)
        self.v_st_hp = tk.StringVar(value="-")
        self.v_st_mp = tk.StringVar(value="-")
        self.v_st_pot_h = tk.StringVar(value="-")
        self.v_st_cost = tk.StringVar(value="-")
        self.v_st_net = tk.StringVar(value="-")
        self.v_st_cov = tk.StringVar(value="-")
        for lbl, var, unit in (("红药", self.v_st_hp, "瓶"),
                               ("蓝药", self.v_st_mp, "瓶"),
                               ("药水速度", self.v_st_pot_h, "瓶/小时"),
                               ("折算消耗", self.v_st_cost, "/小时"),
                               ("净收益", self.v_st_net, "/小时"),
                               ("有效观测", self.v_st_cov, "")):
            self._st_row(c3.body, lbl, var, unit)

        # ---------------- 操作 + 按图排行 ----------------
        r2 = tk.Frame(wrap, bg=T.BG_APP)
        r2.pack(fill="x", pady=(10, 0))
        bar = tk.Frame(r2, bg=T.BG_APP)
        bar.pack(fill="x")
        tk.Label(bar, text="当前等级", bg=T.BG_APP, fg=T.TEXT,
                 font=T.F_BODY).pack(side="left")
        self.v_st_level_in = tk.StringVar(
            value=str(((self.cfg.get("stats") or {}).get("level", 0) or "")))
        ttk.Entry(bar, textvariable=self.v_st_level_in, width=6).pack(
            side="left", padx=(4, 12))
        PillButton(bar, "保存参数", command=self._stats_save, kind="accent",
                   width=110, height=26).pack(side="left")
        PillButton(bar, "重新开始统计", command=self._stats_reset, kind="ghost",
                   width=130, height=26).pack(side="left", padx=8)
        PillButton(bar, "✎ 重框区域并标定", command=self._stats_calibrate,
                   kind="ghost", width=150, height=26).pack(side="left")
        PillButton(bar, "🔁 学数字（区域已固定）", command=self._stats_learn_fixed,
                   kind="accent", width=180, height=26).pack(side="left", padx=8)
        PillButton(bar, "🔍 识别自检", command=self._stats_selftest,
                   kind="ghost").pack(side="left", padx=(6, 0))
        PillButton(bar, "▶ 开始测量经验速度", command=self._measure_toggle,
                   kind="ghost", width=170, height=26).pack(side="left", padx=8)
        self.v_st_status = tk.StringVar(value="未开始")
        tk.Label(bar, textvariable=self.v_st_status, bg=T.BG_APP,
                 fg=T.ACCENT, font=T.F_BODY).pack(side="left", padx=12)

        tbl = Card(r2, "④ 按地图排行（本次会话）", pad=10)
        tbl.pack(fill="both", expand=True, pady=(10, 0))
        cols = ("地图", "经验", "红药", "蓝药", "拾取", "有效时长")
        self.st_tbl = ttk.Treeview(tbl.body, columns=cols, show="headings",
                                   height=6)
        for c, w in zip(cols, (260, 120, 70, 70, 70, 100)):
            self.st_tbl.heading(c, text=c)
            self.st_tbl.column(c, width=w, anchor="w")
        self.st_tbl.pack(fill="both", expand=True)

        self._stats_after = None
        self._stats_tick()

    @staticmethod
    def _st_row(parent, label, var, unit=""):
        row = tk.Frame(parent, bg=T.BG_CARD)
        row.pack(fill="x", pady=2)
        tk.Label(row, text=label, bg=T.BG_CARD, fg=T.TEXT_MUTED,
                 font=T.F_BODY, width=9, anchor="w").pack(side="left")
        tk.Label(row, textvariable=var, bg=T.BG_CARD, fg=T.ACCENT,
                 font=T.F_BODY, anchor="w").pack(side="left")
        if unit:
            tk.Label(row, text=unit, bg=T.BG_CARD, fg=T.TEXT_MUTED,
                     font=T.F_CAP).pack(side="left", padx=4)

    # ------------------------------------------------------------------ 刷新
    def _stats_session(self):
        """当前(或最近)会话的统计快照"""
        try:
            loop = getattr(getattr(self, "session", None), "loop", None)
            if loop is not None and hasattr(loop, "stats_snapshot"):
                sn = loop.stats_snapshot()
                if sn:
                    return sn
        except Exception:  # noqa: BLE001
            pass
        return getattr(self, "_stats_last", None)

    def _stats_tick(self):
        try:
            if getattr(self, "_closing", False):
                return
        except Exception:  # noqa: BLE001
            return
        # ① 先用**独立读数器**更新等级/经验条/经验值 (不挂机也有)
        lr = None
        try:
            lr = self._live_reader()
        except Exception:  # noqa: BLE001
            lr = None
        live = None
        if lr is not None:
            try:
                live = lr.snapshot()
            except Exception:  # noqa: BLE001
                live = None
        if live:
            self._stats_apply_live(live)
        # ② 挂机会话的统计 (金币/消耗/按图) 有就覆盖上去
        sn = self._stats_session()
        if sn:
            self._stats_last = sn
            self._stats_apply(sn)
        try:
            self._stats_after = self.root.after(1000, self._stats_tick)
        except Exception:  # noqa: BLE001
            self._stats_after = None

    @staticmethod
    def _fmt_eta(sec):
        """秒 -> 人类可读 (12m / 1h23m / 2d3h)"""
        if sec is None or sec < 0:
            return "-"
        sec = float(sec)
        if sec < 60:
            return f"{sec:.0f}s"
        m = sec / 60.0
        if m < 60:
            return f"{m:.0f}m"
        h = m / 60.0
        if h < 24:
            return f"{int(h)}h{int(round((h - int(h)) * 60)):02d}m"
        d = h / 24.0
        return f"{int(d)}d{int(round(h - int(d) * 24))}h"

    def _stats_apply_live(self, live):
        """独立读数的渲染 (等级/经验条/经验值/测量)"""
        if not live.get("ok"):
            _e = live.get("err") or ""
            if _e:
                self.v_st_status.set(f"读数未就绪: {_e}")
            return
        if live.get("level") is not None:
            self.v_st_level.set(str(live["level"]))
        _gold = live.get("gold")
        if _gold is not None and hasattr(self, "v_st_gold"):
            try:
                self.v_st_gold.set(f"{int(_gold):,}")
            except Exception:  # noqa: BLE001
                pass
        elif hasattr(self, "v_st_gold") and not live.get("gold_roi", True):
            # 金币没有 ROI -> 读不到, 明确提示怎么补
            self.v_st_gold.set("未标定(点「✎ 重框区域并标定」框金币)")
        _gph = live.get("gold_per_hour")
        if hasattr(self, "v_st_meso_h"):
            self.v_st_meso_h.set(f"{float(_gph):,.0f}" if _gph else "-")
        _pct = live.get("exp_pct")
        if _pct is not None:
            self.v_st_exp.set(f"{float(_pct):.2f}%")      # 直接读百分比(最准)
        else:
            r = live.get("exp_ratio")
            if r is not None:
                self.v_st_exp.set(f"{float(r) * 100:.1f}%")   # 退回条填充率
        ev = live.get("exp_stable")
        if ev is None:
            ev = live.get("exp_value")
        _est = live.get("exp_value_est")
        if ev is not None:
            _txt = f"{int(ev):,}"
            if _est is not None and abs(int(ev) - int(_est)) > max(
                    3000, int(_est) * 0.05):
                _txt += f"  (条推算 ≈{int(_est):,})"
            self.v_st_expv.set(_txt)
        elif _est is not None:
            self.v_st_expv.set(f"≈{int(_est):,}  (条推算)")
        elif live.get("exp_reject"):
            self.v_st_expv.set(f"?  ({live['exp_reject']})")
        # 经验速度: 点/小时 优先, 读不稳就用 %/小时(经验条 10 秒采样)
        _ph = live.get("per_hour")
        if _ph is None:
            _ph = live.get("measure_per_hour")
        if _ph:
            self.v_st_exp_h.set(f"{float(_ph):,.0f}")        # 只要点数/小时
        elif live.get("measuring"):
            self.v_st_exp_h.set("测量中…")
        else:
            self.v_st_exp_h.set("-")
        _eta = live.get("eta_s")
        self.v_st_eta.set(self._fmt_eta(float(_eta)) if _eta is not None else "-")
        _ups = live.get("ups")
        if _ups is not None:
            self.v_st_ups.set(str(int(_ups)))
        if live.get("measuring"):
            _s = float(live.get("measure_s") or 0.0)
            _ph = live.get("measure_per_hour")
            if _ph:
                self.v_st_exp_h.set(f"{_ph:,.0f}")
                self.v_st_status.set(f"测量中 {_fmt(_s)}：经验 {_ph:,.0f} /小时")
            else:
                self.v_st_exp_h.set("测量中…")
                self.v_st_status.set(f"测量中 {_fmt(_s)}（至少 10 秒出结果）")
        elif live.get("age_s") is not None and live["age_s"] > 3.0:
            self.v_st_status.set("读数停了（画面源断了）")

    def _stats_selftest(self):
        """🔍 识别自检: 抓当前画面 -> 存图 -> 逐字段打印"看到了什么/读成什么"

        只用**当前帧**, 不依赖挂机; 结果是可复制的日志, 出问题时一眼定位
        (ROI 偏了? OCR 认错字? 准入拒了?)
        """
        import io as _io
        import os as _os
        try:
            import cv2 as _cv
            import yaml as _y
        except Exception as e:                     # noqa: BLE001
            self._append(f"[自检] 依赖缺失: {e!r}\n", "err")
            return
        frame = None
        try:
            frame = self._live_frame_src()
        except Exception:                          # noqa: BLE001
            frame = None
        if frame is None:
            self._append("[自检] 没有画面(设备还在启动? 等 5 秒再点)\n", "err")
            return
        _os.makedirs("frames", exist_ok=True)
        _full = _os.path.abspath("frames/selftest_now.png")
        _cv.imwrite(_full, frame)
        H, W = frame.shape[:2]
        self._append(f"[自检] 画面 {W}x{H} 已存 {_full}\n", "head")
        try:
            rois = _y.safe_load(_io.open("config/rois.yaml",
                                         encoding="utf-8"))["rois"]
        except Exception as e:                     # noqa: BLE001
            self._append(f"[自检] 读不到 rois.yaml: {e!r}\n", "err")
            return
        try:
            from vision.ocr_paddle import ocr as _ocr_get
            o = _ocr_get()
        except Exception as e:                     # noqa: BLE001
            self._append(f"[自检] PP-OCR 不可用: {e!r}\n", "err")
            return
        self._append(f"[自检] PP-OCR available={o.available} err={o.err!r}\n",
                     "head")
        # 经验条填充率(独立测量, 用来和百分比互证)
        _bar = None
        try:
            from vision.extractor import Extractor as _Ex
            _bar = _Ex().bar_fill(frame, "exp_bar", 0, 0)
        except Exception:                          # noqa: BLE001
            _bar = None
        self._append(f"[自检] 经验条填充率 = {_bar}\n", "head")
        for name in ("level_text", "exp_text", "gold_text"):
            r = rois.get(name)
            if not r:
                self._append(f"[自检] {name}: rois.yaml 里没有这个 ROI\n", "err")
                continue
            x0 = int(r["x"] * W)
            y0 = int(r["y"] * H)
            w0 = max(4, int(r["w"] * W))
            h0 = max(4, int(r["h"] * H))
            patch = frame[max(0, y0 - 2):y0 + h0 + 2,
                          max(0, x0 - 2):x0 + w0 + 2]
            _crop_p = _os.path.abspath(f"frames/selftest_{name}.png")
            if patch.size:
                _cv.imwrite(_crop_p, patch)
            if name == "level_text":
                v, sc, txt = o.read_number(patch)
                self._append(f"[自检] 等级: 值={v} conf={sc:.2f} 原文={txt!r} "
                             f"图={_crop_p}\n", "head")
            elif name == "exp_text":
                v, p_, txt, cands = o.read_num_pct(patch)
                _pick = cands[0] if cands else None      # "%"锚定的主候选
                if cands and _bar is not None and float(_bar) >= 0.005:
                    _pick = min(cands,
                                key=lambda c: abs((float(c[1]) if c[1] else -1)
                                                  - float(_bar) * 100.0))
                self._append(
                    f"[自检] 经验: 原文={txt!r}\n"
                    f"         候选={cands[:5]}\n"
                    f"         采用={_pick}"
                    f" ({'经验条互证' if (_bar is not None and float(_bar) >= 0.005) else '条不可用, 按%锚定'})\n"
                    f"         图={_crop_p}\n", "head")
            else:
                v, sc, txt = o.read_number(patch)
                self._append(f"[自检] 金币: 值={v} conf={sc:.2f} 原文={txt!r} "
                             f"图={_crop_p}\n", "head")

    def _measure_toggle(self):
        """▶ 开始 / ■ 停止 经验速度测量"""
        lr = None
        try:
            lr = self._live_reader()
        except Exception:  # noqa: BLE001
            lr = None
        if lr is None:
            self._append("[stats] 读数器不可用，无法测量\n", "err")
            return
        try:
            sn = lr.snapshot()
            if sn.get("measuring"):
                lr.measure_stop()
                self._append("[stats] 已停止经验速度测量\n", "head")
            else:
                if sn.get("exp_value") is None:
                    _n_tpl = 0
                    try:
                        _lr = getattr(self, "_lr", None)
                        _hr = getattr(_lr, "_hr", None) if _lr else None
                        _n_tpl = int(_hr.coverage("exp_text")) if _hr else 0
                    except Exception:  # noqa: BLE001
                        _n_tpl = -1
                    _g = None
                    try:
                        _g = (sn.get("diag") or {})
                    except Exception:  # noqa: BLE001
                        _g = {}
                    _why = ("经验模板 0 个 -> 还没标定成功"
                            if _n_tpl <= 0 else
                            f"经验模板 {_n_tpl} 个, 但这一帧没读出数字"
                            f"（画面在动/被遮挡/框偏了）")
                    self._append(f"[stats] 还没读到经验数字（{_why}）。"
                                 f"若刚标定过, 先等 1~2 秒让它重载模板;"
                                 f"仍不行就再点「✎ 重框区域并标定」\n", "err")
                    return
                lr.measure_start()
                self._append(f"[stats] 开始测量经验速度 (起点 {sn['exp_value']:,} 点)；"
                             f"练一会儿再点一次停止\n", "head")
        except Exception as e:  # noqa: BLE001
            self._append(f"[stats] 测量开关失败: {e!r}\n", "err")

    def _stats_apply(self, sn):
        st = sn.get("status")
        zh = {"warming": "预热中(不足1分钟)", "ready": "统计中",
              "partial": "统计中(部分时间门禁暂停)", "paused": "已暂停"}
        cov = sn.get("coverage")
        self.v_st_status.set(f"{zh.get(st, st or '-')}"
                             f"  {'有效' if cov is None else f'有效 {cov:.0%}'}"
                             f"  已跑 {_fmt(sn.get('observed_s'))}")
        self.v_st_level.set(str(sn.get("level") or "-"))
        r = sn.get("exp_ratio")
        self.v_st_exp.set("-" if r is None else f"{r * 100:.1f}%")
        ev = sn.get("exp_value")
        self.v_st_expv.set("-" if ev is None else f"{ev:,}")
        _eph = sn.get("exp_points_per_hour")
        if _eph:
            self.v_st_exp_h.set(f"{_eph:,.0f}")
        else:
            eh = sn.get("exp_per_hour")
            self.v_st_exp_h.set("-" if eh is None else f"{eh * 100:.1f}%/h")
        self.v_st_eta.set(_fmt(sn.get("eta_s")))
        self.v_st_ups.set(str(sn.get("level_ups", 0)))
        self.v_st_pick.set(str(sn.get("pick", 0)))
        meso = sn.get("meso_est")
        self.v_st_meso.set(f"{meso:,.0f}" if meso else "-")
        mh = sn.get("meso_per_hour")
        self.v_st_meso_h.set(f"{mh:,.0f}" if mh else "-")
        self.v_st_hp.set(str(sn.get("pot_hp", 0)))
        self.v_st_mp.set(str(sn.get("pot_mp", 0)))
        ph = sn.get("pot_per_hour")
        self.v_st_pot_h.set("-" if ph is None else f"{ph:.0f}")
        ch = sn.get("cost_per_hour")
        self.v_st_cost.set(f"{ch:,.0f}" if ch else "-")
        nh = sn.get("net_per_hour")
        self.v_st_net.set(f"{nh:,.0f}" if nh is not None else "-")
        # 按图排行
        try:
            rows = sorted((sn.get("per_map") or {}).items(),
                          key=lambda kv: -float(kv[1].get("exp_pct") or 0))
            self.st_tbl.delete(*self.st_tbl.get_children())
            for name, d in rows[:20]:
                self.st_tbl.insert("", "end", values=(
                    name,
                    f"{float(d.get('exp_pct') or 0) * 100:.1f}%",
                    d.get("hp_pot", 0), d.get("mp_pot", 0),
                    d.get("pick", 0),
                    _fmt(d.get("observed_s"))))
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ 动作
    def _stats_calibrate(self):
        """标定等级/经验数字: 框一块区域 + 敲当前数字 -> 自动学 0-9 模板

        两步:
          ① LV 后面那串数字 (等级)
          ② EXP 处的数字 (经验值)
        """
        import os as _os
        try:
            import cv2
            from tkinter import simpledialog, messagebox
            from vision import digits
            from vision.hudnum import HudNumber
            from vision.hudread import HudReader
        except Exception as e:  # noqa: BLE001
            self._append(f"[ocr] 依赖缺失: {e!r}\n", "err")
            return
        frame = None
        for _getter in ("_live_frame_src", "_pv_live_frame"):
            try:
                _f = getattr(self, _getter, None)
                if callable(_f):
                    frame = _f()
            except Exception:  # noqa: BLE001
                frame = None
            if frame is not None:
                break
        if frame is None:
            messagebox.showwarning(
                "标定数字",
                "没有实时画面。请先点「游戏画面预览 → ▶ 打开预览」\n"
                "（标定必须用**当前游戏画面**，用旧图学会把模板教错）")
            return
        H, W = frame.shape[:2]
        ocr = digits.reload_ocr()
        learned_total = 0
        for name, label in (
                ("level_text", "等级：框住 LV 后面的数字（如 42）"),
                ("exp_text", "经验：把 EXP 后面那一整段一起框进来"
                             "（例如 47395[16.11%]），数值和百分比都框住"),
                ("gold_text", "金币（可选）：框住角色金币数字"
                              "（如 12,345），没有就回车跳过")):
            view = frame
            k = 1.0
            if W > 1280:                      # 显示缩到 1280 宽，选完换算回原图
                k = 1280.0 / W
                view = cv2.resize(frame, (1280, int(H * k)),
                                  interpolation=cv2.INTER_AREA)
            messagebox.showinfo("标定数字", label + "\n\n回车确认；ESC/取消跳过这一项。")
            # selectROI 自己会建窗口; 不用 namedWindow/imshow (项目约定:
            # 生产代码不许调 cv2 的 GUI 入口, 见 tools/test_color_space.py)
            r = cv2.selectROI("选数字区域", view, showCrosshair=True,
                              fromCenter=False)
            try:
                cv2.destroyWindow("选数字区域")
            except Exception:  # noqa: BLE001
                pass
            x, y, w, h = [int(v / k) for v in r]
            if w < 4 or h < 4:
                continue
            patch = frame[y:y + h, x:x + w]
            # **无条件落盘**: 引擎看到的原始块(放大 4 倍), 出问题直接发这张图
            try:
                import cv2 as _cv
                _os.makedirs("logs", exist_ok=True)
                _big = _cv.resize(patch, (patch.shape[1] * 4, patch.shape[0] * 4),
                                  interpolation=_cv.INTER_NEAREST)
                _ok2, _e2 = _cv.imencode(".png", _big)
                if _ok2:
                    _e2.tofile(_os.path.join("logs", f"ocr_pick_{name}.png"))
                _g2 = _cv.cvtColor(patch[:, :, :3], _cv.COLOR_BGR2GRAY)
                _ok3, _e3 = _cv.imencode(".png",
                                        (_cv.resize(_g2, (patch.shape[1] * 4,
                                                          patch.shape[0] * 4),
                                                    interpolation=_cv.INTER_NEAREST)))
                if _ok3:
                    _e3.tofile(_os.path.join("logs", f"ocr_pick_{name}_gray.png"))
            except Exception:  # noqa: BLE001
                pass
            # 区域坐标**框完就存**(相对窗口 0~1): 以前放在学字形之后,
            # 金币分支里 continue 了 -> gold_text 永远写不进 rois.yaml
            try:
                from ruamel.yaml import YAML
                from core.configio import dump_yaml_atomic as _dump
                _y2 = YAML(); _y2.width = 4096; _y2.preserve_quotes = True
                with open("config/rois.yaml", encoding="utf-8") as _f2:
                    _d2 = _y2.load(_f2)
                _d2.setdefault("rois", {})[name] = {
                    "x": round(x / float(W), 4), "y": round(y / float(H), 4),
                    "w": round(w / float(W), 4), "h": round(h / float(H), 4)}
                _dump("config/rois.yaml", _d2, _y2)
                self._append(f"[ocr] {name}: 区域已写入 rois.yaml\n", "head")
            except Exception as e:  # noqa: BLE001
                self._append(f"[ocr] 区域保存失败: {e!r}\n", "err")

            _hud = None
            _hr = None
            try:
                _hud = HudNumber(os.path.join("vision", "digits"))
            except Exception:  # noqa: BLE001
                _hud = None
            try:
                _hr = HudReader(os.path.join("vision", "digits"))
            except Exception:  # noqa: BLE001
                _hr = None
            if name == "gold_text":
                g_txt = simpledialog.askstring(
                    "标定金币（可留空跳过）", "这块区域里的**金币数**是多少？（如 12345）")
                if not g_txt:
                    continue
                try:
                    got, segs = 0, 0
                    if _hr is not None:
                        got, segs = _hr.learn(patch, g_txt, "gold_text",
                                              kind="auto")
                    if got <= 0 and _hud is not None:
                        got, segs = _hud.learn(patch, g_txt, "gold_text")
                except Exception as e:  # noqa: BLE001
                    self._append(f"[ocr] 金币学习失败: {e!r}\n", "err")
                    continue
                if got > 0:
                    learned_total += got
                    self._append(f"[ocr] gold_text: 学到 {got} 个字形\n",
                                 "head")
                else:
                    self._append("[ocr] gold_text: 位数不符 -> 没学（框偏了）\n",
                                 "err")
                continue
            if name == "exp_text":
                v_txt = simpledialog.askstring(
                    "标定经验（1/2）", "这块区域里的**经验值**是多少？（如 47395）")
                p_txt = simpledialog.askstring(
                    "标定经验（2/2）", "同一块区域里的**经验百分比**是多少？（如 16.11）")
                if not v_txt and not p_txt:
                    continue
                try:
                    got, segs = 0, 0
                    if _hr is not None and v_txt:
                        # 新版: 白底黑字掩膜 + 一框两值
                        got, segs = _hr.learn_pair(patch, v_txt, p_txt or "",
                                                   "exp_text", kind="auto")
                    if got <= 0 and _hud is not None and v_txt:
                        got, segs = _hud.learn(patch, v_txt, "exp_text")
                    if p_txt:
                        try:
                            ocr.learn_float(patch, p_txt)
                        except Exception:  # noqa: BLE001
                            pass
                except Exception as e:  # noqa: BLE001
                    self._append(f"[ocr] 学习失败: {e!r}\n", "err")
                    continue
                num = v_txt or p_txt
            else:
                num = simpledialog.askstring(
                    "标定数字", f"{label}是多少？（只填数字，例如 42）")
                if not num:
                    continue
                try:
                    got, segs = 0, 0
                    if _hr is not None:
                        got, segs = _hr.learn(patch, num, name,
                                              kind="orange")
                    if got <= 0 and _hud is not None:
                        got, segs = _hud.learn(patch, num, name)
                except Exception as e:  # noqa: BLE001
                    self._append(f"[ocr] 学习失败: {e!r}\n", "err")
                    continue
            if got <= 0:
                _segs = segs if not isinstance(segs, list) else \
                    "/".join(str(x) for x in segs)
                self._append(f"[ocr] {name}: 切出 {_segs} 段, 与数字位数不符 -> 没学"
                             f"（框偏了/含非数字）\n", "err")
            else:
                learned_total += got
                _sc = getattr(ocr, "_last_selfcheck", None) or (None, 0.0)
                if _hr is not None:
                    if name == "exp_text":
                        _nv, _np, _nc, _ni = _hr.read_pair(patch, name,
                                                           kind="auto")
                        if _nv is not None:
                            _sc = (f"{_nv}/{_np}", _nc)
                    else:
                        _nv, _nc, _ni = _hr.read(patch, name, kind="orange")
                        if _nv is not None:
                            _sc = (_nv, _nc)
                if _sc[0] is None and _hud is not None:
                    _hv, _hc = _hud.read(patch, name)
                    if _hv is not None:
                        _sc = (_hv, _hc)
                if name == "exp_text":
                    _v, _p, _c = ocr.read_pair(patch)
                    if _sc[0] is None:
                        _sc = (_v, _c)
                    else:
                        _v = _sc[0]
                    if p_txt:
                        _sc = (f"{_v}/{_p}", _c)
                _gh = 0
                try:
                    _gh = ocr.glyph_height(patch)
                except Exception:  # noqa: BLE001
                    _gh = 0
                _same = (_sc[0] is not None and str(_sc[0]) == str(num)) \
                    if name != "exp_text" else (_sc[0] is not None)
                self._append(
                    f"[ocr] {name}: 学到 {got} 个字形（{segs} 段）"
                    + (f"，字高 {_gh}px" if _gh else "")
                    + f"，自检读数 {_sc[0]}"
                    + (" ✓ 与输入一致\n" if _same else " ✗ 与输入不一致\n"),
                    "head" if _same else "err")
                if not _same:
                    self._append(
                        "[ocr] 提示：自检读成了别的数字。"
                        "重框时只包数字（别框 LV./EXP/百分号）；"
                        "字高 <8px 的话建议游戏改窗口模式/放大 UI\n", "err")
        if learned_total:
            self._append(f"[ocr] 数字模板已更新（共学到 {learned_total} 个字形）；" +
                         "挂机时每秒读一次等级/经验\n", "head")
        else:
            self._append("[ocr] 这次没学到东西。提示：框要只包住数字，别把 LV./EXP/百分号框进去\n", "err")

    def _stats_learn_fixed(self):
        """区域已固定: 用 rois.yaml 里保存的区域裁图, 只问当前数字 -> 更新模板

        (位置固定就不用每次都框 —— 换分辨率/改 UI 缩放时才需要「重框区域并标定」)
        """
        try:
            import cv2
            from tkinter import simpledialog, messagebox
            from vision import digits
            from vision.hudnum import HudNumber
            from vision.extractor import Extractor
        except Exception as e:  # noqa: BLE001
            self._append(f"[ocr] 依赖缺失: {e!r}\n", "err")
            return
        frame = None
        for _getter in ("_live_frame_src", "_pv_live_frame"):
            try:
                _f = getattr(self, _getter, None)
                if callable(_f):
                    frame = _f()
            except Exception:  # noqa: BLE001
                frame = None
            if frame is not None:
                break
        if frame is None:
            messagebox.showwarning("学数字", "没有实时画面 —— 先开预览。")
            return
        try:
            ext = Extractor()
        except Exception as e:  # noqa: BLE001
            self._append(f"[ocr] 读 rois.yaml 失败: {e!r}\n", "err")
            return
        ocr = digits.reload_ocr()
        H, W = frame.shape[:2]
        learned = 0
        for name, label in (
                ("level_text", "当前等级（LV 后的数字）"),
                ("exp_text", "经验区（同一个框里已有 数值[百分比]）")):
            if name not in (ext.rois or {}):
                continue
            try:
                x0, y0, w0, h0 = ext.roi_px(name, 0, 0)
                patch = frame[max(0, y0):min(H, y0 + max(4, h0)),
                              max(0, x0):min(W, x0 + max(4, w0))]
            except Exception:  # noqa: BLE001
                continue
            if patch.size == 0:
                continue
            # 先显示这一小块(放大), 让人确认框对不对
            try:
                _big = cv2.resize(patch, (patch.shape[1] * 4,
                                          patch.shape[0] * 4),
                                  interpolation=cv2.INTER_NEAREST)
                _cv2_show = getattr(cv2, "selectROI", None)
                if callable(_cv2_show):
                    pass      # 不用 GUI 显示, 只靠数字判断
                del _big
            except Exception:  # noqa: BLE001
                pass
            if name == "exp_text":
                v_txt = simpledialog.askstring(
                    "学数字（1/2）", "当前**经验值**是多少？（如 47395；留空跳过）")
                p_txt = simpledialog.askstring(
                    "学数字（2/2）", "当前**经验百分比**是多少？（如 16.11；留空跳过）")
                if not v_txt and not p_txt:
                    continue
                num = v_txt or p_txt
                try:
                    _hud2 = None
                    try:
                        _hud2 = HudNumber(os.path.join("vision", "digits"))
                    except Exception:  # noqa: BLE001
                        _hud2 = None
                    if _hud2 is not None and v_txt:
                        got, segs = _hud2.learn(patch, v_txt, "exp_text")
                        if p_txt:
                            ocr.learn_float(patch, p_txt)
                        _hv, _hc = _hud2.read(patch, "exp_text")
                        _sc = (f"{_hv}/-", _hc)
                    else:
                        got, segs = ocr.learn_pair(patch, v_txt or None,
                                                   p_txt or None)
                        _v, _p, _c = ocr.read_pair(patch)
                        _sc = (f"{_v}/{_p}", _c)
                except Exception as e:  # noqa: BLE001
                    self._append(f"[ocr] {name} 学习失败: {e!r}\n", "err")
                    continue
            else:
                num = simpledialog.askstring(
                    "学数字", f"{label}是多少？（只填数字；留空跳过）")
                if not num:
                    continue
                try:
                    got, segs = ocr.learn(patch, num)
                    _sc = getattr(ocr, "_last_selfcheck", None) or (None, 0.0)
                except Exception as e:  # noqa: BLE001
                    self._append(f"[ocr] {name} 学习失败: {e!r}\n", "err")
                    continue
            try:
                _same = (_sc[0] is not None and
                         abs(float(_sc[0]) - float(num.replace(',', ''))) < 0.02)
                self._append(
                    f"[ocr] {name}: 学到 {got} 个字形（{segs} 段），"
                    f"自检 {_sc[0]}"
                    + (" ✓\n" if _same else " ✗（区域可能不对，用「重框区域并标定」）\n"),
                    "head" if _same else "err")
                if _same:
                    learned += got
            except Exception as e:  # noqa: BLE001
                self._append(f"[ocr] {name} 学习失败: {e!r}\n", "err")
        try:
            _lr = getattr(self, "_lr", None)
            if _lr is not None:
                # 让运行中的读数器**立刻**换上新模板 (不用等文件时间戳)
                try:
                    _lr.reload_readers(force=True)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    _lr._aroi = {}
                    if _lr._gate is not None:
                        _lr._gate.reset()
                except Exception:  # noqa: BLE001
                    pass
                _lr.stop()
            self._lr = None
            self._live_reader()
        except Exception:  # noqa: BLE001
            pass
        if learned:
            _o = digits.get_ocr()
            _miss = _o.missing_digits()
            self._append(f"[ocr] 数字模板已更新（{_o.coverage()}/10"
                         + (f"，还缺 {','.join(_miss)}：换个数字再点一次「学数字」补上"
                            if _miss else "，0-9 齐全")
                         + "）\n", "head")

    def _stats_save(self):
        """把等级/单价写回 config/farm.yaml (只动 stats 段)"""
        try:
            s = self.cfg.setdefault("stats", {})
            try:
                s["level"] = int(str(self.v_st_level_in.get()).strip() or 0)
            except ValueError:
                s["level"] = 0
            try:
                s["meso_per_pickup"] = float(str(self.v_st_unit.get()).strip() or 0)
            except ValueError:
                s["meso_per_pickup"] = 0.0
            # 与 params.py 同一套: ruamel 保留注释 + 原子写
            from ruamel.yaml import YAML
            from core.configio import dump_yaml_atomic
            _y = YAML()
            _y.width = 4096
            _y.preserve_quotes = True
            with open("config/farm.yaml", encoding="utf-8") as _f:
                _data = _y.load(_f)
            _data.setdefault("stats", {}).update(s)
            dump_yaml_atomic("config/farm.yaml", _data, _y)

            self._append(f"[stats] 已保存: 等级={s.get('level')} "
                         f"拾取单价={s.get('meso_per_pickup')}\n", "head")
        except Exception as e:  # noqa: BLE001
            self._append(f"[stats] 保存失败: {e!r}\n", "err")

    def _stats_reset(self):
        try:
            loop = getattr(getattr(self, "session", None), "loop", None)
            tr = getattr(loop, "stats_tracker", None) if loop is not None else None
            if tr is not None:
                tr.reset()
                self._append("[stats] 统计已清零 (药水/经验/拾取从 0 重新累计)\n",
                             "head")
            else:
                self._stats_last = None
                self._append("[stats] 下个会话重新开始统计\n", "head")
        except Exception as e:  # noqa: BLE001
            self._append(f"[stats] 清零失败: {e!r}\n", "err")