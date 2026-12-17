# -*- coding: utf-8 -*-
"""新·地图数据层（只依赖官方解包产物，不依赖任何旧代码）

数据目录（默认 engine/data/world，可用 D:/mxd-map-full）：
    geom/<map>.geom.json   台沿(footholds)/绳索(ladderRopes)/传送门(portals)/miniMap
    maps/<map>.png         官方小地图（canvas，像素尺寸即 canvas 尺寸）

坐标约定（与文档 01 一致）：
    canvas 像素  ── 1 px ≈ 16 世界 px
    world_x = canvas_x*width/canvas_w - centerX
    world_y = canvas_y*height/canvas_h - centerY
"""
from __future__ import annotations

import json
import os

import cv2


def _engine_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# 外部完整数据集候选（本机实测 D:/mxd-map-full 有 16366 张 geom）
_EXTERNAL_DIRS = ("D:/mxd-map-full", "D:/mxd-map", "E:/mxd-map-full",
                  "E:/mxd-map", "C:/mxd-map-full")


def _data_candidates(d: str | None = None) -> list:
    """按优先级列出候选数据目录（去重、只保留字符串）"""
    raw = []
    env = os.environ.get("KINGSMAN_MAP_DATA") or ""
    if env.strip():
        raw.append(env.strip())
    if d:
        raw.append(str(d))
    raw.append("data/world")
    raw.extend(_EXTERNAL_DIRS)
    out, seen = [], set()
    for c in raw:
        if not c:
            continue
        paths = []
        if os.path.isabs(c):
            paths = [c]
        else:
            for base in (_engine_root(), os.path.dirname(_engine_root())):
                paths.append(os.path.join(base, c))
            paths.append(os.path.join(_engine_root(), c))
        for p in paths:
            k = os.path.normcase(os.path.abspath(p))
            if k in seen:
                continue
            seen.add(k)
            out.append(p)
    return out


def resolve_data_dir(d: str | None = None) -> str:
    """存在即用（第一个存在的目录），都不存在则回落 engine/data/world"""
    for p in _data_candidates(d):
        if os.path.isdir(p):
            return p
    return os.path.join(_engine_root(), str(d or "data/world"))


def resolve_data_dir_for(map_id: str, d: str | None = None) -> str:
    """返回**真正含**该 map_id geom 的目录；都没有则回落 resolve_data_dir()"""
    mid = str(map_id)
    for p in _data_candidates(d):
        if os.path.exists(os.path.join(p, "geom", f"{mid}.geom.json")):
            return p
    return resolve_data_dir(d)


class MapData:
    """一张图的官方数据 + canvas↔world 换算。"""

    def __init__(self, map_id: str, data_dir: str | None = None):
        self.map_id = str(map_id)
        # 自动挑「确实有这张图」的数据目录（内置 1 张 → 外部完整数据集）
        self.root = resolve_data_dir_for(self.map_id, data_dir)
        self.geom_path = os.path.join(self.root, "geom", f"{self.map_id}.geom.json")
        self.png_path = os.path.join(self.root, "maps", f"{self.map_id}.png")
        if not os.path.exists(self.geom_path):
            raise FileNotFoundError(self.geom_path)
        with open(self.geom_path, encoding="utf-8") as f:
            self.geom = json.load(f)
        mm = self.geom.get("miniMap") or {}
        self.center_x = float(mm.get("centerX") or 0.0)
        self.center_y = float(mm.get("centerY") or 0.0)
        self.width = float(mm.get("width") or 0.0)
        self.height = float(mm.get("height") or 0.0)
        self.canvas = None
        if os.path.exists(self.png_path):
            with open(self.png_path, "rb") as f:
                self.canvas = cv2.imdecode(
                    __import__("numpy").frombuffer(f.read(), dtype="uint8"),
                    cv2.IMREAD_COLOR)
        if self.canvas is not None:
            self.canvas_h, self.canvas_w = self.canvas.shape[:2]
        else:
            self.canvas_w, self.canvas_h = 250, 99
        self.footholds = list(self.geom.get("footholds") or [])
        self.ladders = list(self.geom.get("ladderRopes") or [])
        self.portals = list(self.geom.get("portals") or [])

    # ---------------- 换算 ----------------
    @property
    def ok(self) -> bool:
        return bool(self.canvas_w and self.canvas_h and self.width and self.height)

    def to_world(self, cx: float, cy: float):
        if not self.ok:
            return None
        return (cx * self.width / self.canvas_w - self.center_x,
                cy * self.height / self.canvas_h - self.center_y)

    def to_canvas(self, wx: float, wy: float):
        if not self.ok:
            return None
        return ((wx + self.center_x) * self.canvas_w / self.width,
                (wy + self.center_y) * self.canvas_h / self.height)

    # ---------------- 台沿 ----------------
    def surface_y_world(self, wx: float):
        """在某世界 x 处，返回 (最接近的台沿表面 y, 该台沿) —— 文档 6.1：只吸 Y"""
        best = None
        for f in self.footholds:
            try:
                x1, x2 = float(f["x1"]), float(f["x2"])
                y1, y2 = float(f["y1"]), float(f["y2"])
            except Exception:                          # noqa: BLE001
                continue
            lo, hi = (x1, x2) if x1 <= x2 else (x2, x1)
            if not (lo - 1.0 <= wx <= hi + 1.0):
                continue
            t = 0.0 if hi == lo else min(1.0, max(0.0, (wx - lo) / (hi - lo)))
            y = y1 + (y2 - y1) * t if x1 <= x2 else y1 + (y2 - y1) * (1 - t)
            d = abs(y)
            if best is None or d < best[0]:
                best = (d, y, f)
        if best is None:
            return None, None
        return best[1], best[2]