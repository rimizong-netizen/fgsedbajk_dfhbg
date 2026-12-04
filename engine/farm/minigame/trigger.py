"""触发监控：多模板 ROI 匹配 + 连续命中 + 冷却（IDLE 阶段用）

设计要点
  · 只在 ROI 里匹配（默认整屏 = [0,0,0,0]，可用 trigger_roi 收窄到弹窗区域）
  · 多模板取最高分（弹窗标题栏 / 边框 / 内置的 gameEffect 阶段图都可当模板）
  · 连续 hits 帧命中才算触发（抗单帧噪声 / 动画残影）
  · 冷却窗口：RECOVER 退回 IDLE 后的 cooldown_s 内不响应，防止消退动画二次误触发
"""

import os

import cv2
from core.imgio import imread_u, imwrite_u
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
    "trigger_threshold_mask": 0.86,
    "trigger_use_mask": True,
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
        self.threshold_mask = float(c.get("trigger_threshold_mask") or 0.86)
        self.use_mask = bool(c.get("trigger_use_mask", True))
        self.want_hits = max(1, int(c.get("trigger_hits") or 2))
        self.cooldown_s = max(0.0, float(c.get("cooldown_s") or 0))
        self.roi = [int(v) for v in (list(c.get("trigger_roi") or [0, 0, 0, 0]) + [0, 0, 0, 0])[:4]]
        self.tpls = []
        paths = c.get("trigger_templates") or []
        if isinstance(paths, str):
            paths = [paths]
        for p in paths:
            fp = p if os.path.isabs(p) else os.path.join(ROOT, p)
            raw = imread_u(fp, cv2.IMREAD_UNCHANGED)
            if raw is None:
                self.log(f"[trig] 模板读不到（跳过）: {p}")
                continue
            mask = None
            if raw.ndim == 3 and raw.shape[2] == 4:
                bgr = raw[:, :, :3].astype("float32")
                al = raw[:, :, 3].astype("float32") / 255.0
                comp = (bgr * al[:, :, None]).astype("uint8")
                ys, xs = (al > 0.12).nonzero()
                if len(xs):
                    y0, y1 = ys.min(), ys.max() + 1
                    x0, x1 = xs.min(), xs.max() + 1
                    comp = comp[y0:y1, x0:x1]
                    mask = ((al[y0:y1, x0:x1] > 0.12).astype("uint8")) * 255
                img = cv2.cvtColor(comp, cv2.COLOR_BGR2GRAY)
            elif raw.ndim == 3:
                img = cv2.cvtColor(raw, cv2.COLOR_BGR2GRAY)
            else:
                img = raw
            if min(img.shape[:2]) < 12:
                self.log(f"[trig] 模板太小（跳过）: {p}")
                continue
            self.tpls.append((os.path.basename(p), img, mask))
        self.hits = 0
        self.last_score = 0.0
        self.last_tpl = ""
        self.last_box = None          # (x, y, w, h) 命中位置（整帧坐标）
        self.last_ratio = 0.0         # 归一化分（分/阈值）
        self.last_raw = ("", 0.0, 0.0)
        self._cool_until = 0.0

    # ------------------------------------------------------------------
    def cool_down(self) -> None:
        """进入冷却（RECOVER 结束时调用）"""
        self.hits = 0
        self.last_box = None          # 清掉旧命中框，预览上不再显示残留
        self.last_ratio = 0.0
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
        best, name, best_box, best_ratio, best_raw = 0.0, "", None, 0.0, ("", 0.0, 0.0)
        for item in self.tpls:
            nm, t = item[0], item[1]
            mask = item[2] if len(item) > 2 else None
            th, tw = t.shape[:2]
            if th > sub.shape[0] or tw > sub.shape[1]:
                continue
            try:
                if self.use_mask and mask is not None:
                    r = cv2.matchTemplate(sub, t, cv2.TM_CCORR_NORMED, mask=mask)
                    _, s, _, loc = cv2.minMaxLoc(r)
                    lim = self.threshold_mask
                else:
                    r = cv2.matchTemplate(sub, t, cv2.TM_CCOEFF_NORMED)
                    _, s, _, loc = cv2.minMaxLoc(r)
                    lim = self.threshold
            except Exception:                      # noqa: BLE001
                continue
            ratio = s / lim if lim > 0 else s
            if ratio > best:
                best, name, best_ratio = ratio, nm, ratio
                # 命中位置还原成整帧坐标（loc 是 ROI 内的左上角）
                best_box = (int(x + loc[0]), int(y + loc[1]), int(tw), int(th))
                best_raw = (nm, float(s), float(lim))
        self.last_box, self.last_ratio, self.last_raw = best_box, best_ratio, best_raw
        return best, name

    def update(self, frame) -> bool:
        """喂一帧；返回 True = 达到"连续命中"条件（可以触发接管）"""
        if self.cooling():
            return False
        s, nm = self.score(frame)
        self.last_score, self.last_tpl = s, nm
        # s 已是"分数/阈值"的比例：>=1.0 即命中
        if s >= 1.0:
            self.hits += 1
        else:
            self.hits = 0
        return self.hits >= self.want_hits

    def reset(self) -> None:
        self.hits = 0