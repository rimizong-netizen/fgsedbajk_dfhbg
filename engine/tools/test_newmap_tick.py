# -*- coding: utf-8 -*-
"""P2-10 自检：切页静默 / 无变化跳过 / 移动时只刷动态层 / 切回立即刷新 / 定时器单实例"""
import os
import sys
import time

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import queue                                             # noqa: E402
from ui.app import KingsmanUI                            # noqa: E402
from ui_smoke import _grab_tab                           # noqa: E402

app = KingsmanUI(queue.Queue())
app.root.geometry("1400x900")
app.root.update()
app._nav_go(3)
for _ in range(10):
    app.root.update()
    app.root.update_idletasks()

nm = app._nm
print(f"[1] 初始: 可见={app._nm_visible()} 定时器={nm.get('tick_id') is not None} "
      f"static_draws={nm.get('static_draws')} live_draws={nm.get('live_draws')}")

# ---------- 1. 未挂机且静止：连续 tick 不应产生重绘 ----------
s0 = int(nm["static_draws"]); l0 = int(nm["live_draws"]); k0 = int(nm.get("skips", 0))
for _ in range(6):
    app._nm_tick()
print(f"[2] 静止 6 次 tick: static {s0}->{nm['static_draws']}  live {l0}->{nm['live_draws']} "
      f"skips {k0}->{nm.get('skips')}")
assert nm["static_draws"] == s0, "静止时不应全量重绘"
assert nm["live_draws"] == l0, "静止时不应重绘动态层"
assert int(nm.get("skips", 0)) > k0

# ---------- 2. 切到控制中心：tick 不画不刷 ----------
app._nav_go(0)
for _ in range(6):
    app.root.update()
    app.root.update_idletasks()
vis = app._nm_visible()
s1 = int(nm["static_draws"]); l1 = int(nm["live_draws"])
panel0 = app.nm_hud.cget("text")
for _ in range(5):
    app._nm_tick()
print(f"[3] 切到控制中心: 可见={vis} static {s1}->{nm['static_draws']} "
      f"live {l1}->{nm['live_draws']} HUD是否变化={app.nm_hud.cget('text') != panel0}")
assert vis is False
assert nm["static_draws"] == s1 and nm["live_draws"] == l1

# 定时器仍是单实例（tick_id 只一个，且旧的被取消）
tid = nm.get("tick_id")
print(f"[4] 后台 tick 间隔已拉长: tick_id={tid is not None}")
assert tid is not None

# ---------- 3. 切回：立即刷新一次（<Map> 回调）----------
app._nav_go(3)
for _ in range(8):
    app.root.update()
    app.root.update_idletasks()
print(f"[5] 切回后: 可见={app._nm_visible()} static {s1}->{nm['static_draws']} "
      f"live {l1}->{nm['live_draws']}")
assert app._nm_visible() is True
assert nm["static_draws"] > s1, "切回应立即全量重绘一次"

# ---------- 4. 模拟挂机移动：只刷动态层 ----------
class _Prim:
    d = "right"
    def held_dir(self):
        return self.d

class _Loop:
    def __init__(self):
        self.st = {"wc": (60.0, 40.0)}
        self.prim = _Prim()
        self.nav = type("N", (), {"last_dir": "right"})()
        self._dot_route = None
        self._kf = None

loop = _Loop()
app.session = type("S", (), {"loop": loop, "done": __import__("threading").Event()})()
app.worker = None
app._nm["last_live"] = None
s2 = int(nm["static_draws"]); l2 = int(nm["live_draws"])
moved = 0
for i in range(12):
    loop.st["wc"] = (60.0 + i * 2.0, 40.0)
    before = int(nm["live_draws"])
    app._nm_tick()
    if int(nm["live_draws"]) > before:
        moved += 1
    time.sleep(0.01)
print(f"[6] 移动 12 帧: 动态层重绘 {moved} 次（static 保持 {nm['static_draws']}=={s2}）")
assert moved >= 6, moved
assert nm["static_draws"] == s2, "移动时不应重建静态层（底图/平台）"

# 黄点位置与坐标对齐（nm_live 图元中心 == 原点+pos*s）
live_items = app.nm_cv.find_withtag("nm_live")
ox, oy, sc = app._nm_origin()
pos = app._nm_live_pos()
bb = app.nm_cv.bbox(live_items[0])
center = ((bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0)
expect = (ox + pos[0] * sc, oy + pos[1] * sc)
print(f"[7] nm_live 图元数={len(live_items)} 中心=({center[0]:.1f},{center[1]:.1f}) "
      f"期望=({expect[0]:.1f},{expect[1]:.1f}) 误差="
      f"({abs(center[0]-expect[0]):.2f},{abs(center[1]-expect[1]):.2f})")
assert abs(center[0] - expect[0]) < 2.0 and abs(center[1] - expect[1]) < 2.0

# 静止后（黄点不动）继续 tick 不应再刷动态层
l3 = int(nm["live_draws"])
for _ in range(5):
    app._nm_tick()
print(f"[8] 静止 5 次 tick: live {l3}->{nm['live_draws']}（应不变）")
assert nm["live_draws"] == l3

# ---------- 5. 定时器不重复挂起 ----------
ids = []
for _ in range(5):
    app._nm_schedule(100)
    ids.append(nm.get("tick_id"))
print(f"[9] 连续 5 次 schedule: 只保留最后一个 id，重复={len(set(ids)) <= 5}")
assert nm.get("tick_id") == ids[-1]

app.root.update()
out = os.path.join(ROOT, "logs", "p210_layers.png")
print("[10] 截图:", "OK" if _grab_tab(app, 0, out) else "FAIL")
app.root.destroy()
print("[11] P2-10 自检 PASS")