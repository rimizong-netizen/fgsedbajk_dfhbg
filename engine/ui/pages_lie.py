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
        wrap = parent

        c1 = Card(wrap, "过测谎（内置：YOLO11s camo_target + KMBOX 精准跟随）", pad=12)
        c1.pack(fill="x")

        row = tk.Frame(c1.body, bg=T.BG_CARD)
        row.pack(fill="x")
        self.btn_lie = PillButton(row, "\u25B6  开始过测谎", command=self._lie_start,
                                  width=150)
        self.btn_lie.pack(side="left")
        PillButton(row, "\u25A0  停止", command=self._lie_stop, kind="ghost",
                   width=90).pack(side="left", padx=(8, 0))
        PillButton(row, "\U0001F50D  检测一帧", command=self._lie_probe,
                   kind="ghost", width=120).pack(side="left", padx=(8, 0))
        PillButton(row, "\U0001F441  开始监视", command=self._mon_start,
                   kind="ghost", width=120).pack(side="left", padx=(8, 0))
        PillButton(row, "\u25A0  停止监视", command=self._mon_stop,
                   kind="ghost", width=110).pack(side="left", padx=(8, 0))
        self.lbl_lie = tk.Label(row, text="未启动", bg=T.BG_CARD, fg=T.TEXT_MUTED,
                                font=T.F_SM)
        self.lbl_lie.pack(side="left", padx=(12, 0))

        # 参数行
        row2 = tk.Frame(c1.body, bg=T.BG_CARD)
        row2.pack(fill="x", pady=(8, 0))
        self.var_lie_conf = tk.DoubleVar(value=0.35)
        self.var_lie_click = tk.BooleanVar(value=False)
        self.var_lie_phase = tk.BooleanVar(value=True)
        tk.Label(row2, text="置信度", bg=T.BG_CARD, fg=T.TEXT_DIM,
                 font=T.F_SM).pack(side="left")
        tk.Spinbox(row2, from_=0.05, to=0.95, increment=0.05, width=6,
                   textvariable=self.var_lie_conf).pack(side="left", padx=(4, 14))
        tk.Checkbutton(row2, text="到位后点击", variable=self.var_lie_click,
                       bg=T.BG_CARD, fg=T.TEXT_DIM, selectcolor=T.BG_CARD,
                       activebackground=T.BG_CARD,
                       font=T.F_SM).pack(side="left", padx=(0, 14))
        tk.Checkbutton(row2, text="只在测谎阶段动作", variable=self.var_lie_phase,
                       bg=T.BG_CARD, fg=T.TEXT_DIM, selectcolor=T.BG_CARD,
                       activebackground=T.BG_CARD,
                       font=T.F_SM).pack(side="left")

        # ---------- 推理计算后端 ----------
        c_gpu = Card(wrap, "\u26A1 推理计算后端", pad=12)
        c_gpu.pack(fill="x", pady=(10, 0))
        r_gpu = tk.Frame(c_gpu.body, bg=T.BG_CARD)
        r_gpu.pack(fill="x")
        self.lbl_gpu_chip = tk.Label(
            r_gpu, text="检测中…", bg="#12351f", fg="#8ef0a8",
            font=("Microsoft YaHei UI", 9, "bold"), padx=10, pady=3)
        self.lbl_gpu_chip.pack(side="left")
        self.var_gpu = tk.StringVar(value="")
        self.cmb_gpu = tk.ttk.Combobox(r_gpu, textvariable=self.var_gpu, width=52,
                                       state="readonly")
        self.cmb_gpu.pack(side="left", padx=(10, 0), fill="x", expand=True)

        r_gpu2 = tk.Frame(c_gpu.body, bg=T.BG_CARD)
        r_gpu2.pack(fill="x", pady=(8, 0))
        PillButton(r_gpu2, "\U0001F50D  检测显卡", command=self._gpu_rescan,
                   kind="ghost", width=130).pack(side="left")
        PillButton(r_gpu2, "\u26A1  切换并重载", command=self._gpu_switch,
                   width=150).pack(side="left", padx=(8, 0))
        self.lbl_gpu_stat = tk.Label(c_gpu.body, text="", bg=T.BG_CARD,
                                     fg=T.TEXT_DIM, font=("Consolas", 9), anchor="w",
                                     justify="left")
        self.lbl_gpu_stat.pack(fill="x", pady=(6, 0))

        # ---------- 画面标注显示 ----------
        c_ann = Card(wrap, "\U0001F5BC 画面标注显示", pad=12)
        c_ann.pack(fill="x", pady=(10, 0))
        self.var_show_boxes = tk.BooleanVar(value=True)
        self.var_show_false = tk.BooleanVar(value=True)
        row_a = tk.Frame(c_ann.body, bg=T.BG_CARD)
        row_a.pack(fill="x")
        tk.Checkbutton(row_a, text="显示识别框", variable=self.var_show_boxes,
                       bg=T.BG_CARD, fg=T.TEXT_DIM, selectcolor=T.BG_CARD,
                       activebackground=T.BG_CARD, font=T.F_SM).pack(side="left")
        tk.Label(row_a, text="仅控制画面预览，不影响算法", bg=T.BG_CARD,
                 fg=T.TEXT_MUTED, font=T.F_SM).pack(side="left", padx=(10, 0))
        row_b = tk.Frame(c_ann.body, bg=T.BG_CARD)
        row_b.pack(fill="x", pady=(4, 0))
        tk.Checkbutton(row_b, text="显示假目标候选框", variable=self.var_show_false,
                       bg=T.BG_CARD, fg=T.TEXT_DIM, selectcolor=T.BG_CARD,
                       activebackground=T.BG_CARD, font=T.F_SM).pack(side="left")
        tk.Label(row_b, text="未选中的候选框（青色）", bg=T.BG_CARD,
                 fg=T.TEXT_MUTED, font=T.F_SM).pack(side="left", padx=(10, 0))

        c2 = Card(wrap, "状态", pad=12)
        c2.pack(fill="x", pady=(10, 0))
        self.lbl_lie_stat = tk.Label(c2.body, text="—", justify="left", anchor="w",
                                     bg=T.BG_CARD, fg=T.TEXT_DIM, font=("Consolas", 9))
        self.lbl_lie_stat.pack(fill="x")

        c_mon = Card(wrap, "共享内存画面（LKVM · LocalKVM_Frame_v1）", pad=12)
        c_mon.pack(fill="both", expand=False, pady=(10, 0))
        from ui.lkvm_monitor import LkvmMonitorPanel
        self.mon = LkvmMonitorPanel(c_mon.body, log=self._lie_log)

        c3 = Card(wrap, "日志", pad=12)
        c3.pack(fill="both", expand=True, pady=(10, 0))
        self.txt_lie = tk.Text(c3.body, height=10, bg="#0b0d10", fg="#cfd6dd",
                               font=("Consolas", 9), relief="flat", wrap="none")
        self.txt_lie.pack(fill="both", expand=True)

        self._lie_th = None
        try:
            self.root.after(200, self._gpu_rescan)
        except Exception:                          # noqa: BLE001
            pass
        self._devices = []
        self._gpu_choice = None
        self._det_overlay = None       # 最近一帧的检测结果（画在监视画面上）
        self._lie_stop_evt = threading.Event()
        self._lie_engine = None
        self._lie_frames = 0
        self._lie_t0 = 0.0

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
    def _lie_cfg(self) -> dict:
        try:
            import yaml
            with open(os.path.join(ROOT, "config", "farm.yaml"), encoding="utf-8") as f:
                doc = yaml.safe_load(f) or {}
            return dict(doc.get("lie") or {})
        except Exception:                          # noqa: BLE001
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

    def _lie_frame(self):
        try:
            sess = getattr(self, "session", None)
            cap = getattr(sess, "cap", None) if sess is not None else None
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
        if det.sess is None:
            self._lie_log("⚠ 模型没加载成功（检查 lie.model）")
            return
        trk = ShapeTracker(cfg, log=self._lie_log)
        self._det = det
        self._trk = trk

        cap = getattr(getattr(self, "session", None), "cap", None)
        last_seq = {"n": 0}

        def _frame():
            if cap is None:
                return None
            fr, seq, _t = cap.wait_new(last_seq["n"], timeout_ms=30)   # 零拷贝
            if seq == last_seq["n"]:
                return None
            last_seq["n"] = seq
            return fr

        def _detect(fr):
            # 识别 → 追踪（防切错/外推/平滑）→ 交回状态机一个目标
            dets = det.detect(fr)
            r = trk.update(dets)
            self._det_overlay = (dets, r.get("out"))
            if r.get("out"):
                x, y = r["out"]
                return [{"cx": x, "cy": y, "conf": 1.0, "true": True,
                         "state": r.get("state")}]
            return []

        def _confirm():
            try:
                from farm.auto_confirm import AutoConfirmer
                conf = AutoConfirmer(dict(cfg), log=self._lie_log)
                r = conf.run(
                    get_frame=lambda: (cap.latest()[0] if cap is not None else None),
                    pointer=ptr, to_screen=self._lie_to_screen)
                self._lie_log(f"[lie] 结算确认 clicked={r.get('clicked')} "
                              f"reason={r.get('reason')}")
                return bool(r.get("clicked"))
            except Exception as e:                 # noqa: BLE001
                self._lie_log(f"[lie] 确认异常（忽略）: {e!r}")
                return False

        sm = ShapesStateMachine(cfg, log=self._lie_log)
        def _on_state(old_st, new_st):
            if new_st in ("PREPARE", "IDLE"):
                det.reset_roi()                     # 下一局重新锁 panel ROI
            if new_st in ("RECOVER", "IDLE"):
                trk.reset()                         # 清轨迹/速度/锁定
            if new_st == "TRACKING":
                self._lie_log(f"[lie] 视觉层: provider={det.provider_used} "
                              f"预热{det.warm_ms:.0f}ms 轨迹={trk.stats}")

        sm.bind(frame_fn=_frame, detect_fn=_detect, pointer=ptr,
                on_state=_on_state,
                trigger=TriggerDetector(cfg, log=self._lie_log),
                host_pause=self._lie_host_pause,
                host_resume=self._lie_host_resume,
                confirm_fn=_confirm)
        self._sm = sm
        self._sm_stop = threading.Event()
        self.lbl_lie.config(text=f"监控中（{sm.state}）")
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

    def _lie_to_screen(self, cx, cy):
        """确认弹窗坐标 -> 屏幕坐标（复用桥接 panel 映射），失败原样返回"""
        try:
            from farm.um_bridge import UmBridgeServer
            ub = UmBridgeServer({}, log=lambda m: None)
            tx, ty = ub.to_screen(cx, cy, 1920, 1080)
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
                disc = [d for d in self._devices if d["kind"] == "独显"]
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
                p = os.path.join(ROOT, "config", "farm.yaml")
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
        mon = getattr(self, "mon", None)
        if mon is None:
            return
        if mon.start():
            self._mon_tick()
            self.lbl_lie.config(text="监视中")

    def _mon_stop(self):
        mon = getattr(self, "mon", None)
        if mon is not None:
            mon.stop()

    def _mon_tick(self):
        mon = getattr(self, "mon", None)
        if mon is None:
            return
        # 标注叠加（只影响预览，不影响算法）
        try:
            ov = getattr(self, "_det_overlay", None)
            if ov is not None:
                dets, target = ov
                from ui.overlay import draw_boxes
                def _mk(frame, _d=dets, _t=target):
                    return draw_boxes(
                        frame, _d, _t,
                        show_boxes=bool(self.var_show_boxes.get()),
                        show_false=bool(self.var_show_false.get()))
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

    def _lie_probe(self):
        """只用一帧做检测并打印结果，不动鼠标"""
        cfg = self._lie_cfg()
        cfg["conf"] = float(self.var_lie_conf.get() or 0.35)
        from farm.minigame.shapes import LieEngine, pick_aim
        eng = LieEngine(cfg, log=self._lie_log)
        fr = self._lie_frame()
        if fr is None:
            self._lie_log("⚠ 没有采集帧")
            return
        dets = eng.model.detect(fr)
        ph = eng.phase.score(fr)
        if not dets:
            self._lie_log(f"本帧无目标（阶段分 {ph:.3f}）")
            return
        d = max(dets, key=lambda x: x["conf"])
        ax, ay = pick_aim(d, eng.aim_mode, eng.aim_offset)
        self._lie_log(f"目标 conf={d['conf']:.3f} 框=({d['x']},{d['y']},{d['w']},{d['h']}) "
                      f"瞄准点=({ax},{ay}) 阶段分={ph:.3f} 检出={len(dets)}")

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

