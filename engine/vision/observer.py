# -*- coding: utf-8 -*-
"""怪物状态观察器 (对齐麦嘟嘟 combat observer)

职责:
  - 怪物血条检测 (目标框上方一条横条): 判断目标是否还活着
  - 死亡确认: 血条连续 N 帧消失 -> 判定死亡 (麦嘟嘟 DEATH_CONFIRM_FRAMES)
  - 伤害数字: 目标附近高亮文字 -> 说明“正在被命中”(麦嘟嘟 DAMAGE_NUMBER_LIVE_HOLD)

参数名对齐 SPEC (mishands)，值可按实机标定。输入帧为 BGR ndarray，框为帧绝对像素
(x, y, w, h)。无血条/无伤害数字时全部安全返回 False，不影响旧行为。
"""
from __future__ import annotations

import cv2


class MobHudObserver:
    def __init__(self, cfg: dict | None = None):
        c = cfg or {}
        # 血条 ROI: 目标框上方 bar_above_px 处, 高 bar_h_px, 左右各 x_pad_px
        self.bar_above = float(c.get("hp_bar_above_px", 16))
        self.bar_h = float(c.get("hp_bar_height_px", 6))
        self.x_pad = float(c.get("hp_bar_x_pad_px", 4))
        # 血条填充判定: 饱和度/亮度阈值 + 该行有“色”的列占比
        self.bar_min_sat = int(c.get("hp_bar_min_sat", 90))
        self.bar_min_val = int(c.get("hp_bar_min_val", 110))
        self.bar_min_ratio = float(c.get("hp_bar_min_fill_ratio", 0.45))
        # 死亡确认帧数
        self.death_frames = int(c.get("death_confirm_frames", 6))
        # 伤害数字: 目标上方区域高亮像素占比 + 保持时长
        self.dmg_above = float(c.get("damage_above_px", 70))
        self.dmg_min_val = int(c.get("damage_min_val", 235))
        self.dmg_min_ratio = float(c.get("damage_min_pixel_ratio", 0.006))
        self.dmg_hold = float(c.get("damage_hold_sec", 0.6))
        self.dmg_x_pad = float(c.get("damage_x_pad_px", 140))

        self.target = None          # 当前目标框 (x, y, w, h)
        self._missing = 0           # 血条连续缺失帧数
        self._last_dmg_t = 0.0

    # ---------- 目标 ----------
    def set_target(self, box) -> None:
        self.target = tuple(box) if box is not None else None
        self._missing = 0

    def clear(self) -> None:
        self.target = None
        self._missing = 0

    # ---------- 血条 ----------
    def hp_bar_present(self, frame, box=None) -> bool:
        box = box if box is not None else self.target
        if frame is None or box is None:
            return False
        x, y, w, h = box
        x0 = max(0, int(round(x - self.x_pad)))
        x1 = min(frame.shape[1], int(round(x + w + self.x_pad)))
        y1 = max(0, int(round(y - self.bar_above)))
        y0 = max(0, int(round(y1 - self.bar_h)))
        if x1 <= x0 or y1 <= y0:
            return False
        roi = frame[y0:y1, x0:x1]
        if roi.size == 0:
            return False
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        mask = ((hsv[:, :, 1] >= self.bar_min_sat)
                & (hsv[:, :, 2] >= self.bar_min_val))
        cols = mask.any(axis=0)
        return bool(cols.size and cols.mean() >= self.bar_min_ratio)

    def update_death(self, frame) -> bool:
        """目标血条连续 death_frames 帧消失 -> 判定死亡 (True)"""
        if self.target is None:
            return False
        if self.hp_bar_present(frame):
            self._missing = 0
            return False
        self._missing += 1
        return self._missing >= self.death_frames

    # ---------- 伤害数字 ----------
    def damage_number_present(self, frame, box=None, now: float = 0.0) -> bool:
        box = box if box is not None else self.target
        if frame is not None and box is not None:
            x, y, w, h = box
            x0 = max(0, int(round(x - w * 0.5 - self.dmg_x_pad)))
            x1 = min(frame.shape[1], int(round(x + w * 1.5 + self.dmg_x_pad)))
            y0 = max(0, int(round(y - self.dmg_above)))
            y1 = min(frame.shape[0], int(round(y + h)))
            roi = frame[y0:y1, x0:x1]
            if roi.size:
                g = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
                bright = (g >= self.dmg_min_val)
                if bright.mean() >= self.dmg_min_ratio:
                    self._last_dmg_t = now
        return (self._last_dmg_t > 0.0 and now - self._last_dmg_t <= self.dmg_hold)
