"""实测：复用版 ScreenGrabber 的内存/GDI 是否稳定（400 帧 + JPEG 编码）"""
import ctypes
import os
import sys
import time
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sender"))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import cv2  # noqa: E402
import app as A  # noqa: E402


class PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


psapi = ctypes.WinDLL("psapi")
k32 = ctypes.WinDLL("kernel32")
u32 = ctypes.WinDLL("user32")
k32.GetCurrentProcess.restype = wintypes.HANDLE
u32.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
u32.GetGuiResources.restype = wintypes.DWORD


def rss():
    p = PMC()
    p.cb = ctypes.sizeof(PMC)
    psapi.GetProcessMemoryInfo(wintypes.HANDLE(k32.GetCurrentProcess()),
                               ctypes.byref(p), p.cb)
    return p.WorkingSetSize / 1e6


def gdi():
    return int(u32.GetGuiResources(wintypes.HANDLE(k32.GetCurrentProcess()), 0))


def main():
    cv2.setNumThreads(1)
    grab = A.ScreenGrabber(None)
    f = grab.grab()
    print("  首帧:", None if f is None else f.shape)
    r0, g0 = rss(), gdi()
    print(f"  起始: RSS={r0:.1f}MB GDI={g0}")

    t0 = time.time()
    n = 0
    while n < 400:
        f = grab.grab()
        if f is None:
            break
        bgr = f[:, :, :3]
        ok, buf = cv2.imencode(".jpg", bgr,
                               [int(cv2.IMWRITE_JPEG_QUALITY), 70])
        n += 1
        if n % 100 == 0:
            print(f"  {n} 帧: RSS={rss():.1f}MB GDI={gdi()} "
                  f"用时 {time.time() - t0:.1f}s")
    grab.close()
    dt = time.time() - t0
    r1, g1 = rss(), gdi()
    print(f"  结束: RSS={r1:.1f}MB GDI={g1}")
    print(f"  {n} 帧用时 {dt:.1f}s -> {n / dt:.1f} fps")
    print(f"  RSS 增长 {r1 - r0:+.1f}MB ; GDI 变化 {g1 - g0:+d}")
    ok = (r1 - r0) < 30 and abs(g1 - g0) <= 4
    print("  结论:", "PASS（内存/GDI 稳定）" if ok else "FAIL（仍在增长）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())