# -*- coding: utf-8 -*-
"""V4/05 平台巡逻高层阶段（P2：映射在 Navigator 的 action state 之上）"""
from enum import Enum


class PatrolPhase(str, Enum):
    OBSERVE = "OBSERVE"
    PLAN = "PLAN"
    EXECUTE = "EXECUTE"
    VERIFY = "VERIFY"
    RECOVER = "RECOVER"
    ARRIVED = "ARRIVED"
    POSITIONING = "POSITIONING"
    DWELLING = "DWELLING"


class DegradedPatrol:
    """P5: 从 FarmLoop._patrol_tick 迁出的简易巡逻兜底（行为逐条保留）。

    只在 patrol.enabled 或路线边反复失败 degraded_until 时使用；不依赖
    路线/小地图/跳跃点，走到屏幕边缘或单腿超时掉头。
    """

    def __init__(self, cfg, prim, rng):
        cfg = cfg or {}
        self.prim = prim
        self.rng = rng
        self.range = tuple(cfg.get("range") or [0.28, 0.72])
        self.turn_thres = int(cfg.get("turn_thres", 2))
        self.max_leg = float(cfg.get("max_leg_s", 6.0))
        self.stuck_s = float(cfg.get("stuck_s", 2.5))
        self.jump_every = cfg.get("jump_every_s")
        self.dir = "left"
        self.cnt = 0
        self.ref = None
        self.turn_t = 0.0
        self.jump_t = 0.0

    def tick(self, host, now: float, frame):
        if frame is None:
            return None
        if host._turn_guard_active(now):
            return None
        if host.combat.owns_movement:
            return None
        cx, _ = host.combat.ref_pt(frame)
        w = frame.shape[1] or 1
        ratio = cx / float(w)
        lo, hi = self.range
        if self.dir == "left" and ratio < lo:
            self.cnt += 1
        elif self.dir == "right" and ratio > hi:
            self.cnt += 1
        else:
            self.cnt = 0
        if self.turn_t == 0.0:
            self.turn_t = now
        # 到屏幕边缘 或 单方向走太久(相机跟随时比例不变 -> 兜底) -> 掉头
        turn = (self.cnt > self.turn_thres
                or now - self.turn_t > self.max_leg)
        # 卡住逃逸: 角色屏幕位置长时间不变 -> 反方向跳一次
        stuck = False
        if self.stuck_s > 0:
            if self.ref is None:
                self.ref = (cx, now)
            else:
                px, pt = self.ref
                if abs(cx - px) > 6:
                    self.ref = (cx, now)
                elif now - pt > self.stuck_s:
                    self.ref = (cx, now)
                    stuck = True
        if turn or stuck:
            self.dir = "right" if self.dir == "left" else "left"
            self.cnt = 0
            self.turn_t = now
            print(f"[patrol] {'卡住' if stuck else '到边缘'} -> 掉头 {self.dir}")
            if stuck:
                self.prim.jump()
                self.prim.walk(self.dir, 160)
                return True
        if self.jump_every and now >= self.jump_t:
            self.jump_t = now + self.rng.uniform(*self.jump_every)
            self.prim.jump()
        host._set_facing(self.dir)
        return self.prim.walk_start(self.dir)
