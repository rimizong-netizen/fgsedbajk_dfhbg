# -*- coding: utf-8 -*-
"""G1: 从官方 geom 自动构建 PlatformGraph（平台聚类 + 梯绳绑定 + 精准表面插值）

对应《04_拓扑地图建模与路径规划》第 3 节，简化但不失真：
  · 剔除 |x2-x1| < 2 的竖直墙体（不可站立）
  · 按 prev/next 把同一段地形串成链
  · 同层水平合并：|Δy| <= 12px 且水平缝隙 <= 20px -> 同一个 PlatformNode
  · 保留 raw_lines（斜坡/台阶插值用），surface_y_at(x) 线内插值（取最接近基准高度的那条）
  · 梯绳按 "底端与平台表面差 <= 35px / 顶端 -20~+40px 且 x 落在平台范围" 绑定上下平台

只读官方 geom，输出 `data/world/graph/<id>.graph.json`；不参与运行时。
"""
from __future__ import annotations

import json
import os

# 聚类/绑定容差
# 1 canvas px ≈ 16 世界 px；合并阈值用 canvas 尺度表达（Δy 1.5px≈24世界px，缝隙 2px≈32世界px）
VERT_WALL_PX = 2.0          # 世界 px：竖直墙判定
CANVAS_W = 250.0
CANVAS_H = 99.0
MERGE_DY_PX = 1.5 * 16.0    # 世界 px 等价：24
MERGE_GAP_PX = 2.0 * 16.0   # 世界 px 等价：32
LADDER_BOTTOM_TOL = 60.0
LADDER_X_SLACK = 64.0     # 世界 px：允许梯子落在平台缝隙附近
LADDER_REACH = 400.0      # 世界 px：绳端到平台面的最大竖直距离（端点是悬空的）
LADDER_TOP_UP = 40.0
LADDER_TOP_DOWN = 120.0


def _seg(f):
    x1, y1 = float(f["x1"]), float(f["y1"])
    x2, y2 = float(f["x2"]), float(f["y2"])
    if x1 > x2:
        x1, y1, x2, y2 = x2, y2, x1, y1
    return x1, y1, x2, y2


def _standable(f) -> bool:
    x1, _y1, x2, _y2 = _seg(f)
    return (x2 - x1) >= VERT_WALL_PX


def _union_find(n: int):
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    return find, union


def build_graph(geom: dict, map_id: str) -> dict:
    """-> graph dict（可直接 json 落盘）"""
    fhs = list(geom.get("footholds") or [])
    idx_of = {}
    for f in fhs:
        try:
            key = tuple(f.get("path") or ())
            if key:
                idx_of[key] = fhs.index(f)
        except Exception:                              # noqa: BLE001
            pass
    stand = [(i, f) for i, f in enumerate(fhs) if _standable(f)]

    # ---- 1) 按几何邻接串链（prev/next 在本客户端不可用：462 个引用仅 21~32 个几何吻合）----
    find, union = _union_find(len(fhs))
    rows_all = sorted(((i, _seg(f)) for i, f in stand), key=lambda t: t[1][0])
    for a in range(len(rows_all)):
        ia, (ax1, ay1, ax2, ay2) = rows_all[a]
        for b in range(a + 1, len(rows_all)):
            ib, (bx1, by1, bx2, by2) = rows_all[b]
            if bx1 > ax2 + MERGE_GAP_PX:
                break                       # x 距离已超容差，后面更远
            dy = abs(((ay1 + ay2) / 2.0) - ((by1 + by2) / 2.0))
            gap = max(0.0, min(abs(bx1 - ax2), abs(ax1 - bx2)))
            overlap = min(ax2, bx2) - max(ax1, bx1)
            if dy <= MERGE_DY_PX and (gap <= MERGE_GAP_PX or overlap >= 0):
                union(ia, ib)
    chains = {}
    for i, f in stand:
        chains.setdefault(find(i), []).append(f)

    # ---- 2) 同层水平合并 ----
    nodes = []
    for _root, segs in chains.items():
        rows = sorted((_seg(s) for s in segs), key=lambda r: r[0])
        cur = []
        for r in rows:
            if not cur:
                cur = [r]
                continue
            px1, _py1, px2, py2 = cur[-1]
            x1, y1, x2, y2 = r
            dy = abs(((y1 + y2) / 2.0) - ((_py1 + py2) / 2.0))
            gap = x1 - px2
            if dy <= MERGE_DY_PX and gap <= MERGE_GAP_PX:
                cur.append(r)
            else:
                nodes.append(cur)
                cur = [r]
        if cur:
            nodes.append(cur)

    platforms = []
    for k, group in enumerate(nodes, start=1):
        xs = [r[0] for r in group] + [r[2] for r in group]
        ys = [(r[1] + r[3]) / 2.0 for r in group]
        platforms.append({
            "id": k,
            "x_min": round(min(xs), 1),
            "x_max": round(max(xs), 1),
            "y": round(sum(ys) / len(ys), 1),
            "length": round(max(xs) - min(xs), 1),
            "raw_lines": [{"x1": round(r[0], 1), "y1": round(r[1], 1),
                           "x2": round(r[2], 1), "y2": round(r[3], 1)} for r in group],
            "layer": 0,
        })
    # layer: 自底向上（y 越大越靠下）
    for layer, p in enumerate(sorted(platforms, key=lambda p: -p["y"]), start=1):
        p["layer"] = layer

    # ---- 3) 梯绳绑定 ----
    def surface_y(p, x):
        cand = []
        for ln in p["raw_lines"]:
            x1, y1, x2, y2 = ln["x1"], ln["y1"], ln["x2"], ln["y2"]
            dx = x2 - x1
            if abs(dx) < 1e-9:
                continue
            if min(x1, x2) <= x <= max(x1, x2):
                t = (x - x1) / dx
                cand.append(y1 + t * (y2 - y1))
        if not cand:
            return float(p["y"])
        return min(cand, key=lambda v: abs(v - p["y"]))

    ladders = []
    for k, lr in enumerate(geom.get("ladderRopes") or [], start=1):
        try:
            x = float(lr["x"])
            y1 = float(lr["y1"])
            y2 = float(lr["y2"])
        except Exception:                              # noqa: BLE001
            continue
        if y1 > y2:
            y1, y2 = y2, y1
        # 方向性最近绑定：绳索端点常见悬空，按"下方最近的底面 / 上方最近的顶面"绑
        bottom = top = None
        for slack in (16.0, LADDER_X_SLACK):
            cand = [p for p in platforms
                    if p["x_min"] - slack <= x <= p["x_max"] + slack]
            if not cand:
                continue
            if bottom is None:
                best = None
                for p in cand:
                    d = surface_y(p, x) - y2          # >0 表示平台在绳底下方
                    if -10.0 <= d <= LADDER_REACH and (best is None or d < best[0]):
                        best = (d, p["id"])
                if best is not None:
                    bottom = best[1]
            if top is None:
                best = None
                for p in cand:
                    d = y1 - surface_y(p, x)          # >0 表示平台在绳顶上方
                    if -10.0 <= d <= LADDER_REACH and (best is None or d < best[0]):
                        best = (d, p["id"])
                if best is not None:
                    top = best[1]
            if bottom is not None and top is not None:
                break
        ladders.append({"id": k, "x": round(x, 1), "y1": round(y1, 1), "y2": round(y2, 1),
                        "is_ladder": int(lr.get("l") or 0) != 0,
                        "bottom_platform_id": bottom, "top_platform_id": top})

    return {
        "schema": "cn-platform-graph-v1",
        "map_id": str(map_id),
        "miniMap": geom.get("miniMap"),
        "foothold_count": len(fhs),
        "standable_count": len(stand),
        "platforms": platforms,
        "ladders": ladders,
        "portals": list(geom.get("portals") or []),
        "life": list(geom.get("life") or []),
    }


def surface_y_at(platform: dict, x: float) -> float:
    cand = []
    for ln in platform.get("raw_lines") or []:
        x1, y1, x2, y2 = ln["x1"], ln["y1"], ln["x2"], ln["y2"]
        dx = x2 - x1
        if abs(dx) < 1e-9:
            continue
        if min(x1, x2) <= x <= max(x1, x2):
            cand.append(y1 + (x - x1) / dx * (y2 - y1))
    if not cand:
        return float(platform.get("y") or 0.0)
    return min(cand, key=lambda v: abs(v - float(platform.get("y") or 0.0)))


def load_or_build(data_dir: str, map_id: str, write: bool = True) -> dict:
    geom_path = os.path.join(data_dir, "geom", f"{map_id}.geom.json")
    with open(geom_path, encoding="utf-8") as f:
        geom = json.load(f)
    g = build_graph(geom, map_id)
    if write:
        out = os.path.join(data_dir, "graph")
        os.makedirs(out, exist_ok=True)
        p = os.path.join(out, f"{map_id}.graph.json")
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(g, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
    return g