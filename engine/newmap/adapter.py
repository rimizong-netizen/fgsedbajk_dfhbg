# -*- coding: utf-8 -*-
"""新路线 -> 运行时 RouteMap 适配层（P0-1）

`NewRoute` 只保存"你选了哪些官方平台/绳索 + 你画的连接 + 巡逻顺序"，
挂机主链路（`nav.executor.Navigator`）吃的是旧结构 `route.model.RouteMap`。
这里做一次**无损转换**，让手绘路线真正驱动寻路与巡逻：

  · platforms : 官方平台 id + canvas 坐标（x0/x1/y 四舍五入成整数）
  · ladders   : 官方绳索 id + 上下平台（up/down 任一为空则跳过并记日志）
  · links     : 手绘连接（walk/jump/drop，保留 ax→bx 的起跳/落点）
  · stations  : 按 `patrol` 顺序生成（Navigator 严格按这个顺序轮巡）
  · params    : auto_reverse=False（不自动补回程，尊重手绘有向边）
"""
from __future__ import annotations

from route.model import Link, Ladder, Platform, RouteMap, Station


def to_route_map(route, *, snap: int = 10, walk_tol: int = 14,
                 auto_reverse: bool = False, name: str | None = None,
                 log=print) -> RouteMap:
    """NewRoute -> RouteMap（会补齐被 links/ropes/patrol 引用但未登记的平台）"""
    topo = route.topo
    rm = RouteMap(name=str(name or route.map_id),
                  snap=int(snap), walk_tol=int(walk_tol),
                  base_image=None,
                  coord_size=tuple(int(v) for v in route.canvas))
    rm.params["auto_reverse"] = bool(auto_reverse)
    rm.params["walk_link_upgrade"] = False      # 连接只负责走路，别自动升级成跳
    # 禁↑避让区（隐藏传送门等）：执行层读 map.params["no_up_zones"]
    rm.params["no_up_zones"] = [dict(z) for z in
                                (getattr(route, "no_up_zones", []) or [])]

    # ---- 需要出现在 RouteMap 里的平台集合 ----
    need = []
    for pid in list(route.platforms):
        if pid not in need:
            need.append(pid)
    for lk in route.links:
        for pid in (lk["a"], lk["b"]):
            if pid not in need:
                need.append(pid)
    for r in route.ropes:
        for pid in (r.get("up"), r.get("down")):
            if pid is not None and pid not in need:
                need.append(pid)
    for pid in route.patrol:
        if pid not in need:
            need.append(pid)
    for x in (getattr(route, "lit_platforms", []) or []):
        try:
            pid = int(x)
        except Exception:                              # noqa: BLE001
            continue
        if pid not in need:
            need.append(pid)
    for st in getattr(route, "stations", []) or []:
        pid = int(st.get("platform", -1))
        if pid >= 0 and pid not in need:
            need.append(pid)

    for pid in need:
        p = topo.plat(pid)
        if p is None:
            log(f"[newmap] 平台 {pid} 不在官方拓扑里，已跳过")
            continue
        rm.platforms.append(Platform(int(p.id),
                                     int(round(p.cx0)), int(round(p.cx1)),
                                     int(round(p.cy))))

    have = {p.id for p in rm.platforms}

    # ---- 绳索 ----
    by_rid = {r.id: r for r in topo.ropes}
    for item in route.ropes:
        rid = int(item.get("rid"))
        r = by_rid.get(rid)
        if r is None:
            log(f"[newmap] 绳索 R{rid} 不在官方拓扑里，已跳过")
            continue
        up, down = item.get("up"), item.get("down")
        if up is None or down is None:
            log(f"[newmap] 绳索 R{rid} 缺少上下平台绑定（up={up} down={down}），已跳过")
            continue
        if up not in have or down not in have:
            log(f"[newmap] 绳索 R{rid} 端平台不在本路线里（p{up}/p{down}），已跳过")
            continue
        y0, y1 = sorted((int(round(r.cy_top)), int(round(r.cy_bot))))
        rm.ladders.append(Ladder(rid, int(round(r.cx)), y0, y1, int(up), int(down)))

    # ---- 连接 ----
    for lk in route.links:
        a, b = int(lk["a"]), int(lk["b"])
        if a not in have or b not in have:
            log(f"[newmap] 连接 #{lk.get('id')} 端平台不在本路线里（p{a}→p{b}），已跳过")
            continue
        rm.links.append(Link(int(lk.get("id", len(rm.links))), str(lk["kind"]),
                             a, int(round(float(lk["ax"]))),
                             b, int(round(float(lk["bx"])))))

    # ---- ① 单平台挂机：自动生成左右两个内缩端点（平台内往返）----
    try:
        span = route.single_span() if hasattr(route, "single_span") else None
    except Exception:                                  # noqa: BLE001
        span = None
    _hand0 = list(getattr(route, "stations", []) or [])
    if span is not None and not _hand0:
        pid = int(str(route.lit_platforms[0])) if getattr(route, "lit_platforms", None) else None
        p = rm.platform(pid) if pid is not None else None
        if p is not None:
            x1, x2 = span
            rm.stations.append(Station(0, pid, int(round(x1)), int(p.y)))
            rm.stations.append(Station(1, pid, int(round(x2)), int(p.y)))
            log(f"[newmap] 单平台挂机: p{pid} 端点 x={round(x1,1)}..{round(x2,1)}（平台内往返）")
            return rm

    # ---- 站桩点：优先用户手绘 stations；为空才回退巡逻顺序 ----
    hand = list(getattr(route, "stations", []) or [])
    if hand:
        for s in hand:
            pid = int(s.get("platform", -1))
            if pid not in have:
                log(f"[newmap] 站桩点 S{s.get('id')} 的平台 p{pid} 不在本路线里，已跳过")
                continue
            p = rm.platform(pid)
            if p is None:
                continue
            x = float(s.get("x", (p.x0 + p.x1) / 2.0))
            y = float(s.get("y", p.y))
            rm.stations.append(Station(int(s.get("id", len(rm.stations))), pid,
                                       int(round(x)), int(round(y))))
        return rm

    _lit = [int(x) for x in (getattr(route, "lit_platforms", []) or [])]
    _order = _lit or list(route.patrol) or list(route.platforms)
    for k, pid in enumerate(_order):
        if pid not in have:
            log(f"[newmap] 巡逻平台 p{pid} 不在本路线里，已跳过")
            continue
        p = rm.platform(pid)
        if p is None:
            continue
        rm.stations.append(Station(k, int(pid),
                                   int(round((p.x0 + p.x1) / 2.0)), int(p.y)))

    return rm