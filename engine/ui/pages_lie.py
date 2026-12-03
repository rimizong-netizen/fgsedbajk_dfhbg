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
        if self._lie_th is not None and self._lie_th.is_alive():
            self._lie_log("已在运行")
            return
        cfg = self._lie_cfg()
        cfg["conf"] = float(self.var_lie_conf.get() or 0.35)
        cfg["click_enabled"] = bool(self.var_lie_click.get())
        from farm.minigame.shapes import LieEngine
        eng = LieEngine(cfg, log=self._lie_log)
        if eng.model.sess is None:
            self._lie_log("⚠ 模型没加载成功，先在 config/farm.yaml 的 lie.model 配好路径")
            return
        ptr = self._lie_pointer()
        if ptr is None:
            self._lie_log("⚠ 拿不到 KMBOX（挂机没启动 / 盒子没连上）")
            return
        self._lie_engine = eng
        self._lie_stop_evt.clear()
        self._lie_t0 = time.monotonic()
        self._lie_frames = 0
        use_phase = bool(self.var_lie_phase.get())
        poll = max(10, int(cfg.get("poll_ms") or 40))

        def _loop():
            frame_err = 0
            while not self._lie_stop_evt.is_set():
                try:
                    fr = self._lie_frame()
                    if fr is None:
                        frame_err += 1
                        if frame_err in (30, 300):
                            self._lie_log(f"⚠ 连续 {frame_err} 次没有采集帧（采集没开？）")
                        time.sleep(poll / 1000.0)
                        continue
                    frame_err = 0
                    out = eng.step(fr, ptr, respect_phase=use_phase)
                    self._lie_frames += 1
                    if out.get("moved"):
                        try:
                            self._lie_auto_pause()
                        except Exception:          # noqa: BLE001
                            pass
                except Exception as e:             # noqa: BLE001
                    self._lie_log(f"循环异常: {e!r}")
                    time.sleep(0.2)
        self._lie_th = threading.Thread(target=_loop, name="lie-engine", daemon=True)
        self._lie_th.start()
        self.lbl_lie.config(text="运行中")
        self._lie_log("开始过测谎：模型=%s 置信度=%.2f 阶段闸=%s"
                      % (os.path.basename(eng.model.model_path), eng.model.conf, use_phase))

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
        self._lie_stop_evt.set()
        th = self._lie_th
        if th is not None:
            th.join(timeout=2.0)
        self._lie_th = None
        if getattr(self, "_lie_paused", False):
            holds = getattr(self, "_lie_holds", None)
            if holds is not None:
                try:
                    holds.resume("lie")
                except Exception:                  # noqa: BLE001
                    pass
            self._lie_paused = False
        try:
            ptr = self._lie_pointer()
            if ptr is not None:
                rel = getattr(ptr, "release_all", None)
                if rel is not None:
                    rel()
        except Exception:                          # noqa: BLE001
            pass
        self.lbl_lie.config(text="已停止")
        self._lie_log("已停止")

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
        eng = self._lie_engine
        if eng is None:
            return
        st = eng.stats
        el = max(1e-6, time.monotonic() - self._lie_t0)
        try:
            self.lbl_lie_stat.config(text=(
                f"帧 {st['frames']} ({self._lie_frames/el:.1f}/s)   命中 {st['hits']}"
                f"   移动 {st['moves']}   点击 {st['clicks']}"
                f"   阶段跳过 {st['phase_skip']}   错误 {st['errors']}"
                f"   最近目标 {getattr(eng, '_last_aim', None)}"))
        except Exception:                          # noqa: BLE001
            pass