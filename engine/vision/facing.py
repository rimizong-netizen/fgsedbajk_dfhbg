# -*- coding: utf-8 -*-
"""主视口朝向识别（V4/02 方案落地）

 - 左右两组灰度模板，在角色参考点附近的小 ROI 上做 TM_CCOEFF_NORMED，取最高分；
 - 双门限滞后：高置信立即翻，低置信需连续 N 帧确认；
 - `lock()`：攻击动作保护锁期间不随视觉翻转（02 的 lock_facing_during_attack）；
 - 没有配置模板/模板文件不存在时 enabled=False，上层自动退回“注入意图”朝向。

硬件按键模态在 KINGSMAN 双机结构下不可用（KMBOX 在游戏机发键，分析机本地
GetAsyncKeyState 看不到），因此本引擎的“意图”来自注入端的方向账本（FarmLoop）。
"""
from __future__ import annotations

import os
import threading
import time

import cv2

from core.imgio import imread_u


class FacingEngine:
    def __init__(self, player_cfg=None):
        pl = player_cfg or {}
        self.enabled = False
        self._lock = threading.RLock()
        self._lock_until = 0.0
        self._intent = None
        self._intent_t = 0.0
        self.current = "right"
        self.valid = False
        self.pending = None
        self.pending_n = 0
        self.confidence = 0.0
        self.sl = -1.0
        self.sr = -1.0
        self._tpl_left = []
        self._tpl_right = []
        try:
            self.min_score = float(pl.get("facing_switch_min_score", 0.60))
            self.min_margin = float(pl.get("facing_switch_min_margin", 0.025))
            self.imm_score = float(pl.get("facing_switch_immediate_score", 0.75))
            self.imm_margin = float(pl.get("facing_switch_immediate_margin", 0.10))
            self.hyst = max(1, int(pl.get("facing_hysteresis_frames", 2) or 2))
            self.lock_s = max(0.0, float(pl.get("facing_lock_ms", 450) or 0) / 1000.0)
            self.intent_hold_s = max(
                0.0, float(pl.get("facing_intent_hold_ms", 180) or 0) / 1000.0)
            pad = pl.get("facing_roi_pad_px") or [80, 90]
            self.pad = (max(16, int(pad[0])), max(16, int(pad[1])))
            off = pl.get("facing_roi_offset_px") or [0, -10]
            self.off = (int(off[0]), int(off[1]))
        except Exception:  # noqa: BLE001
            self.min_score, self.min_margin = 0.60, 0.025
            self.imm_score, self.imm_margin = 0.75, 0.10
            self.hyst, self.lock_s = 2, 0.45
            self.intent_hold_s = 0.18
            self.pad, self.off = (80, 90), (0, -10)
        self._tpl_left = self._load_group(pl, "left")
        self._tpl_right = self._load_group(pl, "right")
        self.enabled = bool(self._tpl_left and self._tpl_right)

    @staticmethod
    def _sources(pl, side):
        """兼容两种写法：facing_templates_gray.{left,right} 或 facing_{left,right}_template"""
        tg = pl.get("facing_templates_gray") or {}
        v = []
        if isinstance(tg, dict):
            v = tg.get(side) or []
        elif isinstance(tg, (list, tuple)):
            v = list(tg)
        if isinstance(v, str):
            v = [v]
        one = pl.get("facing_%s_template" % side)
        if one:
            v = list(v) + [one]
        return [str(x) for x in v if str(x or "").strip()]

    def _load_group(self, pl, side):
        out = []
        for p in self._sources(pl, side):
            try:
                if not os.path.isfile(p):
                    continue
                img = imread_u(p, cv2.IMREAD_GRAYSCALE)
                if img is not None and min(img.shape[:2]) >= 6:
                    out.append(img)
            except Exception:  # noqa: BLE001
                continue
        return out

    def observe(self, frame, center, now=None):
        if not self.enabled or frame is None or center is None:
            return None
        now = time.monotonic() if now is None else float(now)
        with self._lock:
            if now < self._lock_until:
                return self._snap(now)
            # V4/02 硬件按键模态的双机等价物: KMBox 方向意图在按住/刚转向后的
            # 短窗内直接决定朝向，避免旧视觉帧/技能光效把刚转好的朝向翻回去。
            if (self._intent is not None and self.valid
                    and now - self._intent_t <= self.intent_hold_s):
                return self._snap(now)
        h, w = frame.shape[:2]
        cx = float(center[0]) + self.off[0]
        cy = float(center[1]) + self.off[1]
        x0 = max(0, int(round(cx - self.pad[0])))
        y0 = max(0, int(round(cy - self.pad[1])))
        x1 = min(w, int(round(cx + self.pad[0])))
        y1 = min(h, int(round(cy + self.pad[1])))
        if x1 - x0 < 8 or y1 - y0 < 8:
            return None
        roi = frame[y0:y1, x0:x1]
        try:
            gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY) if roi.ndim == 3 else roi
        except Exception:  # noqa: BLE001
            return None
        sl = self._best(gray, self._tpl_left)
        sr = self._best(gray, self._tpl_right)
        if sl < 0 or sr < 0:
            return None
        best = max(sl, sr)
        diff = abs(sl - sr)
        side = "left" if sl > sr else "right"
        with self._lock:
            self.sl, self.sr, self.confidence = float(sl), float(sr), float(best)
            if now < self._lock_until:
                return self._snap(now)
            if best >= self.imm_score and diff >= self.imm_margin:
                self.current = side
                self.pending, self.pending_n = None, 0
                self.valid = True
            elif best >= self.min_score and diff >= self.min_margin:
                if side == self.current:
                    self.pending, self.pending_n = None, 0
                    self.valid = True
                else:
                    if self.pending == side:
                        self.pending_n += 1
                    else:
                        self.pending, self.pending_n = side, 1
                    if self.pending_n >= self.hyst:
                        self.current = side
                        self.pending, self.pending_n = None, 0
                        self.valid = True
            return self._snap(now)

    def note_intent(self, direction, now=None):
        """注入端方向账本 -> 朝向意图（02 hardware bypass 在双机下的等价输入）。"""
        if direction not in ("left", "right"):
            return
        now = time.monotonic() if now is None else float(now)
        with self._lock:
            self._intent = direction
            self._intent_t = now
            if not self.enabled:
                return self._snap(now)
            if now < self._lock_until:
                return self._snap(now)
            if self.current != direction:
                self.current = direction
                self.pending, self.pending_n = None, 0
            self.valid = True
            return self._snap(now)

    @staticmethod
    def _best(gray, tpls):
        best = -1.0
        gh, gw = gray.shape[:2]
        for t in tpls:
            th, tw = t.shape[:2]
            if gh < th or gw < tw:
                continue
            try:
                res = cv2.matchTemplate(gray, t, cv2.TM_CCOEFF_NORMED)
                _, mx, _, _ = cv2.minMaxLoc(res)
                if mx > best:
                    best = float(mx)
            except Exception:  # noqa: BLE001
                continue
        return best

    def lock(self, facing=None, seconds=None, now=None) -> dict:
        now = time.monotonic() if now is None else float(now)
        dur = self.lock_s if seconds is None else max(0.0, float(seconds))
        with self._lock:
            # 无视觉模板时锁没有意义：不能让 valid 变 True，否则 _get_facing 会
            # 永久用最后一次锁定的朝向，盖掉注入意图回退。
            if not self.enabled:
                return self._snap(now)
            if facing in ("left", "right"):
                self.current = facing
                self.valid = True
            self.pending, self.pending_n = None, 0
            self._lock_until = max(self._lock_until, now + dur)
            return self._snap(now)

    def _snap(self, now=None):
        now = time.monotonic() if now is None else float(now)
        return {"facing": self.current if self.valid else None,
                "valid": bool(self.valid),
                "locked": bool(now < self._lock_until),
                "confidence": round(float(self.confidence), 3),
                "s_left": round(float(self.sl), 3),
                "s_right": round(float(self.sr), 3),
                "pending": self.pending,
                "pending_n": int(self.pending_n),
                "enabled": bool(self.enabled)}

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._snap())
