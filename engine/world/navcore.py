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

    def _h(self, pid: int, goal_pid: int) -> float:
        """启发：平台中心水平距离 / 标准移速 1.0（cost 单位≈秒当量，水平 1px≈1/260 秒）"""
        a, b = self.platform(pid), self.platform(goal_pid)
        if a is None or b is None:
            return 0.0
        ax = (float(a["x_min"]) + float(a["x_max"])) / 2.0
        bx = (float(b["x_min"]) + float(b["x_max"])) / 2.0
        return abs(ax - bx) / 260.0

    # ---------------- 寻路 ----------------
    def find_path(self, start_pid: int, goal_pid: int):
        """-> [(edge, metric_after), ...] | None"""
        start_pid, goal_pid = int(start_pid), int(goal_pid)
        if start_pid == goal_pid:
            return []
        o = (0.0, 0, 0)
        heap = [(self._h(start_pid, goal_pid), o, start_pid, ())]
        best = {start_pid: o}
        while heap:
            _f, met, pid, path = heapq.heappop(heap)
            if met != best.get(pid):
                continue
            if pid == goal_pid:
                return list(path)
            for e in self._adj.get(pid, []):
                nxt = int(e["to"])
                nm = self._add(met, self._metric(e))
                if nxt not in best or nm < best[nxt]:
                    best[nxt] = nm
                    heapq.heappush(heap, (nm[0] + self._h(nxt, goal_pid),
                                          nm, nxt, path + ((e, nm),)))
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
    """把平台坐标预先换算到 canvas（原地写入 cx_min/cx_max/cy），供 nearest_platform 快速用。"""
    graph["_canvas_w"], graph["_canvas_h"] = canvas_w, canvas_h
    for p in graph.get("platforms") or []:
        c1 = canvas_of(graph, float(p["x_min"]), float(p["y"]))
        c2 = canvas_of(graph, float(p["x_max"]), float(p["y"]))
        p["cx_min"] = round(min(c1[0], c2[0]), 2)
        p["cx_max"] = round(max(c1[0], c2[0]), 2)
        p["cy"] = round((c1[1] + c2[1]) / 2.0, 2)
    return graph