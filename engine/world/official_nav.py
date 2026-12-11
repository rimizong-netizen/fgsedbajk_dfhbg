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
CLIMB_WAIT = 2.2        # s：爬梯最长等待
FAIL_LIMIT = 3          # 同一 (from,to,action) 连续失败次数 -> 加罚重规划
PENALTY = 8.0           # 加罚代价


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

        if self.state == "ACT":
            if now - self.t_state >= self._act_wait(e):
                ok = (pid is not None and int(pid) == int(e["to"]))
                # 爬梯允许"还在爬"：平台未变但时间没到上限则继续
                if not ok and e["action"].startswith("CLIMB") \
                        and now - self.t_state < CLIMB_WAIT:
                    return self.status()
                self._after_action(e, ok)
            return self.status()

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
            self._begin_action(now, e)
            return self.status()
        self._walk(dirn)
        return self.status()

    # ---------------- 内部 ----------------
    def _do_replan(self, x, y, pid) -> None:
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

    def _walk(self, dirn: str) -> None:
        if self.hold_dirn == dirn:
            return
        self._stop_walk()
        try:
            self.prim.walk_start(dirn)
            self.hold_dirn = dirn
        except Exception:                              # noqa: BLE001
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

    def _begin_action(self, now: float, e) -> None:
        act = e.get("action")
        self.state = "ACT"
        self.t_state = now
        try:
            if act == "DOWN_JUMP":
                self.prim.down_jump()
            elif act in ("JUMP_LEFT", "JUMP_RIGHT"):
                air = float(e.get("air_time") or 0.36) * 1000.0
                if not hasattr(self.prim, "jump_move"):
                    self.prim.jump()
                else:
                    self.prim.jump_move("right" if act == "JUMP_RIGHT" else "left",
                                        air_ms=air)
            elif act == "CLIMB_UP":
                self.prim.climb_start("up")
            elif act == "CLIMB_DOWN":
                self.prim.climb_start("down")
            elif act in ("WALK_RIGHT_DROP", "WALK_LEFT_DROP"):
                d = "right" if act.endswith("RIGHT_DROP") else "left"
                self._walk(d)
            else:
                self.prim.jump()
        except Exception as ex:                        # noqa: BLE001
            self.log(f"[onav] 动作异常 {act}: {type(ex).__name__}: {ex}")