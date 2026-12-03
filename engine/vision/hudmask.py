# -*- coding: utf-8 -*-
"""HUD 掩膜: 亮度分位归一 + 白底黑字反相 + 目标字高缩放

来源: 枫记 fj.need.run 的 `presets/mxdc/level-image.ts` / `yellow-level-image.ts` /
`core/image.ts`（2026-11-23 精读，见 docs/枫记-源码逐份精读.md）。

三件事:
  1. 找"底/字": 橙牌底、黄字、白字 各一套颜色判据（不是亮度阈值）
  2. 亮度分位归一: low=p90(底亮度) / high=p95(全区亮度)，alpha=(L-low)/(high-low)
     -> 输出 **白底黑字** (255*(1-alpha))，后面所有识别都喂这张图
  3. 缩放到**目标字高** (默认 120px)，最大 8 倍，步进 0.25

一律"宁可不读，不许猜": 触边、太稀、太淡、前景过多 -> 返回 None。
"""
from __future__ import annotations

import cv2
import numpy as np

# ---- 颜色判据 (逐字来自枫记源码) ----
ORANGE = dict(r_min=180, g_min=65, g_max=200, b_max=100, r_over_g=45)
YELLOW = dict(r_min=110, g_min=100, min_rg_minus_b=60, abs_rg_max=65)
WHITE = dict(v_min=150, s_max=140)        # 我们自己的白字判据(HSV)

# ---- 归一化门槛 ----
MIN_CONTRAST_ORANGE = 32       # 橙牌: high-low >= 32
MIN_CONTRAST_YELLOW = 60       # 黄字: high-low >= 60
MIN_FOREGROUND_RATIO = 0.004   # 前景至少占 0.4%
MAX_FOREGROUND_RATIO = 0.65    # 前景最多占 65%

# ---- 缩放 ----
TARGET_HEIGHT = 120
MAX_SCALE = 8
MIN_SCALE = 1.5
SCALE_STEP = 0.25
PADDING = 3


def to_rgb(img):
    if img is None or getattr(img, "size", 0) == 0:
        return None
    if img.ndim == 2:
        return cv2.cvtColor(img, cv2.COLOR_GRAY2RGB)
    return cv2.cvtColor(img[:, :, :3], cv2.COLOR_BGR2RGB)


def luminance(rgb):
    f = rgb.astype(np.float32)
    return 0.299 * f[:, :, 0] + 0.587 * f[:, :, 1] + 0.114 * f[:, :, 2]


def _pct(arr, q):
    if arr is None or len(arr) == 0:
        return 0.0
    return float(np.percentile(np.asarray(arr, dtype=np.float32), q * 100.0))


def orange_mask(rgb):
    """橙牌底 (亮橙/琥珀). 返回 bool 掩膜"""
    f = rgb.astype(np.int16)
    r, g, b = f[:, :, 0], f[:, :, 1], f[:, :, 2]
    return ((r > ORANGE["r_min"]) & (g > ORANGE["g_min"]) & (g < ORANGE["g_max"])
            & (b < ORANGE["b_max"]) & (r > g + ORANGE["r_over_g"]))


def yellow_mask(rgb):
    """黄字墨迹 (压在暗底上). 返回 bool 掩膜"""
    f = rgb.astype(np.int16)
    r, g, b = f[:, :, 0], f[:, :, 1], f[:, :, 2]
    mn = np.minimum(r, g)
    return ((r >= YELLOW["r_min"]) & (g >= YELLOW["g_min"])
            & (mn - b >= YELLOW["min_rg_minus_b"])
            & (np.abs(r - g) <= YELLOW["abs_rg_max"]))


def white_mask(img):
    """白字 (亮 + 低饱和). 返回 bool 掩膜"""
    rgb = to_rgb(img)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    return ((hsv[:, :, 2] >= WHITE["v_min"]) & (hsv[:, :, 1] <= WHITE["s_max"]))


def _bbox(mask):
    ys, xs = np.where(mask)
    if xs.size == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def _touches_edge(bb, shape, margin=0):
    x0, y0, x1, y1 = bb
    h, w = shape[:2]
    return x0 <= margin or y0 <= margin or x1 >= w - 1 - margin or y1 >= h - 1 - margin


def normalize_invert(rgb, bg_mask=None, min_contrast=MIN_CONTRAST_ORANGE,
                     margin=2, ink_mask=None):
    """亮度分位归一 + 反相成"白底黑字" -> (mask8, info)

    bg_mask: 底色掩膜 (橙牌) 。None 时用"全区分位"当黑场。
    info: dict(bbox, low, high, contrast, fg_ratio, reason)
    """
    if rgb is None:
        return None, {"reason": "no-image"}
    lum = luminance(rgb)
    if ink_mask is not None and ink_mask.any():
        # **已知墨迹时**: 黑场取"非墨迹"高分位, 白场取"墨迹"高分位
        # (暗底白字不能用全图分位, 否则面板把白场压扁)
        bg = lum[~ink_mask]
        fg = lum[ink_mask]
        low = _pct(bg if bg.size else lum.ravel(), 0.90)
        high = _pct(fg, 0.90)
    elif bg_mask is not None and bg_mask.any():
        background = lum[bg_mask]
        low = _pct(background, 0.90)
        high = _pct(lum.ravel(), 0.95)
    else:
        background = lum.ravel()
        low = _pct(background, 0.20)
        high = _pct(lum.ravel(), 0.95)
    contrast = high - low
    if contrast < min_contrast:
        return None, {"reason": "low-contrast", "low": round(low, 1),
                      "high": round(high, 1), "contrast": round(contrast, 1)}
    alpha = np.clip((lum - low) / max(1e-6, contrast), 0.0, 1.0)
    fg = float((alpha >= 0.5).mean())
    if fg < MIN_FOREGROUND_RATIO:
        return None, {"reason": "no-ink", "fg_ratio": round(fg, 4)}
    if fg > MAX_FOREGROUND_RATIO:
        return None, {"reason": "too-much-ink", "fg_ratio": round(fg, 4)}
    mask = np.full(rgb.shape[:2], 255, np.uint8)
    mask[:] = (255.0 * (1.0 - alpha)).astype(np.uint8)

    # 裁到墨迹外框 + 加白边距 (对应枫记 margin 2/3)
    ink = mask < 200
    bb = _bbox(ink)
    if bb is None:
        return None, {"reason": "no-ink"}
    x0, y0, x1, y1 = bb
    crop = mask[y0:y1 + 1, x0:x1 + 1]
    crop = cv2.copyMakeBorder(crop, margin, margin, margin, margin,
                              cv2.BORDER_CONSTANT, value=255)
    return crop, {"bbox": bb, "low": round(low, 1), "high": round(high, 1),
                  "contrast": round(contrast, 1), "fg_ratio": round(fg, 4),
                  "size": (int(crop.shape[1]), int(crop.shape[0]))}


def resolve_scale(src_h, target=TARGET_HEIGHT, max_scale=MAX_SCALE,
                  min_scale=MIN_SCALE, step=SCALE_STEP):
    """目标字高 -> 缩放倍数 (步进 0.25, 夹在 [min_scale, max_scale])"""
    if not src_h or src_h <= 0:
        return 1.0
    desired = float(target) / float(src_h)
    stepped = round(desired / step) * step
    return round(min(max_scale, max(min_scale, stepped)), 4)


def enhance(mask, scale=None, padding=PADDING, contrast=1.0, sharpen=0.0,
            gray=False, interpolation="smooth", target=TARGET_HEIGHT,
            max_scale=MAX_SCALE):
    """放大(复制边缘填充)+对比+锐化, 与枫记 enhanceOcrTextImage 同序"""
    if mask is None or mask.size == 0:
        return None
    h = mask.shape[0]
    s = scale if scale else resolve_scale(h, target=target, max_scale=max_scale)
    pad = max(0, int(round(padding * 1)))       # padding 单位: 源像素
    out = None
    if interpolation == "pixelated":
        out = cv2.resize(mask, (max(1, int(round(mask.shape[1] * s))),
                                max(1, int(round(mask.shape[0] * s)))),
                         interpolation=cv2.INTER_NEAREST)
    else:
        out = cv2.resize(mask, (max(1, int(round(mask.shape[1] * s))),
                                max(1, int(round(mask.shape[0] * s)))),
                         interpolation=cv2.INTER_CUBIC)
    scaled_pad = int(round(pad * s))
    if scaled_pad > 0:
        out = cv2.copyMakeBorder(out, scaled_pad, scaled_pad, scaled_pad,
                                 scaled_pad, cv2.BORDER_REPLICATE)
    if gray and out.ndim == 3:
        out = cv2.cvtColor(out, cv2.COLOR_BGR2GRAY)
    if abs(contrast - 1.0) > 1e-6 or sharpen > 0:
        f = out.astype(np.float32)
        if abs(contrast - 1.0) > 1e-6:
            f = 128.0 + (f - 128.0) * max(0.0, contrast)
        if sharpen > 0 and f.shape[0] > 2 and f.shape[1] > 2:
            k = np.array([[0, -1, 0], [-1, 4, -1], [0, -1, 0]], np.float32)
            blur = cv2.filter2D(f, -1, k, borderType=cv2.BORDER_REPLICATE)
            f = f + blur * max(0.0, sharpen) * 0.5
        out = np.clip(f, 0, 255).astype(np.uint8)
    return out


def invert(mask):
    if mask is None:
        return None
    return (255 - mask).astype(np.uint8)


def prepare(img, kind="auto", strict_edge=False):
    """一步到位: 找底/字 -> 归一化 -> 白底黑字

    kind: 'orange'(橙牌白字) / 'yellow'(暗底黄字) / 'white'(纯白字) / 'auto'
    -> (mask8, info)
    """
    rgb = to_rgb(img)
    if rgb is None:
        return None, {"reason": "no-image"}
    kind = (kind or "auto").lower()
    if kind in ("auto", "orange"):
        om = orange_mask(rgb)
        bb = _bbox(om)
        if bb is not None:
            area = (bb[2] - bb[0] + 1) * (bb[3] - bb[1] + 1)
            cover = float(om.sum()) / float(max(1, area))
            if _touches_edge(bb, rgb.shape[:2]) and (strict_edge or kind == "orange"):
                if kind == "orange" and strict_edge:
                    return None, {"reason": "touches-edge", "bbox": bb}
                if kind == "orange":
                    pass          # 非严格: 允许贴边, 继续走归一化
            if cover >= 0.25:
                mask, info = normalize_invert(rgb, om, MIN_CONTRAST_ORANGE, margin=2)
                if mask is not None:
                    info["kind"] = "orange"
                    return mask, info
        if kind == "orange":
            return None, {"reason": "no-orange-badge"}
    if kind in ("auto", "yellow"):
        ym = yellow_mask(rgb)
        bb = _bbox(ym)
        if bb is not None and (not strict_edge or not _touches_edge(bb, rgb.shape[:2])):
            mask, info = normalize_invert(rgb, None, MIN_CONTRAST_YELLOW,
                                          margin=3, ink_mask=ym)
            if mask is not None:
                info["kind"] = "yellow"
                return mask, info
        if kind == "yellow":
            return None, {"reason": "no-yellow-ink"}
    # 兜底: 纯白字
    wm = white_mask(rgb)
    bb = _bbox(wm)
    if bb is None:
        return None, {"reason": "no-white-ink"}
    if strict_edge and _touches_edge(bb, rgb.shape[:2]):
        return None, {"reason": "touches-edge", "bbox": bb}
    mask, info = normalize_invert(rgb, None, 20, margin=2, ink_mask=wm)
    if mask is None:
        return None, info
    info["kind"] = "white"
    return mask, info