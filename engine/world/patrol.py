# -*- coding: utf-8 -*-
"""G5-2 闭环巡航生成（文档 5.3）：从图里自动挑目标平台并串成闭环

做法：
  1. 候选 = 可站立平台里"长度 >= min_len"且"附近有 life(怪) 更佳"的平台
  2. 用 A* 计算两两可达性（不可达的边直接剔除）
  3. 贪心最近邻串成闭环（起点 -> ... -> 起点），若某跳不可达则跳过该目标
  4. 输出：pids 顺序 + 每段代价 + 总代价 + 是否闭环
"""
from __future__ import annotations

import os

from world.navcore import Router, prepare_canvas


def build_patrol(graph, edges, count: int = 8, min_len: int = 60,
                 start_pid: int | None = None, verbose: bool = False):
    prepare_canvas(graph, 250.0, 99.0)
    r = Router(graph, edges)
    cand = []
    for p in graph["platforms"]:
        ln = float(p.get("length") or 0.0)
        if ln < min_len:
            continue
        cand.append(int(p["id"]))
    if not cand:
        return {"pids": [], "legs": [], "total": 0.0, "closed": False}
    # 起点：默认取最长平台的左端
    if start_pid is None or start_pid not in cand:
        start_pid = max(cand, key=lambda pid: next(
            float(p["length"]) for p in graph["platforms"] if int(p["id"]) == pid))

    def center(pid):
        p = next(q for q in graph["platforms"] if int(q["id"]) == pid)
        return ((float(p["cx_min"]) + float(p["cx_max"])) / 2.0,
                float(p["cy"]))

    tour = [start_pid]
    legs = []
    remaining = set(cand) - {start_pid}
    cur = start_pid
    while remaining and len(tour) <= count:
        cx, cy = center(cur)
        best = None
        for pid in remaining:
            gx, gy = center(pid)
            path = r.find_path(cur, pid, cx, gx)
            if path is None:
                continue
            cost = path[-1][1][0] if path else 0.0
            dist = abs(gx - cx) + abs(gy - cy) * 2.0
            score = (cost, dist)
            if best is None or score < best[0]:
                best = (score, pid, cost, len(path))
        if best is None:
            break
        _score, pid, cost, nsteps = best
        legs.append((cur, pid, cost, nsteps))
        tour.append(pid)
        remaining.discard(pid)
        cur = pid
        if verbose:
            print(f"  leg p{tour[-2]} -> p{pid}  代价 {cost:.2f}  {nsteps} 步")
    # 收尾：回起点
    cx, cy = center(cur)
    sx, sy = center(start_pid)
    back = r.find_path(cur, start_pid, cx, sx)
    closed = back is not None
    if closed:
        cost = back[-1][1][0] if back else 0.0
        legs.append((cur, start_pid, cost, len(back)))
        if verbose:
            print(f"  leg p{cur} -> p{start_pid}(闭环)  代价 {cost:.2f}  {len(back)} 步")
    total = sum(l[2] for l in legs)
    return {"pids": tour, "legs": legs, "total": round(total, 3), "closed": closed}


if __name__ == "__main__":
    import json
    import sys
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    mid = sys.argv[1] if len(sys.argv) > 1 else "101040000"
    g = json.load(open(os.path.join(ROOT, "data", "world", "graph", f"{mid}.graph.json"),
                       encoding="utf-8"))
    e = json.load(open(os.path.join(ROOT, "data", "world", "graph", f"{mid}.edges.json"),
                       encoding="utf-8"))
    res = build_patrol(g, e, count=8, verbose=True)
    print(f"闭环: {res['closed']}  目标序列: {res['pids']}  总代价 {res['total']}")