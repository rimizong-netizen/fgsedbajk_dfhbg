# -*- coding: utf-8 -*-
"""帧差判定 (从 FarmLoop 顶层抽出, 供 loop 与 login_flow 共用)"""
from __future__ import annotations


def changed(a, b, min_px: int = 3000) -> bool:
    """两帧是否有实质变化 (整屏变化像素数 > min_px) —— 判断一次点击有没有生效。

    阈值 3000px: 实测登录界面完全静止时是 0; 但频道界面有场景动画(负载条闪动等),
    按钮/选中高亮变化是几千 px 以上。取 400 兼顾"光标自己动"不算数。
    """
    if a is None or b is None or a.shape != b.shape:
        return False
    try:
        import cv2 as _cv
        d = _cv.absdiff(_cv.cvtColor(a, _cv.COLOR_BGR2GRAY),
                        _cv.cvtColor(b, _cv.COLOR_BGR2GRAY))
        return int((d > 18).sum()) > min_px
    except Exception:  # noqa: BLE001
        return False
