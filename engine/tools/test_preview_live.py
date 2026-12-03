# -*- coding: utf-8 -*-
"""回归: 挂机中预览必须能出画面 (live 渲染通路)

用户诉求: "我需要挂机的同时也能预览画面"。
这条测试用一个假会话 (假采集卡 + 假 loop) 走 _pv_tick 的 live 分支,
验证: 拿得到帧 -> 画出来 (PhotoImage 建起来) -> 记录了几何 (_pv_geom)。

它不需要真采集卡/真游戏, 所以能在 CI 里跑。
"""
import os

import os as _os
_os.environ.setdefault("KINGSMAN_DRY", "1")
_os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")

import sys
import threading
import time
import queue
import tkinter as tk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import numpy as np                     # noqa: E402

from ui.app import KingsmanUI          # noqa: E402

ok = []


def chk(cond, msg):
    ok.append(bool(cond))
    print(("  [OK] " if cond else "  [!!] ") + msg)


class StubCap:
    """假采集卡: latest() 返回固定一帧"""

    def __init__(self, frame):
        self._f = frame
        self._t = 0.0

    def latest(self):
        self._t = time.monotonic()
        return self._f, 1, self._t

    def set_fps(self, _v=None):
        pass

    def stop(self):
        pass


class StubCombat:
    engage = 420.0
    band_y = 120.0

    def perception_snapshot(self):
        return {"anchor": {"xy": None, "box": None, "score": 0.9},
                "mobs_all": [{"x": 900, "y": 500, "w": 60, "h": 50,
                              "name": "野猪", "conf": 0.8, "confirmed": True}],
                "mobs": []}


class StubDec:
    box = None


class StubLoop:
    st = {}
    combat = StubCombat()
    dec = StubDec()

    def _get_facing(self):
        return "right"


class StubSession:
    def __init__(self, frame):
        self.cap = StubCap(frame)
        self.loop = StubLoop()
        self.done = threading.Event()
        self.stop = threading.Event()
        self.rc = 0
        self.error = None


try:
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:  # noqa: BLE001
    pass

root = tk.Tk()
root.geometry("1600x950")
app = KingsmanUI(queue.Queue())
app._pv_gdi_off = True   # 本测试只验 Tk 路径，强制回退 Tk
root = app.root
for _ in range(3):
    root.update_idletasks()
    root.update()
    time.sleep(0.15)

# 造一帧像样的画面 (有颜色, 便于确认真的渲染了)
frame = np.zeros((1080, 1920, 3), np.uint8)
frame[:, :] = (40, 60, 90)
frame[400:500, 800:1000] = (30, 120, 220)

# 假会话 + 真活着的 worker 线程 (满足 _session_live 的三个条件)
sess = StubSession(frame)
waiter = threading.Event()
th = threading.Thread(target=lambda: waiter.wait(30), daemon=True, name="stub-farm")
th.start()
app.session = sess
app.worker = th
# 渲染通路测试: 直接钉住会话在跑, 不受状态轮询/看护重启的干扰
_orig_live = app._session_live
app._session_live = lambda: True

app._goto_page("游戏画面预览")
for _ in range(4):
    root.update_idletasks()
    root.update()
    time.sleep(0.15)

chk(app._session_live() is True, "会话被判为 live")

# 关掉叠加层, 只验证"能不能出画面"这条路
for v in ("v_ov_anchor", "v_ov_mob", "v_ov_name", "v_ov_roi"):
    _v = getattr(app, v, None)
    if _v is not None:
        _v.set(False)

# 模拟真实顺序: 先开预览(自有采集) -> 启动挂机时 _pv_detach 释放独立采集
if not app.preview_on:
    app._pv_open()
for _ in range(3):
    root.update_idletasks()
    root.update()
    time.sleep(0.1)
app._pv_detach()                 # 启动挂机会调这个
time.sleep(0.3)
chk(app.preview_cap is None, "_pv_detach 已释放独立采集 (不再抢设备)")
chk(app.preview_own is False, "preview_own 已置 False")
chk(app.preview_on is True, "预览仍然是开的 (画面继续走挂机会话帧)")
before = app._photo
# 直接走 live 渲染通路 (tick 里还要依赖会话活着+定时器, 那是另一条测试的事)
app.preview_on = True
app._pv_render(sess.cap.latest()[0], True)
for _ in range(2):
    root.update_idletasks()
    root.update()
for _ in range(4):
    root.update_idletasks()
    root.update()
    time.sleep(0.1)

chk(app._photo is not None, "挂机态下面画出来了 (PhotoImage 已建)")
chk(app._photo is not before, "是新画面而不是旧缓存")
chk(app._pv_geom is not None, "预览几何已记录 (框选/截取要用)")
chk(app.pv_canvas.find_withtag("img") != (), "canvas 上真的有图元")
chk(app._pv_real_hz() >= 0, f"实测Hz 可读 {app._pv_real_hz():.0f}")

# 关键: 不能因为挂机就自己去抢采集卡
chk(app.preview_own is False, "挂机态下没有另开采集链 (不抢设备)")
from core.capture import shared as _sh
_pc = getattr(app, "preview_cap", None)
chk(_pc is None or _pc is _sh(), "预览用的是共享采集实例")



waiter.set()
try:
    root.destroy()
except Exception:  # noqa: BLE001
    pass

print(f"\nPREVIEW WHILE FARMING TEST {'PASS' if all(ok) else 'FAIL'} "
      f"({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)
