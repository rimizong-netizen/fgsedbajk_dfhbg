# -*- coding: utf-8 -*-
"""P2-9 自检：wc 写入链、单源兜底、UI 黄点与 Kalman HUD（三种场景）

用"影子 loop"模拟运行期，不启采集/注入。
"""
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
from world.kalman import InputAwareHorizontalKalman       # noqa: E402
from newmap.plan import Kalman1D                         # noqa: E402

app = KingsmanUI(queue.Queue())
app.root.geometry("1400x900")
app.root.update()
app._nav_go(3)
for _ in range(8):
    app.root.update()
    app.root.update_idletasks()

# ---------------- 1. 未启动挂机 ----------------
hud = app.nm_hud.cget("text")
print(f"[1] loop=None → HUD 提示: {'未启动挂机' in hud} | pos={app._nm_live_pos()}")
assert "未启动挂机" in hud and app._nm_live_pos() is None

# ---------------- 2. 影子 loop：只写 st["wc"]（world.enabled 打开的场景）----------------
class _Prim:
    def __init__(self):
        self.d = None
    def held_dir(self):
        return self.d

class _Nav:
    last_dir = None

class _Loop:
    def __init__(self):
        self.st = {"wc": (120.0, 60.0)}
        self.prim = _Prim()
        self.nav = _Nav()
        self._dot_route = None
        self._kf = InputAwareHorizontalKalman()

loop = _Loop()
app.session = type("S", (), {"loop": loop, "done": __import__("threading").Event()})()
app.worker = None
pos = app._nm_live_pos()
print(f"[2] 仅 st['wc'] → 画布坐标 {pos}")
assert pos == (120.0, 60.0)

# 画布上出现黄点图元
app._nm_draw()
_dots = [i for i in app.nm_cv.find_all()
         if app.nm_cv.type(i) == "oval"
         and app.nm_cv.itemcget(i, "fill") == "#fde047"]
print(f"[3] 画布黄点图元数: {len(_dots)}（应 >=1）")
assert _dots

# ---------------- 3. 运行期 Kalman（loop._kf）HUD 真实跳动 ----------------
kf = loop._kf
hits = []
for i in range(24):
    kf.update(120.0 + i * 0.8, time.monotonic(), "right")
    loop.st["wc"] = (120.0 + i * 0.8, 60.0)
    app._nm_refresh_panels()
    if i in (0, 11, 23):
        hits.append(app.nm_hud.cget("text"))
print(f"[4] 运行期 HUD（3 帧抽样）:")
for h in hits:
    line = [x for x in h.splitlines() if "Kalman" in x]
    print("     ", line[0] if line else h)
assert any("运行期" in h for h in hits)
assert any("x=None" not in h for h in hits)
assert any("保持" in h and "校正" in h for h in hits)
kf_line = [x for x in hits[-1].splitlines() if "Kalman" in x][0]
print(f"[5] 末帧 Kalman 行: {kf_line}")
assert "x=None" not in kf_line and "保持0" not in kf_line

# ---------------- 4. 无 kf 时走 UI 兜底 Kalman1D ----------------
loop2 = _Loop()
loop2._kf = None
loop2.st["wc"] = (60.0, 40.0)
loop2.prim.d = "right"
app.session = type("S", (), {"loop": loop2, "done": __import__("threading").Event()})()
for i in range(10):
    loop2.st["wc"] = (60.0 + i * 1.5, 40.0)
    app._nm_refresh_panels()
    time.sleep(0.02)
hud2 = app.nm_hud.cget("text")
kf2_line = [x for x in hud2.splitlines() if "Kalman" in x][0]
print(f"[6] UI 兜底 Kalman: {kf2_line}")
assert "UI兜底" in kf2_line and "x=None" not in kf2_line
ui_kf = app._nm["kf"]
print(f"[7] UI Kalman1D 状态: x={ui_kf.x:.1f} vx={ui_kf.vx:+.2f} "
      f"保持{ui_kf.holds} 校正{ui_kf.fixes} 重锚{ui_kf.anchors}")
assert ui_kf.x is not None and (ui_kf.holds + ui_kf.fixes + ui_kf.anchors) > 0

# ---------------- 5. 单源 _dot_route 兜底（world.enabled=False） ----------------
loop3 = _Loop()
loop3._kf = InputAwareHorizontalKalman()
loop3.st = {}
loop3._dot_route = (88.0, 55.0)
app.session = type("S", (), {"loop": loop3, "done": __import__("threading").Event()})()
pos3 = app._nm_live_pos()
app._nm_refresh_panels()
print(f"[8] 无 wc → _dot_route 兜底: {pos3} | HUD 有黄点行:"
      f" {'黄点 canvas=(88,55)' in app.nm_hud.cget('text')}")
assert pos3 == (88.0, 55.0)

# 世界坐标反算兜底
loop4 = _Loop()
loop4.st = {"wx": -258.0, "wy": 2000.0}
loop4._dot_route = None
app.session = type("S", (), {"loop": loop4, "done": __import__("threading").Event()})()
pos4 = app._nm_live_pos()
print(f"[9] 仅世界坐标 → 反算画布: {tuple(round(v,1) for v in pos4) if pos4 else None}")
assert pos4 is not None

# ---------------- 6. 丢点提示 ----------------
loop5 = _Loop()
loop5.st = {}
loop5._dot_route = None
app.session = type("S", (), {"loop": loop5, "done": __import__("threading").Event()})()
app._nm_refresh_panels()
hud5 = app.nm_hud.cget("text")
print(f"[10] 运行中无黄点 → 提示清晰: "
      f"{'黄点未就绪' in hud5} | 未抛异常")
assert "黄点未就绪" in hud5

app.root.update()
out = os.path.join(ROOT, "logs", "p29_hud.png")
print("[11] 截图:", "OK" if _grab_tab(app, 0, out) else "FAIL")
app.root.destroy()
print("[12] P2-9 自检 PASS")