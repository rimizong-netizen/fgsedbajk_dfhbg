"""窗口锚点定位: 标题栏模板匹配 -> 窗口外框 rect + 置信度

窗口模式下的坐标基准: 所有 ROI 都相对此 rect, 拖动窗口不失效。
置信度 < threshold 连续 K tick -> 上层判 WINDOW_LOST (禁止盲打)。

性能 (实测 2026-10-08): 全帧 matchTemplate = 222ms (模板仅34x200但输出图1.8M位置),
超过 10Hz 视觉周期预算 -> 稳态走"上次位置 ±margin 局部搜索"(约3ms),
局部低置信度或首帧/窗口被拖动 -> 全帧兜底一次性重捕 (约0.2s)。
"""
import yaml

import cv2
from core.imgio import imread_u
import numpy as np


class WindowAnchor:
    def __init__(self, cfg_path: str = "config/rois.yaml"):
        with open(cfg_path, encoding="utf-8") as f:
            self.cfg = yaml.safe_load(f)["window"]
        # 全屏模式: 游戏铺满画面 -> box=整帧, 不依赖标题栏模板
        self.fullscreen = bool(self.cfg.get("fullscreen", False))
        self.tmpl = None
        if not self.fullscreen:
            self.tmpl = imread_u(self.cfg["anchor_template"])
            if self.tmpl is None:
                raise FileNotFoundError(self.cfg["anchor_template"])
        self.W, self.H = self.cfg["size"]
        self._std = float(self.tmpl.std()) if self.tmpl is not None else 0.0
        if self.tmpl is not None and self._std < 8.0:
            raise ValueError(f"锚点模板方差过低(std={self._std:.1f}), 疑似纯色退化模板, 重新标定")
        self._th, self._tw = (self.tmpl.shape[:2] if self.tmpl is not None
                              else (0, 0))

    @property
    def threshold(self) -> float:
        return float(self.cfg["match_threshold"])

    @property
    def template_std(self) -> float:
        return self._std

    def locate(self, frame, prev=None, margin: int = 100):
        """-> (x, y, w, h, conf) 窗口外框; conf 低于 threshold 即视为丢失

        prev=(x, y) 上次锚点位置: 局部邻域搜索 (毫秒级, 稳态路径);
        无 prev / 局部低置信度 (窗口被拖动等) -> 全帧兜底重捕。
        """
        if self.fullscreen:
            h, w = frame.shape[:2]
            return 0, 0, w, h, 1.0
        if prev is not None:
            hit = self._match_region(frame, int(prev[0]), int(prev[1]), margin)
            if hit is not None:
                x, y, conf = hit
                if conf >= self.threshold:
                    return x, y, self.W, self.H, conf
        return self._match_full(frame)

    def _match_full(self, frame):
        res = cv2.matchTemplate(frame, self.tmpl, cv2.TM_CCOEFF_NORMED)
        _, conf, _, loc = cv2.minMaxLoc(res)
        if not np.isfinite(conf):
            conf = -1.0
        return loc[0], loc[1], self.W, self.H, float(conf)

    def _match_region(self, frame, px: int, py: int, margin: int):
        """上次位置 ±margin 邻域匹配; 邻域装不下模板返回 None (交给全帧)"""
        h, w = frame.shape[:2]
        x0 = max(0, px - margin)
        y0 = max(0, py - margin)
        x1 = min(w, px + self._tw + margin)
        y1 = min(h, py + self._th + margin)
        if x1 - x0 < self._tw or y1 - y0 < self._th:
            return None
        roi = frame[y0:y1, x0:x1]
        res = cv2.matchTemplate(roi, self.tmpl, cv2.TM_CCOEFF_NORMED)
        _, conf, _, loc = cv2.minMaxLoc(res)
        if not np.isfinite(conf):
            conf = -1.0
        return x0 + loc[0], y0 + loc[1], float(conf)
