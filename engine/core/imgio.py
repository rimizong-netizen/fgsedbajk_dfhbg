"""Unicode 安全的图片读写（OpenCV 在 Windows 上用 ANSI fopen，中文路径会读不到）

用法：
    from core.imgio import imread_u, imwrite_u
    img = imread_u(r"C:\\...\\触发模板\\minigame\\cover.png", cv2.IMREAD_GRAYSCALE)
    imwrite_u(r"C:\\...\\模板.png", img)
"""
import os

import cv2
import numpy as np


def imread_u(path: str, flags: int = cv2.IMREAD_COLOR):
    """同 cv2.imread，但支持中文/空格路径；失败返回 None"""
    try:
        with open(path, "rb") as f:
            buf = np.frombuffer(f.read(), np.uint8)
        return cv2.imdecode(buf, flags)
    except Exception:                              # noqa: BLE001
        return None


def imwrite_u(path: str, img) -> bool:
    """同 cv2.imwrite，但支持中文/空格路径"""
    try:
        ext = os.path.splitext(path)[1] or ".png"
        ok, buf = cv2.imencode(ext, img)
        if not ok:
            return False
        with open(path, "wb") as f:
            f.write(buf.tobytes())
        return True
    except Exception:                              # noqa: BLE001
        return False