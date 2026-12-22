# -*- coding: utf-8 -*-
"""前台窗口诊断（V514）：KMBox HID 输入只到当前前台窗口。

日志卡死时若游戏窗口不在前台，所有 walk/jump 注入都不会作用于游戏；
这里只读 GetForegroundWindow 标题，不改变窗口状态。
"""
from __future__ import annotations


def foreground_title() -> str:
    try:
        import ctypes
        import sys
        if sys.platform != "win32":
            return ""
        u = ctypes.windll.user32
        u.GetForegroundWindow.restype = ctypes.c_void_p
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return ""
        u.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        u.GetWindowTextLengthW.restype = ctypes.c_int
        n = int(u.GetWindowTextLengthW(ctypes.c_void_p(hwnd)))
        if n <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW.argtypes = [ctypes.c_void_p,
                                     ctypes.c_wchar_p, ctypes.c_int]
        u.GetWindowTextW(ctypes.c_void_p(hwnd), buf, n + 1)
        return str(buf.value or "")
    except Exception:                              # noqa: BLE001
        return ""


def _window_list():
    try:
        import ctypes
        import sys
        from ctypes import wintypes
        if sys.platform != "win32":
            return []
        u = ctypes.windll.user32
        out = []
        EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND,
                                      wintypes.LPARAM)

        def _cb(hwnd, _l):
            try:
                if not u.IsWindowVisible(hwnd):
                    return True
                u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
                u.GetWindowTextLengthW.restype = ctypes.c_int
                n = int(u.GetWindowTextLengthW(hwnd))
                if n <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW.argtypes = [wintypes.HWND,
                                             ctypes.c_wchar_p, ctypes.c_int]
                u.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value:
                    out.append((hwnd, str(buf.value)))
            except Exception:                      # noqa: BLE001
                pass
            return True

        cb = EnumProc(_cb)
        u.EnumWindows(cb, 0)
        return out
    except Exception:                              # noqa: BLE001
        return []


def ensure_game_foreground(keywords, exclude=("kingsman", "deepseek")):
    """若游戏窗口不在前台，按标题关键字切过去。

    返回 (当前前台标题, 是否找到游戏窗口, 是否发生了切换)。
    只做前台窗口提示，不做输入注入；KMBox 是 HID，只作用前台窗口。
    """
    kws = [str(k).strip().lower() for k in (keywords or [])
           if str(k).strip()]
    fg = foreground_title()
    _fgl = fg.lower()
    if kws and any(k in _fgl for k in kws) and not any(x in _fgl for x in exclude):
        return fg, True, False
    for hwnd, title in _window_list():
        low = title.lower()
        if any(x in low for x in exclude):
            continue
        if kws and any(k in low for k in kws):
            try:
                import ctypes
                u = ctypes.windll.user32
                u.ShowWindow(hwnd, 9)        # SW_RESTORE
                u.SetForegroundWindow(hwnd)
            except Exception:                  # noqa: BLE001
                pass
            return foreground_title(), True, True
    return fg, False, False
