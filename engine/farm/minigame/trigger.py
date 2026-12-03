"""触发监控：多模板 ROI 匹配 + 连续命中 + 冷却（IDLE 阶段用）

设计要点
  · 只在 ROI 里匹配（默认整屏 = [0,0,0,0]，可用 trigger_roi 收窄到弹窗区域）
  · 多模板取最高分（弹窗标题栏 / 边框 / 内置的 gameEffect 阶段图都可当模板）
  · 连续 hits 帧命中才算触发（抗单帧噪声 / 动画残影）
  · 冷却窗口：RECOVER 退回 IDLE 后的 cooldown_s 内不响应，防止消退动画二次误触发
"""

import os

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULTS = {
    "trigger_templates": [
        "assets/lie/lieDetector__gameEffect__start__0.png",
        "assets/lie/lieDetector__gameEffect__ready__2.png",
        "assets/lie/lieDetectorStandBy__back.png",
    ],
    "trigger_roi": [0, 0, 0, 0],      # 0 宽高 = 全屏
    "trigger_threshold": 0.82,
    "trigger_hits": 2,
    "cooldown_s": 2.5,
}


class TriggerDetector:
    def __init__(self, cfg: dict | None = None, log=print, now=None):
        import time as _t
        c = dict(DEFAULTS)
        c.update(cfg or {})
        self.log = log
        self.now = now or _t.monotonic
        self.threshold = float(c.get("trigger_threshold") or 0.82)
        self.want_hits = max(1, int(c.get("trigger_hits") or 2))
        self.cooldown_s = max(0.0, float(c.get("cooldown_s") or 0))
        self.roi = [int(v) for v in (list(c.get("trigger_roi") or [0, 0, 0, 0]) + [0, 0, 0, 0])[:4]]
        self.tpls = []
        paths = c.get("trigger_templates") or []
        if isinstance(paths, str):
            paths = [paths]
        for p in paths:
            fp = p if os.path.isabs(p) else os.path.join(ROOT, p)
            img = cv2.imread(fp, cv2.IMREAD_GRAYSCALE)
            if img is None:
                self.log(f"[trig] 模板读不到（跳过）: {p}")
                continue
            self.tpls.append((os.path.basename(p), img))
        self.hits = 0
        self.last_score = 0.0
        self.last_tpl = ""
        self._cool_until = 0.0

    # ------------------------------------------------------------------
    def cool_down(self) -> None:
        """进入冷却（RECOVER 结束时调用）"""
        self.hits = 0
        self._cool_until = self.now() + self.cooldown_s

    def cooling(self) -> bool:
        return self.now() < self._cool_until

    def _roi_of(self, frame):
        h, w = frame.shape[:2]
        x, y, rw, rh = self.roi
        if rw <= 0 or rh <= 0:
            return 0, 0, w, h
        x = max(0, min(x, w - 1))
        y = max(0, min(y, h - 1))
        rw = max(1, min(rw, w - x))
        rh = max(1, min(rh, h - y))
        return x, y, rw, rh

    def score(self, frame) -> tuple:
        """-> (最高分, 模板名)"""
        if frame is None or not self.tpls:
            return 0.0, ""
        g = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        x, y, rw, rh = self._roi_of(g)
        sub = g[y:y + rh, x:x + rw]
        best, name = 0.0, ""
        for nm, t in self.tpls:
            th, tw = t.shape[:2]
            if th > sub.shape[0] or tw > sub.shape[1]:
                continue
            r = cv2.matchTemplate(sub, t, cv2.TM_CCOEFF_NORMED)
            s = float(cv2.minMaxLoc(r)[1])
            if s > best:
                best, name = s, nm
        return best, name

    def update(self, frame) -> bool:
        """喂一帧；返回 True = 达到"连续命中"条件（可以触发接管）"""
        if self.cooling():
            return False
        s, nm = self.score(frame)
        self.last_score, self.last_tpl = s, nm
        if s >= self.threshold:
            self.hits += 1
        else:
            self.hits = 0
        return self.hits >= self.want_hits

    def reset(self) -> None:
        self.hits = 0