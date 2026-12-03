"""复现"启动挂机后预览断开"的真实时序（无设备、无真实会话）

真实时序（来自用户日志）:
  1) 预览先开 -> 独立采集(共享实例) -> 正常出画面
  2) 点启动挂机 -> _pv_detach() 注销预览消费方 -> 改成读 session.cap
  3) 挂机线程刚起, session.cap 还是 None（日志里那句 "session.cap=None frame=None"）
  4) 之后 session.cap 变成真的共享实例 -> 预览应该恢复

本脚本验证 3->4 这段能恢复, 并且 tick 链不会断。
"""
import os
import sys
import time
import types

os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import cv2                                        # noqa: E402
import numpy as np                                # noqa: E402
import tkinter as tk                              # noqa: E402

OK = []


def chk(cond, msg):
    if cond:
        OK.append(msg)
        print(f"  [OK] {msg}")
    else:
        print(f"  [!!] {msg}")
        raise SystemExit(1)


class StubCap:
    def __init__(self, fr):
        self.fr = fr
        self.seq = 0

    def latest(self):
        self.seq += 1
        return self.fr, self.seq, time.monotonic()

    def set_fps(self, *a, **k):
        pass

    def acquire(self, *a, **k):
        return True

    def release(self, *a, **k):
        pass


def drawn(app):
    """画布上到底有没有图像（_photo 或 canvas item 数量）"""
    has_photo = getattr(app, "_photo", None) is not None
    try:
        items = len(app.pv_canvas.find_all())
    except Exception:                             # noqa: BLE001
        items = -1
    return has_photo, items


print("=== 建 App ===")
from ui import app as A                          # noqa: E402

root = tk.Tk()
app = A.KingsmanUI(root)
root.update()
app.pv_canvas.configure(width=900, height=505)
root.update()
print(f"  画布尺寸: {app.pv_canvas.winfo_width()}x{app.pv_canvas.winfo_height()}")

frame = np.full((1080, 1920, 3), 60, np.uint8)
cv2.rectangle(frame, (700, 300), (1250, 820), (110, 130, 150), -1)
cv2.circle(frame, (980, 560), 45, (255, 255, 255), -1)

print("\n=== 1) 预览先开（独立态）===")
app.preview_on = True
app.preview_own = True
app.preview_cap = StubCap(frame)
app.preview_dec = None
app.preview_det = None
for _ in range(3):
    app._pv_tick()
    root.update()
    time.sleep(0.03)
hp, items = drawn(app)
chk(app.preview_on is True, "预览仍开着")
chk(hp or items > 0, f"画布已有画面 (photo={hp}, items={items})")
seq_before = app.preview_cap.seq

print("\n=== 2) 启动挂机：session.cap 先为 None（模拟真实时序）===")


class _StubCombat:
    engage = 260.0
    band_y = 180.0

    def perception_snapshot(self):
        return {"anchor": {"xy": (960.0, 540.0), "score": 0.9,
                           "box": (900, 500, 80, 40)},
                "mobs_all": []}


class _StubDec:
    box = (700, 300, 500, 500)


class _StubLoop:
    st = {"conf": 0.8, "state": "hunt"}
    combat = _StubCombat()
    dec = _StubDec()

    def _get_facing(self):
        return "right"


class StubSession:
    def __init__(self):
        self.cap = None
        self.loop = None
        self.done = types.SimpleNamespace(is_set=lambda: False)


sess = StubSession()
app.session = sess
app.worker = types.SimpleNamespace(is_alive=lambda: True)
app._pv_detach()                                  # 真实启动挂机时会调
for _ in range(4):
    app._pv_tick()
    root.update()
    time.sleep(0.05)
chk(app.preview_on is True, "session.cap=None 期间预览没有被关掉")

print("\n=== 3) 挂机线程就绪：session.cap 变成真采集 ===")
sess.cap = StubCap(frame)
app.session.loop = _StubLoop()
for _ in range(4):
    app._pv_tick()
    root.update()
    time.sleep(0.05)
hp2, items2 = drawn(app)
chk(app.preview_on is True, "恢复后预览仍开着")
chk(hp2 or items2 > 0, f"恢复后画布有画面 (photo={hp2}, items={items2})")
chk(app._pv_live_frame() is not None, "确实取到新鲜帧了")

print("\n=== 4) 挂机中 session.cap 又被置空（重连/重启采集）===")
sess.cap = None
for _ in range(3):
    app._pv_tick()
    root.update()
    time.sleep(0.05)
chk(app.preview_on is True, "capture 变 None 时预览不关")
sess.cap = StubCap(frame)
for _ in range(3):
    app._pv_tick()
    root.update()
    time.sleep(0.05)
chk(app._pv_live_frame() is not None, "再次恢复后继续取帧")

root.update()
root.destroy()
print(f"\nPREVIEW LIVE-START TEST PASS ({len(OK)} 项)")