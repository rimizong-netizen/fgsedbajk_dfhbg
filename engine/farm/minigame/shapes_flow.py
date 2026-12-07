"""测谎（真假图形）接管状态机：IDLE → PREPARE → TRACKING → CONFIRM → RECOVER

设计原则
  · 单线程 step() 推进：UI/工作线程只是"按节拍调 step()"，逻辑可在测试里同步驱动
  · 算力让渡：进入 PREPARE 立刻叫 host_pause（停键鼠 + 放键 + 挂起视觉线程）
  · 撞角延迟：PREPARE 不撞角；TRACKING 拿到第一帧有效目标才 home 一次
  · 硬超时兜底：从 PREPARE 起 max_takeover_sec（默认 45s），任何异常/超时 → RECOVER
  · RECOVER 一定：释放所有键 → 重置 tracker/缓存 → host_resume → 冷却 → IDLE
"""

import math
import time

DEFAULTS = {
    "idle_hz": 8,                  # IDLE 触发检测频率
    "trigger_threshold": 0.82,
    "trigger_hits": 2,
    "cooldown_s": 2.5,
    "prepare_timeout_sec": 8.0,
    "end_grace_ms": 2800,
    "end_grace_hard_ms": 9000,
    "confirm_timeout_ms": 2500,
    "max_takeover_sec": 45.0,
    "track_hz": 30,                # TRACKING 跟随帧率上限
    "min_conf": 0.35,              # 认作有效图形的最低置信度
    "aim_deadband_px": 3,
    "target_roi": [0, 0, 0, 0],   # 只接受落在这个区域内的目标（0 宽高=全屏）
    "wait_dialog_close": True,   # 说明弹窗还在时不要开始跟随
    "dialog_check_ms": 300,      # 复查弹窗是否还在的间隔
    "dialog_gone_ms": 600,       # 弹窗消失持续这么久才认为游戏开始
    "dialog_wait_max_s": 10.0,   # 弹窗一直不消失的上限
    "home_after_move_px": 15,  # 目标累计位移超过它（且 ROI 内）才撞角，避免为静态 UI 白拉鼠标
    "home_delay_ms": 250,      # 攒位移的最小观测时间
    "suppress_px": 35,         # 静态误检抑制半径（以上次 stuck 点为中心）
    "backoff_base_s": 10.0,    # 假阳性退避起始
    "backoff_max_s": 30.0,     # 退避封顶
    "backoff_factor": 2.0,     # 每多一次假阳性乘它
    "success_moves": 20,       # TRACKING 里输出这么多条 move 视为"有效跟随"，清零退避
    "stuck_ms": 3500,          # 目标几乎不动超过这么久 -> 判为假阳性（HUD/固定图标）
    "stuck_px": 6,             # 单帧位移阈值（像素）
    "min_conf_track": 0.10,    # 已在跟随中（渐隐/半透明）时的最低置信度（比 min_conf 更松）
    "stuck_span_px": 10,       # 窗口内最大活动跨度（包络），小于它才算"没动"""
}

IDLE, PREPARE, TRACKING, CONFIRM, RECOVER = (
    "IDLE", "PREPARE", "TRACKING", "CONFIRM", "RECOVER")


class ShapesStateMachine:
    """依赖全部外部注入，可无真机跑测试"""

    def __init__(self, cfg: dict | None = None, *, log=print,
                 now=time.monotonic, sleep=time.sleep):
        c = dict(DEFAULTS)
        c.update(cfg or {})
        self.cfg = c
        self.log = log
        self.now = now
        self.sleep = sleep

        self.idle_period = 1.0 / max(1.0, float(c.get("idle_hz") or 8))
        self.prepare_timeout = float(c.get("prepare_timeout_sec") or 8.0)
        self.end_grace = float(c.get("end_grace_ms") or 2800) / 1000.0
        self.end_grace_hard = float(c.get("end_grace_hard_ms") or 9000) / 1000.0
        self.confirm_timeout = float(c.get("confirm_timeout_ms") or 2500) / 1000.0
        self.hard_timeout = float(c.get("max_takeover_sec") or 45.0)
        self.track_period = 1.0 / max(1.0, float(c.get("track_hz") or 30))
        self.min_conf = float(c.get("min_conf") or 0.35)
        self.min_conf_track = float(c.get("min_conf_track") or 0.10)
        self.aim_deadband = int(c.get("aim_deadband_px") or 3)
        self.stuck_ms = float(c.get("stuck_ms") or 3500)
        self.stuck_px = int(c.get("stuck_px") or 6)
        self.stuck_span_px = float(c.get("stuck_span_px") or 10)
        self.wait_dialog = bool(c.get("wait_dialog_close", True))
        self.dialog_check = max(0.05, float(c.get("dialog_check_ms", 300) or 300) / 1000.0)
        self.dialog_gone = max(0.0, float(c.get("dialog_gone_ms", 600) or 0) / 1000.0)
        self.dialog_wait_max = float(c.get("dialog_wait_max_s", 10.0) or 10.0)
        self.home_after_move = max(0, int(c.get("home_after_move_px", 15) or 0))
        self.home_delay = max(0.0, float(c.get("home_delay_ms", 250) or 0)) / 1000.0
        self.suppress_px = int(c.get("suppress_px") or 35)
        self.backoff_base = float(c.get("backoff_base_s") or 10.0)
        self.backoff_max = float(c.get("backoff_max_s") or 30.0)
        self.backoff_factor = float(c.get("backoff_factor") or 2.0)
        self.success_moves = int(c.get("success_moves") or 20)
        self.target_roi = [int(v) for v in (list(c.get("target_roi") or [0, 0, 0, 0]) + [0, 0, 0, 0])[:4]]
        self.cooldown_s = float(c.get("cooldown_s") or 2.5)

        # 注入点
        self.frame_fn = None            # () -> frame | None
        self.detect_fn = None           # (frame) -> [{"cx","cy","conf","true"}] （已按 ROI 裁过）
        self.pointer = None             # InjectorPointer
        self.host_pause = None          # (reason) -> None  停键鼠+放键+挂起视觉
        self.host_resume = None         # (reason) -> None  恢复挂机
        self.confirm_fn = None          # () -> bool  结算确认（内部自带超时/复检）
        self.on_dialog_closed = None    # 说明弹窗消失瞬间的回调（重置外部追踪器）
        self._dialog_open_prev = False
        self._verified = False          # 本局是否已通过"真动验证"
        self._follow_logged = False     # 本局"有效跟随达标"日志只打一次
        self._win = []                  # [(t,x,y)] 活动窗口样本（判静止用）
        self.home_fn = None             # () -> bool  撞角归零（默认走 pointer.resync）
        self.trigger = None             # farm.minigame.trigger.TriggerDetector
        self.on_state = None            # (old, new) -> None  状态切换通知（UI/视觉层用）

        self.state = IDLE
        self.stats = {"trigger": 0, "tracked": 0, "moved": 0, "homes": 0,
                      "confirm_ok": 0, "recover": 0, "errors": 0,
                      "timeouts": 0}
        self.last_aim = None
        self.last_error = ""
        self._t_state = now()
        self._t_takeover = 0.0
        self._next_idle_tick = 0.0
        self._next_track_tick = 0.0
        self._last_seen = 0.0
        self._dialog_visible_until = 0.0   # 弹窗可见的判定缓存
        self._dialog_seen_at = 0.0         # 最近一次确认可见的时刻
        self._next_dialog_check = 0.0
        self._home_done = False
        self._pause_ok = False
        self._anchor = None        # 卡死判定的锚点 (x, y)
        self._anchor_t = 0.0       # 锚点建立时刻
        self._cum_move = 0.0       # 本局 TRACKING 累计真实位移（判"真动"）
        self._first_pos = None
        self._t_first = 0.0
        self._moves_n = 0          # TRACKING 里真正下发的 move 条数
        self._false_streak = 0     # 连续假阳性次数（退避用）
        self._suppress_pos = None  # 静态误检点
        self._suppress_until = 0.0
        self.stats.update({"false_exits": 0, "backoffs": 0, "suppress_hits": 0,
                           "homes_skipped": 0})

    # ------------------------------------------------------------ 装配
    def bind(self, *, frame_fn=None, detect_fn=None, pointer=None,
             on_dialog_closed=None,
             host_pause=None, host_resume=None, confirm_fn=None,
             home_fn=None, trigger=None, on_state=None):
        if frame_fn is not None:
            self.frame_fn = frame_fn
        if detect_fn is not None:
            self.detect_fn = detect_fn
        if pointer is not None:
            self.pointer = pointer
        if host_pause is not None:
            self.host_pause = host_pause
        if host_resume is not None:
            self.host_resume = host_resume
        if confirm_fn is not None:
            self.confirm_fn = confirm_fn
        if on_dialog_closed is not None:
            self.on_dialog_closed = on_dialog_closed
        if home_fn is not None:
            self.home_fn = home_fn
        if trigger is not None:
            self.trigger = trigger
        if on_state is not None:
            self.on_state = on_state
        return self

    # ------------------------------------------------------------ 状态迁移
    def _enter(self, state: str, why: str = "") -> None:
        if state == self.state and not why:
            return
        old, self.state, self._t_state = self.state, state, self.now()
        self.log(f"[lie] {old} -> {state}" + (f"（{why}）" if why else ""))
        try:
            if self.on_state is not None:
                self.on_state(old, state)
        except Exception as e:                      # noqa: BLE001
            self.stats["errors"] += 1
            self.log(f"[lie] ⚠ on_state 回调异常: {e!r}")

        if state == PREPARE:
            self._t_takeover = self.now()
            self._home_done = False
            self._cum_move = 0.0
            self._first_pos = None
            self._moves_n = 0
            self.last_aim = None
            self._pause_ok = False
            self.stats["trigger"] += 1
            self._do_pause("测谎接管：让渡算力")
        elif state == TRACKING:
            self._last_seen = self.now()
            self._next_track_tick = 0.0
            self._anchor = None
            self._anchor_t = 0.0
            self._first_pos = None          # 首帧锚点（净位移的基准）
            self._cum_move = 0.0
            self._dialog_visible_until = 0.0
            self._dialog_seen_at = 0.0
            self._next_dialog_check = 0.0
            self._dialog_logged = False
        elif state == CONFIRM:
            self._do_confirm()
        elif state == RECOVER:
            self._do_recover()
        elif state == IDLE:
            self._next_idle_tick = 0.0

    # ------------------------------------------------------------ 让渡 / 恢复
    def _do_pause(self, reason: str) -> None:
        try:
            if self.host_pause is not None:
                self.host_pause(reason)
                self._pause_ok = True
                self.log(f"[lie] 挂机已暂停（{reason}）：键鼠已释放、视觉线程已挂起")
        except Exception as e:                      # noqa: BLE001
            self.stats["errors"] += 1
            self.last_error = f"host_pause 失败: {e!r}"
            self.log(f"[lie] ⚠ {self.last_error}（继续，但挂机可能仍在跑）")

    def _do_recover(self) -> None:
        # 1) 按键全抬起（优先硬释放：连鼠标按下态/掩码一起清）
        try:
            p = self.pointer
            inj = getattr(p, "inj", None) if p is not None else None
            hard = getattr(inj, "hard_release_all", None)
            if callable(hard):
                r = hard()
                self.log(f"[lie] 收尾硬释放: 鼠标 {r.get('mouse_up')} 掩码 {r.get('mask')} "
                         f"键盘 {r.get('key_up')}")
            elif p is not None:
                fn = getattr(p, "release_all", None)
                if fn is not None:
                    fn()
        except Exception as e:                      # noqa: BLE001
            self.log(f"[lie] 收尾释放异常: {e!r}")
        # 2) 重置追踪缓存
        self.last_aim = None
        self._home_done = False
        if self.trigger is not None:
            try:
                self.trigger.cool_down()
            except Exception:                       # noqa: BLE001
                pass
        # 3) 恢复挂机
        try:
            if self.host_resume is not None:
                self.host_resume("测谎接管结束")
        except Exception as e:                      # noqa: BLE001
            self.stats["errors"] += 1
            self.last_error = f"host_resume 失败: {e!r}"
            self.log(f"[lie] ⚠ {self.last_error}")
        self.stats["recover"] += 1
        # 4) 冷却后回 IDLE（step 里处理）
        self._t_state = self.now()

    def _do_confirm(self) -> None:
        """结算确认：交给外部实现（auto_confirm），自带超时，失败也一定回 RECOVER"""
        ok = False
        self.log("[lie] 结算确认开始（匹配成功弹窗 -> ESC 消除）")
        try:
            if self.confirm_fn is not None:
                ok = bool(self.confirm_fn())
        except Exception as e:                      # noqa: BLE001
            self.stats["errors"] += 1
            self.last_error = f"confirm 失败: {e!r}"
            self.log(f"[lie] ⚠ {self.last_error}")
        self.log(f"[lie] 结算确认结果: {'已消除弹窗' if ok else '未命中/未消除'}")
        if ok:
            self.stats["confirm_ok"] += 1
            self._on_success()                  # 弹窗确认成功：清退避/抑制
        self._enter(RECOVER, "confirm 完成" if ok else "confirm 超时/跳过")

    # ------------------------------------------------------------ 主步进
    def step(self) -> str:
        """推进一次；返回当前状态。异常一律转 RECOVER。"""
        try:
            return self._step_inner()
        except Exception as e:                      # noqa: BLE001
            self.stats["errors"] += 1
            self.last_error = f"step 异常: {e!r}"
            self.log(f"[lie] ⚠ {self.last_error} -> 强制 RECOVER")
            if self.state != RECOVER:
                self._enter(RECOVER, "异常兜底")
            return self.state

    def _frame(self):
        try:
            return self.frame_fn() if self.frame_fn is not None else None
        except Exception as e:                      # noqa: BLE001
            self.stats["errors"] += 1
            self.last_error = f"取帧失败: {e!r}"
            return None

    def _detect(self, frame):
        if self.detect_fn is None:
            return []
        return list(self.detect_fn(frame) or [])

    def _pick(self, dets):
        """挑一个有效真图形（置信度最高，且落在 target_roi 内）"""
        best = None
        rx, ry, rw, rh = self.target_roi
        now = self.now()
        for d in dets:
            if d.get("true") is False:
                continue
            kind = d.get("kind")
            if kind in ("false_shape", "unknown", "game_panel"):
                continue                     # 只跟随被判定为真的图形
            _min_conf = (self.min_conf_track
                         if (self.state == TRACKING and getattr(self, "_home_done", False))
                         else self.min_conf)
            if float(d.get("conf") or 0) < _min_conf:
                continue
            if (self._suppress_pos is not None and now < self._suppress_until):
                sx, sy = self._suppress_pos
                if (abs(float(d.get("cx") or 0) - sx) <= self.suppress_px
                        and abs(float(d.get("cy") or 0) - sy) <= self.suppress_px):
                    self.stats["suppress_hits"] = int(self.stats.get("suppress_hits", 0)) + 1
                    continue                       # 已知静态误检点，忽略
            if rw > 0 and rh > 0:                    # ROI 外的一律当假阳性
                cx, cy = float(d.get("cx") or 0), float(d.get("cy") or 0)
                if not (rx <= cx < rx + rw and ry <= cy < ry + rh):
                    self.stats.setdefault("roi_reject", 0)
                    self.stats["roi_reject"] = int(self.stats.get("roi_reject", 0)) + 1
                    continue
            if best is None or float(d["conf"]) > float(best["conf"]):
                best = d
        return best

    def _step_inner(self) -> str:
        now = self.now()

        # ---- 全局硬超时（从 PREPARE 起算）----
        if self.state in (PREPARE, TRACKING, CONFIRM):
            if self.hard_timeout > 0 and (now - self._t_takeover) > self.hard_timeout:
                self.stats["timeouts"] += 1
                self.log(f"[lie] ⚠ 全局硬超时 {self.hard_timeout:.0f}s -> RECOVER")
                self._enter(RECOVER, "hard-timeout")
                return self.state

        # ---------------- IDLE：低频触发检测 ----------------
        if self.state == IDLE:
            if self.trigger is None:
                return self.state
            if now < self._next_idle_tick:
                return self.state
            self._next_idle_tick = now + self.idle_period
            fr = self._frame()
            if fr is not None and self.trigger.update(fr):
                self._enter(PREPARE, f"触发命中 {self.trigger.last_score:.3f}"
                                     f"×{self.trigger.want_hits}")
            return self.state

        # ---------------- PREPARE：全速等真图形出现 ----------------
        if self.state == PREPARE:
            fr = self._frame()
            hit = self._pick(self._detect(fr)) if fr is not None else None
            if hit is not None:
                self._enter(TRACKING, f"首次检出 ({hit.get('cx')},{hit.get('cy')})")
                return self.state
            if (now - self._t_state) > self.prepare_timeout:
                self.stats["timeouts"] += 1
                self.log(f"[lie] PREPARE {self.prepare_timeout:.0f}s 未见真图形"
                         f"（误触发/小游戏已跳过）-> CONFIRM")
                self._enter(CONFIRM, "prepare-timeout")
            return self.state

        # ---------------- TRACKING：先验证"真动"再撞角，然后跟随 ----------------
        if self.state == TRACKING:
            # 不做 rate 门控（track_hz 只作为上限保护）：有帧就处理，没帧极短休眠
            fr = self._frame()
            if fr is None:
                self.sleep(0.002)                     # 2ms 兜底，防止空转占满 CPU
                return self.state

            # ---- 弹窗闸：说明弹窗还在，就别跟着样例图/背景石头跑 ----
            _dlg_open = bool(self.wait_dialog and self._dialog_still_open(fr, now))
            if self._dialog_open_prev and not _dlg_open:
                # 弹窗刚消失：清掉弹窗期间被污染的追踪状态
                self._first_pos = None
                self._anchor, self._anchor_t = None, 0.0
                self._win.clear()
                self._home_done = False
                self._verified = False
                self.log("[lie] 说明弹窗已消失 -> 重置追踪，开始寻找真图形")
                try:
                    if callable(self.on_dialog_closed):
                        self.on_dialog_closed()
                except Exception as e:             # noqa: BLE001
                    self.log(f"[lie] 弹窗消失回调异常: {e!r}")
            self._dialog_open_prev = _dlg_open
            if _dlg_open:
                self._last_seen = now                 # 别触发 end_grace
                waited = now - self._t_takeover
                if waited > self.dialog_wait_max:
                    self.log(f"[lie] 说明弹窗 {waited:.1f}s 仍未消失 -> 判异常收尾")
                    self._on_false_positive(None, "dialog-stuck")
                return self.state

            dets = self._detect(fr)
            hit = self._pick(dets)
            if hit is None:
                gap = now - self._last_seen
                if gap * 1000.0 >= self.end_grace * 1000.0:
                    # ★ 二次确认：测谎标题还在屏上 -> 小游戏没结束，继续等目标重现
                    title_on = False
                    try:
                        trg = self.trigger
                        if trg is not None:
                            _sc, _nm = trg.score(fr)
                            _lim = float(getattr(trg, "last_limit", 0.0) or 0.0) \
                                or float(getattr(trg, "threshold", 0.84))
                            title_on = _sc >= _lim
                    except Exception:              # noqa: BLE001
                        title_on = False
                    if title_on and gap < self.end_grace_hard:
                        if not getattr(self, "_endgrace_wait_logged", False):
                            self._endgrace_wait_logged = True
                            self.log(f"[lie] 无图形 {gap*1000:.0f}ms，但测谎标题仍在屏上 "
                                     f"-> 继续 TRACKING（硬上限 {self.end_grace_hard:.0f}s）")
                        return self.state
                    if title_on:
                        self.log(f"[lie] 无图形 {gap*1000:.0f}ms 且标题仍在，但已达硬上限 "
                                 f"{self.end_grace_hard:.0f}s -> 收尾")
                    else:
                        self.log(f"[lie] 连续 {gap*1000:.0f}ms 无图形（标题已消失）-> CONFIRM")
                    self._on_success()          # 正常走完一局：清退避/抑制
                    self._enter(CONFIRM, "end-grace")
                return self.state

            self._last_seen = now
            self._endgrace_wait_logged = False        # 目标重现 -> 允许再次提示
            ax, ay = int(hit["cx"]), int(hit["cy"])

            # ---- ① 真动验证：净位移(首帧锚点) + 窗口活动跨度，双条件 ----
            # 已经验证过（撞角完成）就不再回退，避免"折返绕回原点"被当成没动
            if self._home_done:
                self._verified = True
            if self._first_pos is None and not self._home_done:
                self._first_pos, self._t_first = (ax, ay), now
                self._cum_move = 0.0
                self._win.clear()
                self.stats["homes_skipped"] = int(self.stats.get("homes_skipped", 0)) + 1
            if self._first_pos is not None:
                ox, oy = self._first_pos
                self._cum_move = float(math.hypot(ax - ox, ay - oy))
            # 窗口样本（判"到底动没动"看包络，不看首尾直线）
            self._win.append((now, ax, ay))
            if len(self._win) > 400:
                del self._win[:200]
            span = 0.0
            if self._win:
                xs = [p[1] for p in self._win]
                ys = [p[2] for p in self._win]
                span = float(math.hypot(max(xs) - min(xs), max(ys) - min(ys)))
            verified = self._home_done or (
                self._cum_move >= self.home_after_move
                and (now - self._t_first) >= self.home_delay)
            if not verified:
                # 还没证明"真动"：不撞角、不下发；用"包络跨度 + 时长"兜底判静态
                if self._anchor is None:
                    self._anchor, self._anchor_t = (ax, ay), now
                elif (now - self._anchor_t) * 1000.0 >= self.stuck_ms:
                    if span >= self.stuck_span_px:
                        # 一直在动，只是没走出首帧锚点半径 -> 刷新锚点，继续等
                        self._anchor, self._anchor_t = (ax, ay), now
                        self.log(f"[lie] 目标仍在活动（跨度 {span:.0f}px，净位移 "
                                 f"{self._cum_move:.0f}px）-> 刷新静止计时")
                    else:
                        self.log(f"[lie] 目标 ({ax},{ay}) 跨度仅 {span:.0f}px / 净位移 "
                                 f"{self._cum_move:.0f}px 且 {self.stuck_ms:.0f}ms 未动 "
                                 f"-> 静态假阳性，直接 RECOVER")
                        self._on_false_positive((ax, ay), "stuck-before-home")
                return self.state

            # ---- ② 通过验证：撞角一次（真正接管鼠标）----
            if not self._home_done:
                self._home_done = True
                ok = False
                try:
                    fn = self.home_fn or getattr(self.pointer, "resync", None)
                    ok = bool(fn()) if fn is not None else False
                except Exception as e:              # noqa: BLE001
                    self.log(f"[lie] home_cursor 异常: {e!r}")
                self.stats["homes"] += 1
                self.log(f"[lie] 真动已验证（净位移 {self._cum_move:.0f}px）-> 撞角: "
                         f"{'OK' if ok else '失败(继续跟随)'}")
                # ★ 撞角完成后重置静止判定窗口：撞角耗时不算进 before-home 未动时长
                self._verified = True
                self._first_pos = None
                self._anchor, self._anchor_t = None, 0.0
                self._win.clear()

            # ---- ③ 卡死判定（撞角之后，同样看窗口包络，不只看首尾）----
            if self._anchor is None:
                self._anchor, self._anchor_t = (ax, ay), now
            else:
                moved = abs(ax - self._anchor[0]) + abs(ay - self._anchor[1])
                if moved > self.stuck_px:
                    self._anchor, self._anchor_t = (ax, ay), now
                elif self.stuck_ms > 0 and (now - self._anchor_t) * 1000.0 >= self.stuck_ms:
                    if span >= self.stuck_span_px:
                        self._anchor, self._anchor_t = (ax, ay), now
                    else:
                        self.log(f"[lie] 目标卡在 ({ax},{ay}) 跨度 {span:.0f}px "
                                 f"{(now - self._anchor_t)*1000:.0f}ms 没动 -> 判为假阳性")
                        self._on_false_positive((ax, ay), "stuck-target")
                        return self.state

            # ---- ④ 跟随（死区）----
            last = self.last_aim
            if last is not None and abs(last[0] - ax) <= self.aim_deadband \
                    and abs(last[1] - ay) <= self.aim_deadband:
                return self.state
            self.last_aim = (ax, ay)
            try:
                p = self.pointer
                fn = getattr(p, "absolute_frame", None)
                if fn is not None:
                    fn(ax, ay)
                    self.stats["moved"] += 1
                    self.stats["tracked"] += 1
                    self._moves_n += 1
                    if self._moves_n >= self.success_moves:      # 有效跟随 -> 清零退避
                        self._on_success()
                        self._moves_n = 0                        # ★ 清零，避免每 move 重复触发
            except Exception as e:                  # noqa: BLE001
                self.stats["errors"] += 1
                self.last_error = f"absolute_frame 失败: {e!r}"
                self.log(f"[lie] ⚠ {self.last_error}")
            return self.state

        # ---------------- CONFIRM 由 _do_confirm 同步完成，这里只兜底 ----------------
        if self.state == CONFIRM:
            self._enter(RECOVER, "confirm-state-guard")
            return self.state

        # ---------------- RECOVER：冷却结束回 IDLE ----------------
        if self.state == RECOVER:
            if (now - self._t_state) >= self.cooldown_s:
                self._enter(IDLE, "冷却结束")
            return self.state

        return self.state

    def force_recover(self, why: str = "external-stop") -> None:
        """外部要求停止：任何状态都安全收尾（放键 -> 恢复挂机 -> 冷却 -> IDLE）"""
        if self.state != RECOVER:
            self._enter(RECOVER, why)
        else:
            self._do_recover()

    # ------------------------------------------------------------ 弹窗闸
    def _dialog_still_open(self, frame, now: float) -> bool:
        """触发模板还命中 = 说明弹窗还在屏上（按 dialog_check 间隔复查，控成本）"""
        if now >= self._next_dialog_check:
            self._next_dialog_check = now + self.dialog_check
            vis = False
            trg = self.trigger
            if trg is not None:
                try:
                    s, _nm = trg.score(frame)
                    lim = float(getattr(trg, "last_limit", 0.0) or 0.0) \
                        or float(getattr(trg, "threshold", 0.84))
                    vis = s >= lim
                except Exception:                  # noqa: BLE001
                    vis = False
            if vis:
                self._dialog_visible_until = now + self.dialog_check * 1.5
                self._dialog_seen_at = now
            else:
                # 消失要持续 dialog_gone_ms 才认定"游戏开始"
                if self._dialog_seen_at and (now - self._dialog_seen_at) < self.dialog_gone:
                    vis = True
        else:
            vis = now < self._dialog_visible_until
        if vis and not getattr(self, "_dialog_logged", False):
            self._dialog_logged = True
            self.log("[lie] 说明弹窗仍在屏上 -> 等待游戏开始（不跟随样例图/背景）")
        elif not vis and getattr(self, "_dialog_logged", False):
            self._dialog_logged = False
            self.log("[lie] 说明弹窗已消失 -> 开始寻找真图形")
        return vis

    # ------------------------------------------------------------ 假阳性 / 成功
    def _on_false_positive(self, pos=None, why: str = "false-positive") -> None:
        """假阳性退出：不进 CONFIRM，直接 RECOVER + 指数退避 + 记住静态点做抑制"""
        self._false_streak += 1
        self.stats["false_exits"] = int(self.stats.get("false_exits", 0)) + 1
        cool = min(self.backoff_max,
                   self.backoff_base * (self.backoff_factor ** (self._false_streak - 1)))
        self.cooldown_s = max(self.cooldown_s, cool)
        if pos is not None:
            self._suppress_pos = (float(pos[0]), float(pos[1]))
            self._suppress_until = self.now() + cool
        self.stats["backoffs"] = int(self.stats.get("backoffs", 0)) + 1
        self.log(f"[lie] 假阳性 #{self._false_streak}（{why}）-> 跳过 CONFIRM，"
                 f"退避 {cool:.0f}s" + (f"，抑制点 ({pos[0]},{pos[1]}) ±{self.suppress_px}px"
                                       if pos else ""))
        self._enter(RECOVER, why)

    def _on_success(self) -> None:
        """有效跟随达标 / 正常收尾 -> 退避与抑制清零（本局只打一条提示）"""
        n = int(getattr(self, "_moves_n", 0))
        if not getattr(self, "_follow_logged", False):
            self._follow_logged = True
            try:
                self.log(f"[lie] 有效跟随 {n} 条（清零退避；是否通过看结算弹窗）")
            except Exception:                      # noqa: BLE001
                pass
        self._false_streak = 0
        self._suppress_pos = None
        self._suppress_until = 0.0
        self.cooldown_s = float(self.cfg.get("cooldown_s") or 2.5)

    # ------------------------------------------------------------ 线程封装
    def run(self, should_stop=None) -> None:
        """工作线程入口：按状态自适应节拍调 step()"""
        while not (should_stop and should_stop()):
            st = self.state
            if st == IDLE:
                self.sleep(self.idle_period)
            elif st == TRACKING:
                # 节拍由 _frame() 里的 cap.wait_new() 阻塞驱动，这里不再 sleep，
                # 否则 "固定 sleep + 等新帧 + 推理" 叠加，等于把帧率砍半。
                pass
            elif st in (PREPARE, CONFIRM):
                self.sleep(0.01)
            else:
                self.sleep(0.02)
            self.step()