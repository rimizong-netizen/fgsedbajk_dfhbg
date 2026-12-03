# -*- coding: utf-8 -*-
"""画面没变就不重新识别 (P3)

移植自枫记 `core/image.ts` 的 `imageChanged` / `imageInferenceRequired`:

    step = max(1, floor(sqrt(pixelCount / 2048)))     # 最多采样约 2048 点
    pixelDiff = (|dR| + |dG| + |dB|) / (255*3)
    pixelDiff >= 0.08 -> changed++
    局部阈值 = clamp(threshold*0.25, 0.0015, 0.006)
    变了 = 平均差 >= threshold 或 changed/sampled >= 局部阈值

另外提供"最长间隔兜底": 即使画面没变, 超过 max_interval 也强制重识别。
"""
from __future__ import annotations

import math

import numpy as np

CHANGED_PIXEL_DIFF = 0.08


def image_changed(prev, cur, threshold=0.002):
    """-> bool ; 尺寸不同 / 首次 -> True"""
    if prev is None or cur is None:
        return True
    if prev.shape != cur.shape:
        return True
    h, w = cur.shape[:2]
    if h < 2 or w < 2:
        return True
    step = max(1, int(math.floor(math.sqrt((h * w) / 2048.0))))
    a = cur[::step, ::step]
    b = prev[::step, ::step]
    if a.ndim == 2:
        d = np.abs(a.astype(np.float32) - b.astype(np.float32)) / 255.0
    else:
        n = min(3, a.shape[2])
        d = (np.abs(a[:, :, :n].astype(np.float32)
                    - b[:, :, :n].astype(np.float32)).sum(axis=2)
             / (255.0 * 3.0))
    if d.size == 0:
        return True
    localized = min(0.006, max(0.0015, float(threshold) * 0.25))
    return bool(d.mean() >= threshold or (d >= CHANGED_PIXEL_DIFF).mean() >= localized)


def inference_required(prev, cur, last_at, now, max_interval=3.0,
                       threshold=0.002):
    """是否需要重新识别 (没变就跳过, 但超过 max_interval 一定重识别)"""
    if prev is None or last_at is None:
        return True
    if now - last_at >= max_interval:
        return True
    return image_changed(prev, cur, threshold)