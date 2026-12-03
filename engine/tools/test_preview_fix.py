"""回归：① 不挂机时不应出现"两个采集框" ② 挂机后帧率不该被锁在 10Hz

对应现象:
  ① 预览页出现两层画面（旧的 Tk PhotoImage + 新的 GDI 子窗口）
     —— 根因是 ui/preview.py 被补丁重复了一半（同名方法后定义覆盖前定义），已去重；
        现在断言非挂机预览只走一条上屏路径。
  ② 挂机后 FPS 控件无效（目标固定 10Hz）
     —— 根因 ui.preview_fps_farm=10 无条件 min()；GDI 下已跳过该上限。
"""
import os
import queue
import sys
import time

os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import numpy as np  # noqa: E402
from ui.app import KingsmanUI  # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


def pump(app, n=15):
    for _ in range(n):
        app.root.update_idletasks()
        app.root.update()
        time.sleep(0.02)


app = KingsmanUI(queue.Queue())
app.root.geometry("1500x950+30+30")
app._goto_page("游戏画面预览")
pump(app, 30)
app.preview_on = True

print("=== ① 非挂机预览：只有一条上屏路径 ===")
frame = np.full((1080, 1920, 3), (60, 90, 120), np.uint8)
for _ in range(3):
    app._pv_render(frame, False)
    pump(app, 3)
items = [app.pv_canvas.itemcget(i, "tags") for i in app.pv_canvas.find_all()]
img_items = [t for t in items if "img" in str(t)]
chk(getattr(app, "_photo", None) is None, "Tk PhotoImage 未生成（不会与 GDI 叠两层）")
chk(len(img_items) == 0, f"canvas 上没有 image 图元（实际 {img_items}）")
g = getattr(app, "_pv_gdi", None)
chk(g is not None and g.ok and g.frames >= 3, f"GDI 在刷图（frames={None if g is None else g.frames}）")

print("\n=== ② 挂机时预览帧率由 FPS 控件决定 ===")
app.v_pv_fps.set("50")
app._session_live = lambda: True
app._pv_visible = lambda: True
app._pv_ms_ema = 3.9                    # GDI 实测单帧
app._pv_tick()
chk(app._pv_fps_now == 50,
    f"GDI + 挂机 + 50Hz -> 目标 {app._pv_fps_now}Hz（旧逻辑会被锁成 10）")

print("\n=== ②b Tk 回退时仍然按 preview_fps_farm 兜底 ===")
app._pv_gdi_release()
app._pv_gdi_off = True
app._pv_ms_ema = 33.0
app._pv_tick()
cap = int((app.cfg.get("ui") or {}).get("preview_fps_farm", 25) or 25)
chk(app._pv_fps_now <= max(5, cap),
    f"Tk 回退 + 挂机 -> 目标 {app._pv_fps_now}Hz（<= farm cap {cap}）")

print("\n=== ②c 不可见仍降频 2Hz ===")
app._pv_visible = lambda: False
app._session_live = lambda: False
app._pv_tick()
chk(app._pv_fps_now == 2, f"不可见 -> {app._pv_fps_now}Hz")

try:
    app.root.destroy()
except Exception:  # noqa: BLE001
    pass

print(f"\nPREVIEW FIX TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)