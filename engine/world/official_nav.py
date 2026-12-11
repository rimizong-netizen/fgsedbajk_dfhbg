# -*- coding: utf-8 -*-
"""G3-3: 官方图执行器（按动作边跑，不依赖手绘 route 的 steps）

设计（对应《04》第 5.4/5.5 的执行层语义）：
  · 计划 = Router.find_path(当前平台, 目标平台) -> 动作边序列
  · 每条边自带"触发条件"：下跳用 trigger_x_range、跳跃用 canvas_takeoff_x、爬梯用梯子 x、
    自然下落用边缘 x —— 执行器只要"走到窗口里再出手"，不再要求"精确落在某一点"
  · 每步校验：动作后平台 id 是否变成 to；失败记 penalty（同一平台对失败 3 次 -> 该边加罚重规划）
  · 站到未知平台（不在计划里）-> 直接用当前位置重规划

坐标：一律 canvas 像素（= 官方小地图 250x99 的像素）。prim 需要 Primitives 风格接口：
  walk_start(dirn) / walk_stop() / jump_move(dirn, air_ms) / down_jump(down_ms, jump_ms)
  / climb_start(dirn) / climb_stop() / key_tap(name, ms)
"""
from __future__ import annotations

from world.navcore import Router, nearest_platform, prepare_canvas

WALK_TOL = 1.6          # canvas px：走到"够近"就停
TRIG_TOL = 0.8          # canvas px：窗口中心容差（窗口本身更宽，这里留余量）
ACTION_WAIT = 0.55      # s：出手后等落地/翻面的时间
CLIMB_WAIT = 4.0        # s：爬梯最长等待（爬一段梯子要几秒）
FAIL_LIMIT = 2          # 同一 (from,to,action) 失败次数 -> 加罚重规划（不再死磕）
PENALTY = 8.0           # 加罚代价
PID_CONFIRM = 3         # 平台归属需连续 N 帧一致
REPLAN_MIN_S = 1.2      # 重规划节流
ACT_MIN_S = 0.9         # 跳跃/下跳最小间隔
CL_STALL = 0.8          # 爬梯无进展判定(更短, 快速松手)


class OfficialNav:
    def __init__(self, graph: dict, edges: dict, prim, canvas=(250.0, 99.0),
                 log=print):
        self.graph = prepare_canvas(graph, canvas[0], canvas[1])
        self.edges = edges
        self.prim = prim
        self.router = Router(graph, edges, penalty_fn=self._penalty_of)
        self.log = log
        self.plan = []
        self.i = 0
        self.goal_pid = None
        self.state = "IDLE"
        self.t_state = 0.0
        self.fails = {}
        self.penalty = {}
        self.hold_dirn = None
        self.stats = {"replan": 0, "fail": 0, "arrived": 0}

    # ---------------- 惩罚钩子 ----------------
    def _key(self, e) -> tuple:
        return (int(e["from"]), int(e["to"]), str(e.get("action")))

    def _penalty_of(self, e) -> float:
        return self.penalty.get(self._key(e), 0.0)

    # ---------------- 对外 ----------------
    def set_goal(self, x: float, y: float) -> bool:
        r = nearest_platform(self.graph, x, y)
        if not r:
            return False
        self.goal_pid = r[0]
        self.plan = []
        self.i = 0
        self.state = "REPLAN"
        return True

    def set_goal_pid(self, pid: int) -> None:
        self.goal_pid = int(pid)
        self.plan = []
        self.i = 0
        self.state = "REPLAN"

    def stop(self) -> None:
        self._stop_walk()
        try:
            self.prim.climb_stop()
        except Exception:                              # noqa: BLE001
            pass
        self.state = "IDLE"
        self.plan = []
        self.i = 0

    @property
    def current_edge(self):
        if 0 <= self.i < len(self.plan):
            return self.plan[self.i][0]
        return None

    def status(self) -> str:
        e = self.current_edge
        if e is None:
            return f"{self.state} (无计划)"
        return (f"{self.state} {self.i + 1}/{len(self.plan)} "
                f"{e.get('action')} p{e['from']}->p{e['to']}")

    # ---------------- 主循环 ----------------
    def tick(self, now: float, x: float, y: float, pid, allow_move: bool = True) -> str:
        try:
            x = float(x)
            y = float(y)
        except (TypeError, ValueError):
            return self.status()
        self._now = float(now)
        self._last_y = float(y)
        pid = self.confirm_pid(pid, now)
        if self.goal_pid is None:
            return "IDLE"
        if self.state == "IDLE":
            self.state = "REPLAN"
        if self.state == "REPLAN":
            self._do_replan(x, y, pid)
        if not self.plan:
            return self.state
        e = self.current_edge
        if e is None:
            self._stop_walk()
            self.state = "DONE"
            self.stats["arrived"] += 1
            return self.state

        # 已经在 to 上 -> 这一步算完成（WALK 伪边例外：它就是"留在本平台走动"）
        if (str(e.get("action")) != "WALK" and pid is not None
                and int(pid) == int(e["to"])):
            self._advance()
            return self.tick(now, x, y, pid)

        # 若站到了计划外的平台（被怪推/掉层）-> 重规划
        if pid is not None and int(pid) != int(e["from"]) and self.state != "ACT":
            self._do_replan(x, y, pid)
            if not self.plan:
                return self.state
            e = self.current_edge
            if e is None:
                return self.state

        # 传送门禁区：只有"要按上键"的爬梯才需要先走开（跳跃/下跳不会触发传送）
        if str(e.get("action", "")).startswith("CLIMB"):
            _z = self._portal_near(x, y)
            if _z is not None:
                dxp = x - _z[0]
                self._walk("right" if dxp >= 0 else "left", now)
                return self.status()

        if self.state == "ACT":
            act = str(e.get("action"))
            ok = (pid is not None and int(pid) == int(e["to"]))
            if act.startswith("CLIMB"):
                # 兜底（正常走不到这里，CLIMB 已由 _climb_step 处理）
                if ok:
                    self._climb_release()
                    self._after_action(e, True)
                    return self.status()
                _tgt_y = self._plat_cy(e["to"])
                _tgt_y = None if _tgt_y is None else float(_tgt_y)
                _moving = (self._act_y0 is not None and _tgt_y is not None
                           and abs(y - _tgt_y) < abs(self._act_y0 - _tgt_y) - 0.3)
                if now - self.t_state >= CLIMB_WAIT:
                    self._climb_release()
                    self._after_action(e, False)
                return self.status()
            if now - self.t_state >= self._act_wait(e):
                self._after_action(e, ok)
            return self.status()

        # ---- 爬梯单独走技能流程 ----
        if str(e.get("action", "")).startswith("CLIMB"):
            if not allow_move:
                self._stop_walk()
                self._climb_release()
                return self.status()
            return self._climb_step(now, e, x, y, pid)

        # 不能走（停步打/转身锁/门禁）：松方向键，保持计划
        if not allow_move:
            self._stop_walk()
            return self.status()

        # WALK：朝这条边的目标点走（平台内移动，走到即完成）
        tx = self._trigger_x(e)
        dirn = self._dir_of(tx, x)
        if dirn is None:
            self._stop_walk()
            if str(e.get("action")) == "WALK":
                self._advance()
                return self.status()
            if not self._act_allowed(now, e):
                return self.status()
            self._last_act_t = float(now)
            self._begin_action(now, e)
            return self.status()
        self._walk(dirn, now)
        return self.status()

    # ---------------- 内部 ----------------
    def confirm_pid(self, pid, now):
        """平台归属滞回：连续 PID_CONFIRM 帧一致才认，否则返回上一次确认值。"""
        if pid is None:
            return getattr(self, "_pid_last", None)
        if pid == getattr(self, "_pid_cand", None):
            self._pid_n = int(getattr(self, "_pid_n", 0)) + 1
        else:
            self._pid_cand = pid
            self._pid_n = 1
        if self._pid_n >= PID_CONFIRM or getattr(self, "_pid_last", None) is None:
            self._pid_last = pid
        return getattr(self, "_pid_last", None)

    def _do_replan(self, x, y, pid) -> None:
        if float(getattr(self, "_last_replan_t", -99.0)) + REPLAN_MIN_S > float(getattr(self, "_now", 0.0)):
            return
        self._last_replan_t = float(getattr(self, "_now", 0.0))
        start = pid if pid is not None else nearest_platform(self.graph, x, y)[0]
        path = self.router.find_path(int(start), int(self.goal_pid))
        self.stats["replan"] += 1
        if path is None:
            self.log(f"[onav] 无路: p{start} -> p{self.goal_pid}")
            self.state = "NOPATH"
            self.plan = []
            return
        self.plan = path
        self.i = 0
        self.state = "WALK"
        if path:
            self.log(f"[onav] 计划 {len(path)} 步: {Router.describe_path(path)[:200]}")

    def _advance(self) -> None:
        self.i += 1
        self.state = "WALK" if self.i < len(self.plan) else "DONE"
        if self.state == "DONE":
            self._stop_walk()
            self.stats["arrived"] += 1

    def _after_action(self, e, ok: bool) -> None:
        k = self._key(e)
        if ok:
            self.fails.pop(k, None)
            self._advance()
            return
        self.stats["fail"] += 1
        n = self.fails.get(k, 0) + 1
        self.fails[k] = n
        self.log(f"[onav] 失败 {k} 第 {n} 次")
        if n >= FAIL_LIMIT:
            self.penalty[k] = self.penalty.get(k, 0.0) + PENALTY
            self.fails.pop(k, None)
            self.state = "REPLAN"
        else:
            self.state = "WALK"

    def _trigger_x(self, e) -> float:
        act = e.get("action")
        if act == "DOWN_JUMP":
            rr = e.get("canvas_trigger_x_range")
            if rr:
                return (float(rr[0]) + float(rr[1])) / 2.0
            return float(e.get("canvas_trigger_x") or e.get("trigger_x") or 0.0)
        if act in ("JUMP_LEFT", "JUMP_RIGHT"):
            return float(e.get("canvas_takeoff_x") or 0.0)
        if act in ("CLIMB_UP", "CLIMB_DOWN"):
            v = e.get("canvas_trigger_x")
            if v is not None:
                return float(v)
            return float(self._canvas_of_world(float(e.get("trigger_x") or 0.0)))
        if act == "WALK":
            return float(e.get("to_x") or 0.0)
        return float(e.get("canvas_trigger_x") or 0.0)

    def _canvas_of_world(self, wx: float) -> float:
        mm = self.graph.get("miniMap") or {}
        ww = float(mm.get("width") or 1.0)
        ccx = float(mm.get("centerX") or 0.0)
        cw = float(self.graph.get("_canvas_w") or 250.0)
        return (wx + ccx) * cw / ww

    def _dir_of(self, tx: float, x: float):
        d = tx - x
        if abs(d) <= TRIG_TOL:
            return None
        return "right" if d > 0 else "left"

    REPRESS_S = 0.12          # s：方向键重按周期（不重按角色会停在半路）

    def _walk(self, dirn: str, now: float | None = None) -> None:
        now = 0.0 if now is None else float(now)
        if self.hold_dirn != dirn:
            self._stop_walk()
            try:
                self.prim.walk_start(dirn)
                self.hold_dirn = dirn
                self._walk_t = now
            except Exception:                          # noqa: BLE001
                pass
            return
        if now - getattr(self, "_walk_t", 0.0) >= self.REPRESS_S:
            self._walk_t = now
            try:
                if hasattr(self.prim, "walk_repress"):
                    self.prim.walk_repress(dirn)
                else:
                    self.prim.walk_start(dirn)
            except Exception:                          # noqa: BLE001
                pass

    def _stop_walk(self) -> None:
        if self.hold_dirn is None:
            return
        try:
            self.prim.walk_stop()
        except Exception:                              # noqa: BLE001
            pass
        self.hold_dirn = None

    def _act_wait(self, e) -> float:
        return CLIMB_WAIT if str(e.get("action", "")).startswith("CLIMB") else ACTION_WAIT

    # ---------------- 爬梯技能 ----------------
    CL_ALIGN_TOL = 1.0        # canvas px
    CL_REPRESS = 0.25         # s：按住方向的重按周期
    CL_STALL = 0.8            # s：无进展多久算卡住（更短，快速放弃）
    CL_MAX_MOUNT = 2          # 最多重抓次数（卡住就放弃，不再死磕）
    CL_TIMEOUT = 8.0          # s：单次爬梯总超时

    def _climb_step(self, now: float, e, x: float, y: float, pid):
        act = str(e.get("action"))
        dirn = "up" if act.endswith("UP") else "down"
        try:
            x = float(x)
            y = float(y)
        except (TypeError, ValueError):
            return self.status()
        lx = self._trigger_x(e)
        lx = 0.0 if lx is None else float(lx)
        tgt_y = self._plat_cy(e["to"])
        tgt_y = None if tgt_y is None else float(tgt_y)

        # 到达：松手 + 推进
        if pid is not None and int(pid) == int(e["to"]):
            self._climb_release()
            self._stop_walk()
            self._cl_reset()
            self._advance()
            return self.status()

        st = getattr(self, "_cl_phase", None)
        if st is None:
            self._cl_phase = "ALIGN"
            self._cl_t = now
            self._cl_y0 = y
            self._cl_mounts = 0
            st = "ALIGN"

        if now - getattr(self, "_cl_t0", now) > self.CL_TIMEOUT:
            self._climb_release()
            self._stop_walk()
            self._cl_reset()
            self._after_action(e, False)
            return self.status()
        if not hasattr(self, "_cl_t0"):
            self._cl_t0 = now
            self._cl_t0 = now

        # 阶段 ALIGN
        if st == "ALIGN":
            d = lx - x
            if abs(d) <= self.CL_ALIGN_TOL:
                self._stop_walk()
                self._cl_mount(now, dirn)
                self._cl_phase = "CLIMB"
                self._cl_y0 = y
                self._cl_t = now
                return self.status()
            self._walk("right" if d > 0 else "left", now)
            return self.status()

        # 阶段 CLIMB：按住 + 进展判断
        if now - getattr(self, "_cl_repress_t", 0.0) >= self.CL_REPRESS:
            self._cl_repress_t = now
            try:
                self.prim.climb_start(dirn)
            except Exception:                          # noqa: BLE001
                pass
        progressed = (tgt_y is not None and self._cl_y0 is not None
                      and abs(y - tgt_y) < abs(self._cl_y0 - tgt_y) - 0.4)
        if progressed:
            self._cl_y0 = y
            self._cl_t = now
        elif now - self._cl_t >= self.CL_STALL:
            self._cl_mounts = int(getattr(self, "_cl_mounts", 0)) + 1
            if self._cl_mounts > self.CL_MAX_MOUNT:
                self._climb_release()
                self._stop_walk()
                self._cl_reset()
                self._after_action(e, False)
                return self.status()
            self._cl_mount(now, dirn)
            self._cl_y0 = y
            self._cl_t = now
        return self.status()

    def _cl_mount(self, now: float, dirn: str) -> None:
        """跳起抓梯（绳底悬空时必需），再按住方向。"""
        self._stop_walk()
        try:
            if hasattr(self.prim, "climb_mount"):
                self.prim.climb_mount(dirn, air_ms=200.0)
            else:
                self.prim.climb_start(dirn)
        except Exception:                              # noqa: BLE001
            pass
        self._cl_repress_t = now

    def _cl_reset(self) -> None:
        self._cl_phase = None
        self._cl_t0 = None
        self._cl_y0 = None
        self._cl_mounts = 0

    def _plat_cy(self, pid):
        from world.navcore import nearest_platform  # noqa: F401
        for p in self.graph.get("platforms") or []:
            if int(p["id"]) == int(pid):
                return float(p.get("cy") or 0.0)
        return None

    PORTAL_DX = 26.0
    PORTAL_DY = 18.0

    def _portal_near(self, x: float, y: float):
        from world.edges import portal_zones
        if getattr(self, "_zones", None) is None:
            try:
                self._zones = portal_zones(self.graph)
            except Exception:                          # noqa: BLE001
                self._zones = []
        for zx, zy in self._zones:
            if abs(x - zx) <= self.PORTAL_DX and abs(y - zy) <= self.PORTAL_DY:
                return (zx, zy)
        return None

    def _act_allowed(self, now: float, e) -> bool:
        if str(e.get("action", "")).startswith("CLIMB"):
            return True
        return (now - float(getattr(self, "_last_act_t", -99.0))) >= ACT_MIN_S

    def _climb_release(self) -> None:
        try:
            self.prim.climb_stop()
        except Exception:                              # noqa: BLE001
            pass

    def _begin_action(self, now: float, e) -> None:
        act = e.get("action")
        self.state = "ACT"
        self.t_state = now
        self._act_y0 = getattr(self, "_last_y", None)
        try:
            if act == "DOWN_JUMP":
                self.prim.down_jump()
            elif act in ("JUMP_LEFT", "JUMP_RIGHT"):
                # 同一对平台重试时逐步放大留空时间（真实落点对物理更敏感）
                _n = int(self.fails.get(self._key(e), 0))
                air = float(e.get("air_time") or 0.36) * 1000.0 * (1.0 + 0.06 * _n)
                if not hasattr(self.prim, "jump_move"):
                    self.prim.jump()
                else:
                    self.prim.jump_move("right" if act == "JUMP_RIGHT" else "left",
                                        air_ms=air)
            elif act == "CLIMB_UP":
                _gap = float(e.get("ladder_bottom_gap") or 0.0)
                if abs(_gap) > 20.0 and hasattr(self.prim, "climb_mount"):
                    # 绳底悬空 -> 跳起抓梯（真实客户端绳索就是这样）
                    self.prim.climb_mount("up", air_ms=180.0)
                else:
                    self.prim.climb_start("up")
            elif act == "CLIMB_DOWN":
                _gap = float(e.get("ladder_bottom_gap") or 0.0)
                if abs(_gap) > 20.0 and hasattr(self.prim, "climb_mount"):
                    self.prim.climb_mount("down", air_ms=180.0)
                else:
                    self.prim.climb_start("down")
            elif act in ("WALK_RIGHT_DROP", "WALK_LEFT_DROP"):
                d = "right" if act.endswith("RIGHT_DROP") else "left"
                self._walk(d, now)
            else:
                self.prim.jump()
        except Exception as ex:                        # noqa: BLE001
            self.log(f"[onav] 动作异常 {act}: {type(ex).__name__}: {ex}")