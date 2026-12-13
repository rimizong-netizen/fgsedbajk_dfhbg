# -*- coding: utf-8 -*-
"""P2-8 自检：平移拖拽、鼠标锚点缩放、拾取一致、重置视图、底图同步移动"""
import os
import sys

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
for _ in range(8):
    app.root.update()
    app.root.update_idletasks()

md = app._nm["md"]
ox0, oy0, s0 = app._nm_origin()
print(f"[1] 初始原点 ox={ox0:.1f} oy={oy0:.1f} scale={s0:.2f} pan=({app._nm['pan_x']},"
      f"{app._nm['pan_y']})")
assert app._nm["pan_x"] == 0.0 and app._nm["pan_y"] == 0.0

# ---------- 平移（模拟中键拖拽）----------
class _E:
    def __init__(self, x, y, delta=0, state=0):
        self.x, self.y, self.delta, self.state = x, y, delta, state

app._nm_pan_begin(_E(400, 300))
app._nm_pan_motion(_E(460, 340))
app._nm_pan_end()
ox1, oy1, _ = app._nm_origin()
print(f"[2] 平移 (+60,+40) 后: pan=({app._nm['pan_x']:.0f},{app._nm['pan_y']:.0f}) "
      f"原点={ox1 - ox0:.0f},{oy1 - oy0:.0f}")
assert abs(app._nm["pan_x"] - 60) < 1e-6 and abs(app._nm["pan_y"] - 40) < 1e-6
assert abs((ox1 - ox0) - 60) < 1e-6 and abs((oy1 - oy0) - 40) < 1e-6

# ---------- 拾取一致性：同一 canvas 坐标在平移前后反算应相同 ----------
target = (120.0, 60.0)                                   # canvas 坐标
def screen_of(cx, cy):
    ox, oy, sc = app._nm_origin()
    return ox + cx * sc, oy + cy * sc

sx, sy = screen_of(*target)
back = app._nm_xy(_E(int(round(sx)), int(round(sy))))
print(f"[3] canvas{target} -> 屏幕({sx:.1f},{sy:.1f}) -> 反算({back[0]:.1f},{back[1]:.1f}) "
      f"误差=({abs(back[0]-target[0]):.2f},{abs(back[1]-target[1]):.2f})")
assert abs(back[0] - target[0]) < 1.0 and abs(back[1] - target[1]) < 1.0

# 平移后再验一次（关键是拾取不能因平移偏移）
app._nm_pan_begin(_E(200, 200))
app._nm_pan_motion(_E(320, 260))
app._nm_pan_end()
sx2, sy2 = screen_of(*target)
back2 = app._nm_xy(_E(int(round(sx2)), int(round(sy2))))
print(f"[4] 再平移后反算({back2[0]:.1f},{back2[1]:.1f}) 误差=({abs(back2[0]-target[0]):.2f},"
      f"{abs(back2[1]-target[1]):.2f})")
assert abs(back2[0] - target[0]) < 1.0 and abs(back2[1] - target[1]) < 1.0

# ---------- 鼠标锚点缩放：锚点下的 canvas 坐标应保持不变 ----------
anchor_screen = (500, 420)
c_before = app._nm_xy(_E(*anchor_screen))
app._nm_wheel(_E(anchor_screen[0], anchor_screen[1], delta=120))
c_after = app._nm_xy(_E(*anchor_screen))
print(f"[5] 缩放 {s0:.2f}→{app._nm['scale']:.2f}：鼠标下 canvas 坐标 "
      f"({c_before[0]:.1f},{c_before[1]:.1f}) → ({c_after[0]:.1f},{c_after[1]:.1f}) "
      f"误差=({abs(c_after[0]-c_before[0]):.2f},{abs(c_after[1]-c_before[1]):.2f})")
assert abs(c_after[0] - c_before[0]) < 1.0 and abs(c_after[1] - c_before[1]) < 1.0

# ---------- 底图随平移移动（bg 图元坐标随 pan 变化）----------
app._nm_draw()
bbox1 = app.nm_cv.bbox("bg")
app._nm_pan_begin(_E(0, 0))
app._nm_pan_motion(_E(50, 25))
app._nm_pan_end()
app._nm_draw()
bbox2 = app.nm_cv.bbox("bg")
print(f"[6] 底图 bbox {bbox1} → {bbox2}（应整体 +50/+25）")
assert abs((bbox2[0] - bbox1[0]) - 50) <= 1 and abs((bbox2[1] - bbox1[1]) - 25) <= 1

# ---------- 重置视图 ----------
app._nm_view_reset()
oxr, oyr, sr = app._nm_origin()
print(f"[7] 重置后: pan=({app._nm['pan_x']},{app._nm['pan_y']}) "
      f"原点=({oxr:.1f},{oyr:.1f}) scale={sr:.2f}（居中）")
assert app._nm["pan_x"] == 0.0 and app._nm["pan_y"] == 0.0
assert abs(oxr - (app.nm_cv.winfo_width() - md.canvas_w * sr) / 2) < 1e-6

# ---------- Shift+左键：不应触发点击选中 ----------
app._nm["sel"] = None
app._nm_press(_E(*[int(v) for v in screen_of(*target)], state=0x0001))
print(f"[8] Shift+左键 press: sel={app._nm['sel']}（应为 None，交给平移）")
assert app._nm["sel"] is None

# ---------- 放大到 8x 后平移，检查无异常并截图 ----------
app._nm["scale"] = 8.0
app._nm_pan_begin(_E(100, 100))
app._nm_pan_motion(_E(-160, -120))
app._nm_pan_end()
app._nm_draw()
app.root.update()
print(f"[9] 8x 平移后 scale={app._nm['scale']:.1f} pan=({app._nm['pan_x']:.0f},"
      f"{app._nm['pan_y']:.0f}) 底图图元={len(app.nm_cv.find_withtag('bg'))}")
assert len(app.nm_cv.find_withtag("bg")) == 1
out = os.path.join(ROOT, "logs", "p28_pan.png")
print("[10] 截图:", "OK" if _grab_tab(app, 0, out) else "FAIL")
app.root.destroy()
print("[11] P2-8 自检 PASS")