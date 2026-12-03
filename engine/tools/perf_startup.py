# -*- coding: utf-8 -*-
"""启动体检: 构建耗时 / 每页控件数 / 可达性 / 内存"""
# 自动化/自检一律演练: 绝不发键, 绝不抢采集卡 (见 core/injector.py / core/capture.py)
import os as _os
_os.environ.setdefault("KINGSMAN_DRY", "1")
_os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
import os
import queue
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

import _guard  # noqa: E402,F401

_guard.install()

import ui.pages as P  # noqa: E402

t0 = time.perf_counter()
from ui.app import KingsmanUI  # noqa: E402

app = KingsmanUI(queue.Queue())
t_build = time.perf_counter() - t0
app.root.geometry("1380x900")
t1 = time.perf_counter()
app.root.update()
t_first = time.perf_counter() - t1

tabs = list(app.nb.tabs())
nav_idx = []
try:
    for i in range(len(app.shell.nav_items)):
        nav_idx.append(P.NAV_TO_TAB[i])
except Exception as e:  # noqa: BLE001
    print("NAV_TO_TAB 读取失败:", e)

print(f"构建 {t_build * 1000:.0f} ms | 首帧 {t_first * 1000:.0f} ms | "
      f"页面 {len(tabs)} 个 | 导航项 {len(app.shell.nav_items)} 个")
print(f"NAV_TO_TAB = {getattr(P, 'NAV_TO_TAB', None)}")


def count(w, d=0):
    n = 1
    for c in w.winfo_children():
        n += count(c, d + 1)
    return n


total = 0
print("\n页号  控件数  导航可达  标题")
for i, t in enumerate(tabs):
    w = app.nb.winfo_children()[i] if False else None
    try:
        w = app.nb._items[i][1]
    except Exception:  # noqa: BLE001
        continue
    n = count(w)
    total += n
    reach = "✓" if i in nav_idx else "✗ 死页"
    print(f"  {i:2d}  {n:6d}   {reach:8} {app.nb._items[i][0]}")
print(f"合计控件 {total}")

# 内存
try:
    import ctypes
    from ctypes import wintypes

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

    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    ctypes.windll.psapi.GetProcessMemoryInfo(
        ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    print(f"\n内存: 工作集 {pmc.WorkingSetSize / 1048576:.0f} MB, "
          f"提交 {pmc.PagefileUsage / 1048576:.0f} MB")
except Exception as e:  # noqa: BLE001
    print("内存读取失败:", e)

app.root.destroy()
