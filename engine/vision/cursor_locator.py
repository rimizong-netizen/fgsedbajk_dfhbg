"""在画面里找到"游戏自己画的鼠标指针"（绿色十字/圆点）

为什么这是关键:
  · KMBOX 是**相对**设备: 它不知道光标真实在哪。我们之前用"记账"来估算位置,
    一旦某个报文被固件截断/丢弃, 记账就永远偏了 —— 表现就是"日志说在目标上, 实际没动"。
  · 这个游戏的指针是**画在画面上的绿色标记**(SM 的 `cursor_mask` 就是为了挖掉它)。
    我们能直接看到它 -> 就有了**闭环**: 误差 = 目标 - 指针实际位置, 每帧修正。

坐标: 整帧坐标(与面板框同一坐标系)。
"""
from __future__ import annotations

import cv2
import numpy as np

# ⚠ SM 的常量是 (35,100,90)-(95,255,255), 但它跑在游戏本机画面上(指针是纯绿)。
# 我们吃的是"采集卡 + 视频回放", 画面里的青色文字(“开始”)和蓝字(“1”)会落进
# 35~95 这个 Hue 区间 -> 之前追着"开始"跑, 就是"鼠标乱动"的真因。
# 这里收紧成"黄绿~绿": H 40~80, S≥140, V≥110。
HSV_LO = (40, 140, 110)
HSV_HI = (80, 255, 255)


def find_cursor(frame: np.ndarray, box=None, min_area: int = 25,
                max_area: int = 4000, broad: bool = True):
    """-> (x, y, area) | None  绿色指针质心(整帧坐标)

    box: (x, y, w, h) 限定搜索区域(一般传面板框, 但指针可能跑到面板外 ->
         这里默认搜整帧, 只排除任务栏那一条)
    """
    if frame is None or frame.size == 0:
        return None
    h, w = frame.shape[:2]
    img = frame
    ox, oy = 0, 0
    if box is not None:
        bx, by, bw, bh = [int(v) for v in box[:4]]
        bx = max(0, bx); by = max(0, by)
        bw = min(bw, w - bx); bh = min(bh, h - by)
        if bw > 32 and bh > 32:
            img = frame[by:by + bh, bx:bx + bw]
            ox, oy = bx, by
    try:
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        m = cv2.inRange(hsv, np.array(HSV_LO), np.array(HSV_HI))
        if int(cv2.countNonZero(m)) < min_area and broad:
            # 兜底: 放宽到 SM 的原始区间(35..95 / S>=100),
            # 再用"实心度+孤立度"把文字笔画排掉(指针是单个实心圆)
            m = cv2.inRange(hsv, (35, 100, 90), (95, 255, 255))
        if int(cv2.countNonZero(m)) < min_area:
            return None
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        n, lab, st, cen = cv2.connectedComponentsWithStats(m, 8)
        best = None
        for k in range(1, n):
            a = int(st[k, 4])
            if not (min_area <= a <= max_area):
                continue
            # 指针是"圆/十字": 外接框接近方形且填充率不低
            bw_, bh_ = int(st[k, 2]), int(st[k, 3])
            if bh_ <= 0 or not (0.55 <= bw_ / float(bh_) <= 1.8):
                continue
            if a / float(bw_ * bh_) < 0.35:
                continue
            if not (30 <= a <= 900):
                continue
            cand = (a, float(cen[k][0]) + ox, float(cen[k][1]) + oy)
            if best is None or cand[0] > best[0]:
                best = cand
        if best is None:
            return None
        return (best[1], best[2], best[0])
    except Exception:                              # noqa: BLE001
        return None

def find_cursor_candidates(frame, box=None):
    """-> [(x, y, area), ...] 所有像"指针"的绿色小块(按面积降序)"""
    out = []
    if frame is None or frame.size == 0:
        return out
    h, w = frame.shape[:2]
    img, ox, oy = frame, 0, 0
    if box is not None:
        bx, by, bw, bh = [int(v) for v in box[:4]]
        bx = max(0, bx); by = max(0, by)
        bw = min(bw, w - bx); bh = min(bh, h - by)
        if bw > 32 and bh > 32:
            img, ox, oy = frame[by:by + bh, bx:bx + bw], bx, by
    try:
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        m = cv2.inRange(hsv, np.array(HSV_LO), np.array(HSV_HI))
        if int(cv2.countNonZero(m)) < 25:
            return out
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        n, lab, st, cen = cv2.connectedComponentsWithStats(m, 8)
        for k in range(1, n):
            a = int(st[k, 4])
            bw_, bh_ = int(st[k, 2]), int(st[k, 3])
            if not (30 <= a <= 900) or bh_ <= 0:
                continue
            if not (0.55 <= bw_ / float(bh_) <= 1.8):
                continue
            if a / float(bw_ * bh_) < 0.35:
                continue
            out.append((float(cen[k][0]) + ox, float(cen[k][1]) + oy, a))
        out.sort(key=lambda t: -t[2])
    except Exception:                              # noqa: BLE001
        return []
    return out
