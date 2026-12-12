# -*- coding: utf-8 -*-
"""G3-1: 平台级 A* 路由器（官方拓扑图 + 动作边；不依赖手绘 route）

对应《04_拓扑地图建模与路径规划》第 5 节：
  · 图：PlatformGraph（world/graph.py） + 动作边（world/edges.py）
  · 代价：边自带 cost（下跳 0.18+ΔY/1000、跳跃 0.55+|ΔY|/800、爬梯 2.0+L/80、自然下落 0.45+ΔY/900）
  · 排序：字典序 (总代价, 绳梯次数, 跳数) —— 与文档 `metric=(cost*100, rope_count, hop_count)` 等价
  · 运行期惩罚：edge_penalty_fn(edge) 可临时抬高某条边代价（实机失败后绕开）

坐标系：本模块内部一律用 **canvas 像素**（= 官方小地图 PNG 的像素，250×99）。
世界坐标 <-> canvas 由 miniMap 元数据换算（1 canvas px ≈ 16 世界 px）。
"""
from __future__ import annotations

import heapq
import math


WALK_RATE = 1.0 / 7.8      # s / canvas px（125 世界 px/s / 16）


class Router:
    def __init__(self, graph: dict, edges: dict, penalty_fn=None):
        self.graph = graph
        self.edges = edges
        self.penalty_fn = penalty_fn
        self._adj = {}
        for key in ("down_jump", "jump", "climb", "walk_drop"):
            for e in (edges.get("action_edges") or {}).get(key) or []:
                self._adj.setdefault(int(e["from"]), []).append(e)
        self._by_id = {int(p["id"]): p for p in graph.get("platforms") or []}

    # ---------------- 基础 ----------------
    def platform(self, pid: int):
        return self._by_id.get(int(pid))

    def _penalty(self, edge: dict) -> float:
        if self.penalty_fn is None:
            return 0.0
        try:
            return float(self.penalty_fn(edge) or 0.0)
        except Exception:                                # noqa: BLE001
            return 0.0

    def _metric(self, edge: dict):
        """返回 (cost, rope, hop) 三元组增量。"""
        c = float(edge.get("cost") or 0.0) + self._penalty(edge)
        rope = 1 if str(edge.get("action", "")).startswith("CLIMB") else 0
        hop = 1 if str(edge.get("action", "")).startswith(("JUMP", "DOWN", "WALK")) else 0
        return (c, rope, hop)

    @staticmethod
    def _add(m, d):
        return (m[0] + d[0], m[1] + d[1], m[2] + d[2])

    def _h(self, x: float, goal_pid: int) -> float:
        """启发：当前 canvas x 到目标平台中心的水平距离 x 走路速率（可采纳）。"""
        b = self.platform(goal_pid)
        if b is None:
            return 0.0
        bx = (float(b.get("cx_min", b["x_min"])) + float(b.get("cx_max", b["x_max"]))) / 2.0
        return abs(bx - x) * WALK_RATE

    def _entry_x(self, edge: dict) -> float:
        """这条边的触发点 canvas x（要走到这里才出手）。"""
        act = str(edge.get("action"))
        if act == "DOWN_JUMP":
            rr = edge.get("canvas_trigger_x_range")
            if rr:
                return (float(rr[0]) + float(rr[1])) / 2.0
            return float(edge.get("canvas_trigger_x") or edge.get("trigger_x") or 0.0)
        if act in ("JUMP_LEFT", "JUMP_RIGHT"):
            v = edge.get("canvas_takeoff_x")
            return float(v) if v is not None else float(edge.get("takeoff_x") or 0.0)
        if act in ("CLIMB_UP", "CLIMB_DOWN"):
            return float(edge.get("canvas_trigger_x") or 0.0)
        return float(edge.get("canvas_trigger_x") or 0.0)

    def _exit_x(self, edge: dict, entry_x: float) -> float:
        """这条边结束后落点 canvas x。"""
        act = str(edge.get("action"))
        if act in ("JUMP_LEFT", "JUMP_RIGHT", "WALK_LEFT_DROP", "WALK_RIGHT_DROP"):
            v = edge.get("canvas_landing_x")
            if v is not None:
                return float(v)
        if act.startswith("CLIMB"):
            v = edge.get("canvas_trigger_x")
            if v is not None:
                return float(v)
        return entry_x

    # ---------------- 寻路 ----------------
    def find_path(self, start_pid: int, goal_pid: int, start_x=None, goal_x=None):
        """-> [(edge, metric_after), ...] | None

        给出 start_x/goal_x 时，把平台上"走到触发点"的距离计入代价（贴近真实耗时）。
        """
        start_pid, goal_pid = int(start_pid), int(goal_pid)
        sp = self.platform(start_pid)
        gplat = self.platform(goal_pid)
        if sp is None or gplat is None:
            return None
        if start_x is None:
            start_x = (float(sp.get("cx_min", sp["x_min"]))
                       + float(sp.get("cx_max", sp["x_max"]))) / 2.0
        if goal_x is None:
            goal_x = (float(gplat.get("cx_min", gplat["x_min"]))
                      + float(gplat.get("cx_max", gplat["x_max"]))) / 2.0
        if start_pid == goal_pid:
            return []
        o = (0.0, 0, 0)
        heap = [(abs(goal_x - start_x) * WALK_RATE, o, start_pid, (), float(start_x))]
        best = {start_pid: o}
        while heap:
            _f, met, pid, path, cur_x = heapq.heappop(heap)
            if met != best.get(pid):
                continue
            if pid == goal_pid:
                tail = abs(goal_x - cur_x) * WALK_RATE
                out = list(path)
                if tail > 0.01:
                    out.append(({"action": "WALK", "from": pid, "to": pid,
                                 "to_x": round(float(goal_x), 2),
                                 "cost": round(tail, 3)},
                                (met[0] + tail, met[1], met[2])))
                return out
            for e in self._adj.get(pid, []):
                nxt = int(e["to"])
                entry = self._entry_x(e)
                walk = abs(entry - cur_x) * WALK_RATE
                m = self._metric(e)
                nm = (met[0] + walk + m[0], met[1] + m[1], met[2] + m[2])
                if nxt not in best or nm < best[nxt]:
                    best[nxt] = nm
                    heapq.heappush(heap, (nm[0] + abs(goal_x - entry) * WALK_RATE,
                                          nm, nxt, path + ((e, nm),),
                                          self._exit_x(e, entry)))
        return None

    # ---------------- 描述 ----------------
    @staticmethod
    def describe_path(path) -> str:
        if path is None:
            return "(无路可达)"
        if not path:
            return "(同一平台)"
        out = []
        for e, met in path:
            act = e.get("action")
            if act == "WALK":
                out.append(f"WALK p{e['from']} 平台内移动 {abs(float(e.get('cost') or 0)):.2f}c")
                continue
            if act == "DOWN_JUMP":
                rr = e.get("canvas_trigger_x_range")
                if rr:
                    extra = f"窗口[{rr[0]:.0f},{rr[1]:.0f}]canvas"
                else:
                    extra = f"窗口[{e['trigger_x_range'][0]:.0f},{e['trigger_x_range'][1]:.0f}]"
            elif act in ("JUMP_LEFT", "JUMP_RIGHT"):
                tx = e.get("canvas_takeoff_x")
                lx = e.get("canvas_landing_x")
                if tx is not None and lx is not None:
                    extra = f"起跳x={tx:.1f} 落点x={lx:.1f}canvas"
                else:
                    extra = f"起跳x={e['takeoff_x']:.0f} 落点x={e['landing_x']:.0f}"
            elif act in ("CLIMB_UP", "CLIMB_DOWN"):
                extra = f"梯x={e['trigger_x']:.0f}"
            else:
                tx = e.get("canvas_trigger_x")
                lx = e.get("canvas_landing_x")
                if tx is not None:
                    extra = f"边缘x={tx:.1f} 落点x={lx if lx is None else round(lx, 1)}canvas"
                else:
                    extra = f"边缘x={e.get('trigger_x')} 落点x={e.get('landing_x')}"
            out.append(f"{act} p{e['from']}->p{e['to']} {extra}")
        last = path[-1][1]
        out.append(f"[总代价 {last[0]:.2f}  绳梯 {last[1]}  跳/落 {last[2]}]")
        return " | ".join(out)


def canvas_of(graph: dict, wx: float, wy: float) -> tuple:
    mm = (graph.get("miniMap") or {})
    cw = (graph.get("_canvas_w") or 250.0)
    ch = (graph.get("_canvas_h") or 99.0)
    ww = float(mm.get("width") or 1.0)
    wh = float(mm.get("height") or 1.0)
    cx = float(mm.get("centerX") or 0.0)
    cy = float(mm.get("centerY") or 0.0)
    return ((wx + cx) * cw / ww, (wy + cy) * ch / wh)


def nearest_platform(graph: dict, x: float, y: float):
    """在 canvas 坐标下找最近的平台 -> (pid, dy, x_overlap)"""
    best = None
    for p in graph.get("platforms") or []:
        x1 = p.get("cx_min")
        x2 = p.get("cx_max")
        py = p.get("cy")
        if x1 is None:
            w1 = canvas_of(graph, float(p["x_min"]), float(p["y"]))
            w2 = canvas_of(graph, float(p["x_max"]), float(p["y"]))
            x1, x2 = min(w1[0], w2[0]), max(w1[0], w2[0])
            py = (w1[1] + w2[1]) / 2.0
        ov = min(x2, x) - max(x1, x)
        dy = abs(py - y)
        score = (0 if ov >= 0 else 1, dy, -ov)
        if best is None or score < best[0]:
            best = (score, int(p["id"]), dy, ov)
    if best is None:
        return None
    return best[1], best[2], best[3]


def prepare_canvas(graph: dict, canvas_w: float = 250.0, canvas_h: float = 99.0) -> dict:
    """把**所有**几何预换算到 canvas（原地写入）：

    平台: cx_min / cx_max / cy / craw_lines（每段线的 canvas 坐标）
    梯绳: cx / cy1 / cy2        传送门: cx / cy
    """
    graph["_canvas_w"], graph["_canvas_h"] = canvas_w, canvas_h
    for p in graph.get("platforms") or []:
        c1 = canvas_of(graph, float(p["x_min"]), float(p["y"]))
        c2 = canvas_of(graph, float(p["x_max"]), float(p["y"]))
        p["cx_min"] = round(min(c1[0], c2[0]), 2)
        p["cx_max"] = round(max(c1[0], c2[0]), 2)
        p["cy"] = round((c1[1] + c2[1]) / 2.0, 2)
        if "craw_lines" not in p:
            out = []
            for ln in p.get("raw_lines") or []:
                try:
                    a = canvas_of(graph, float(ln["x1"]), float(ln["y1"]))
                    b = canvas_of(graph, float(ln["x2"]), float(ln["y2"]))
                    out.append([round(a[0], 2), round(a[1], 2),
                                round(b[0], 2), round(b[1], 2)])
                except Exception:                      # noqa: BLE001
                    continue
            p["craw_lines"] = out
    for ld in graph.get("ladders") or []:
        try:
            c = canvas_of(graph, float(ld["x"]), float(ld["y1"]))
            c2 = canvas_of(graph, float(ld["x"]), float(ld["y2"]))
            ld["cx"] = round(c[0], 2)
            ld["cy1"] = round(min(c[1], c2[1]), 2)
            ld["cy2"] = round(max(c[1], c2[1]), 2)
        except Exception:                              # noqa: BLE001
            continue
    for pt in graph.get("portals") or []:
        try:
            c = canvas_of(graph, float(pt["x"]), float(pt["y"]))
            pt["cx"] = round(c[0], 2)
            pt["cy"] = round(c[1], 2)
        except Exception:                              # noqa: BLE001
            continue
    return graph