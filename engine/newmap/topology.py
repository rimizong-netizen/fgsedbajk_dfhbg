# -*- coding: utf-8 -*-
"""新·拓扑层：从官方 geom 生成"平台 / 绳索 / 传送门"（canvas 坐标）

比旧实现强调两点（呼应文档 04）：
  · 平台 = 可站立 foothold 的**几何邻接聚类**（Δy 与缝隙都在 canvas 尺度判定），保留 raw_lines
  · 绳索 = 记录 canvas x / 上下端 y / 上下平台绑定（方向性最近）
"""
from __future__ import annotations

from .mapdata import MapData

# canvas 尺度的聚类阈值（1 canvas px ≈ 16 世界 px）
MERGE_DY_PX = 1.6
MERGE_GAP_PX = 2.2
LADDER_X_SLACK = 4.0          # 绑定时允许的横向误差
LADDER_REACH = 26.0           # 绳端到台面的最大竖直距离（canvas px）


class Platform:
    __slots__ = ("id", "cx0", "cx1", "cy", "lines", "length")

    def __init__(self, pid, cx0, cx1, cy, lines):
        self.id = int(pid)
        self.cx0, self.cx1 = float(cx0), float(cx1)
        self.cy = float(cy)
        self.lines = lines                      # [[x1,y1,x2,y2]...] canvas
        self.length = self.cx1 - self.cx0

    def surface_y(self, cx: float) -> float:
        cand = []
        for x1, y1, x2, y2 in self.lines:
            if abs(x2 - x1) < 1e-6:
                continue
            if min(x1, x2) <= cx <= max(x1, x2):
                cand.append(y1 + (y2 - y1) * (cx - x1) / (x2 - x1))
        if not cand:
            return self.cy
        return min(cand, key=lambda v: abs(v - self.cy))

    def contains(self, cx: float, slack: float = 0.0) -> bool:
        return self.cx0 - slack <= cx <= self.cx1 + slack


class Rope:
    __slots__ = ("id", "cx", "cy_top", "cy_bot", "up", "down", "is_ladder")

    def __init__(self, rid, cx, cy_top, cy_bot, up, down, is_ladder):
        self.id = int(rid)
        self.cx = float(cx)
        self.cy_top = float(cy_top)
        self.cy_bot = float(cy_bot)
        self.up = up
        self.down = down
        self.is_ladder = bool(is_ladder)


class Portal:
    __slots__ = ("id", "cx", "cy", "tm", "tn")

    def __init__(self, pid, cx, cy, tm, tn):
        self.id = int(pid)
        self.cx, self.cy = float(cx), float(cy)
        self.tm, self.tn = tm, tn


class Topology:
    def __init__(self, md: MapData):
        self.md = md
        self.platforms: list[Platform] = []
        self.ropes: list[Rope] = []
        self.portals: list[Portal] = []
        self._build()

    # ---------------- 构建 ----------------
    def _build(self):
        md = self.md
        segs = []
        for f in md.footholds:
            try:
                x1, y1 = float(f["x1"]), float(f["y1"])
                x2, y2 = float(f["x2"]), float(f["y2"])
            except Exception:                          # noqa: BLE001
                continue
            if abs(x2 - x1) < 2.0:                      # 竖直墙，不可站
                continue
            c1 = md.to_canvas(x1, y1)
            c2 = md.to_canvas(x2, y2)
            if c1 is None or c2 is None:
                continue
            a, b = (c1, c2) if c1[0] <= c2[0] else (c2, c1)
            segs.append((a[0], a[1], b[0], b[1]))
        segs.sort(key=lambda s: s[0])

        # 几何邻接聚类（并查集）
        parent = list(range(len(segs)))

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for i in range(len(segs)):
            x1, y1, x2, y2 = segs[i]
            for j in range(i + 1, len(segs)):
                a1, b1, c1, d1 = segs[j]
                if a1 > x2 + MERGE_GAP_PX:
                    break
                if abs(((y1 + y2) / 2) - ((b1 + d1) / 2)) <= MERGE_DY_PX:
                    gap = max(0.0, a1 - x2)
                    ov = min(x2, c1) - max(x1, a1)
                    if gap <= MERGE_GAP_PX or ov >= 0:
                        union(i, j)

        groups = {}
        for i, s in enumerate(segs):
            groups.setdefault(find(i), []).append(s)
        plats = []
        for _r, g in groups.items():
            xs = [s[0] for s in g] + [s[2] for s in g]
            ys = [(s[1] + s[3]) / 2 for s in g]
            lines = [[round(s[0], 2), round(s[1], 2), round(s[2], 2), round(s[3], 2)]
                     for s in g]
            plats.append((min(xs), max(xs), sum(ys) / len(ys), lines))
        plats.sort(key=lambda t: (-t[2], t[0]))
        self.platforms = [Platform(i, x0, x1, y, ln)
                          for i, (x0, x1, y, ln) in enumerate(plats)]

        # 绳索：canvas x + 上下平台（方向性最近）
        for k, ld in enumerate(md.ladders):
            try:
                c_top = md.to_canvas(float(ld["x"]), float(ld["y1"]))
                c_bot = md.to_canvas(float(ld["x"]), float(ld["y2"]))
            except Exception:                          # noqa: BLE001
                continue
            cx = c_top[0]
            yt, yb = min(c_top[1], c_bot[1]), max(c_top[1], c_bot[1])
            up = down = None
            best_dn = None
            best_up = None
            for p in self.platforms:
                if not p.contains(cx, LADDER_X_SLACK):
                    continue
                sy = p.surface_y(cx)
                dn = sy - yb                      # 平台在绳底下方
                if -1.0 <= dn <= LADDER_REACH and (best_dn is None or dn < best_dn[0]):
                    best_dn = (dn, p.id)
                upv = yt - sy                     # 平台在绳顶上方
                if -1.0 <= upv <= LADDER_REACH and (best_up is None or upv < best_up[0]):
                    best_up = (upv, p.id)
            if best_dn:
                down = best_dn[1]
            if best_up:
                up = best_up[1]
            self.ropes.append(Rope(k, cx, yt, yb, up, down,
                                   bool(int(ld.get("l") or 0))))

        # 传送门
        for k, pt in enumerate(md.portals):
            try:
                c = md.to_canvas(float(pt["x"]), float(pt["y"]))
            except Exception:                          # noqa: BLE001
                continue
            self.portals.append(Portal(k, c[0], c[1], pt.get("tm"), pt.get("tn")))

    # ---------------- 查询 ----------------
    def plat(self, pid):
        for p in self.platforms:
            if p.id == int(pid):
                return p
        return None

    def nearest_platform(self, cx: float, cy: float, y_tol: float = 6.0):
        best = None
        for p in self.platforms:
            dx = 0.0 if p.cx0 <= cx <= p.cx1 else min(abs(cx - p.cx0), abs(cx - p.cx1))
            dy = abs(p.surface_y(cx) - cy)
            if dy > y_tol and dx > 2.0:
                continue
            sc = (dx, dy)
            if best is None or sc < best[0]:
                best = (sc, p)
        return best[1] if best else None

    def rope_at(self, cx: float, tol: float = 2.0):
        best = None
        for r in self.ropes:
            d = abs(r.cx - cx)
            if d <= tol and (best is None or d < best[0]):
                best = (d, r)
        return best[1] if best else None