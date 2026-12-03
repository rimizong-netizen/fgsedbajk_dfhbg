# -*- coding: utf-8 -*-
"""回归: 启动挂机后的采集暖机期(约 1s)**不能**把预览画面清掉

用户实测 (2026-11-22): 一点"启动挂机"预览画面就没了。
根因: _pv_tick 里 "没帧就清画布" 的分支, 把会话接管采集卡的暖机期也算成"没画面"。
修法: 挂机态下先给 3 秒宽限, 期间保留上一帧只叠提示; 超时才清并明确提示。
"""
import os
import sys
import threading
import time

os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import queue
import tkinter as tk                     # noqa: E402
import numpy as np                       # noqa: E402
from ui.app import KingsmanUI            # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


root = tk.Tk()
root.geometry("1600x950")
app = KingsmanUI(queue.Queue())
app._pv_gdi_off = True   # 本测试只验 Tk 路径，强制回退 Tk
root = app.root
for _ in range(3):
    root.update_idletasks()
    root.update()
    time.sleep(0.1)

logs = []
app._append = lambda s, tag=None: logs.append(str(s).strip())


class FakeCap:
    """前 1.2 秒暖机无帧, 之后有帧"""

    def __init__(self):
        self.t0 = None

    def latest(self):
        if self.t0 is None:
            self.t0 = time.monotonic()
        if time.monotonic() - self.t0 < 1.2:
            return None, 0, 0.0
        fr = np.full((1080, 1920, 3), 60, np.uint8)
        return fr, 1, time.monotonic()

    def set_fps(self, v):
        pass


class FakeWorker:
    def is_alive(self):
        return True


class FakeSess:
    def __init__(self):
        self.cap = FakeCap()
        self.done = threading.Event()
        self.loop = None


app.session = FakeSess()
app.worker = FakeWorker()
app.preview_on = True
app._pvd_stop.set()

# 模拟"启动挂机前最后一张画面还在"
app._photo = object()
app.pv_canvas.create_rectangle(0, 0, 10, 10, tags=("img",))

# 手驱 tick, 每次取消它自己排的 after, 避免链式风暴
for i in range(10):
    app._pv_tick()
    root.update()
    if getattr(app, "_pv_after", None):
        try:
            root.after_cancel(app._pv_after)
        except Exception:  # noqa: BLE001
            pass
        app._pv_after = None
    n_img = len(app.pv_canvas.find_withtag("img"))
    t = (i + 1) * 0.25
    if t <= 1.0:
        chk(n_img == 1, f"t={t:.2f}s 暖机期保留旧画面 (img={n_img})")
    time.sleep(0.25)

# 出帧之后: 应该有图
app._pv_tick()
root.update()
if getattr(app, "_pv_after", None):
    try:
        root.after_cancel(app._pv_after)
    except Exception:  # noqa: BLE001
        pass
chk(len(app.pv_canvas.find_withtag("img")) >= 1, "出帧后画布上有图")
chk(app._photo is not None, "出帧后 _photo 有内容")

# 真·长时间无帧 (>3s) 才允许清
class DeadCap(FakeCap):
    def latest(self):
        return None, 0, 0.0


app.session.cap = DeadCap()
app._pv_live_t0 = time.monotonic() - 5.0
app._pv_tick()
root.update()
if getattr(app, "_pv_after", None):
    try:
        root.after_cancel(app._pv_after)
    except Exception:  # noqa: BLE001
        pass
chk(app._photo is None, ">3s 无帧才清画面")
_msgs = []
for _it in app.pv_canvas.find_withtag("msg"):
    try:
        _msgs.append(app.pv_canvas.itemcget(_it, "text"))
    except Exception:  # noqa: BLE001
        pass
chk(any("掉线" in m for m in _msgs), f"画布提示采集掉线: {_msgs[-1:]}")

try:
    root.destroy()
except Exception:  # noqa: BLE001
    pass

print(f"\nPREVIEW WARMUP TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)