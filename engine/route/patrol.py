# -*- coding: utf-8 -*-
"""平台巡逻点序 (对齐麦嘟嘟 get_platform_patrol_points / KING 录制线路的"顺路走")

无站桩点时, 把平台排成一条访问序, **每个平台按序出点**:
  - mode="id"  : 按平台编号 p0→p1→…→pN→回到 p0 的**固定循环** (默认, 用户要求:
                 "平台按顺序排序, 固定循环巡逻" —— 行为可预期, 不会越走越乱);
  - mode="auto": 沿画好的连接/绳梯 DFS (从最左平台起顺路走)。

点怎么取 (两种模式共用):
  - 短平台: 一个点 = 沿访问序"走向下一个平台"那一侧的端点;
  - 长平台(> _TWO_POINT_MIN): 两端各一个点 (否则永远走不到远端)。
"""
from __future__ import annotations

from types import SimpleNamespace


def _adjacency(rmap):
    adj: dict = {}
    for lk in rmap.links:
        adj.setdefault(lk.from_p, []).append(lk.to_p)
        if lk.kind == "walk":          # 平接双向 (与寻路一致)
            adj.setdefault(lk.to_p, []).append(lk.from_p)
    for ld in rmap.ladders:            # 绳梯只上不下 (与寻路一致): 巡逻序也不靠绳梯往下
        adj.setdefault(ld.down, []).append(ld.up)
    return adj


def platform_visit_order(rmap, mode: str = "id") -> list:
    """平台访问序 -> [平台id, ...]

    mode="id"   : 按平台编号排序 (p0→p1→…→pN→p0 固定循环)。
    mode="auto" : 沿画好的连接/绳梯 DFS, 从最左平台起 (旧行为)。
    """
    pmap = {p.id: p for p in rmap.platforms}
    if not pmap:
        return []
    if str(mode or "id").lower() != "auto":
        return sorted(pmap)                    # 固定顺序: 平台编号

    def x0(j):
        return pmap[j].x0 if j in pmap else 0

    adj = _adjacency(rmap)
    order: list = []
    seen: set = set()
    for s in sorted(pmap, key=lambda i: (pmap[i].x0, pmap[i].id)):
        if s in seen:
            continue
        stack = [s]
        while stack:
            pid = stack.pop()
            if pid in seen or pid not in pmap:
                continue
            seen.add(pid)
            order.append(pid)
            nbs = sorted(set(adj.get(pid, [])), key=x0, reverse=True)
            for nb in nbs:
                if nb not in seen:
                    stack.append(nb)
    return order


_TWO_POINT_MIN = 30        # 平台宽于该值 -> 两端各出一个巡逻点 (长平台要扫全程,
                           # 否则永远走不到远端: 用户实测 p8 左端不巡逻)


def platform_patrol_points(rmap, margin: int = 6, mode: str = "id"):
    """-> 有序 [SimpleNamespace(id, platform, x)] 巡逻点

    短平台(<= _TWO_POINT_MIN): 一个点 = 朝下一个平台那侧的端点 (顺路扫过去);
    **长平台(> _TWO_POINT_MIN): 两端各一个点** (先到进入侧, 再扫到离开侧)。
    """
    pmap = {p.id: p for p in rmap.platforms}
    order = platform_visit_order(rmap, mode)
    pts = []
    for k, pid in enumerate(order):
        p = pmap[pid]
        nxt = pmap.get(order[k + 1]) if k + 1 < len(order) else None
        prev = pmap.get(order[k - 1]) if k > 0 else None
        cx = (p.x0 + p.x1) / 2.0
        lo, hi = p.x0 + margin, p.x1 - margin
        if hi < lo:                                   # 太窄: 单点居中
            pts.append(SimpleNamespace(id=len(pts), platform=pid, x=int(cx)))
            continue
        if (p.x1 - p.x0) > _TWO_POINT_MIN:            # 长平台: 两端都走到
            _pc = (prev.x0 + prev.x1) / 2.0 if prev is not None else cx
            _nc = (nxt.x0 + nxt.x1) / 2.0 if nxt is not None else cx
            _enter_right = _pc >= cx
            _exit_right = _nc >= cx
            xs = [hi if _enter_right else lo, hi if _exit_right else lo]
            if xs[0] == xs[1]:
                xs = [lo, hi]
            for x in xs:
                pts.append(SimpleNamespace(id=len(pts), platform=pid, x=int(x)))
            continue
        if nxt is not None:
            go_right = (nxt.x0 + nxt.x1) / 2.0 >= cx      # 朝下一个平台那一侧
        elif prev is not None:
            go_right = cx >= (prev.x0 + prev.x1) / 2.0    # 末尾平台: 顺着来的方向走到底
        else:
            go_right = True
        pts.append(SimpleNamespace(id=len(pts), platform=pid, x=int(hi if go_right else lo)))
    return pts
