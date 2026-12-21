# -*- coding: utf-8 -*-
"""采集原始帧自解码自检（不碰真采集卡，用假 VideoCapture）

验证 MSMF CONVERT_RGB=0 -> NV12 原始字节 -> 自己 cvtColor 这条低延迟快路：
  1) NV12 解码得到正确的 BGR 形状/中性灰
  2) 走 MSMF 且 CONVERT_RGB=0 时 _open 进入 raw_mode=nv12
  3) 采集线程发布的是解码后的 BGR 帧（不是原来的 1 行原始缓冲）
  4) 设备不支持 raw（read 直接给 BGR）时，自动切回驱动内转换并仍能打开
"""
import os
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ.pop("KINGSMAN_NO_CAPTURE", None)

import cv2                                              # noqa: E402
import core.capture as C                                # noqa: E402

FAIL = []


def chk(cond, msg):
    print(("  [OK] " if cond else "  [!!] ") + msg)
    if not cond:
        FAIL.append(msg)


def make_nv12(w, h, y=128):
    return np.full((1, w * h * 3 // 2), y, np.uint8)


class FakeRawCap:
    made = []

    def __init__(self, index=0, api=0):
        self.api = api
        self.opened = True
        self.props = {}
        self.released = False
        self.raw = False
        FakeRawCap.made.append(api)

    def isOpened(self):
        return self.opened

    def set(self, prop, val):
        self.props[prop] = val
        if prop == cv2.CAP_PROP_CONVERT_RGB:
            self.raw = (float(val) == 0.0)
        return True

    def get(self, prop):
        if prop == cv2.CAP_PROP_FPS:
            return 30.0
        if prop == cv2.CAP_PROP_FRAME_WIDTH:
            return 1920
        if prop == cv2.CAP_PROP_FRAME_HEIGHT:
            return 1080
        if prop == cv2.CAP_PROP_FOURCC:
            return 0
        return self.props.get(prop, 0)

    def read(self):
        time.sleep(0.01)
        if self.raw:
            return True, make_nv12(1920, 1080)
        f = np.full((1080, 1920, 3), 128, np.uint8)
        return True, f

    def release(self):
        self.released = True


def t1_decode_unit():
    print("① _raw_nv12_to_bgr 单元")
    cap = C.CaptureThread("config/device.yaml")
    cap._w, cap._h = 320, 180
    for raw in (make_nv12(320, 180).reshape(180 * 3 // 2, 320),
                make_nv12(320, 180)):
        out = cap._raw_nv12_to_bgr(raw)
        chk(out is not None and out.shape == (180, 320, 3) and out.dtype == np.uint8,
            f"NV12 -> BGR 形状 {None if out is None else out.shape}")
        if out is not None:
            chk(int(out.max()) - int(out.min()) < 8 and 100 < float(out.mean()) < 150,
                f"中性灰解码正常（min={out.min()} max={out.max()} mean={out.mean():.1f}）")
    chk(cap._raw_nv12_to_bgr(None) is None, "None 输入返回 None")
    chk(cap._raw_nv12_to_bgr(np.zeros((2, 3), np.uint8)) is None, "形状不符返回 None")
    yuy2 = np.full((180, 320, 2), 128, np.uint8)
    out2 = cap._raw_nv12_to_bgr(yuy2)
    chk(out2 is not None and out2.shape == (180, 320, 3),
        f"YUY2 -> BGR 形状 {None if out2 is None else out2.shape}")


def t2_raw_mode_open_and_loop():
    print("② 假设备 raw NV12：_open 进 raw_mode，采集线程交付 BGR")
    orig = cv2.VideoCapture
    cv2.VideoCapture = lambda *a, **k: FakeRawCap(*a, **k)   # noqa: E731
    FakeRawCap.made.clear()
    cap = None
    try:
        cap = C.CaptureThread("config/device.yaml")
        cap._backend = "msmf"          # 自检与当前 device.yaml 的后端选择无关
        ok = cap._open()
        chk(ok and cap._raw_mode == "nv12", f"open={ok} raw_mode={cap._raw_mode}")
        chk(FakeRawCap.made and FakeRawCap.made[0] == cv2.CAP_MSMF,
            f"先试 MSMF（{FakeRawCap.made[:2]}）")
        chk(cap.start(), "采集线程启动")
        time.sleep(0.25)
        fr, seq, _t = cap.latest()
        chk(seq > 0 and fr is not None and fr.ndim == 3 and fr.shape == (1080, 1920, 3),
            f"latest() 是解码后的 BGR（seq={seq} shape={None if fr is None else fr.shape}）")
        if fr is not None:
            chk(abs(float(fr.mean()) - 128.0) < 10.0, f"帧内容为中性灰（mean={fr.mean():.1f}）")
        chk(cap.status().get("raw_mode") == "nv12", "status().raw_mode = nv12")
    finally:
        if cap is not None:
            cap.stop()
        cv2.VideoCapture = orig


def t3_fallback_to_converted_bgr():
    print("③ 设备不支持 raw：自动切回 CONVERT_RGB=1 并正常打开")
    orig = cv2.VideoCapture
    cv2.VideoCapture = lambda *a, **k: FakeRawCap(*a, **k)   # noqa: E731

    class FakeAlwaysBgr(FakeRawCap):
        def read(self):
            time.sleep(0.01)
            return True, np.full((1080, 1920, 3), 128, np.uint8)

    cv2.VideoCapture = lambda *a, **k: FakeAlwaysBgr(*a, **k)
    cap = None
    try:
        cap = C.CaptureThread("config/device.yaml")
        cap._backend = "msmf"
        ok = cap._open()
        chk(ok and cap._raw_mode is None, f"open={ok} raw_mode={cap._raw_mode}（回退驱动转换）")
        chk(float(cap._cap.props.get(cv2.CAP_PROP_CONVERT_RGB, 1)) == 1.0,
            "CONVERT_RGB 已切回 1")
    finally:
        if cap is not None:
            cap.stop()
        cv2.VideoCapture = orig


def main():
    for fn in (t1_decode_unit, t2_raw_mode_open_and_loop,
               t3_fallback_to_converted_bgr):
        fn()
    print()
    if FAIL:
        print(f"采集原始帧自解码 FAIL ({len(FAIL)} 项)")
        return 1
    print("采集原始帧自解码 PASS（NV12 解码/raw_mode/回退 BGR）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
