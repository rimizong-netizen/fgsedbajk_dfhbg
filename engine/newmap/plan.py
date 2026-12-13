# -*- coding: utf-8 -*-
"""新·规划与滤波（一页 UI 用）：A* 走手绘路线；Kalman 一维位置滤波

规划只在**你画的**平台/连接/绳索图上走（呼应"手动选平台形成闭环"）：
  · 节点 = 平台 id
  · 边   = 你画的 links（walk/jump/drop，有向）+ ropes（双向，但要按上下方向走）
  · 代价 = 步行距离（canvas px）/ 动作固定代价
这样不会出现"自动绕路"的观感。
"""
from __future__ import annotations

import heapq
import math

WALK_S_PER_PX = 1.0 / 7.8      # canvas px -> 秒
COST = {"walk": 0.0, "jump": 0.7, "drop": 0.4, "rope_up": 2.2, "rope_down": 1.4,
        "portal": 0.6, "teleport": 0.7}


class RoutePlanner:
    def __init__(self, route):
        self.route = route
        self._adj = {}
        for x in route.links:
            c = COST.get(x["kind"], 0.5) + abs(float(x["bx"]) - float(x["ax"])) * WALK_S_PER_PX
            self._adj.setdefault(x["a"], []).append((x["b"], c, x["kind"], x))
        for r in route.ropes:
            up, dn = r.get("up"), r.get("down")
            if up is None or dn is None:
                continue
            self._adj.setdefault(dn, []).append((up, COST["rope_up"], "rope_up", r))
            self._adj.setdefault(up, []).append((dn, COST["rope_down"], "rope_down", r))

    def path(self, a: int, b: int):
        """-> [(from, to, kind, extra), ...] | None"""
        a, b = int(a), int(b)
        if a == b:
            return []
        best = {a: 0.0}
        prev = {}
        heap = [(0.0, a)]
        while heap:
            cost, cur = heapq.heappop(heap)
            if cost > best.get(cur, 1e18):
                continue
            if cur == b:
                break
            for nxt, c, kind, extra in self._adj.get(cur, ()):
                nc = cost + c
                if nc < best.get(nxt, 1e18):
                    best[nxt] = nc
                    prev[nxt] = (cur, kind, extra)
                    heapq.heappush(heap, (nc, nxt))
        if b not in best:
            return None
        out = []
        cur = b
        while cur != a:
            p, kind, extra = prev[cur]
            out.append((p, cur, kind, extra))
            cur = p
        out.reverse()
        return out

    # ---------------- 整圈闭环规划（P1-7） ----------------
    def plan_patrol(self, patrol, closed: bool = True) -> dict:
        """按巡逻顺序规划整圈（含末点回首点）

        返回 {"segments":[{a,b,path,ok}], "full_path":[...], "broken":[(a,b)],
              "ok": bool}
        """
        pts = [int(x) for x in (patrol or [])]
        res = {"segments": [], "full_path": [], "broken": [], "ok": False}
        if len(pts) < 2:
            return res
        pairs = [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
        if closed:
            pairs.append((pts[-1], pts[0]))
        for a, b in pairs:
            seg = [] if a == b else self.path(a, b)
            ok = seg is not None
            res["segments"].append({"a": a, "b": b, "path": seg, "ok": ok})
            if ok:
                res["full_path"].extend(seg)
            else:
                res["broken"].append((a, b))
        res["ok"] = (not res["broken"]) and bool(res["segments"])
        return res

    def describe_patrol(self, res: dict) -> str:
        """整圈摘要（一行）"""
        if not res or not res.get("segments"):
            return "整圈规划: 巡逻点不足（至少 2 个）"
        if res.get("broken"):
            first = res["broken"][0]
            return (f"整圈规划: 存在 {len(res['broken'])} 处断点"
                    f"（首个 p{first[0]}→p{first[1]}）")
        return f"整圈规划: 可达（共 {len(res['segments'])} 段）"

    def describe(self, path) -> str:
        if path is None:
            return "无路（平台之间还没画连接/绳索）"
        if not path:
            return "同一平台"
        parts = []
        for a, b, kind, _x in path:
            k = {"walk": "走", "jump": "跳", "drop": "下跳",
                 "rope_up": "爬梯↑", "rope_down": "爬梯↓",
                 "portal": "传送门", "teleport": "瞬移"}.get(kind, kind)
            parts.append(f"{k} p{a}→p{b}")
        return " | ".join(parts)


class Kalman1D:
    """文档 01 第 7 节的 InputAwareHorizontalKalman（x, vx 两状态）"""

    WALK_V = 125.0 / 16.0
    IDLE_ZERO_S = 0.15
    K_REANCHOR = 2.25

    def __init__(self):
        self.x = None
        self.vx = 0.0
        self.p00, self.p01, self.p11 = 4.0, 0.0, 25.0
        self.t = 0.0
        self.dirn = 0
        self.last_in = None
        self.holds = 0
        self.fixes = 0
        self.anchors = 0

    def update(self, z, now, dirn):
        d = -1 if dirn == "left" else (1 if dirn == "right" else 0)
        if d:
            self.last_in = now
        self.dirn = d
        if self.x is None:
            self.x, self.vx, self.t = float(z), 0.0, now
            self.anchors += 1
            return self.x
        dt = max(0.0, min(1.0, now - self.t))
        self.t = now
        if self.dirn:
            self.vx += (self.dirn * self.WALK_V - self.vx) * min(1.0, dt * 6.0)
        elif self.last_in is not None and (now - self.last_in) >= self.IDLE_ZERO_S:
            self.vx = 0.0
        self.x += self.vx * dt
        self.p00 += 2 * dt * self.p01 + dt * dt * self.p11 + 0.06 ** 2
        self.p01 += dt * self.p11
        self.p11 += 4.0 ** 2
        lo, hi = float(z) - 0.5, float(z) + 0.5
        if lo <= self.x <= hi:
            self.holds += 1
            return self.x
        if abs(self.vx) < 0.5 and abs(self.x - float(z)) <= 1.0:
            self.holds += 1
            return self.x
        eff = lo if self.x < lo else hi
        innov = eff - self.x
        step = abs(self.vx) * max(dt, 1e-3) + 0.6
        if abs(innov) > self.K_REANCHOR * max(step, 1.0):
            self.x, self.vx = float(z), 0.0
            self.p00, self.p01, self.p11 = 1.0, 0.0, 4.0
            self.anchors += 1
            return self.x
        R = (1 / 12 ** 0.5) ** 2 + 0.8 ** 2
        S = self.p00 + R
        k0, k1 = self.p00 / S, self.p01 / S
        self.x += k0 * innov
        self.vx += k1 * innov
        self.x = min(max(self.x, lo), hi)
        self.p00 = max((1 - k0) * self.p00, 1e-3)
        self.p01 = (1 - k0) * self.p01
        self.p11 = max(self.p11 - k1 * self.p01, 1e-3)
        self.fixes += 1
        return self.x