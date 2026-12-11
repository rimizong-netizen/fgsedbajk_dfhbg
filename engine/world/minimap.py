# -*- coding: utf-8 -*-
"""小地图定位：自适应 inner_box + 视口在官方 canvas 中的偏移（卷轴逆解）

对应《01_小地图定位与世界坐标解算》第 3、5 节，落成两个确定性函数：

  find_inner_box(frame)                 自适应找小地图内部深色画布（含边框剥离）
  align_view(crop, canvas)              当前视口 -> 官方 canvas 的 (dx, dy, score)

本模块只做"图 -> 坐标"的换算，不参与任何导航/战斗判定。
"""
from __future__ import annotations

import cv2
import numpy as np


def _refine_pure_dark_client_rect(roi_img: np.ndarray, outer_box: tuple) -> tuple:
    """沿四边向内扫描亮度，剔除 1~3px 浅色边框/标题分割线（文档 3.3 节）。"""
    x, y, w, h = outer_box
    gray = cv2.cvtColor(roi_img[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY)
    sh, sw = gray.shape
    if sh < 8 or sw < 8:
        return outer_box

    edge_y = int(min(12, max(2, sh // 10)))
    top_in = 0
    while top_in < edge_y and float(np.mean(gray[top_in, :])) >= 90.0:
        top_in += 1
    bot_in = 0
    while bot_in < edge_y and float(np.mean(gray[sh - 1 - bot_in, :])) >= 90.0:
        bot_in += 1

    valid = gray[top_in:max(top_in + 5, sh - bot_in), :]
    if valid.size == 0:
        return outer_box
    edge_x = int(min(12, max(2, sw // 15)))
    left_in = 0
    while left_in < edge_x and float(np.mean(valid[:, left_in])) >= 90.0:
        left_in += 1
    right_in = 0
    while right_in < edge_x and float(np.mean(valid[:, sw - 1 - right_in])) >= 90.0:
        right_in += 1

    return (x + left_in, y + top_in,
            max(10, w - left_in - right_in), max(10, h - top_in - bot_in))


def find_inner_box(frame: np.ndarray, roi_frac=(0.40, 0.35)) -> tuple | None:
    """-> (x, y, w, h) | None。只扫左上角 ROI 找"深色矩形"。"""
    if frame is None or frame.ndim != 3:
        return None
    h0, w0 = frame.shape[:2]
    rw, rh = int(w0 * roi_frac[0]), int(h0 * roi_frac[1])
    roi = frame[:rh, :rw]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 30, 100)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=1)
    cnts, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    best = None
    for c in cnts:
        bx, by, bw, bh = cv2.boundingRect(c)
        if not (3 <= bx <= 18 and 60 <= by <= 120):
            continue
        if bw < 100 or bh < 80:
            continue
        ar = bw / float(bh)
        if not (0.4 <= ar <= 3.0):
            continue
        sub = roi[by:by + bh, bx:bx + bw]
        b, g, r = cv2.split(sub)
        dark = float(np.mean((b < 85) & (g < 85) & (r < 85)))
        if dark <= 0.40 or float(np.mean(sub)) >= 110.0:
            continue
        score = (bw * bh) * (1.0 + dark)
        if best is None or score > best[0]:
            best = (score, (bx, by, bw, bh))

    if best is None:
        # 备选：深色掩码形态学闭运算（文档 3.1 的兜底分支）
        dark_mask = ((gray < 85).astype(np.uint8) * 255)
        dark_mask = cv2.morphologyEx(dark_mask, cv2.MORPH_CLOSE,
                                     np.ones((15, 15), np.uint8))
        cnts2, _ = cv2.findContours(dark_mask, cv2.RETR_EXTERNAL,
                                    cv2.CHAIN_APPROX_SIMPLE)
        for c in cnts2:
            bx, by, bw, bh = cv2.boundingRect(c)
            if bx <= 18 and by >= 60 and bw >= 100 and bh >= 80:
                sc = bw * bh
                if best is None or sc > best[0]:
                    best = (sc, (bx, by, bw, bh))
        if best is None:
            return None

    box = _refine_pure_dark_client_rect(roi, best[1])
    return (int(box[0]), int(box[1]), int(box[2]), int(box[3]))


def align_view(crop: np.ndarray, canvas: np.ndarray) -> tuple:
    """当前视口在官方 canvas 里的偏移 -> (dx, dy, score, matched)

    crop / canvas 都是 BGR。约定：
      · 尺寸相等 -> 同一空间，偏移 (0,0)，score=1
      · canvas 更大 -> 用 canvas 上做模板匹配（crop 视口 ⊂ canvas 局部）
      · crop 更大   -> 用 crop 上做（说明我们的裁剪比官方底图大，可能是 pad）
    匹配失败（得分 < 0.35）时返回 matched=False，调用方应退回"不做卷轴补偿"。
    """
    if crop is None or canvas is None:
        return 0, 0, -1.0, False
    cg = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    bg = cv2.cvtColor(canvas, cv2.COLOR_BGR2GRAY) if canvas.ndim == 3 else canvas
    ch, cw = cg.shape[:2]
    bh, bw = bg.shape[:2]
    if (ch, cw) == (bh, bw):
        return 0, 0, 1.0, True
    if ch <= bh and cw <= bw:
        res = cv2.matchTemplate(bg, cg, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        return int(loc[0]), int(loc[1]), float(mx), float(mx) >= 0.35
    if bh <= ch and bw <= cw:
        res = cv2.matchTemplate(cg, bg, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        return -int(loc[0]), -int(loc[1]), float(mx), float(mx) >= 0.35
    return 0, 0, -1.0, False


def scale_to_canvas(crop_size: tuple, canvas_size: tuple) -> tuple:
    """视口像素 -> canvas 像素的线性缩放系数（尺寸不同时才需要）。"""
    cw, ch = float(crop_size[0]), float(crop_size[1])
    bw, bh = float(canvas_size[0]), float(canvas_size[1])
    if not (cw and ch):
        return 1.0, 1.0
    return bw / cw, bh / ch

def locate_view_by_canvas(frame, canvas, roi_frac=(0.40, 0.35),
                          scales=(1.0, 0.98, 1.02, 0.95, 1.05),
                          min_score: float = 0.5) -> dict:
    """用官方小地图底图直接在画面上定位视口（本客户端的小地图是有彩色的，
    文档里"深色矩形"的判据不适用，直接拿官方 canvas 做模板匹配最稳）。

    -> {"box": (x, y, w, h) | None, "scale": s, "score": f, "matched": bool}
    先按 1:1，得分不够再试 ±几 %（应对客户端缩放/DPI 差异）。
    """
    if frame is None or canvas is None:
        return {"box": None, "scale": 1.0, "score": -1.0, "matched": False}
    h0, w0 = frame.shape[:2]
    rw, rh = int(w0 * roi_frac[0]), int(h0 * roi_frac[1])
    roi = frame[:rh, :rw]
    best = None
    for s in scales:
        t = canvas if abs(s - 1.0) < 1e-6 else cv2.resize(
            canvas, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        th, tw = t.shape[:2]
        if th > roi.shape[0] or tw > roi.shape[1] or th < 20 or tw < 40:
            continue
        res = cv2.matchTemplate(roi, t, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        if best is None or mx > best[0]:
            best = (float(mx), float(s), int(loc[0]), int(loc[1]), tw, th)
    if best is None:
        return {"box": None, "scale": 1.0, "score": -1.0, "matched": False}
    mx, s, x, y, tw, th = best
    return {"box": (x, y, tw, th), "scale": s, "score": mx, "matched": mx >= min_score}
