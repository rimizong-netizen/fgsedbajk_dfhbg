"""白星检测/跟踪（不依赖训练模型，对"渐隐"鲁棒）

星形定位（通用模板/径向峰值）:
  1. 白色星形出现
  2. 白色慢慢淡掉，星形融进背景
  3. 鼠标必须一直压在这个星形上

所以做法参考 SM:
  · 先按"亮块 + 径向 5 峰(=星形)"判定白星 -> 锁定
  · 之后用**边缘(梯度)模板**做 NCC 跟踪: 星形淡出后亮度没了，但**轮廓还在**
  · 跟踪失败 -> 返回 None(交给上层报丢，不要瞎猜)
"""
from __future__ import annotations

import math

import cv2
import numpy as np


def _radial_profile(mask: np.ndarray, cx: float, cy: float, n: int = 72):
    """轮廓到质心的半径序列(归一化到 0..1)"""
    ys, xs = np.nonzero(mask)
    if len(xs) < 30:
        return None
    ang = np.arctan2(ys - cy, xs - cx)
    rad = np.hypot(xs - cx, ys - cy)
    bins = ((ang + math.pi) / (2 * math.pi) * n).astype(int) % n
    prof = np.zeros(n, np.float32)
    for b in range(n):
        sel = rad[bins == b]
        prof[b] = sel.max() if len(sel) else 0.0
    if prof.max() <= 0:
        return None
    return prof / prof.max()


def _star_score(prof: np.ndarray) -> tuple[float, int]:
    """径向轮廓像不像 5 角星 -> (score, peaks)"""
    if prof is None:
        return 0.0, 0
    p = prof - prof.mean()
    peaks = 0
    n = len(prof)
    for i in range(n):
        a, b, c = prof[(i - 1) % n], prof[i], prof[(i + 1) % n]
        if b > a and b > c and b > prof.mean() + 0.12:
            peaks += 1
    return float(np.std(p)), peaks


def find_star(img: np.ndarray, cfg: dict | None = None):
    """在画面里找白色星形 -> (cx, cy, size, score) | None"""
    cfg = cfg or {}
    thr = int(cfg.get("star_white_thr", 195))
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    m = (g >= thr).astype(np.uint8)
    if int(m.sum()) < 50:
        return None
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, lab, st, cen = cv2.connectedComponentsWithStats(m, 8)
    best = None
    for k in range(1, n):
        area = int(st[k, 4])
        if not (int(cfg.get("star_min_area", 150)) <= area
                <= int(cfg.get("star_max_area", 6000))):
            continue
        x, y, w, h = st[k, 0], st[k, 1], st[k, 2], st[k, 3]
        if w < 10 or h < 10:
            continue
        ar = w / float(h)
        if not (0.55 <= ar <= 1.8):
            continue
        fill = area / float(w * h)
        if not (0.30 <= fill <= 0.92):
            continue
        comp = (lab[y:y + h, x:x + w] == k).astype(np.uint8)
        prof = _radial_profile(comp, cen[k][0] - x, cen[k][1] - y)
        std, peaks = _star_score(prof)
        if not (4 <= peaks <= 7):
            continue
        score = min(1.0, (peaks / 5.0) * 0.6 + min(std, 0.35) / 0.35 * 0.4)
        cand = (float(cen[k][0]), float(cen[k][1]),
                float(max(w, h)), score)
        if best is None or cand[3] > best[3]:
            best = cand
    return best


def edge_patch(img: np.ndarray, cx: float, cy: float, r: int):
    """取以 (cx,cy) 为中心的梯度幅值小块(用于跟踪"已淡出的轮廓")"""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    H, W = mag.shape[:2]
    x0 = int(max(0, cx - r))
    y0 = int(max(0, cy - r))
    x1 = int(min(W, cx + r))
    y1 = int(min(H, cy + r))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    return mag[y0:y1, x0:x1].copy()


def track_edge(img: np.ndarray, patch: np.ndarray, cx: float, cy: float,
               search: int = 28, min_score: float = 0.45):
    """在上一位置附近用梯度模板做 NCC -> (x, y, score) | None"""
    if patch is None or patch.size == 0:
        return None
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    r = patch.shape[1] // 2
    H, W = mag.shape[:2]
    x0 = int(max(0, cx - r - search))
    y0 = int(max(0, cy - r - search))
    x1 = int(min(W, cx + r + search))
    y1 = int(min(H, cy + r + search))
    area = mag[y0:y1, x0:x1]
    if area.shape[0] < patch.shape[0] or area.shape[1] < patch.shape[1]:
        return None
    res = cv2.matchTemplate(area.astype(np.float32),
                            patch.astype(np.float32), cv2.TM_CCOEFF_NORMED)
    _mn, mx, _ml, ml = cv2.minMaxLoc(res)
    if mx < min_score:
        return None
    return (x0 + ml[0] + patch.shape[1] / 2.0,
            y0 + ml[1] + patch.shape[0] / 2.0, float(mx))