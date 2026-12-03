# -*- coding: utf-8 -*-
"""怪物血条检测 (绿色种子法) —— 移植麦嘟嘟的 detect_monster_hp_bars_by_green_seed

上游参数 (config_default.yaml):  attack.hp_bar_color: [71, 204, 64]   # BGR
上游实现 (ghidra):                __main____detect_monster_hp_bars_by_green_seed (291KB)

比模板匹配稳的原因: 血条是**纯色横条**, 不受怪物动画帧/朝向/遮挡影响;
只要血条一出现, 位置就是怪物头顶 -> 极少误报。

⚠️ 实测结论 (2026-11-01, 国服怀旧 野猪的领土):
    整帧按 [71,204,64] 严格匹配 = 0 像素 (tol 60 只有 42 个散点, 无一成块)
    -> **这版客户端平时不显示怪物血条** (多半只在受击瞬间/特定怪显示)。
    所以它默认是"可选引擎", 不参与默认 hybrid; 换版本或换怪时打开即可。

接口与 MimiMobDetector 一致:
    .count / .threshold / .detect(frame) -> [{name,x,y,w,h,box,conf}] / .close()
    .center_coords = False
"""
from __future__ import annotations

import numpy as np

# 上游默认血条颜色 (BGR)
DEFAULT_BGR = (71, 204, 64)


class HpBarMobDetector:
    """绿色血条 -> 怪物位置 (血条正下方就是怪)"""

    def __init__(self, bgr=DEFAULT_BGR, tol=38, min_w=16, max_w=90,
                 min_h=2, max_h=10, aspect=2.6, min_fill=0.55,
                 head_offset=6, conf=0.9, verbose=True, **_ignored):
        self.bgr = tuple(int(v) for v in (bgr or DEFAULT_BGR))
        self.tol = int(tol)
        self.min_w, self.max_w = int(min_w), int(max_w)
        self.min_h, self.max_h = int(min_h), int(max_h)
        self.aspect = float(aspect)
        self.min_fill = float(min_fill)
        self.head_offset = int(head_offset)
        self.conf = float(conf)
        self.threshold = self.conf
        self.center_coords = False
        self.count = 1
        self.loaded_dirs = [("hpbar", 1)]
        self._closed = False
        if verbose:
            print(f"[hpbar] 血条检测: BGR={self.bgr} tol={self.tol} "
                  f"宽 {self.min_w}~{self.max_w} 高 {self.min_h}~{self.max_h}")

    def _mask(self, frame):
        import cv2
        f = frame[:, :, :3].astype(np.int16)
        lo = np.array([max(0, c - self.tol) for c in self.bgr], np.int16)
        hi = np.array([min(255, c + self.tol) for c in self.bgr], np.int16)
        m = np.all((f >= lo) & (f <= hi), axis=2).astype(np.uint8) * 255
        # 横条: 先横着闭一下 (补齐抗锯齿造成的断点), 再竖着开 (去掉散点)
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE,
                             cv2.getStructuringElement(cv2.MORPH_RECT, (5, 1)))
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN,
                             cv2.getStructuringElement(cv2.MORPH_RECT, (1, 2)))
        return m

    def detect(self, frame):
        if frame is None or self._closed:
            return []
        import cv2
        H, W = frame.shape[:2]
        m = self._mask(frame)
        n, _lab, stats, cents = cv2.connectedComponentsWithStats(m, 8)
        out = []
        for i in range(1, n):
            x, y, w, h, area = [int(v) for v in stats[i]]
            if not (self.min_w <= w <= self.max_w):
                continue
            if not (self.min_h <= h <= self.max_h):
                continue
            if w / float(max(1, h)) < self.aspect:
                continue
            if area / float(max(1, w * h)) < self.min_fill:
                continue
            cx = int(round(cents[i][0]))
            top = y + h + self.head_offset
            bw, bh = max(8, w), max(8, h * 3)
            bx = max(0, min(W - 2, cx - bw // 2))
            by = max(0, min(H - 2, top))
            out.append({"name": "mob", "x": bx, "y": by,
                        "w": min(bw, W - bx), "h": min(bh, H - by),
                        "box": (bx, by, min(bw, W - bx), min(bh, H - by)),
                        "conf": float(min(1.0, 0.6 + 0.4 * min(1.0, area / 300.0)))})
        out.sort(key=lambda d: -d["conf"])
        return out

    def self_test(self, frame) -> int:
        """诊断用: 这一帧有多少"像血条"的绿色像素块 (不经过尺寸过滤)"""
        import cv2
        m = self._mask(frame)
        n, _l, stats, _c = cv2.connectedComponentsWithStats(m, 8)
        return sum(1 for i in range(1, n) if int(stats[i, 4]) >= 8)

    def close(self):
        self._closed = True
