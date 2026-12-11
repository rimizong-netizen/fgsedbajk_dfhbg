# -*- coding: utf-8 -*-
"""G10: 巡逻改成"路线平台级闭环"（修"在同一个平台打转"）

为什么：上一版巡逻顺序来自**官方图平台**的闭环（9 个图平台），但映射回路线平台后只剩 4 个
（其它图平台和手绘平台对不上）→ 17 个巡逻点全挤在 4 个平台上 → 看起来就是"原地来回转"。

做法：
  1. 每个**路线平台**取一个代表图平台（图平台 -> 路线平台的映射里第一个）
  2. 用官方图 A* 计算两两代价（含走到触发点的步行代价）
  3. 贪心最近邻串成闭环，按这个顺序排巡逻点
"""
from __future__ import annotations

import os

from world.navcore import Router, prepare_canvas


def build_route_patrol(graph, edges, route_map, count: int | None = None,
                       verbose: bool = False):
    """-> {"pids": [路线平台id...], "legs": [(a,b,cost,n)], "total": float, "closed": bool}"""
    prepare_canvas(graph, 250.0, 99.0)
    from world.bridge import build_pid_map
    g2r = build_pid_map(graph, route_map)             # 图平台 -> 路线平台
    if not g2r:
        return {"pids": [], "legs": [], "total": 0.0, "closed": False}
    # 每个路线平台的代表图平台
    rep = {}
    for gpid, rpid in g2r.items():
        rep.setdefault(int(rpid), int(gpid))
    # 只把**宽度 >= 12px** 的平台作为巡逻目标（route-audit 提示 p3/p5/p7/p9 只有 6~9px，站不稳）
    rpids = []
    for rpid in sorted(rep.keys()):
        try:
            p = route_map.platform(rpid)
            if (float(p.x1) - float(p.x0)) >= 12.0:
                rpids.append(rpid)
        except Exception:
            continue
    if not rpids:
        return {"pids": [], "legs": [], "total": 0.0, "closed": False}
    if count:
        rpids = rpids[:count]
    router = Router(graph, edges)

    def center_canvas(rpid):
        p = route_map.platform(rpid)
        return ((float(p.x0) + float(p.x1)) / 2.0, float(p.y))

    # 起点：最左的路线平台，保证巡逻覆盖整条路线
    start = min(rpids, key=lambda r: route_map.platform(r).x0)
    tour = [start]
    legs = []
    left = set(rpids) - {start}
    cur = start
    while left:
        cx, cy = center_canvas(cur)
        best = None
        for rp in left:
            gx, gy = center_canvas(rp)
            path = router.find_path(rep[cur], rep[rp], cx, gx)
            if not path:
                continue
            cost = float(path[-1][1][0]) if path else 0.0
            score = (cost, abs(gx - cx))
            if best is None or score < best[0]:
                best = (score, rp, cost, len(path))
        if best is None:
            break
        _s, rp, cost, n = best
        legs.append((cur, rp, round(cost, 2), n))
        tour.append(rp)
        left.discard(rp)
        cur = rp
        if verbose:
            print(f"  leg p{cur} ... {rp}  {cost:.2f}  {n}步")
    cx, cy = center_canvas(cur)
    sx, sy = center_canvas(start)
    back = router.find_path(rep[cur], rep[start], cx, sx)
    closed = bool(back)
    if closed:
        legs.append((cur, start, round(float(back[-1][1][0]), 2), len(back)))
    total = round(sum(l[2] for l in legs), 3)
    return {"pids": tour, "legs": legs, "total": total, "closed": closed}


if __name__ == "__main__":
    import json
    import sys
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, ROOT)
    from route.model import RouteMap
    mid = sys.argv[1] if len(sys.argv) > 1 else "101040000"
    rm = RouteMap.load(os.path.join(ROOT, "routes", "勇士部落东部入口.json"))
    g = json.load(open(os.path.join(ROOT, "data", "world", "graph", f"{mid}.graph.json"),
                       encoding="utf-8"))
    e = json.load(open(os.path.join(ROOT, "data", "world", "graph", f"{mid}.edges.json"),
                       encoding="utf-8"))
    res = build_route_patrol(g, e, rm, verbose=True)
    print("闭环:", res["closed"], " 顺序:", res["pids"], " 总代价:", res["total"])