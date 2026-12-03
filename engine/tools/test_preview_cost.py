"""回归: 预览渲染不能把采集拖到 min_fps 以下（否则门禁 hold=gate -> 人物原地不动）

检查:
  [1] 挂机态渲染预算用的是**实际帧率**(fps_hint), 不是界面上的 50Hz
  [2] 挂机态再压一档(<=12fps) -> 图像更小 -> Tk 解析更快
  [3] 复用 image item / 首次创建前会清掉历史 img 图元(停止挂机后叠图的根因)
"""
import os
import sys

os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import io                                       # noqa: E402
import cv2                                      # noqa: E402
import numpy as np                              # noqa: E402
import tkinter as tk                            # noqa: E402
import yaml                                     # noqa: E402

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

    def latest(self):
        import time
        return self.fr, 1, time.monotonic()

    def set_fps(self, *a, **k):
        pass

    def acquire(self, *a, **k):
        return True

    def release(self, *a, **k):
        pass


from ui import app as A                         # noqa: E402

root = tk.Tk()
app = A.KingsmanUI(root)
app._pv_gdi_off = True   # 本测试只验 Tk 路径（几何/像素成本语义），强制回退 Tk

root.update()
with io.open(os.path.join("config", "rois.yaml"), encoding="utf-8") as f:
    app._rois = yaml.safe_load(f).get("rois", {})

app.pv_canvas.winfo_width = lambda: 900
app.pv_canvas.winfo_height = lambda: 505
app.preview_on = True
app.preview_own = True
app.preview_cap = StubCap(np.full((1080, 1920, 3), 60, np.uint8))
app.preview_dec = None
app.session = None
app.v_pv_fps.set(50)

frame = np.full((1080, 1920, 3), 60, np.uint8)
cv2.rectangle(frame, (600, 200), (1300, 900), (90, 120, 140), -1)

print("=== 1) 渲染预算用实际帧率（挂机 10Hz 时图像应更小）===")
sizes = {}


def render_and_measure(hint, live):
    app._pv_item = None
    app._pv_render(frame.copy(), live, fps_hint=hint)
    ph = app._photo
    return (ph.width(), ph.height()) if ph is not None else (0, 0)


big = render_and_measure(50, False)      # 界面要 50Hz（不挂机）
small = render_and_measure(10, True)     # 挂机 10Hz
print(f"  50Hz(不挂机) -> {big} | 10Hz(挂机) -> {small}")
chk(big[0] > 0 and small[0] > 0, "两次都出图")
# 关键指标是"每秒要解析的像素"(px × 帧率): 挂机档必须明显低于 50Hz 档
px_big, px_small = big[0] * big[1], small[0] * small[1]
cost_big, cost_small = px_big * 50, px_small * 10
print(f"  每秒像素: 50Hz档 {cost_big/1e6:.2f}M | 挂机10Hz档 {cost_small/1e6:.2f}M")
chk(cost_small < cost_big * 0.6,
    f"挂机档每秒像素只有 50Hz 档的 {100.0*cost_small/cost_big:.0f}%")

print("=== 2) 挂机档被压到 <=12fps 预算 ===")
src = io.open(os.path.join("ui", "preview.py"), encoding="utf-8").read()
chk("_tfps = min(_tfps, 12.0)" in src, "挂机时 _tfps 压到 12Hz 以内")
chk("fps_hint" in src, "渲染接受 fps_hint")
chk('delete("img")' in src, "首次建图前清历史 img 图元")

print("=== 3) 门禁 fps 不足会给出原因 ===")
lsrc = io.open(os.path.join("farm", "loop.py"), encoding="utf-8").read()
chk("采集 {self.cap.fps_ema:.1f}fps < " in lsrc, "loop.py 会打印采集fps不足的原因")

print("=== 4) 配置: 挂机预览帧率 ===")
cfg = yaml.safe_load(io.open(os.path.join("config", "farm.yaml"), encoding="utf-8"))
fps_farm = (cfg.get("ui") or {}).get("preview_fps_farm")
chk(5 <= float(fps_farm) <= 60,
    f"ui.preview_fps_farm = {fps_farm}（GDI 渲染下不再是硬上限，仅在 Tk 回退时兜底）")
_mf = None
for _sec, _kv in cfg.items():
    if isinstance(_kv, dict) and "min_fps" in _kv:
        _mf = _kv["min_fps"]
        break
chk(_mf is not None and float(_mf) >= 5, f"min_fps = {_mf}")

root.destroy()
print(f"\nPREVIEW COST TEST PASS ({len(OK)} 项)")