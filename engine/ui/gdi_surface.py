"""Win32 GDI 直刷（替代 Tk PhotoImage/PPM 软解码）

核心：StretchDIBits 把一段 BGRA(32bpp, top-down) 位图直接刷到控件 HWND。
      · biHeight = -height  -> top-down，图像不会上下颠倒
      · 32bpp BGRA          -> 每行天然 4 字节对齐，不会有斜纹/错位
      · SetStretchBltMode(COLORONCOLOR) -> 缩放不做抖动，边缘清晰
      · 每次 blit 都 GetDC/ReleaseDC —— 不长期持有 HDC，不泄露 GDI 句柄

非 Windows / 初始化失败时 available() 返回 False，调用方回退 Tk 路径。
"""
from __future__ import annotations

import ctypes
import struct
import sys

BI_RGB = 0
DIB_RGB_COLORS = 0
SRCCOPY = 0x00CC0020
COLORONCOLOR = 3

_IS_WIN = sys.platform.startswith("win")


def make_dib_header(width: int, height: int, bpp: int = 32) -> bytes:
    """构造 BITMAPINFOHEADER(40B)：负高度 = top-down；返回 packed bytes（可测试）"""
    w = int(width)
    h = int(height)
    if bpp not in (24, 32):
        raise ValueError(f"只支持 24/32bpp，收到 {bpp}")
    stride = ((w * bpp + 31) // 32) * 4          # DIB 行对齐：4 字节倍数
    return struct.pack("<IiiHHIIiiII",
                       40,          # biSize
                       w,           # biWidth
                       -h,          # biHeight（负 = top-down）
                       1,           # biPlanes
                       bpp,         # biBitCount
                       BI_RGB,      # biCompression
                       stride * h,  # biSizeImage
                       0, 0,        # 分辨率
                       0, 0)        # 调色板


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32),
                ("biWidth", ctypes.c_int32),
                ("biHeight", ctypes.c_int32),
                ("biPlanes", ctypes.c_uint16),
                ("biBitCount", ctypes.c_uint16),
                ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32),
                ("biXPelsPerMeter", ctypes.c_int32),
                ("biYPelsPerMeter", ctypes.c_int32),
                ("biClrUsed", ctypes.c_uint32),
                ("biClrImportant", ctypes.c_uint32)]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER)]


def available() -> bool:
    """当前平台支持吗（Windows 且有 user32/gdi32）"""
    if not _IS_WIN:
        return False
    try:
        ctypes.WinDLL("user32")
        ctypes.WinDLL("gdi32")
        return True
    except Exception:                              # noqa: BLE001
        return False


def _libs():
    u = ctypes.WinDLL("user32", use_last_error=True)
    g = ctypes.WinDLL("gdi32", use_last_error=True)
    u.GetDC.restype = ctypes.c_void_p
    u.GetDC.argtypes = [ctypes.c_void_p]
    u.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    g.StretchDIBits.restype = ctypes.c_int
    g.StretchDIBits.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int,
                                ctypes.c_void_p, ctypes.c_void_p,
                                ctypes.c_uint32, ctypes.c_uint32]
    g.SetStretchBltMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    g.CreateCompatibleDC.restype = ctypes.c_void_p
    g.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    g.DeleteDC.argtypes = [ctypes.c_void_p]
    return u, g


def blit_to_hdc(hdc, bgra, x: int, y: int, w: int, h: int) -> bool:
    """把 bgra(HxWx4, top-down, 连续) 缩放刷到 hdc 的 (x,y,w,h) 矩形。

    可脱离窗口使用（测试里用内存 DC），失败返回 False。
    """
    if not _IS_WIN:
        return False
    try:
        import numpy as np
        if not isinstance(bgra, np.ndarray) or bgra.ndim != 3 or bgra.shape[2] != 4:
            return False
        if not bgra.flags["C_CONTIGUOUS"]:
            bgra = np.ascontiguousarray(bgra)
        sh, sw = int(bgra.shape[0]), int(bgra.shape[1])
        if sw <= 0 or sh <= 0 or w <= 0 or h <= 0:
            return False
        _, g = _libs()
        g.SetStretchBltMode(ctypes.c_void_p(hdc), COLORONCOLOR)
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = sw
        bmi.bmiHeader.biHeight = -sh          # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        bmi.bmiHeader.biSizeImage = sw * sh * 4
        r = g.StretchDIBits(ctypes.c_void_p(hdc),
                            int(x), int(y), int(w), int(h),
                            0, 0, sw, sh,
                            bgra.ctypes.data,
                            ctypes.byref(bmi),
                            DIB_RGB_COLORS, SRCCOPY)
        return r not in (0, -1)                 # 0 / GDI_ERROR(0xFFFFFFFF->-1) 都算失败
    except Exception:                          # noqa: BLE001
        return False


class GdiSurface:
    """把 HWND 当作画布，逐帧 StretchDIBits（不持有 HDC）"""

    def __init__(self, hwnd: int, log=print):
        self.hwnd = int(hwnd or 0)
        self.log = log
        self.ok = bool(self.hwnd) and available()
        self.error = "" if self.ok else ("不支持 GDI" if not _IS_WIN else "无效 HWND")
        self.frames = 0
        self.last_ms = 0.0

    # ---- 信息 ----
    def describe(self) -> str:
        return (f"GDI StretchDIBits hwnd={self.hwnd} "
                f"{'ok' if self.ok else '不可用(' + self.error + ')'}")

    # ---- 刷图 ----
    def blit(self, bgra, w: int, h: int, x: int = 0, y: int = 0) -> bool:
        import time
        t0 = time.monotonic()
        if not self.ok:
            return False
        u, _ = _libs()
        hdc = u.GetDC(ctypes.c_void_p(self.hwnd))
        if not hdc:
            self.error = "GetDC 失败"
            return False
        try:
            ok = blit_to_hdc(hdc, bgra, x, y, w, h)
            if ok:
                self.frames += 1
            return ok
        finally:
            u.ReleaseDC(ctypes.c_void_p(self.hwnd), ctypes.c_void_p(hdc))
            self.last_ms = (time.monotonic() - t0) * 1000.0

    # ---- 退出 ----
    def close(self):
        self.ok = False
        self.hwnd = 0


def blit_to_memory_dc(bgra, w: int, h: int):
    """测试用：把图片刷进内存 DC 再读回（返回 HxWx4 的 BGRA 或 None）"""
    if not _IS_WIN:
        return None
    try:
        import numpy as np
        u, g = _libs()
        g.CreateDIBSection.restype = ctypes.c_void_p
        g.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_uint32, ctypes.c_void_p,
                                       ctypes.c_void_p, ctypes.c_uint32]
        g.SelectObject.restype = ctypes.c_void_p
        g.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        g.DeleteObject.argtypes = [ctypes.c_void_p]
        g.GetDIBits.restype = ctypes.c_int
        g.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                                ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p,
                                ctypes.c_uint32]
        hdc = g.CreateCompatibleDC(None)
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = int(w)
        bmi.bmiHeader.biHeight = -int(h)
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        bits = ctypes.c_void_p()
        hbmp = g.CreateDIBSection(ctypes.c_void_p(hdc), ctypes.byref(bmi),
                                  DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        if not hbmp:
            g.DeleteDC(ctypes.c_void_p(hdc))
            return None
        old = g.SelectObject(ctypes.c_void_p(hdc), ctypes.c_void_p(hbmp))
        try:
            if not blit_to_hdc(hdc, bgra, 0, 0, int(w), int(h)):
                return None
            out = np.zeros((int(h), int(w), 4), np.uint8)
            g.GetDIBits(ctypes.c_void_p(hdc), ctypes.c_void_p(hbmp), 0,
                        int(h), out.ctypes.data, ctypes.byref(bmi), DIB_RGB_COLORS)
            return out
        finally:
            g.SelectObject(ctypes.c_void_p(hdc), ctypes.c_void_p(old))
            g.DeleteObject(ctypes.c_void_p(hbmp))
            g.DeleteDC(ctypes.c_void_p(hdc))
    except Exception:                          # noqa: BLE001
        return None