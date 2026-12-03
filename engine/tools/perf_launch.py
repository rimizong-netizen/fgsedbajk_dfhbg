# -*- coding: utf-8 -*-
"""精确测启动: 清残留 -> 启动 -> 等"属于该进程"的主窗口出现 (ctypes, 不依赖 PowerShell)"""
# 自动化/自检一律演练: 绝不发键, 绝不抢采集卡 (见 core/injector.py / core/capture.py)
import os as _os
_os.environ.setdefault("KINGSMAN_DRY", "1")
_os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
import ctypes
import os
import subprocess
import sys
import time

TITLE_KEY = os.environ.get("WIN_KEY", "Kingsman")
TARGETS = [a for a in sys.argv[1:]] or [r"C:\Users\Administrator\Desktop\kingsman\kingsman.exe"]

u32 = ctypes.windll.user32
u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p,
                                         ctypes.POINTER(ctypes.c_ulong)]


def windows_of(pid):
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _l):
        pidv = ctypes.c_ulong(0)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pidv))
        # onefile 的窗口属于子进程, 不能按 pid 匹配 -> 按标题匹配 (已先清残留)
        if u32.IsWindowVisible(hwnd):
            n = u32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u32.GetWindowTextW(hwnd, buf, n + 1)
                if TITLE_KEY.lower() in buf.value.lower():
                    out.append(buf.value)
        return True

    u32.EnumWindows(cb, 0)
    return out


def clean():
    subprocess.run(["taskkill", "/F", "/IM", "kingsman.exe", "/T"],
                   capture_output=True, check=False)
    time.sleep(1.2)


for exe in TARGETS:
    clean()
    workdir = os.path.dirname(os.path.abspath(exe)) or "."
    if exe.lower().endswith(".exe"):
        cmd = [exe]
    else:
        workdir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cmd = [os.path.join(workdir, ".venv", "Scripts", "pythonw.exe"),
               "kingsman_main.py"]
    t0 = time.perf_counter()
    p = subprocess.Popen(cmd, cwd=workdir)
    win = None
    while time.perf_counter() - t0 < 45:
        ws = windows_of(p.pid)
        if ws:
            win = (time.perf_counter() - t0, ws[0])
            break
        time.sleep(0.03)
    print(f"{os.path.basename(exe):16} -> "
          + (f"主窗口 {win[0]:.2f}s  「{win[1][:28]}」" if win else "45s 超时"))
    try:
        p.terminate()
        p.wait(timeout=6)
    except Exception:  # noqa: BLE001
        p.kill()
    time.sleep(0.6)
