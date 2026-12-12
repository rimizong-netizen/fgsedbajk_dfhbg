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


def _route_links(route_map) -> dict:
    """{(from_p, to_p): [link, ...]} —— 手绘连接（实机验证过，优先用）"""
    out = {}
    for lk in getattr(route_map, "links", []) or []:
        try:
            out.setdefault((int(lk.from_p), int(lk.to_p)), []).append(lk)
        except Exception:                              # noqa: BLE001
            continue
    return out


def _route_drops(route_map) -> dict:
    out = {}
    for lk in getattr(route_map, "drops", []) or []:
        try:
            out.setdefault((int(lk.from_p), int(lk.to_p)), []).append(lk)
        except Exception:                              # noqa: BLE001
            continue
    return out


def _walls_canvas(graph) -> list:
    """竖直 foothold（|x2-x1|<2）在 canvas 空间的 [(cx, cy)]，用于判断"走路被墙挡"。"""
    if graph is None:
        return []
    mm = graph.get("miniMap") or {}
    cw = float(graph.get("_canvas_w") or 250.0)
    ch = float(graph.get("_canvas_h") or 99.0)
    ww = float(mm.get("width") or 1.0)
    wh = float(mm.get("height") or 1.0)
    ccx = float(mm.get("centerX") or 0.0)
    ccy = float(mm.get("centerY") or 0.0)
    out = []
    for f in graph.get("footholds") or []:
        try:
            x1, y1, x2, y2 = (float(f["x1"]), float(f["y1"]),
                              float(f["x2"]), float(f["y2"]))
        except Exception:                              # noqa: BLE001
            continue
        if abs(x2 - x1) > 2.0:                         # 只关心竖直墙
            continue
        out.append((((x1 + x2) / 2.0 + ccx) * cw / ww,
                    ((y1 + y2) / 2.0 + ccy) * ch / wh))
    return out


def _clamp_to_platform(route_map, plat_id, x):
    """把 canvas x 夹到路线平台范围内（留 1px 余量）；平台不存在则原样返回。"""
    try:
        p = route_map.platform(int(plat_id))
        lo = float(p.x0) + 1.0
        hi = float(p.x1) - 1.0
        if hi <= lo:
            return float(x)
        return round(min(max(float(x), lo), hi), 2)
    except Exception:                                  # noqa: BLE001
        return x


def bridge_path(path, g2r: dict, route_map=None, graph=None) -> list:
    """官方路径 -> 旧执行器 steps

    优先级：手绘 link/drop（验证过） > 同高/小高差走 link > 其余按图边 jump/ladder
    """
    links = _route_links(route_map) if route_map is not None else {}
    drops = _route_drops(route_map) if route_map is not None else {}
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
            elif (rf, rt) in drops:
                lk = drops[(rf, rt)][0]
                steps[-1] = {"op": "walk", "platform": rf, "to_x": float(lk.from_x)}
                steps.append({"op": "drop", "platform": rf, "from_x": float(lk.from_x),
                              "to": rt, "to_x": float(lk.to_x),
                              "edge": _eid("drop")})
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
            elif (rf, rt) in links:            # ★ 手绘平接优先（实机验证过的边）
                lk = links[(rf, rt)][0]
                steps[-1] = {"op": "walk", "platform": rf, "to_x": float(lk.from_x)}
                steps.append({"op": "link", "platform": rf, "from_x": float(lk.from_x),
                              "to": rt, "to_x": float(lk.to_x),
                              "edge": _eid("link")})
            elif abs(float(e.get("canvas_dy") or 0.0)) <= 4.0:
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
    # ★ 后处理 A：同平台内的走，若中间有竖直墙 -> 拆成 走+跳+走
    walls = _walls_canvas(graph)
    if walls:
        with_wall = []
        for st in steps:
            if st.get("op") != "walk" or st.get("to_x") is None:
                with_wall.append(st)
                continue
            to_x = float(st["to_x"])
            plat_id = int(st.get("platform"))
            py = None
            for gp in (graph.get("platforms") or []):
                if g2r.get(int(gp["id"])) == plat_id:
                    py = float(gp.get("cy") or 0.0)
                    break
            if py is None:
                with_wall.append(st)
                continue
            # 起点：优先用上一步落点；没有就用**平台中心**作代理
            prev = with_wall[-1] if with_wall else None
            if prev is not None and prev.get("to_x") is not None:
                from_x = float(prev["to_x"])
            else:
                pcx = None
                for gp in (graph.get("platforms") or []):
                    if int(g2r.get(int(gp["id"]), -1)) == plat_id:
                        pcx = (float(gp["cx_min"]) + float(gp["cx_max"])) / 2.0
                        break
                from_x = float(pcx) if pcx is not None else to_x
            lo, hi = (from_x, to_x) if from_x <= to_x else (to_x, from_x)
            hit = None
            for (wx, wy) in walls:
                if abs(wy - py) <= 6.0 and lo + 1.0 <= wx <= hi - 1.0:
                    hit = wx
                    break
            if hit is None:
                with_wall.append(st)
                continue
            d = 1 if to_x > from_x else -1
            with_wall.append({"op": "walk", "platform": plat_id,
                              "to_x": round(hit - 2.0 * d, 2)})
            with_wall.append({"op": "jump", "platform": plat_id,
                              "from_x": round(hit - 2.0 * d, 2),
                              "to": plat_id, "to_x": round(hit + 3.0 * d, 2),
                              "edge": _eid("jump")})
            with_wall.append({"op": "walk", "platform": plat_id, "to_x": to_x})
        steps = with_wall

    # ★ 后处理：连续 walk 跨平台时补 link（否则执行器判"站错平台"反复换路）
    fixed = []
    for st in steps:
        if (st["op"] == "walk" and fixed
                and fixed[-1].get("platform") != st.get("platform")
                and fixed[-1].get("op") in ("walk", "link")):
            prev = fixed[-1]
            cur_p = int(prev.get("platform"))
            tgt_p = int(st.get("platform"))
            frm = float(prev.get("to_x") or 0.0)
            lk_list = links.get((cur_p, tgt_p)) if route_map is not None else None
            if lk_list:
                lk = lk_list[0]
                fixed.append({"op": "link", "platform": cur_p,
                              "from_x": float(lk.from_x), "to": tgt_p,
                              "to_x": float(lk.to_x), "edge": _eid("link")})
            else:
                fixed.append({"op": "link", "platform": cur_p, "from_x": frm,
                              "to": tgt_p, "to_x": float(st.get("to_x") or frm),
                              "edge": _eid("link")})
        fixed.append(st)
    steps = fixed

    # ★ 夹取：所有 walk/link/jump/drop 的目标 x 必须落在对应路线平台范围内
    if route_map is not None:
        for st in steps:
            tx = st.get("to_x")
            if tx is None:
                continue
            tgt = st.get("to") if st.get("to") is not None else st.get("platform")
            st["to_x"] = _clamp_to_platform(route_map, tgt, tx)
            fx = st.get("from_x")
            if fx is not None:
                st["from_x"] = _clamp_to_platform(route_map, st.get("platform"), fx)

    # 去掉连续重复的 link（同平台同 x）与 walk
    dedup = []
    for s in steps:
        # link 之后紧跟同平台同落点的 walk -> 冗余，丢掉
        if (s["op"] == "walk" and dedup and dedup[-1].get("op") == "link"
                and dedup[-1].get("to") == s.get("platform")
                and abs(float(dedup[-1].get("to_x", 0))
                        - float(s.get("to_x", 0))) < 0.5):
            continue
        if (dedup and s["op"] == dedup[-1].get("op")
                and s["op"] in ("walk", "link")
                and dedup[-1].get("platform") == s.get("platform")
                and dedup[-1].get("to") == s.get("to")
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
        steps = bridge_path(path, self.g2r, self.route_map, self.graph)
        if not steps:
            self.stats["fallback"] += 1
            return self.fallback(sp, sx, gp, gx, penalties) if self.fallback else None
        self.stats["graph"] += 1
        cost = float(path[-1][1][0]) if path else 0.0
        return {"cost": cost, "steps": steps}