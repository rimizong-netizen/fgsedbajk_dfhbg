# -*- coding: utf-8 -*-
"""Unicode 路径可靠的图片读写 (Windows 中文路径 cv2.imread/imwrite 会失败)"""
from __future__ import annotations

import os

import cv2
import numpy as np


def imread_u(path, flags=cv2.IMREAD_COLOR):
    try:
        return cv2.imdecode(np.fromfile(path, dtype=np.uint8), flags)
    except Exception:  # noqa: BLE001
        return None


def imwrite_u(path, img) -> bool:
    try:
        ext = os.path.splitext(path)[1] or ".png"
        ok, buf = cv2.imencode(ext, img)
        if not ok:
            return False
        buf.tofile(path)
        return True
    except Exception:  # noqa: BLE001
        return False
