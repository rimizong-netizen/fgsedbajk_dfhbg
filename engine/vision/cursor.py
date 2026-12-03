# -*- coding: utf-8 -*-
"""光标定位 (闭环点击用)

为什么要闭环: A 端鼠标的"相对移动"会被 指针速度/指针加速 缩放 (实测 0.6~0.8 且
**非线性**) -> 靠"撞角+相对移动"做开环绝对定位必然点歪 (点【连接】点了 3 次都没
反应就是这个原因)。但采集卡**拍得到光标**, 所以可以"看着光标挪":
  移动 -> 从画面里找出光标真实位置 -> 按误差修正 -> 到位再点 (实测 2~4 次收敛到 <=3px)。

判据: 两帧差异 + 光标尺寸过滤 (光标约 20x28, 面积 150~900), 再排除"移动前光标所在"
那一块 -> 剩下的就是新位置。
"""
from __future__ import annotations

import cv2
import numpy as np


def diff_blobs(prev, now, thr: int = 18):
    """两帧差异里"像光标"的候选块 -> [(x, y, w, h, area), ...] (面积大的在前)"""
    if prev is None or now is None or prev.shape != now.shape:
        return []
    try:
        d = cv2.absdiff(cv2.cvtColor(prev, cv2.COLOR_BGR2GRAY),
                        cv2.cvtColor(now, cv2.COLOR_BGR2GRAY))
        m = (d > thr).astype(np.uint8)
        n, _lab, st, _c = cv2.connectedComponentsWithStats(m, 8)
        out = []
        for i in range(1, n):
            x, y, w, h, area = (int(st[i][0]), int(st[i][1]), int(st[i][2]),
                                int(st[i][3]), int(st[i][4]))
            if 12 <= w <= 48 and 12 <= h <= 48 and 120 <= area <= 1200:
                out.append((x, y, w, h, area))
        out.sort(key=lambda t: -t[4])
        return out
    except Exception:  # noqa: BLE001
        return []


def cursor_like(frame, blob, white_min: float = 0.08,
                dark_min: float = 0.02) -> bool:
    """这个块像不像鼠标光标? 光标 = **白箭头 + 黑描边**。

    实测 (真帧): 光标块 白像素占比 0.16~0.33; 场景动画块 (频道负载条闪动等)
    白占比 <= 0.034 -> 用白占比就能干净区分。黑描边作次要条件。
    用途: 差异里除了光标还有场景动画块, 光靠"离期望近"会挑错 (踩过: 挑到动画块 ->
    按 -312px 去"修正" -> 来回震荡永不收敛)。
    """
    x, y, w, h = blob[0], blob[1], blob[2], blob[3]
    fh, fw = frame.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(fw, x + w), min(fh, y + h)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return False
    crop = frame[y0:y1, x0:x1]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    v, s = hsv[:, :, 2], hsv[:, :, 1]
    white = float(((v > 225) & (s < 45)).mean())
    dark = float((v < 70).mean())
    return white >= white_min and dark >= dark_min


def cursor_at(prev, now, last=(0, 0), expect=None, thr: int = 18,
              max_jump: int = 500):
    """prev -> now 之间, 光标**新位置** -> (x, y) | None

    last   : 移动前光标的已知位置 (排除"旧位置"那一块差异)。
    expect : **期望的新位置** (我们命令去的目标); 给了就取"离它最近"的候选。
    判据链: 尺寸像光标 -> 形状像光标(白箭头+黑描边) -> 排除旧位置 -> 取离期望最近。
    找不到 -> None。
    """
    cands = diff_blobs(prev, now, thr)
    if not cands:
        return None
    if now is not None:
        shaped = [c for c in cands if cursor_like(now, c)]
        cands = shaped or cands        # 形状全不像 (光标压在纯白背景上等) -> 不硬筛
    keep = [c for c in cands
            if abs(c[0] - last[0]) > 8 or abs(c[1] - last[1]) > 8]
    cands = keep or cands
    if expect is not None:
        near = [c for c in cands
                if abs(c[0] - expect[0]) <= max_jump
                and abs(c[1] - expect[1]) <= max_jump]
        cands = near or cands
        cands.sort(key=lambda c: (c[0] - expect[0]) ** 2 + (c[1] - expect[1]) ** 2)
    else:
        cands.sort(key=lambda c: -((c[0] - last[0]) ** 2 + (c[1] - last[1]) ** 2))
    return cands[0][0], cands[0][1]
