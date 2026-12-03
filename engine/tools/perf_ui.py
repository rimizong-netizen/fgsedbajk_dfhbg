# -*- coding: utf-8 -*-
"""预览页**可见**时的卡顿测量 (用户实际看画面时的体感)"""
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

from ui.app import KingsmanUI  # noqa: E402

app = KingsmanUI(queue.Queue())
app.root.geometry("1380x900")
app.shell.select(2)                     # 游戏画面预览
app.root.update()
time.sleep(1.2)

R = [0.0, 0]
_orig = app._pv_render


def timed(frame, live):
    t = time.perf_counter()
    try:
        return _orig(frame, live)
    finally:
        R[0] += (time.perf_counter() - t) * 1000
        R[1] += 1


app._pv_render = timed

ups = []
t0 = time.perf_counter()
while time.perf_counter() - t0 < 4.0:
    t = time.perf_counter()
    app.root.update()
    ups.append((time.perf_counter() - t) * 1000)
    time.sleep(0.005)
ups.sort()
print(f"预览页可见: update p50={ups[len(ups)//2]:.2f}ms "
      f"p95={ups[int(len(ups)*0.95)]:.2f}ms max={ups[-1]:.0f}ms")
print(f"_pv_render {R[1]} 次, 平均 {R[0] / max(1, R[1]):.0f}ms, "
      f"帧率 {R[1] / 4.0:.1f} Hz")
app.root.destroy()
