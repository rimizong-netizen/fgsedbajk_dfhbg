# -*- coding: utf-8 -*-
"""把帧切成 4 块并画坐标网格, 方便人工标定真值 (每块 960x540, 网格 100px)"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

import _guard  # noqa: E402,F401

_guard.install()

import cv2  # noqa: E402
import numpy as np  # noqa: E402

FRAME = sys.argv[1] if len(sys.argv) > 1 else "frames/test_last.png"
TAG = os.path.splitext(os.path.basename(FRAME))[0]
frame = cv2.imdecode(np.fromfile(FRAME, dtype=np.uint8), cv2.IMREAD_COLOR)
H, W = frame.shape[:2]
print(f"{FRAME} {W}x{H}")

QUADS = [("TL", 0, 0), ("TR", W // 2, 0), ("BL", 0, H // 2), ("BR", W // 2, H // 2)]
for name, x0, y0 in QUADS:
    crop = frame[y0:y0 + H // 2, x0:x0 + W // 2].copy()
    ch, cw = crop.shape[:2]
    # 网格: 每 100px 一条, 标签写绝对坐标
    for gx in range(0, cw + 1, 100):
        col = (0, 255, 255) if (x0 + gx) % 500 == 0 else (90, 90, 90)
        cv2.line(crop, (gx, 0), (gx, ch - 1), col, 1)
        cv2.putText(crop, str(x0 + gx), (gx + 2, 14),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.38, (0, 255, 255), 1, cv2.LINE_AA)
    for gy in range(0, ch + 1, 100):
        col = (0, 255, 255) if (y0 + gy) % 500 == 0 else (90, 90, 90)
        cv2.line(crop, (0, gy), (cw - 1, gy), col, 1)
        cv2.putText(crop, str(y0 + gy), (2, gy + 14),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.38, (0, 255, 255), 1, cv2.LINE_AA)
    out = f"frames/_grid_{TAG}_{name}.png"
    cv2.imencode(".png", crop)[1].tofile(out)
    print(f"  {out}  (原点绝对坐标 {x0},{y0})")