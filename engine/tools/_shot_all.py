# -*- coding: utf-8 -*-
"""全导航截图 (9 页) - CardHost 改造后复验"""
import os
import queue
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

import _guard  # noqa: E402

if not _guard.install():
    raise SystemExit("[guard] snapshot failed")

from ui.app import KingsmanUI  # noqa: E402


def grab(app, path):
    import ctypes
    from ctypes import wintypes

    class BIH(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long),
                    ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

    u, g = ctypes.windll.user32, ctypes.windll.gdi32
    hwnd = u.GetAncestor(app.root.winfo_id(), 2) or app.root.winfo_id()
    r = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    hdc = u.GetWindowDC(hwnd)
    mdc = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, w, h)
    g.SelectObject(mdc, bmp)
    if not u.PrintWindow(hwnd, mdc, 2):
        return False
    bi = BIH()
    bi.biSize = ctypes.sizeof(BIH)
    bi.biWidth, bi.biHeight = w, -h
    bi.biPlanes, bi.biBitCount = 1, 32
    buf = ctypes.create_string_buffer(w * h * 4)
    g.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    g.DeleteObject(bmp)
    g.DeleteDC(mdc)
    u.ReleaseDC(hwnd, hdc)
    img = np.frombuffer(buf, np.uint8).reshape(h, w, 4)[:, :, :3]
    cv2.imencode(".png", img)[1].tofile(path)
    return True


NAMES = ("center", "monitor", "preview", "route", "mapdiag", "mobtpl",
         "combat", "adv", "log", "settings")


def main():
    app = KingsmanUI(queue.Queue())
    try:
        for _a in app.root.tk.call("after", "info"):
            app.root.after_cancel(_a)
    except Exception:
        pass
    app.root.geometry("1380x900")
    for i, nm in enumerate(NAMES):
        app.shell.select(i)
        app.root.update_idletasks()
        app.root.update()
        ok = grab(app, "frames/_nav_%d_%s.png" % (i, nm))
        print(("saved  " if ok else "FAIL   ") + "frames/_nav_%d_%s.png" % (i, nm))
    app.root.destroy()


if __name__ == "__main__":
    main()
