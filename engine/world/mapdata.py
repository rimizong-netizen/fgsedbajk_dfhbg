# -*- coding: utf-8 -*-
"""官方地图数据（Map.wz 解包产物）—— canvas ↔ 世界坐标 ↔ 台沿吸附

数据来源（离线解包，只读）：
    <data_dir>\\geom\\<id>.geom.json      台沿/绳梯/传送门/life + miniMap 参数
    <data_dir>\\maps\\<id>.png            官方小地图 canvas 底图（真实像素尺寸）

换算（与《01_小地图定位与世界坐标解算》第 5.1 节一致）：
    world_x = canvas_x * miniMap.width  / canvas_w - miniMap.centerX
    world_y = canvas_y * miniMap.height / canvas_h - miniMap.centerY
反向：
    canvas_x = (world_x + centerX) * canvas_w / width
    canvas_y = (world_y + centerY) * canvas_h / height

台沿吸附（第 6.1 节）：只在 X 覆盖到的台沿里取 **Y 最接近当前 y** 的一条；
**只吸 Y、不动 X**。本模块不参与导航判定，只提供确定性换算。
"""
from __future__ import annotations

import json
import os
from bisect import bisect_left

try:
    import cv2
except Exception:                                        # noqa: BLE001
    cv2 = None


class OfficialMap:
    """一张官图的几何 + canvas。缺 geom 文件时构造失败（调用方据此降级）。"""

    def __init__(self, data_dir: str, map_id: str):
        self.map_id = str(map_id)
        self.data_dir = data_dir
        self.geom_path = os.path.join(data_dir, "geom", f"{self.map_id}.geom.json")
        self.png_path = os.path.join(data_dir, "maps", f"{self.map_id}.png")
        if not os.path.exists(self.geom_path):
            raise FileNotFoundError(self.geom_path)

        with open(self.geom_path, encoding="utf-8") as f:
            self.geom = json.load(f)

        mm = self.geom.get("miniMap") or {}
        self.center_x = float(mm.get("centerX") or 0.0)
        self.center_y = float(mm.get("centerY") or 0.0)
        self.world_w = float(mm.get("width") or 0.0)
        self.world_h = float(mm.get("height") or 0.0)
        self.mag = mm.get("mag")

        self.canvas = None
        self.canvas_w = 0
        self.canvas_h = 0
        if cv2 is not None and os.path.exists(self.png_path):
            img = cv2.imread(self.png_path)
            if img is not None:
                self.canvas = img
                self.canvas_h, self.canvas_w = img.shape[:2]

        self.footholds = [f for f in (self.geom.get("footholds") or [])
                          if f.get("x1") is not None and f.get("y1") is not None]
        self.ladders = list(self.geom.get("ladderRopes") or [])
        self.portals = list(self.geom.get("portals") or [])
        self.life = list(self.geom.get("life") or [])
        self._idx = None                 # 延迟构建 (x1, x2, y1, y2, fh) 列表

    # ------------------------------------------------------------------ 换算
    @property
    def calibratable(self) -> bool:
        """四要素齐全才能做世界坐标换算（canvas 尺寸 + miniMap 宽高）。"""
        return bool(self.canvas_w and self.canvas_h and self.world_w and self.world_h)

    def canvas_to_world(self, cx: float, cy: float) -> tuple:
        if not self.calibratable:
            return None
        return (cx * self.world_w / self.canvas_w - self.center_x,
                cy * self.world_h / self.canvas_h - self.center_y)

    def world_to_canvas(self, wx: float, wy: float) -> tuple:
        if not self.calibratable:
            return None
        return ((wx + self.center_x) * self.canvas_w / self.world_w,
                (wy + self.center_y) * self.canvas_h / self.world_h)

    # ------------------------------------------------------------------ 台沿
    def _build_index(self) -> None:
        rows = []
        for f in self.footholds:
            x1, x2 = float(f["x1"]), float(f["x2"])
            if x1 > x2:
                x1, x2 = x2, x1
            rows.append((x1, x2, float(f["y1"]), float(f["y2"]), f))
        rows.sort(key=lambda r: r[0])
        self._idx = (rows, [r[0] for r in rows])

    def nearest_surface(self, wx: float, wy: float, x_slack: float = 0.0) -> tuple:
        """-> (surface_y | None, foothold | None)

        在 x 覆盖 wx(±slack) 的台沿里，取表面 y 与 wy 差距最小的一条（线性插值）。
        """
        if self._idx is None:
            self._build_index()
        rows, x1s = self._idx
        if not rows:
            return None, None
        # 只扫插入点附近（footholds 按 x1 排序，长图也够用）
        lo = bisect_left(x1s, wx - 8000.0)
        hi = bisect_left(x1s, wx + x_slack + 1.0)
        best = None
        for k in range(max(0, lo), min(len(rows), hi)):
            x1, x2, y1, y2, f = rows[k]
            if not (x1 - x_slack <= wx <= x2 + x_slack):
                continue
            t = 0.0 if x2 <= x1 else min(1.0, max(0.0, (wx - x1) / (x2 - x1)))
            y = y1 + (y2 - y1) * t
            d = abs(y - wy)
            if best is None or d < best[0]:
                best = (d, y, f)
        if best is None:
            return None, None
        return best[1], best[2]

    def snap(self, wx: float, wy: float, foot_offset: float = 0.0,
             x_slack: float = 0.0) -> tuple:
        """-> (snapped_wx, snapped_wy, foothold | None)。仅吸附 Y（X 原样返回）。"""
        y, f = self.nearest_surface(wx, wy, x_slack=x_slack)
        if y is None:
            return wx, wy, None
        return wx, y - foot_offset, f


    # ------------------------------------------------------------------ 归属
    def build_attribution(self, route_map, tol_px: float = 6.0) -> int:
        """把官方台沿归属到路线平台：给每条 foothold 打 `_pid`（平台 id）。

        规则（整段重叠，纯几何，一次构建）：
          · 把每条 foothold 的两端换算到 canvas 坐标；
          · 若它的 x 区间与某平台 x 区间有重叠，且两者 y 差 <= tol_px -> 候选；
          · 一条台沿只归属给 y 差最小的平台。
        返回成功归属的台沿条数。
        """
        if route_map is None or not self.calibratable:
            return 0
        plats = list(getattr(route_map, "platforms", []) or [])
        if not plats:
            return 0
        # 平台 -> canvas 区间
        pinfo = []
        for p in plats:
            try:
                pinfo.append((float(p.x0), float(p.x1), float(p.y),
                              int(getattr(p, "id", -1))))
            except Exception:                          # noqa: BLE001
                continue
        n = 0
        for f in self.footholds:
            try:
                c1 = self.world_to_canvas(float(f["x1"]), float(f["y1"]))
                c2 = self.world_to_canvas(float(f["x2"]), float(f["y2"]))
            except Exception:                          # noqa: BLE001
                continue
            if c1 is None or c2 is None:
                continue
            fx0, fx1 = (c1[0], c2[0]) if c1[0] <= c2[0] else (c2[0], c1[0])
            fy = (c1[1] + c2[1]) / 2.0
            best = None
            for px0, px1, py, pid in pinfo:
                if fx1 < px0 - 1.0 or fx0 > px1 + 1.0:
                    continue                        # x 不重叠
                d = abs(fy - py)
                if d > tol_px:
                    continue
                if best is None or d < best[0]:
                    best = (d, pid)
            if best is None:
                f.pop("_pid", None)
                f.pop("_pd", None)
            else:
                f["_pid"] = best[1]
                f["_pd"] = round(best[0], 2)
                n += 1
        return n

def resolve_data_dir(data_dir: str) -> str:
    """相对路径按 engine 根解析（也允许 D:/... 这样的绝对路径）。"""
    d = str(data_dir or "")
    if not d:
        return d
    if os.path.isabs(d) and os.path.exists(d):
        return d
    here = os.path.dirname(os.path.abspath(__file__))          # engine/world/
    eng = os.path.dirname(here)                                # engine/
    for base in (eng, os.path.dirname(eng)):
        cand = os.path.join(base, d)
        if os.path.exists(cand):
            return cand
    return os.path.join(eng, d)


def load_map(data_dir: str, map_id: str):
    """加载失败返回 None（调用方降级为"无官方数据"模式）。"""
    try:
        # 官方完整数据集可能放在 KINGSMAN_MAP_DATA / C:/mxd-map-full 等外部目录
        # （和 newmap/mapdata.py 共用同一条回退链）；只认 data/world 会让
        # 101030103 这类没内置的图整条官方几何/视口对齐失效（黄点偏差、导航崩）。
        try:
            from newmap.mapdata import resolve_data_dir_for
            root = resolve_data_dir_for(str(map_id), data_dir)
        except Exception:  # noqa: BLE001
            root = resolve_data_dir(data_dir)
        return OfficialMap(root, map_id)
    except Exception:                                    # noqa: BLE001
        return None
