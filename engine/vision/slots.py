# -*- coding: utf-8 -*-
"""锚点 -> 槽位: 用户只框一次, 等级/经验区自动算出来 (P0-1)

移植自枫记 `presets/mxdc/layout-regions.ts` + `layout-locator.ts`（2026-11-23 精读）:
  · HUD 参考尺寸 1364 x 39, 三条彩条的 x 偏移 offsets = [0, 168, 344]
  · 槽位(像素): level {8,7,86,28} / jobName {106,5,210,14} / exp 控件 {808,3,167,32}
  · 彩条(像素): hp {465,19,165,14}, mp = +168, exp = +344
  · 锚点 = 彩条左沿; HUD 左上 = (anchorX - 465*sx, anchorY - 19*sy)

用法:
    rois = yaml["rois"]
    derived = derive(rois)          # -> {level_text, exp_text, exp_pct, ...}
    ok, diffs = check(rois)         # 现有 ROI 与推导值是否一致
"""
from __future__ import annotations

import numpy as np

BAR_OFFSETS = (0, 168, 344)
BAR_HP = (465.0, 19.0, 165.0, 14.0)      # x, y, w, h (参考像素)
SLOT_LEVEL = (8.0, 7.0, 86.0, 28.0)
SLOT_JOB = (106.0, 5.0, 210.0, 14.0)
SLOT_EXP_WIDGET = (808.0, 3.0, 167.0, 32.0)
# 经验数字条: 控件上方那一行 (实测: 约占控件高的 0..52%)
EXP_TEXT_BAND = (808.0, 3.0, 167.0, 17.0)
# 百分比: 数字条右侧 (实测: 括号与百分比在该条的右半段)
EXP_PCT_BAND = (956.0, 3.0, 70.0, 17.0)
# 金币: 帧级 ROI (枫记 FRAME_ROI.mesos = {.79,.486,.125,.034}) —— 与 HUD 锚点无关
FRAME_GOLD = (0.79, 0.486, 0.125, 0.034)


def _n(roi):
    if not roi:
        return None
    try:
        return (float(roi["x"]), float(roi["y"]),
                float(roi["w"]), float(roi["h"]))
    except (KeyError, TypeError, ValueError):
        return None


def scale_from_bars(rois):
    """三条彩条 -> (sx, sy, origin_x, origin_y)  (归一化坐标)"""
    hp = _n(rois.get("hp_bar"))
    exp = _n(rois.get("exp_bar"))
    if not hp or not exp:
        return None
    sx = (exp[0] - hp[0]) / float(BAR_OFFSETS[2] - BAR_OFFSETS[0])
    if sx <= 0:
        return None
    sy = hp[3] / BAR_HP[3]
    if sy <= 0:
        return None
    ox = hp[0] - BAR_HP[0] * sx
    oy = hp[1] - BAR_HP[1] * sy
    return sx, sy, ox, oy


def _band(origin, sx, sy, band):
    bx, by, bw, bh = band
    return {"x": round(origin[0] + bx * sx, 6),
            "y": round(origin[1] + by * sy, 6),
            "w": round(bw * sx, 6),
            "h": round(bh * sy, 6)}


def derive(rois):
    """彩条 -> 各字段 ROI (归一化)。彩条缺失时返回 {}"""
    sc = scale_from_bars(rois or {})
    if not sc:
        return {}
    sx, sy, ox, oy = sc
    origin = (ox, oy)
    out = {
        "level_text": _band(origin, sx, sy, SLOT_LEVEL),
        "job_name": _band(origin, sx, sy, SLOT_JOB),
        "exp_text": _band(origin, sx, sy, EXP_TEXT_BAND),
        "exp_pct": _band(origin, sx, sy, EXP_PCT_BAND),
        "gold_text": {"x": round(FRAME_GOLD[0], 6), "y": round(FRAME_GOLD[1], 6),
                      "w": round(FRAME_GOLD[2], 6), "h": round(FRAME_GOLD[3], 6)},
        "_scale": {"sx": round(sx, 6), "sy": round(sy, 6),
                   "origin": [round(ox, 6), round(oy, 6)]},
    }
    return out


def check(rois, tol=0.012):
    """现有 ROI 与推导 ROI 是否一致 -> (ok, diffs)

    diffs: [(name, 现有, 推导, 最大偏差)]。偏差 > tol 视为不一致
    """
    derived = derive(rois)
    if not derived:
        return False, []
    diffs = []
    for name in ("level_text", "exp_text", "exp_pct"):
        cur = _n(rois.get(name))
        want = _n(derived.get(name))
        if not cur or not want:
            continue
        d = max(abs(cur[i] - want[i]) for i in range(4))
        if d > tol:
            diffs.append((name, cur, want, round(d, 4)))
    return (not diffs), diffs


def apply(rois, names=("level_text", "exp_text", "exp_pct", "gold_text")):
    """把推导值写回 rois (原地, 返回被改的名字列表)"""
    derived = derive(rois)
    changed = []
    for name in names:
        want = derived.get(name)
        if not want:
            continue
        cur = _n(rois.get(name))
        if cur and max(abs(cur[i] - _n(want)[i]) for i in range(4)) <= 0.002:
            continue
        rois[name] = dict(want)
        changed.append(name)
    return changed


NEUTRAL_CHROMA_MAX = 65          # 彩度差上限 (枫记: max-min < 65)
NEUTRAL_R_MIN = 15
NEUTRAL_R_MAX = 150
NEUTRAL_RATIO_MIN = 0.55         # 低于此值 -> 槽位可能被遮挡/被彩底铺满


def neutral_ratio(frame, rect_px, step=2):
    """槽位里"低彩度中性像素"的占比 (枫记 layout-locator 的遮挡闸门)

    frame: BGR 帧; rect_px: (x, y, w, h)
    -> 0.0~1.0 ; 帧/框非法返回 None
    """
    if frame is None or rect_px is None:
        return None
    try:
        x, y, w, h = [int(v) for v in rect_px]
    except (TypeError, ValueError):
        return None
    H, W = frame.shape[:2]
    x = max(0, min(x, W - 1))
    y = max(0, min(y, H - 1))
    w = max(1, min(w, W - x))
    h = max(1, min(h, H - y))
    if w < 4 or h < 4:
        return None
    sub = frame[y:y + h:step, x:x + w:step, :3].astype(np.int16)
    if sub.size == 0:
        return None
    b, g, r = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    neutral = (mx - mn < NEUTRAL_CHROMA_MAX) & (r > NEUTRAL_R_MIN) \
        & (r < NEUTRAL_R_MAX)
    return float(neutral.mean())


def occlusion(frame, rois, step=2):
    """用推导出的等级槽位判断"HUD 是否被彩底/遮挡铺满" -> (ratio|None, ok)

    ok=False 表示 `neutral_ratio < 0.55`（枫记会直接不产出该区域）
    """
    derived = derive(rois or {})
    slot = derived.get("level_text")
    if not slot or frame is None:
        return None, True
    px = slot_px(derived, "level_text", frame.shape[1], frame.shape[0])
    ratio = neutral_ratio(frame, px, step=step)
    if ratio is None:
        return None, True
    return ratio, ratio >= NEUTRAL_RATIO_MIN


def slot_px(rois, name, frame_w, frame_h):
    """归一化槽位 -> 像素框 (供裁图)"""
    r = _n((rois or {}).get(name))
    if not r:
        return None
    x = int(round(r[0] * frame_w))
    y = int(round(r[1] * frame_h))
    w = max(4, int(round(r[2] * frame_w)))
    h = max(4, int(round(r[3] * frame_h)))
    x = max(0, min(x, frame_w - 4))
    y = max(0, min(y, frame_h - 4))
    w = min(w, frame_w - x)
    h = min(h, frame_h - y)
    return x, y, w, h