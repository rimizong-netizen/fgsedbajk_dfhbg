# -*- coding: utf-8 -*-
"""启动分阶段计时: 导入 / 构建 / 首帧 各占多少"""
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

T = {}
t0 = time.perf_counter()

import tkinter as tk  # noqa: E402
T["tkinter"] = time.perf_counter() - t0

t = time.perf_counter()
import cv2  # noqa: E402,F401
T["cv2"] = time.perf_counter() - t

t = time.perf_counter()
import numpy  # noqa: E402,F401
T["numpy"] = time.perf_counter() - t

t = time.perf_counter()
import yaml  # noqa: E402,F401
T["yaml"] = time.perf_counter() - t

t = time.perf_counter()
import ui.common  # noqa: E402,F401
T["ui.common"] = time.perf_counter() - t

t = time.perf_counter()
from ui.app import KingsmanUI  # noqa: E402
T["ui.app"] = time.perf_counter() - t

t = time.perf_counter()
app = KingsmanUI(queue.Queue())
T["KingsmanUI()"] = time.perf_counter() - t

t = time.perf_counter()
app.root.update()
T["首帧 update"] = time.perf_counter() - t

t = time.perf_counter()
app.root.after(60, app.root.quit)
app.root.mainloop()
T["idle 队列 (布局收尾)"] = time.perf_counter() - t

print(f"\n总耗时 {time.perf_counter() - t0:.2f}s")
for k, v in sorted(T.items(), key=lambda kv: -kv[1]):
    print(f"  {v * 1000:7.0f} ms  {k}")
app.root.destroy()
