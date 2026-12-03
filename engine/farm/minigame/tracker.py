"""单目标追踪 + 防抖（ShapeTracker）

对真假图形高速穿插 / 短暂遮挡的实现要点：
  1) 连续性选框：优先"离上一帧预测位置最近"的 true_shape，而不是盲目取置信度最高；
     超过 max_jump_px 直接判为跳错，不接管
  2) 假图形抑制：候选与高置信度 false_shape 的 IoU 过大时降权（防止交叉瞬间吸偏）
  3) 短时丢帧外推：lost_ttl_ms 内按衰减速度外推，让鼠标不乱甩；超时则清锁、停止输出
  4) 自适应平滑：低速强平滑（滤 1~2px 抖动）、高速弱平滑（降低滞后）—— 速度自适应 EMA
"""

import math

DEFAULTS = {
    "max_jump_px": 220,          # 帧间最大可信跳变
    "lost_ttl_ms": 180,          # 丢帧保持/外推时长
    "iou_penalty": 0.65,         # 与 false_shape IoU 超过它就降权
    "iou_penalty_w": 0.8,        # 降权系数（乘到距离得分上）
    "smooth_slow": 0.55,         # 低速平滑系数（0=不平滑，1=完全不动）
    "smooth_fast": 0.10,         # 高速平滑系数
    "speed_split_px_s": 900.0,   # 低速/高速分界
    "vel_alpha": 0.5,            # 速度 EMA
    "extrap_decay": 0.75,        # 外推衰减
}


def iou(a, b) -> float:
    ax2, ay2 = a["x"] + a["w"], a["y"] + a["h"]
    bx2, by2 = b["x"] + b["w"], b["y"] + b["h"]
    ix = max(0, min(ax2, bx2) - max(a["x"], b["x"]))
    iy = max(0, min(ay2, by2) - max(a["y"], b["y"]))
    inter = ix * iy
    ua = a["w"] * a["h"] + b["w"] * b["h"] - inter
    return inter / ua if ua > 0 else 0.0


class ShapeTracker:
    def __init__(self, cfg: dict | None = None, log=print, now=None):
        import time as _t
        c = dict(DEFAULTS)
        c.update(cfg or {})
        self.log = log
        self.now = now or _t.monotonic
        self.max_jump = float(c.get("max_jump_px") or 220)
        self.lost_ttl = float(c.get("lost_ttl_ms") or 180) / 1000.0
        self.iou_pen = float(c.get("iou_penalty") or 0.65)
        self.iou_pen_w = float(c.get("iou_penalty_w") or 0.8)
        self.slow = float(c.get("smooth_slow") or 0.55)
        self.fast = float(c.get("smooth_fast") or 0.10)
        self.vsplit = float(c.get("speed_split_px_s") or 900.0)
        self.valpha = float(c.get("vel_alpha") or 0.5)
        self.decay = float(c.get("extrap_decay") or 0.75)
        self.reset()

    # ------------------------------------------------------------------
    def reset(self) -> None:
        self.locked = False
        self.pos = None            # 平滑后的中心 (x, y)
        self.raw = None            # 最近一次原始检出中心
        self.vel = (0.0, 0.0)
        self.t_last = 0.0
        self.lost_since = 0.0
        self.stats = {"locks": 0, "updates": 0, "extrap": 0, "lost": 0,
                      "rejected_jump": 0, "iou_penalized": 0}

    # ------------------------------------------------------------------
    def _predict(self, now):
        if self.pos is None:
            return None
        dt = max(1e-3, now - self.t_last)
        return (self.pos[0] + self.vel[0] * dt, self.pos[1] + self.vel[1] * dt)

    def _smooth(self, prev, new, dt):
        v = math.hypot(new[0] - prev[0], new[1] - prev[1]) / max(1e-3, dt)   # px/s
        t = min(1.0, v / max(1.0, self.vsplit))
        a = self.slow + (self.fast - self.slow) * t            # 低速→slow，高速→fast
        return (prev[0] + (new[0] - prev[0]) * (1.0 - a),
                prev[1] + (new[1] - prev[1]) * (1.0 - a))

    def update(self, dets, now=None):
        """喂一帧检测列表；返回 dict(out=平滑坐标|None, state='locked'|'extrap'|'lost'|'none')"""
        now = self.now() if now is None else now
        trues = [d for d in dets if d.get("kind") == "true_shape"]
        falses = [d for d in dets if d.get("kind") == "false_shape"]

        # ---- 已锁定：按"离预测位置最近"选候选 ----
        if self.locked and self.pos is not None:
            pred = self._predict(now)
            best, best_score = None, None
            for d in trues:
                dist = math.hypot(d["cx"] - pred[0], d["cy"] - pred[1])
                if dist > self.max_jump:
                    self.stats["rejected_jump"] += 1
                    continue
                w = 1.0
                for f in falses:
                    if iou(d, f) >= self.iou_pen:
                        w *= self.iou_pen_w
                        self.stats["iou_penalized"] += 1
                        break
                score = dist / max(1e-3, w)
                if best_score is None or score < best_score:
                    best, best_score = d, score
            if best is not None:
                dt = max(1e-3, now - self.t_last)
                old = self.pos
                new = (float(best["cx"]), float(best["cy"]))
                sm = self._smooth(old, new, dt)
                vx = (new[0] - old[0]) / dt
                vy = (new[1] - old[1]) / dt
                self.vel = (self.vel[0] * (1 - self.valpha) + vx * self.valpha,
                            self.vel[1] * (1 - self.valpha) + vy * self.valpha)
                self.pos, self.raw, self.t_last = sm, new, now
                self.lost_since = 0.0
                self.stats["updates"] += 1
                return {"out": (int(round(sm[0])), int(round(sm[1]))), "state": "locked"}

            # ---- 丢了：ttl 内外推，超时清锁 ----
            if self.lost_since <= 0:
                self.lost_since = now
            if (now - self.lost_since) <= self.lost_ttl:
                pred = self._predict(now)
                self.pos = pred
                self.vel = (self.vel[0] * self.decay, self.vel[1] * self.decay)
                self.t_last = now
                self.stats["extrap"] += 1
                return {"out": (int(round(pred[0])), int(round(pred[1]))), "state": "extrap"}
            self.locked = False
            self.pos = None
            self.vel = (0.0, 0.0)
            self.stats["lost"] += 1
            return {"out": None, "state": "lost"}

        # ---- 未锁定：首帧取置信度最高的真图形 ----
        if trues:
            d = max(trues, key=lambda x: float(x.get("conf") or 0))
            self.locked = True
            self.pos = (float(d["cx"]), float(d["cy"]))
            self.raw = self.pos
            self.vel = (0.0, 0.0)
            self.t_last = now
            self.lost_since = 0.0
            self.stats["locks"] += 1
            return {"out": (int(d["cx"]), int(d["cy"])), "state": "locked"}
        return {"out": None, "state": "none"}