# -*- coding: utf-8 -*-
"""把 10 个页面逐个渲染出来存成图片, 用来人工审布局 (交付前检查用)

用法:
    .venv\\Scripts\\python.exe -X utf8 tools\\ui_shots.py [--size 1600x950] [--out docs\\shots]

做法: 建一次 App, 逐页 _goto_page -> update -> PrintWindow 抓窗口 -> 存 png。
比 CopyFromScreen 可靠(窗口被遮挡也能抓到), 也不需要 PIL。
"""
import os
import sys
import time

# 自动化: 绝不发键, 绝不抢采集卡
import os as _os
_os.environ.setdefault("KINGSMAN_DRY", "1")
_os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import argparse  # noqa: E402
import ctypes  # noqa: E402
from ctypes import wintypes  # noqa: E402

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import queue
import tkinter as tk  # noqa: E402

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

PW_RENDERFULLCONTENT = 0x00000002


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


SRCCOPY = 0x00CC0020


def activate(hwnd, wait=0.35):
    """把窗口提到前台: Tk 不支持 WM_PRINT, 只能从屏幕抓, 所以必须真的可见"""
    try:
        user32.ShowWindow(hwnd, 5)          # SW_SHOW
        user32.SetWindowPos(hwnd, 0, 40, 40, 0, 0, 0x0001 | 0x0004)  # NOSIZE|NOZORDER
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    except Exception:  # noqa: BLE001
        pass
    time.sleep(wait)


def grab(hwnd):
    """从屏幕 BitBlt 窗口区域 (Tk 只能用这个办法)"""
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    x, y = rect.left, rect.top
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    if w <= 0 or h <= 0:
        return None
    hscreen = user32.GetDC(0)
    mfc = gdi32.CreateCompatibleDC(hscreen)
    bmp = gdi32.CreateCompatibleBitmap(hscreen, w, h)
    gdi32.SelectObject(mfc, bmp)
    gdi32.BitBlt(mfc, 0, 0, w, h, hscreen, x, y, SRCCOPY)
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = w
    bi.bmiHeader.biHeight = -h          # 负数 = top-down
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    bi.bmiHeader.biCompression = 0
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mfc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mfc)
    user32.ReleaseDC(0, hscreen)
    arr = np.frombuffer(buf.raw, np.uint8).reshape(h, w, 4)
    return cv2.cvtColor(arr[:, :, :3], cv2.COLOR_BGRA2BGR)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", default="1600x950")
    ap.add_argument("--out", default=os.path.join("docs", "shots"))
    a = ap.parse_args()
    sw, sh = [int(v) for v in a.size.lower().split("x")]
    outdir = os.path.join(ROOT, a.out)
    os.makedirs(outdir, exist_ok=True)

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        pass

    from ui.app import KingsmanUI
    NAV_PAGES = tuple(KingsmanUI.NAV_PAGES)

    root = tk.Tk()
    root.geometry(f"{sw}x{sh}+40+40")
    app = KingsmanUI(queue.Queue())
    # Tk 窗口不支持 WM_PRINT, 只能从屏幕抓 -> 必须置顶保证真的在最前面
    try:
        root.attributes("-topmost", True)
        root.lift()
        root.deiconify()
    except Exception:  # noqa: BLE001
        pass
    root.update_idletasks()
    root.update()
    time.sleep(0.8)
    root.update()

    hwnd = int(root.winfo_id())
    # 有些 Tk 版本 winfo_id 返回子窗口, 往上找一层真正的顶层
    parent = user32.GetParent(hwnd)
    if parent:
        hwnd = parent

    print(f"窗口 {sw}x{sh} hwnd={hwnd}")
    for i, name in enumerate(NAV_PAGES):
        try:
            ok = app._goto_page(name)
        except Exception as e:  # noqa: BLE001
            print(f"  [{i + 1}] {name}: 切页异常 {e!r}")
            continue
        for _ in range(3):
            root.update_idletasks()
            root.update()
            time.sleep(0.15)
        activate(hwnd, 0.35)
        img = grab(hwnd)
        if img is None:
            print(f"  [{i + 1}] {name}: 抓图失败")
            continue
        p = os.path.join(outdir, f"{i + 1:02d}_{name}.png")
        cv2.imencode(".png", img)[1].tofile(p)
        print(f"  [{i + 1}] {name}: {img.shape[1]}x{img.shape[0]} -> "
              f"{os.path.relpath(p, ROOT)}  (goto={ok})")
    try:
        root.destroy()
    except Exception:  # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())