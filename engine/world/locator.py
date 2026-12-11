# -*- coding: utf-8 -*-
"""位置解算：黄点(小地图像素) -> canvas -> 世界坐标 -> 官方台沿吸附

零接线用途：只把结果写进日志/状态（`[world] ...`），不改任何导航判定。
"""
from __future__ import annotations


class WorldLocator:
    """把"小地图里的黄点"换算成世界坐标（含官方台沿 Y 吸附）。"""

    def __init__(self, omap, *, foot_offset: float = 45.0, x_slack: float = 0.0,
                 crop_offset=(0, 0), canvas_scale=None):
        self.omap = omap
        self.foot_offset = float(foot_offset)
        self.x_slack = float(x_slack)
        self.off_x, self.off_y = int(crop_offset[0]), int(crop_offset[1])
        self.scale = canvas_scale          # None -> 用 "视口尺寸与 canvas 一致" 假设
        self.last = None

    def update(self, dot_x, dot_y, crop_size=None):
        """dot 为小地图裁剪坐标（我们现有的 route 坐标空间）。-> dict | None"""
        o = self.omap
        if o is None or not o.calibratable or dot_x is None:
            return None
        sx, sy = self.scale if self.scale else (1.0, 1.0)
        cx = (float(dot_x) + self.off_x) * sx
        cy = (float(dot_y) + self.off_y) * sy
        w = o.canvas_to_world(cx, cy)
        if w is None:
            return None
        wx, wy = w
        s_wx, s_wy, fh = o.snap(wx, wy, foot_offset=self.foot_offset,
                                x_slack=self.x_slack)
        self.last = {
            "canvas": (cx, cy), "world": (wx, wy), "snapped": (s_wx, s_wy),
            "foothold": fh, "dy_snap": (s_wy - wy) if fh is not None else None,
        }
        return self.last

    def as_status(self) -> dict:
        """给状态行/日志用的扁平字段。"""
        if not self.last:
            return {}
        cx, cy = self.last["canvas"]
        wx, wy = self.last["world"]
        sx, sy = self.last["snapped"]
        fh = self.last["foothold"]
        return {
            "wc": (int(round(cx)), int(round(cy))),
            "ww": (int(round(wx)), int(round(wy))),
            "ws": (int(round(sx)), int(round(sy))),
            "wfh": (fh.get("prev"), fh.get("next")) if fh else None,
        }