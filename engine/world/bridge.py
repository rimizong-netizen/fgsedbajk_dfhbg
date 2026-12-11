# -*- coding: utf-8 -*-
"""G8-2 桥接：**官方图 A\\* 规划** + **旧执行器（已验证的走/跳/下跳/爬梯技能）**

思路：04 的价值在于"图 + 规划"，而执行层旧版已被实机验证。
桥接把官方路径翻译成旧执行器认识的 steps（op=walk/link/jump/drop/ladder），
执行完全走旧 Navigator —— 零新技能风险。

映射：
  官方 edge → steps
    DOWN_JUMP : walk(到 trigger_x) + drop(from_x=trigger, to=目标平台, to_x=trigger)
    JUMP_*    : walk(到 takeoff_x)  + jump(from_x=takeoff, to=目标, to_x=landing)
    CLIMB_*   : walk(到梯子 x)      + ladder(platform=from, to=to, x=梯x)
    WALK 伪边 : walk(to_x)
  平台 id：图平台 -> 路线平台（|Δy|≤6 且 x 有重叠，取最优）；x 直接用 canvas px（两者同空间）
"""
from __future__ import annotations

import os

from world.navcore import Router, prepare_canvas


def build_pid_map(graph, route_map) -> dict:
    """图平台 id -> 路线平台 id"""
    out = {}
    for gp in graph.get("platforms") or []:
        best = None
        for rp in route_map.platforms:
            dy = abs(float(gp["cy"]) - float(rp.y))
            ov = (min(float(gp["cx_max"]), float(rp.x1))
                  - max(float(gp["cx_min"]), float(rp.x0)))
            if dy <= 6.0 and ov > 0:
                if best is None or (dy, -ov) < best[0]:
                    best = ((dy, -ov), rp.id)
        if best is not None:
            out[int(gp["id"])] = int(best[1])
    return out


def bridge_path(path, g2r: dict) -> list:
    """官方路径 -> 旧执行器 steps（无法映射的边丢掉）"""
    steps = []
    _seq = [0]

    def _eid(kind):
        _seq[0] += 1
        return (kind, 90000 + _seq[0])
    for item in path:
        e = item[0] if isinstance(item, tuple) else item
        act = str(e.get("action"))
        gfrom, gto = int(e.get("from")), int(e.get("to"))
        rf, rt = g2r.get(gfrom), g2r.get(gto)
        if act == "WALK":
            if rf is None:
                continue
            steps.append({"op": "walk", "platform": rf,
                          "to_x": float(e.get("to_x") or 0.0)})
            continue
        if rf is None:
            continue
        if act == "DOWN_JUMP":
            rr = e.get("canvas_trigger_x_range") or (0, 0)
            tx = float((float(rr[0]) + float(rr[1])) / 2.0)
            steps.append({"op": "walk", "platform": rf, "to_x": tx})
            if rt is None:
                continue
            if rt == rf:
                steps.append({"op": "walk", "platform": rf, "to_x": tx})
            else:
                steps.append({"op": "drop", "platform": rf, "from_x": tx,
                              "to": rt, "to_x": tx, "edge": _eid("drop")})
        elif act in ("JUMP_LEFT", "JUMP_RIGHT"):
            take = float(e.get("canvas_takeoff_x") or 0.0)
            land = float(e.get("canvas_landing_x") or take)
            steps.append({"op": "walk", "platform": rf, "to_x": take})
            if rt is None:
                continue
            if rt == rf:                       # 图把同一路线平台切段 -> 平台内挪动即可
                steps.append({"op": "walk", "platform": rf, "to_x": land})
            elif abs(float(e.get("canvas_dy") or 0.0)) <= 2.0:
                # 高度几乎一样 -> 其实是"平接"，用 link（旧执行器宽容得多）
                steps.append({"op": "link", "platform": rf, "from_x": take,
                              "to": rt, "to_x": land, "edge": _eid("link")})
            else:
                steps.append({"op": "jump", "platform": rf, "from_x": take,
                              "to": rt, "to_x": land, "edge": _eid("jump")})
        elif act in ("CLIMB_UP", "CLIMB_DOWN"):
            lx = float(e.get("canvas_trigger_x") or 0.0)
            steps.append({"op": "walk", "platform": rf, "to_x": lx})
            if rt is None:
                continue
            steps.append({"op": "ladder", "platform": rf, "to": rt,
                          "x": lx, "edge": _eid("ladder")})
        elif act in ("WALK_LEFT_DROP", "WALK_RIGHT_DROP"):
            tx = float(e.get("canvas_trigger_x") or 0.0)
            steps.append({"op": "walk", "platform": rf, "to_x": tx})
            if rt is None:
                continue
            steps.append({"op": "drop", "platform": rf, "from_x": tx,
                          "to": rt, "to_x": tx, "edge": _eid("drop")})
    # 去掉连续重复的 walk（同平台同 x）
    dedup = []
    for s in steps:
        if (dedup and s["op"] == "walk" and dedup[-1].get("op") == "walk"
                and dedup[-1].get("platform") == s.get("platform")
                and abs(float(dedup[-1].get("to_x", 0)) - float(s.get("to_x", 0))) < 0.5):
            continue
        dedup.append(s)
    return dedup


class GraphRoutePlanner:
    """给旧 Navigator 用的"图规划"适配器：_route(sp,sx,gp,gx) -> {cost, steps}"""

    def __init__(self, graph, edges, route_map, fallback=None):
        prepare_canvas(graph, 250.0, 99.0)
        self.graph = graph
        self.edges = edges
        self.route_map = route_map
        self.router = Router(graph, edges)
        self.g2r = build_pid_map(graph, route_map)
        self.r2g = {v: k for k, v in self.g2r.items()}
        self.fallback = fallback
        self.stats = {"graph": 0, "fallback": 0}

    def _route(self, sp, sx, gp, gx, penalties=None):
        gf, gt = self.r2g.get(int(sp)), self.r2g.get(int(gp))
        if gf is None or gt is None:
            self.stats["fallback"] += 1
            return self.fallback(sp, sx, gp, gx, penalties) if self.fallback else None
        path = self.router.find_path(gf, gt, float(sx), float(gx))
        if not path:
            self.stats["fallback"] += 1
            return self.fallback(sp, sx, gp, gx, penalties) if self.fallback else None
        steps = bridge_path(path, self.g2r)
        if not steps:
            self.stats["fallback"] += 1
            return self.fallback(sp, sx, gp, gx, penalties) if self.fallback else None
        self.stats["graph"] += 1
        cost = float(path[-1][1][0]) if path else 0.0
        return {"cost": cost, "steps": steps}