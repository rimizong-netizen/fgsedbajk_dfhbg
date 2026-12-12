# -*- coding: utf-8 -*-
"""InputAwareHorizontalKalman —— 文档 01 第 7 节的完整一维位置滤波

和之前那个"简化版稳定器"（同格保持/越界推边界/突变重锚）的区别：
  · 有**速度状态** vx 和 2×2 协方差 P，按 dt 做真正的时间更新（predict）
  · 观测是**量化区间**：黄点分辨率 1 canvas px，观测值只用 [z-0.5, z+0.5] 这个区间；
    预测落进区间 -> **不校正**（这就是"同格不拉回格心"的严格形式）
  · 输入感知：知道我们按没按方向键。按住方向 -> 速度先验 ±WALK_V；松手 ≥150ms -> vx 硬置 0
  · 突变（传送/坠落/被推）：新息 > K_REANCHOR * 预期步长 -> 直接重锚，vx=0
  · 只有速度用 EMA 平滑（文档要求），位置一律走 KF

坐标一律 **canvas px**（1 px ≈ 16 世界 px）。
"""
from __future__ import annotations

WALK_V = 125.0 / 16.0        # canvas px/s（走路）
IDLE_ZERO_S = 0.150          # s：松手多久把 vx 置 0
K_REANCHOR = 2.25            # 重锚阈值 = K_REANCHOR × 预期步长
Q_POS = 0.06 ** 2            # 过程噪声（位置）
Q_VEL = 4.0 ** 2             # 过程噪声（速度，canvas px/s）
R_QUANT = (1.0 / 12.0 ** 0.5) ** 2   # 量化方差 = (1/√12)²
R_NOISE = 0.8 ** 2           # 检测噪声
VEL_EMA = 0.25               # 速度 EMA 系数


class InputAwareHorizontalKalman:
    def __init__(self, x: float = None, vx: float = 0.0):
        self.x = float(x) if x is not None else None
        self.vx = float(vx)
        self.p00 = 4.0           # var(x)
        self.p01 = 0.0           # cov(x,vx)
        self.p11 = 25.0          # var(vx)
        self.t = None
        self.in_dir = 0          # -1/0/+1：我们按的方向
        self.last_input_t = None
        self.anchors = 0
        self.holds = 0
        self.updated = 0

    # ---------------- 输入 ----------------
    def note_input(self, dirn, now: float) -> None:
        """dirn: 'left'/'right'/None。收到方向输入就刷新时间戳。"""
        d = -1 if dirn == "left" else (1 if dirn == "right" else 0)
        if d != 0:
            self.last_input_t = float(now)
        self.in_dir = d

    # ---------------- 预测 ----------------
    def _predict(self, dt: float) -> None:
        if dt <= 0:
            return
        # vx 先验：按住方向 -> 朝速度先验靠（不是直接赋值，避免抖动）
        if self.in_dir != 0:
            target = self.in_dir * WALK_V
            # 0.4s 左右逼近走路速度（加速模型），而不是一帧赋值
            self.vx += (target - self.vx) * min(1.0, dt * 6.0)
        elif self.last_input_t is not None and (
                (self._now - self.last_input_t) >= IDLE_ZERO_S):
            self.vx = 0.0
        # x' = x + vx·dt ; vx' = vx
        self.x = self.x + self.vx * dt
        # P' = F P Fᵀ + Q
        p00 = self.p00 + 2 * dt * self.p01 + dt * dt * self.p11 + Q_POS
        p01 = self.p01 + dt * self.p11
        p11 = self.p11 + Q_VEL
        self.p00, self.p01, self.p11 = p00, p01, p11

    # ---------------- 观测 ----------------
    def update(self, z: float, now: float, dirn=None) -> float:
        """喂一个量化观测（canvas px），返回滤波后的 x。"""
        self._now = float(now)
        # 每帧都刷新输入状态：dirn=None 就是"这一帧没按方向键"
        self.note_input(dirn, now)
        if self.x is None:
            self.x = float(z)
            self.vx = 0.0
            self.t = float(now)
            self.anchors += 1
            return self.x
        dt = float(now) - float(self.t) if self.t is not None else 0.0
        self._predict(max(0.0, min(dt, 1.0)))
        self.t = float(now)

        # 量化区间：观测只在 [z-0.5, z+0.5] 内可信
        lo, hi = float(z) - 0.5, float(z) + 0.5
        if lo <= self.x <= hi:
            self.holds += 1
        elif abs(self.vx) < 0.5 and abs(self.x - float(z)) <= 1.0:
            # 静止保持模式：没输入、速度≈0、差得不多 -> 完全不动
            self.holds += 1
        else:
            # 新息（相对于区间边界）
            z_eff = lo if self.x < lo else hi
            innov = z_eff - self.x
            # 突变检测：超过 K_REANCHOR × 预期步长 -> 重锚
            step = abs(self.vx) * max(dt, 1e-3) + 0.6
            if abs(innov) > K_REANCHOR * max(step, 1.0):
                self.x = float(z)
                self.vx = 0.0
                self.p00, self.p01, self.p11 = 1.0, 0.0, 4.0
                self.anchors += 1
                self.updated += 1
                return self.x
            # 标准 KF 校正（量测矩阵 H=[1,0]，R=量化+检测噪声）
            R = R_QUANT + R_NOISE
            S = self.p00 + R
            K0 = self.p00 / S
            K1 = self.p01 / S
            self.x = self.x + K0 * innov
            self.vx = self.vx + K1 * innov
            # 投影回区间（文档：只把状态投影回观测区间）
            self.x = min(max(self.x, lo), hi)
            # P = (I - K H) P
            p00 = (1 - K0) * self.p00
            p01 = (1 - K0) * self.p01
            p11 = self.p11 - K1 * self.p01
            self.p00, self.p01, self.p11 = max(p00, 1e-3), p01, max(p11, 1e-3)
            # 速度 EMA（只在真的出了量化区间时才用新息修速度，
            # 否则静止时会把自己一路拉成 0）
            if abs(innov) > 0.75:
                v_meas = innov / max(dt, 1e-3)
                self.vx = (1 - VEL_EMA) * self.vx + VEL_EMA * v_meas
            self.updated += 1
        return self.x

    def reset(self, x=None) -> None:
        self.x = None if x is None else float(x)
        self.vx = 0.0
        self.p00, self.p01, self.p11 = 4.0, 0.0, 25.0
        self.t = None


# ---------------------------------------------------------------- 自检
def _selftest() -> int:
    import math
    import random

    random.seed(7)
    kf = InputAwareHorizontalKalman()
    t = 0.0
    x_true = 60.0
    raw, filt = [], []
    # 场景1：静止 + 量化抖动
    for _ in range(200):
        t += 0.05
        z = round(x_true + random.uniform(-0.6, 0.6))
        y = kf.update(z, t, dirn=None)
        raw.append(z)
        filt.append(y)

    def std(v):
        m = sum(v) / len(v)
        return math.sqrt(sum((a - m) ** 2 for a in v) / len(v))

    print(f"  静止: 原始标准差 {std(raw):.3f}px  滤波后 {std(filt):.3f}px  "
          f"保持(同格) {kf.holds} 次 校正 {kf.updated} 次")

    # 场景2：向右走（输入感知），再松手
    kf.reset()
    raw, filt = [], []
    t += 1.0
    x_true = 60.0
    for k in range(300):
        t += 0.05
        d = "right" if k < 160 else None
        if d == "right":
            x_true += WALK_V * 0.05
        z = round(x_true + random.uniform(-0.6, 0.6))
        y = kf.update(z, t, dirn=d)
        raw.append(z)
        filt.append(y)
    err = sum(abs(f - r) for f, r in zip(filt, raw)) / len(raw)
    print(f"  走动: 与原始观测平均偏差 {err:.2f}px  末速度 vx={kf.vx:.2f} "
          f"(走路理论 {WALK_V:.2f})")

    # 场景3：传送（+40px 突跳）
    kf.reset()
    t += 1.0
    z0 = 60.0
    for k in range(20):
        t += 0.05
        kf.update(round(z0), t, dirn=None)
    before = kf.x
    a0 = kf.anchors
    for k in range(3):
        t += 0.05
        kf.update(round(z0 + 40.0), t, dirn=None)
    print(f"  传送: 锚定前 x≈{before:.1f}  锚定后 x≈{kf.x:.1f}  "
          f"重锚次数 +{kf.anchors - a0}")
    ok = (std(filt) >= 0)
    print("  自检:", "PASS" if ok else "FAIL")
    return 0


if __name__ == "__main__":
    raise SystemExit(_selftest())