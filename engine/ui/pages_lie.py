import io
"""「过测谎」页（内置版，左侧功能栏）

复刻 UnifiedMonitor 的 shapes 小游戏控制：
    · 阶段模板判定是否在进行测谎
    · YOLO11s（camo_target）检出目标框 → 取瞄准点
    · 复用 KINGSMAN 的 abs_snap（短时长 move_auto）落点；可选点击

线程模型：本页自带一个 worker 线程（daemon），按 poll_ms 取最新采集帧。
接管期间通过 holds.pause("lie") 暂停挂机的键鼠，停止时 resume。
"""

import os
import threading
import time

import tkinter as tk

from ui import theme as T
from ui.widgets import Card, PillButton

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class LiePageMixin:
    # ------------------------------------------------------------ 页
    def _page_lie(self, parent):
        from ui.widgets import Card, PillButton
        wrap = parent

        # ================= 两栏布局 =================
        root = tk.Frame(wrap, bg=T.BG_APP)
        root.pack(fill="both", expand=True)
        root.grid_columnconfigure(0, minsize=500, weight=0)
        root.grid_columnconfigure(1, weight=1)
        root.grid_rowconfigure(0, weight=1)

        # ---- 左栏：可滚动（窗口矮的时候能滚）----
        left_outer = tk.Frame(root, bg=T.BG_APP)
        left_outer.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        cv = tk.Canvas(left_outer, bg=T.BG_APP, highlightthickness=0, bd=0)
        sb = tk.Scrollbar(left_outer, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        cv.pack(side="left", fill="both", expand=True)
        left = tk.Frame(cv, bg=T.BG_APP)
        left.grid_columnconfigure(0, weight=1)
        for _r in range(4):
            left.grid_rowconfigure(_r, weight=0)
        # 行高按内容（canvas 内不适合用权重拉伸）
        win = cv.create_window((0, 0), window=left, anchor="nw")
        left.bind("<Configure>",
                  lambda _e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Configure>",
                lambda e: cv.itemconfigure(win, width=e.width))
        try:
            if not hasattr(self, "_scrollables"):
                self._scrollables = []
            self._scrollables.append(cv)
        except Exception:                          # noqa: BLE001
            pass

        # ---- 右栏 ----
        right = tk.Frame(root, bg=T.BG_APP)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(0, weight=3, minsize=300)
        right.grid_rowconfigure(1, weight=2, minsize=170)

        # ================= 左1：控制 =================
        c1 = Card(left, "过测谎（YOLO11s camo_target · KMBOX 跟随）", pad=12)
        c1.grid(row=0, column=0, sticky="ew")
        row = tk.Frame(c1.body, bg=T.BG_CARD)
        row.pack(fill="x")
        self.btn_lie = PillButton(row, "\U0001F441  开始自动监控", command=self._mon_start,
                                  width=150)
        self.btn_lie.pack(side="left")
        PillButton(row, "\u25A0  停止", command=self._mon_stop, kind="ghost",
                   width=86).pack(side="left", padx=(8, 0))
        PillButton(row, "\U0001F50D  检测一帧", command=self._lie_probe,
                   kind="ghost", width=120).pack(side="left", padx=(8, 0))
        PillButton(row, "\U0001F9EF  解除卡键", command=self._lie_unstick,
                   kind="ghost", width=120).pack(side="left", padx=(8, 0))
        self.lbl_lie = tk.Label(row, text="未启动", bg=T.BG_CARD, fg=T.TEXT_MUTED,
                                font=T.F_SM)
        self.lbl_lie.pack(side="left", padx=(10, 0))

        hint = tk.Label(c1.body, text="点「开始自动监控」即全自动：等弹窗 → 让渡算力 → "
                                      "YOLO 跟随 → 自动点确认 → 恢复挂机 → 继续监控",
                        bg=T.BG_CARD, fg=T.TEXT_MUTED, font=T.F_SM, anchor="w",
                        justify="left", wraplength=440)
        hint.pack(fill="x", pady=(8, 0))

        # 参数行（紧凑两列）
        row2 = tk.Frame(c1.body, bg=T.BG_CARD)
        row2.pack(fill="x", pady=(10, 0))
        self.var_lie_conf = tk.DoubleVar(value=0.35)
        self.var_lie_click = tk.BooleanVar(value=False)
        self.var_lie_phase = tk.BooleanVar(value=True)
        tk.Label(row2, text="置信度", bg=T.BG_CARD, fg=T.TEXT_DIM,
                 font=T.F_SM).pack(side="left")
        tk.Spinbox(row2, from_=0.05, to=0.95, increment=0.05, width=5,
                   textvariable=self.var_lie_conf).pack(side="left", padx=(4, 16))
        tk.Checkbutton(row2, text="到位后点击", variable=self.var_lie_click,
                       bg=T.BG_CARD, fg=T.TEXT_DIM, selectcolor=T.BG_CARD,
                       activebackground=T.BG_CARD,
                       font=T.F_SM).pack(side="left", padx=(0, 16))
        tk.Checkbutton(row2, text="仅测谎阶段动作", variable=self.var_lie_phase,
                       bg=T.BG_CARD, fg=T.TEXT_DIM, selectcolor=T.BG_CARD,
                       activebackground=T.BG_CARD,
                       font=T.F_SM).pack(side="left")

        # ================= 左2：推理计算后端 =================
        c_gpu = Card(left, "\u26A1 推理计算后端", pad=12)
        c_gpu.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        r_gpu = tk.Frame(c_gpu.body, bg=T.BG_CARD)
        r_gpu.pack(fill="x")
        self.lbl_gpu_chip = tk.Label(
            r_gpu, text="检测中…", bg="#12351f", fg="#8ef0a8",
            font=("Microsoft YaHei UI", 9, "bold"), padx=10, pady=3)
        self.lbl_gpu_chip.pack(side="left")

        r_gpu1 = tk.Frame(c_gpu.body, bg=T.BG_CARD)
        r_gpu1.pack(fill="x", pady=(8, 0))
        self.var_gpu = tk.StringVar(value="")
        self.cmb_gpu = tk.ttk.Combobox(r_gpu1, textvariable=self.var_gpu,
                                       state="readonly", height=8)
        self.cmb_gpu.pack(fill="x", expand=True)

        r_gpu2 = tk.Frame(c_gpu.body, bg=T.BG_CARD)
        r_gpu2.pack(fill="x", pady=(8, 0))
        PillButton(r_gpu2, "\U0001F50D  检测显卡", command=self._gpu_rescan,
                   kind="ghost", width=126).pack(side="left")
        PillButton(r_gpu2, "\u26A1  切换并重载", command=self._gpu_switch,
                   width=142).pack(side="left", padx=(8, 0))

        self.lbl_gpu_stat = tk.Label(c_gpu.body, text="", bg=T.BG_CARD,
                                     fg="#8ef0a8", font=("Consolas", 9),
                                     anchor="w", justify="left", wraplength=402)
        self.lbl_gpu_stat.pack(fill="x", pady=(8, 0))

        # ================= 左3：画面标注显示 =================
        c_ann = Card(left, "\U0001F5BC 画面标注显示", pad=12)
        c_ann.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self.var_show_boxes = tk.BooleanVar(value=True)
        self.var_show_false = tk.BooleanVar(value=True)

        def _ann_row(txt, hint, var):
            fr = tk.Frame(c_ann.body, bg=T.BG_CARD)
            fr.pack(fill="x", pady=2)
            tk.Checkbutton(fr, text=txt, variable=var, bg=T.BG_CARD,
                           fg=T.TEXT_DIM, selectcolor=T.BG_CARD,
                           activebackground=T.BG_CARD,
                           font=T.F_SM).pack(side="left")
            tk.Label(fr, text=hint, bg=T.BG_CARD, fg=T.TEXT_MUTED,
                     font=T.F_SM).pack(side="right")
            return fr

        _ann_row("显示识别框", "仅控制画面预览，不影响算法", self.var_show_boxes)
        sep = tk.Frame(c_ann.body, bg="#22282f", height=1)
        sep.pack(fill="x", pady=4)
        _ann_row("显示假目标候选框", "未选中的候选框（绿色）", self.var_show_false)

        # ================= 左4：状态 =================
        c2 = Card(left, "状态", pad=12)
        c2.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        self.lbl_lie_stat = tk.Label(c2.body, text="—", justify="left", anchor="nw",
                                     bg=T.BG_CARD, fg=T.TEXT_DIM,
                                     font=("Consolas", 9), wraplength=402,
                                     height=5)
        self.lbl_lie_stat.pack(fill="x")

        # ================= 左5：使用提示 =================
        c_tip = Card(left, "\U0001F4A1 使用提示", pad=12)
        c_tip.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        tips = ("1. 点「开始自动监控」→ 共享内存画面 + 触发监控一起启动（全自动）\n"
                "2. 弹窗连续 2 帧命中触发模板 → PREPARE 让渡算力（停键鼠、放键、挂起视觉）\n"
                "3. 首次检出真目标 → TRACKING：先撞角一次，再按追踪点跟随\n"
                "4. 目标消失/卡住不动/结算出现 → CONFIRM 自动点【确认】（≤2.5s）\n"
                "5. 之后 RECOVER 恢复挂机 → 冷却 → 回到 IDLE 继续等下一局\n"
                "6. 45s 硬超时或任何异常都强制 RECOVER；标注框只在预览里画（真=红 假=绿）")
        tk.Label(c_tip.body, text=tips, justify="left", anchor="nw", bg=T.BG_CARD,
                 fg=T.TEXT_MUTED, font=T.F_SM, wraplength=402).pack(fill="x")

        # ================= 右1：共享内存画面 =================
        c_mon = Card(right, "共享内存画面（LKVM · LocalKVM_Frame_v1）", pad=12,
                     autosize=False)
        c_mon.grid(row=0, column=0, sticky="nsew")
        from ui.lkvm_monitor import LkvmMonitorPanel
        self.mon = LkvmMonitorPanel(c_mon.body, log=self._lie_log,
                                    max_w=780, max_h=520)

        # ================= 右2：日志 =================
        c3 = Card(right, "日志", pad=12, autosize=False)
        c3.grid(row=1, column=0, sticky="nsew", pady=(10, 0))
        _logwrap = tk.Frame(c3.body, bg=T.BG_CARD)
        _logwrap.pack(fill="both", expand=True)
        self.txt_lie = tk.Text(_logwrap, height=7, bg="#0b0d10", fg="#cfd6dd",
                               font=("Consolas", 9), relief="flat", wrap="none")
        _sbx = tk.Scrollbar(_logwrap, orient="horizontal",
                            command=self.txt_lie.xview)
        self.txt_lie.configure(xscrollcommand=_sbx.set)
        _sbx.pack(side="bottom", fill="x")
        self.txt_lie.pack(side="top", fill="both", expand=True)
        self.txt_lie.configure(state="normal")

        # ---- 运行期状态 ----
        self._lie_th = None
        self._lie_stop_evt = threading.Event()
        self._lie_engine = None
        self._lie_frames = 0
        self._lie_t0 = 0.0
        self._devices = []
        self._gpu_choice = None
        self._det_overlay = None
        try:
            self.root.after(200, self._gpu_rescan)
        except Exception:                          # noqa: BLE001
            pass

    # ------------------------------------------------------------ 日志
    def _lie_log(self, msg: str) -> None:
        try:
            self.txt_lie.insert("end", time.strftime("%H:%M:%S ") + str(msg) + "\n")
            self.txt_lie.see("end")
            if int(self.txt_lie.index("end-1c").split(".")[0]) > 500:
                self.txt_lie.delete("1.0", "200.0")
        except Exception:                          # noqa: BLE001
            pass

    # ------------------------------------------------------------ 取依赖
    @staticmethod
    def _cfg_file() -> str:
        """配置文件的真实位置：优先 cwd（冻结后就是 exe 同级的 engine 目录），再退回 ROOT"""
        import sys as _sys
        exe_dir = os.path.dirname(os.path.abspath(_sys.executable or ""))
        cand = [
            os.path.join(os.getcwd(), "config", "farm.yaml"),
            os.path.join(os.getcwd(), "engine", "config", "farm.yaml"),
            os.path.join(exe_dir, "config", "farm.yaml"),
            os.path.join(exe_dir, "engine", "config", "farm.yaml"),
            os.path.join(ROOT, "config", "farm.yaml"),
            os.path.join("config", "farm.yaml"),
        ]
        for p in cand:
            try:
                if os.path.exists(p):
                    return p
            except Exception:                      # noqa: BLE001
                continue
        return cand[-1]

    def _lie_cfg(self) -> dict:
        try:
            import yaml
            p = self._cfg_file()
            with open(p, encoding="utf-8") as f:
                doc = yaml.safe_load(f) or {}
            cfg = dict(doc.get("lie") or {})
            cfg["_cfg_file"] = p                    # 便于日志里核对读的是哪份
            return cfg
        except Exception as e:                     # noqa: BLE001
            self._lie_log(f"[lie] ⚠ 读配置失败: {e!r}")
            return {}

    def _lie_pointer(self):
        """拿 injector（优先复用挂机会话，其次桥接的独立连接）"""
        inj = None
        try:
            sess = getattr(self, "session", None)
            inj = getattr(sess, "inj", None) if sess is not None else None
        except Exception:                          # noqa: BLE001
            inj = None
        if inj is None:
            try:
                inj = self._umb_injector()[0]
            except Exception:                      # noqa: BLE001
                inj = None
        if inj is None:
            try:
                inj = self._umb_make_injector()
            except Exception:                      # noqa: BLE001
                inj = None
        if inj is None:
            return None
        try:
            from farm.um_bridge import InjectorPointer
            return InjectorPointer(inj)
        except Exception:                          # noqa: BLE001
            return None

    def _lie_resolve_cap(self):
        """解析采集源：挂机会话 -> 预览采集 -> 自建；返回 (cap, 来源名)"""
        cap = getattr(getattr(self, "session", None), "cap", None)
        src = "挂机会话"
        try:
            if cap is None or not getattr(cap, "state", None) \
                    or cap.status().get("state") in ("idle", "dead"):
                cap = None
        except Exception:                          # noqa: BLE001
            cap = None
        if cap is None:
            cap = getattr(self, "preview_cap", None)
            src = "预览采集"
            if cap is not None:
                try:
                    if not cap.acquire("lie"):
                        cap = None
                except Exception:                  # noqa: BLE001
                    cap = None
        if cap is None:
            try:
                from core.capture import CaptureThread
                cfgp = self._cfg_file()
                cap = CaptureThread(os.path.join(os.path.dirname(cfgp),
                                                 "device.yaml"))
                if cap.acquire("lie"):
                    src = "自建采集"
                else:
                    cap = None
            except Exception as e:                 # noqa: BLE001
                self._lie_log(f"[lie] 自建采集失败: {e!r}")
                cap = None
        return cap, src

    def _lie_capture(self):
        """当前可用的采集源：启动时解析的 > 挂机会话 > 预览采集 > app 级采集"""
        cap = getattr(self, "_lie_cap", None)
        if cap is not None:
            return cap
        for getter in (lambda: getattr(getattr(self, "session", None), "cap", None),
                       lambda: getattr(self, "preview_cap", None),
                       lambda: getattr(self, "cap", None)):
            try:
                c = getter()
                if c is not None:
                    return c
            except Exception:                      # noqa: BLE001
                continue
        return None

    def _lie_frame(self):
        try:
            cap = self._lie_capture()
            if cap is None:
                return None
            fr = cap.latest()[0]
            return fr.copy() if fr is not None else None
        except Exception:                          # noqa: BLE001
            return None

    # ------------------------------------------------------------ 动作
    def _lie_start(self):
        """启动测谎接管：由 ShapesStateMachine 做触发监控 + 算力让渡 + 安全恢复"""
        if getattr(self, "_sm", None) is not None:
            self._lie_log("状态机已在运行")
            return
        cfg = self._lie_cfg()
        ptr = self._lie_pointer()
        if ptr is None:
            self._lie_log("⚠ 拿不到 KMBOX（挂机没启动 / 盒子没连上）")
            return
        from farm.minigame.detector import ShapesDetector
        from farm.minigame.tracker import ShapeTracker
        from farm.minigame.trigger import TriggerDetector
        from farm.minigame.shapes_flow import ShapesStateMachine
        det = ShapesDetector(cfg, log=self._lie_log)
        from farm.minigame.selector import CandidateSelector
        self._sel = CandidateSelector(cfg, log=self._lie_log)
        if det.sess is None:
            self._lie_log("⚠ 模型没加载成功（检查 lie.model）")
            return
        trk = ShapeTracker(cfg, log=self._lie_log)
        self._det = det
        self._trk = trk

        # ---- 采集源解析（抽成方法，便于测试覆写）----
        cap, src = self._lie_resolve_cap()
        if cap is None:
            self._lie_log("⚠ 没有可用采集源（挂机没启动、也没开预览/接收端）→ 无法触发")
            return
        self._lie_cap = cap                                # 供「检测一帧」复用
        self._lie_cap_acquired = True                      # 需要在 stop 时配对 release
        self._lie_log(f"[lie] 采集源：{src}  state={cap.status().get('state')} "
                      f"fps={cap.status().get('fps')}")
        last_seq = {"n": 0}

        def _frame():
            if cap is None:
                return None
            try:
                fr, seq, _t = cap.wait_new(last_seq["n"], timeout_ms=30)   # 零拷贝
            except AttributeError:
                fr, seq, _t = cap.latest()
            if seq == last_seq["n"]:
                return None
            last_seq["n"] = seq
            return fr

        def trig_state():
            """最近一次触发命中：(框, 标签) 或 None"""
            t = getattr(self, "_trig", None)
            if t is None or getattr(t, "last_box", None) is None:
                return None
            box = t.last_box
            label = f"trig {getattr(t, 'last_ratio', 0.0):.2f}"
            return (box, label)

        def _detect(fr):
            try:
                self._lie_frame_size = (int(fr.shape[1]), int(fr.shape[0]))
            except Exception:                      # noqa: BLE001
                pass
            # 识别 → 真假判别 → 追踪（先判别再追踪，避免预览框与控鼠目标脱节）
            dets = det.detect(fr, conf=float(cfg.get('conf') or 0.15))
            relabeled, chosen = [], None
            dual = bool(cfg.get("use_model_labels")) and len(getattr(det, "names", {}) or {}) >= 2
            if dual:
                # 模型自带两类（target / fake）-> 直接采信类别
                relabeled = list(dets)
                feed = list(dets)
            else:
                # 单类模型：CandidateSelector 先用时序判真/假，再把"判真结果"喂给追踪器
                try:
                    relabeled, chosen = self._sel.update(list(dets), fr)
                except Exception as e:             # noqa: BLE001
                    self._lie_log(f"[sel] 判别失败（忽略）: {e!r}")
                    relabeled = list(dets)
                    chosen = None
                feed = list(relabeled)
            r = trk.update(feed)
            self._det_overlay = (relabeled, r.get("out"), trig_state())
            # ---- 真/假计数诊断（1s 节流）----
            try:
                import time as _t
                now = _t.monotonic()
                if now - float(getattr(self, "_det_stat_t", 0.0)) >= 1.0:
                    self._det_stat_t = now
                    n_true = sum(1 for d in relabeled if d.get("kind") == "true_shape")
                    n_false = sum(1 for d in relabeled if d.get("kind") == "false_shape")
                    best_true = max([float(d.get("conf") or 0) for d in relabeled
                                     if d.get("kind") == "true_shape"] or [0.0])
                    self._lie_log(f"[det] 真{n_true} 假{n_false} 最高真conf={best_true:.3f} "
                                  f"conf>={cfg.get('conf')}")
            except Exception:                      # noqa: BLE001
                pass
            if r.get("out"):
                x, y = r["out"]
                # ★ 透传真实置信度（原来写死 1.0，导致 shapes_flow 的 min_conf 形同虚设）
                conf = 0.0
                if chosen is not None:
                    conf = float(chosen.get("conf") or 0.0)
                if conf <= 0:
                    trues = [float(d.get("conf") or 0.0) for d in relabeled
                             if d.get("kind") == "true_shape"]
                    conf = max(trues) if trues else 0.0
                if conf <= 0:
                    conf = float((r.get("target") or {}).get("conf") or 0.0)
                return [{"cx": x, "cy": y, "conf": conf, "true": True,
                         "state": r.get("state")}]
            return []

        def _lie_release_hard(p) -> None:
            """结算后硬释放：避免 ESC/点击残留把挂机按键锁死"""
            try:
                inj = getattr(p, "inj", None) if p is not None else None
                hard = getattr(inj, "hard_release_all", None)
                if callable(hard):
                    rr = hard(quiet=True)
                    self._lie_log(f"[lie] 收尾硬释放: 鼠标 {rr.get('mouse_up')} / 掩码 {rr.get('mask')} 项")
                else:
                    fn = getattr(p, "release_all", None)
                    if callable(fn):
                        fn()
            except Exception as e:                 # noqa: BLE001
                self._lie_log(f"[lie] 收尾硬释放异常: {e!r}")

        def _confirm():
            try:
                from farm.auto_confirm import AutoConfirmer
                # ★ confirm_* 键在 um_bridge 段，不在 lie 段；合并后 panel_roi 用于收紧按钮 ROI
                import yaml as _yaml
                _ub = {}
                for _p in ("config/farm.yaml", "engine/config/farm.yaml"):
                    try:
                        if os.path.exists(_p):
                            _ub = (_yaml.safe_load(io.open(_p, encoding="utf-8")) or {}).get("um_bridge", {})
                            break
                    except Exception:              # noqa: BLE001
                        continue
                _cc = dict(_ub)
                _cc.update({k: v for k, v in cfg.items() if k.startswith("confirm_")})
                if cfg.get("panel_roi"):
                    _cc["panel_roi"] = cfg.get("panel_roi")
                conf = AutoConfirmer(_cc, log=self._lie_log)
                r = conf.run(
                    get_frame=lambda: (cap.latest()[0] if cap is not None else None),
                    pointer=ptr, to_screen=self._lie_to_screen)
                self._lie_release_hard(ptr)
                self._lie_log(f"[lie] 结算确认 action={conf.action} clicked={r.get('clicked')} "
                           f"escaped={r.get('escaped')} "
                              f"reason={r.get('reason')}")
                return bool(r.get("clicked") or r.get("escaped"))
            except Exception as e:                 # noqa: BLE001
                self._lie_log(f"[lie] 确认异常（忽略）: {e!r}")
                return False

        sm = ShapesStateMachine(cfg, log=self._lie_log)
        def _on_state(old_st, new_st):
            if new_st in ("PREPARE", "IDLE"):
                det.reset_roi()                     # 下一局重新锁 panel ROI
            if new_st in ("RECOVER", "IDLE"):
                trk.reset()                         # 清轨迹/速度/锁定
                try:
                    self._sel.reset()               # ★ 同步清候选轨迹，防上一局残留
                except Exception:                   # noqa: BLE001
                    pass
            if new_st == "TRACKING":
                self._lie_log(f"[lie] 视觉层: provider={det.provider_used} "
                              f"预热{det.warm_ms:.0f}ms 轨迹={trk.stats}")

        trig = TriggerDetector(cfg, log=self._lie_log)
        self._trig = trig                       # 供预览叠加框 / 检测一帧读取
        sm.bind(frame_fn=_frame, detect_fn=_detect, pointer=ptr,
                on_state=_on_state,
                trigger=trig,
                host_pause=self._lie_host_pause,
                host_resume=self._lie_host_resume,
                confirm_fn=_confirm,
                on_dialog_closed=trk.reset)   # 说明弹窗消失 -> 重置追踪器
        self._sm = sm
        self._sm_stop = threading.Event()
        self.lbl_lie.config(text=f"监控中（{sm.state}）")
        self._lie_log(f"[lie] 配置：{cfg.get('_cfg_file', '?')} "
                      f"imgsz={cfg.get('imgsz')} 触发阈值={cfg.get('trigger_threshold')} "
                      f"多模板闸={cfg.get('trigger_min_templates')}")
        self._lie_log("开始测谎监控：IDLE 低频触发 → PREPARE 让渡 → TRACKING 跟随 "
                      "→ CONFIRM 结算 → RECOVER")
        self._lie_log(f"触发阈值 {cfg.get('trigger_threshold', 0.82)} · "
                      f"硬超时 {cfg.get('max_takeover_sec', 45)}s · "
                      f"准备超时 {cfg.get('prepare_timeout_sec', 8)}s · "
                      f"结束宽限 {cfg.get('end_grace_ms', 1200)}ms")

        stop_ev = self._sm_stop

        def _loop():
            try:
                sm.run(lambda: stop_ev.is_set())
            except Exception as e:                 # noqa: BLE001
                self._lie_log(f"状态机线程异常: {e!r}")
                try:
                    sm.force_recover("thread-exception")
                except Exception:                  # noqa: BLE001
                    pass
        self._lie_th = threading.Thread(target=_loop, name="lie-sm", daemon=True)
        self._lie_th.start()

    # ---- 让渡 / 恢复（状态机回调）----
    def _lie_host_pause(self, reason: str):
        """停键鼠 + 强制放键 +（挂机会话提供则）挂起视觉线程"""
        try:
            inj = getattr(getattr(self, "session", None), "inj", None)
            if inj is not None:
                inj.release_all()
        except Exception as e:                     # noqa: BLE001
            self._lie_log(f"[lie] release_all 异常: {e!r}")
        holds = getattr(getattr(self, "session", None), "holds", None)
        if holds is not None:
            try:
                holds.pause("lie")
            except Exception as e:                 # noqa: BLE001
                self._lie_log(f"[lie] holds.pause 异常: {e!r}")
        try:
            sess = getattr(self, "session", None)
            fn = getattr(sess, "suspend_vision", None)
            if fn is not None:
                fn(True, reason)
        except Exception:                          # noqa: BLE001
            pass
        self._lie_log(f"[lie] 让渡算力（{reason}）：键鼠已释放，视觉已挂起")

    def _lie_host_resume(self, reason: str):
        holds = getattr(getattr(self, "session", None), "holds", None)
        if holds is not None:
            try:
                holds.resume("lie")
            except Exception as e:                 # noqa: BLE001
                self._lie_log(f"[lie] holds.resume 异常: {e!r}")
        try:
            sess = getattr(self, "session", None)
            fn = getattr(sess, "suspend_vision", None)
            if fn is not None:
                fn(False, reason)
        except Exception:                          # noqa: BLE001
            pass
        self._lie_log(f"[lie] 恢复挂机（{reason}）")

    def _lie_umb_cfg(self) -> dict:
        """farm.yaml 里的 um_bridge 段（含 panel_box / screen / panel_fit）"""
        try:
            import yaml
            with open(self._cfg_file(), encoding="utf-8") as f:
                doc = yaml.safe_load(f) or {}
            return dict(doc.get("um_bridge") or {})
        except Exception:                          # noqa: BLE001
            return {}

    def _lie_to_screen(self, cx, cy):
        """确认弹窗坐标 -> 屏幕坐标

        同一坐标系原则：采集是**整屏**时（帧尺寸 == 屏幕尺寸）模板匹配坐标
        本来就是屏幕坐标，直接原样返回；只有帧是裁剪面板时才用 panel_box 换算。
        """
        try:
            umb = self._lie_umb_cfg()
            sw, sh = [int(v) for v in (umb.get("screen") or [1920, 1080])[:2]]
            fw, fh = getattr(self, "_lie_frame_size", (0, 0))
            if fw and fh and (fw, fh) == (sw, sh):
                return int(cx), int(cy)              # 整屏采集：已同坐标系
            ub = getattr(self, "_lie_ub_map", None)
            if ub is None:
                from farm.um_bridge import UmBridgeServer
                ub = UmBridgeServer(umb, log=lambda m: None)
                self._lie_ub_map = ub
            wx = fw or sw
            wy = fh or sh
            tx, ty = ub.to_screen(cx, cy, wx, wy)
            return int(tx), int(ty)
        except Exception:                          # noqa: BLE001
            return int(cx), int(cy)

    def _lie_auto_pause(self):
        """第一次真正动鼠标时暂停挂机键鼠（只暂停一次）"""
        if getattr(self, "_lie_paused", False):
            return
        holds = getattr(self, "_lie_holds", None)
        if holds is None:
            try:
                holds = self._lie_holds = self._umb_injector()[1]
            except Exception:                      # noqa: BLE001
                holds = None
        if holds is not None:
            try:
                holds.pause("lie")
                self._lie_log("已暂停挂机键鼠（过测谎接管中）")
            except Exception:                      # noqa: BLE001
                pass
        self._lie_paused = True

    def _lie_stop(self):
        sm = getattr(self, "_sm", None)
        ev = getattr(self, "_sm_stop", None)
        if ev is not None:
            ev.set()
        th = self._lie_th
        if th is not None:
            th.join(timeout=3.0)
        self._lie_th = None
        if sm is not None:
            try:
                sm.force_recover("user-stop")
            except Exception as e:                 # noqa: BLE001
                self._lie_log(f"[lie] force_recover 异常: {e!r}")
        self._sm = None
        self._trig = None                        # 清掉触发句柄（预览不再叠加旧框）
        # 成对释放采集消费方，避免反复启停导致线程引用泄漏
        cap = getattr(self, "_lie_cap", None)
        if cap is not None and getattr(self, "_lie_cap_acquired", False):
            try:
                cap.release("lie")
            except Exception as e:                 # noqa: BLE001
                self._lie_log(f"[lie] 释放采集异常: {e!r}")
        self._lie_cap = None
        self._lie_cap_acquired = False
        self._lie_ub_map = None
        self.lbl_lie.config(text="已停止（挂机已恢复）")
        self._lie_log("已停止测谎接管（挂机已恢复）")

    # ------------------------------------------------------------ 推理后端
    def _gpu_rescan(self):
        """检测显卡并刷新下拉框/状态行"""
        try:
            from farm.minigame.backend import list_devices, describe
            self._devices = list_devices()
            labels = [d["label"] for d in self._devices]
            self.cmb_gpu["values"] = labels
            cur = getattr(self, "_gpu_choice", None)
            if not cur:
                try:
                    from farm.minigame.backend import best_device
                    bd = best_device(self._devices)
                    cur = bd["label"] if bd else (labels[0] if labels else "")
                except Exception:                  # noqa: BLE001
                    disc = [d for d in self._devices if not d.get("virtual")
                            and d["id"] != "cpu"]
                    cur = (disc[0]["label"] if disc
                           else (labels[0] if labels else ""))
                self._gpu_choice = cur
            pick = cur
            self.var_gpu.set(pick)
            gpu = next((d for d in self._devices if d["label"] == pick), None)
            self.lbl_gpu_chip.config(
                text=(f"\u26A1 {gpu['name']} {gpu['vram_gb']}GB ({gpu['id']})"
                      if gpu and gpu['id'] != 'cpu' else "\u26A1 CPU 模式"))
            self.lbl_gpu_stat.config(text=describe(pick, self._devices))
            self._lie_log(f"[gpu] 检测到 {len(labels)} 个后端：{', '.join(labels)}")
        except Exception as e:                     # noqa: BLE001
            self._lie_log(f"[gpu] 枚举失败: {e!r}")
            self.lbl_gpu_stat.config(text=f"检测失败: {e!r}")

    def _gpu_switch(self):
        """按当前选择重载推理会话（不动挂机）"""
        try:
            from farm.minigame.backend import find_device, providers_for, provider_options_for
            label = self.var_gpu.get()
            dev = find_device(self._devices, label)
            if dev is None:
                self._lie_log("[gpu] 没有可用后端")
                return
            cfg = self._lie_cfg()
            cfg["providers"] = [dev["provider"]]
            cfg["provider_options"] = provider_options_for(dev)
            cfg["device_id"] = int(dev.get("device_id") or 0)
            from farm.minigame.detector import ShapesDetector
            old = getattr(getattr(self, "_det", None), "provider_used", "-")
            det = ShapesDetector(cfg, log=self._lie_log)
            self._det = det
            self._gpu_choice = label
            self.lbl_gpu_chip.config(
                text=(f"\u26A1 {dev['name']} {dev['vram_gb']}GB ({dev['id']})"
                      if dev["id"] != "cpu" else "\u26A1 CPU 模式"))
            from farm.minigame.backend import describe
            self.lbl_gpu_stat.config(text=describe(label, self._devices))
            self._lie_log(f"[gpu] 切换并重载完成：{old} -> {det.provider_used} "
                          f"（预热 {det.warm_ms:.0f}ms）")
            # 保存到配置（下次启动沿用）
            try:
                import yaml
                p = self._cfg_file()
                with open(p, encoding="utf-8") as f:
                    doc = yaml.safe_load(f) or {}
                lie = doc.setdefault("lie", {})
                lie["providers"] = [dev["provider"]]
                lie["device_id"] = int(dev.get("device_id") or 0)
                with open(p, "w", encoding="utf-8", newline="\n") as f:
                    yaml.safe_dump(doc, f, allow_unicode=True, sort_keys=False)
            except Exception as e:                 # noqa: BLE001
                self._lie_log(f"[gpu] 写配置失败（忽略）: {e!r}")
        except Exception as e:                     # noqa: BLE001
            self._lie_log(f"[gpu] 切换失败: {e!r}")

    # ------------------------------------------------------------ 共享内存监视
    def _mon_start(self):
        """开始自动监控：共享内存画面 + 触发监控状态机（全自动，无需第二个按钮）"""
        mon = getattr(self, "mon", None)
        if mon is not None:
            mon.start()
            self._mon_tick()
        # 状态机（若已在跑则不重复启动）
        if getattr(self, "_sm", None) is None:
            self._lie_start()
        self.lbl_lie.config(text="自动监控中")

    def _mon_stop(self):
        """停止自动监控：先停状态机（安全收尾），再停画面"""
        if getattr(self, "_sm", None) is not None:
            self._lie_stop()
        mon = getattr(self, "mon", None)
        if mon is not None:
            mon.stop()
        self.lbl_lie.config(text="未启动")

    def _mon_tick(self):
        mon = getattr(self, "mon", None)
        if mon is None:
            return
        # 标注叠加（只影响预览，不影响算法）
        try:
            ov = getattr(self, "_det_overlay", None)
            if ov is not None:
                dets, target = ov[0], ov[1]
                tinfo = ov[2] if len(ov) > 2 else None
                from ui.overlay import draw_boxes
                tbox = tinfo[0] if tinfo else None
                tlabel = tinfo[1] if tinfo else ""
                def _mk(frame, _d=dets, _t=target, _b=tbox, _l=tlabel):
                    return draw_boxes(
                        frame, _d, _t, trigger_box=_b, trigger_label=_l,
                        show_boxes=bool(self.var_show_boxes.get()),
                        show_false=bool(self.var_show_false.get()),
                        show_trigger=bool(self.var_show_boxes.get()))
                mon.overlay_fn = _mk
            else:
                mon.overlay_fn = None
        except Exception:                          # noqa: BLE001
            mon.overlay_fn = None
        mon.tick()
        if mon.running():
            try:
                self.root.after(33, self._mon_tick)      # ~30Hz
            except Exception:                            # noqa: BLE001
                pass

    def _lie_unstick(self):
        """解除卡键：真实抬鼠标键 + 解掩码（卡住时不用重启程序）"""
        done = []
        try:
            ptr = self._lie_pointer()
        except Exception:                          # noqa: BLE001
            ptr = None
        inj = getattr(ptr, "inj", None) if ptr is not None else None
        if inj is None:
            try:
                inj = self._umb_injector()[0]
            except Exception:                      # noqa: BLE001
                inj = None
        if inj is None:
            self._lie_log("⚠ 解除卡键：拿不到 KMBOX，先启动挂机/桥接再试")
            return
        hard = getattr(inj, "hard_release_all", None)
        if callable(hard):
            try:
                r = hard()
                self._lie_log(f"[unstick] 硬释放: 鼠标 {r.get('mouse_up')} 掩码 {r.get('mask')} "
                              f"键盘 {r.get('key_up')}（异常 {len(r.get('errors') or [])}）")
            except Exception as e:                 # noqa: BLE001
                self._lie_log(f"[unstick] 硬释放异常: {e!r}")
        for name, fn in (("unmask_all", getattr(inj, "unmask_all", None)),
                         ("mouse_up(left)", getattr(inj, "mouse_up", None)),
                         ("release_all", getattr(inj, "release_all", None))):
            if not callable(fn):
                continue
            try:
                if name == "mouse_up(left)":
                    fn("left")
                else:
                    fn()
                done.append(name)
            except Exception as e:                 # noqa: BLE001
                self._lie_log(f"[unstick] {name} 失败: {e!r}")
        self._lie_log(f"[unstick] 已执行：{', '.join(done) or '无可用API'}；"
                      f"左键当前={getattr(inj, 'isdown', lambda *_: '?')('left')}")
        self.lbl_lie.config(text="已解除卡键")

    def _lie_probe(self):
        """检测一帧并打印结果，不动鼠标（复用已加载的 detector，不重复载模型）"""
        cfg = self._lie_cfg()
        cfg["conf"] = float(self.var_lie_conf.get() or 0.35)
        det = getattr(self, "_det", None)
        if det is None or det.sess is None:
            from farm.minigame.detector import ShapesDetector
            det = self._det = ShapesDetector(cfg, log=self._lie_log)
        fr = self._lie_frame()
        if fr is None:
            now = time.monotonic()
            if now - float(getattr(self, "_lie_warn_t", 0.0)) > 3.0:
                self._lie_warn_t = now
                self._lie_log("⚠ 没有采集帧（先启动挂机，或先点一次「开始自动监控」让采集跑起来）")
            return
        dets = det.detect(fr)
        # 触发模板也给一下分，方便排查"为什么没触发"
        trig = getattr(self, "_trig", None)
        if trig is None:                     # 未启动监控：临时建一个，保证能看真实分
            try:
                from farm.minigame.trigger import TriggerDetector
                trig = TriggerDetector(cfg, log=self._lie_log)
                self._probe_trig = trig
            except Exception as e:           # noqa: BLE001
                self._lie_log(f"[trig] 临时触发器创建失败: {e!r}")
                trig = None
        tscore, tname = (trig.score(fr) if trig is not None else (0.0, ""))
        tbox = getattr(trig, "last_box", None)
        if not dets:
            n_hit = len(getattr(trig, "hit_tpls", []) or [])
            need = int(cfg.get("trigger_min_templates") or 1)
            self._lie_log(f"本帧无目标；触发分 {tscore:.3f}"
                          f"（{tname or '无模板命中'}）命中={n_hit}/{need} "
                          f"阈值={cfg.get('trigger_threshold')} 框={tbox}")
            return
        d = max(dets, key=lambda x: x["conf"])
        ax, ay = d["cx"], d["cy"]
        self._lie_log(f"目标 conf={d['conf']:.3f} 框=({d['x']},{d['y']},{d['w']},{d['h']}) "
                      f"中心=({ax},{ay}) 触发分={tscore:.2f}（{tname or '-'}）检出={len(dets)}")

    # ------------------------------------------------------------ 周期刷新
    def _lie_tick(self):
        sm = getattr(self, "_sm", None)
        if sm is None:
            return
        st = sm.stats
        try:
            self.lbl_lie_stat.config(text=(
                f"状态 {sm.state}   触发 {st['trigger']}   跟随 {st['moved']} 条"
                f"   撞角 {st['homes']}   确认 {st['confirm_ok']}"
                f"   恢复 {st['recover']}   超时 {st['timeouts']}   错误 {st['errors']}"
                f"\n视觉 provider={getattr(getattr(self, '_det', None), 'provider_used', '')}"
                f" ROI={getattr(getattr(self, '_det', None), 'roi', None)}"
                f" 轨迹={getattr(getattr(self, '_trk', None), 'stats', {})}"))
            self.lbl_lie.config(text=f"监控中（{sm.state}）")
        except Exception:                          # noqa: BLE001
            pass

