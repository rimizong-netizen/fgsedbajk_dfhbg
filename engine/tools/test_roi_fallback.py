"""复现/回归: 锚点未定位时 ROI 框必须仍然可见（用户报"所有 ROI 标定框都看不见"）

用法: .venv\\Scripts\\python.exe tools\\test_roi_fallback.py
"""
import os
import sys

os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import io                                         # noqa: E402
import cv2                                        # noqa: E402
import numpy as np                               # noqa: E402
import tkinter as tk                             # noqa: E402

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
        import time
        return self.fr, self.seq, time.monotonic()

    def set_fps(self, *a, **k):
        pass

    def acquire(self, *a, **k):
        return True

    def release(self, *a, **k):
        pass


from ui import app as A                           # noqa: E402

root = tk.Tk()
app = A.KingsmanUI(root)
app._pv_gdi_off = True   # 本测试只验 Tk 路径（几何/像素成本语义），强制回退 Tk

root.update()

# rois.yaml 由 _load_rois 之类装载; 这里直接读一份, 保证 ROI 名称齐全
import yaml
with io.open(os.path.join("config", "rois.yaml"), encoding="utf-8") as _f:
    app._rois = yaml.safe_load(_f).get("rois", {})

frame = np.full((1080, 1920, 3), 55, np.uint8)
app.preview_on = True
app.preview_own = True
app.preview_cap = StubCap(frame)
app.preview_dec = None                            # 锚点未定位（就是用户那次的状态）
app.session = None

print("=== 1) 锚点未定位: ROI 基底应回退到整帧 ===")
basis = app._roi_basis(frame)
chk(basis == (0, 0, 1920, 1080), f"基底回退整帧 ({basis})")

print("=== 2) 各 ROI 都能算出矩形（不再 None）===")
for n in ("minimap", "hp_bar", "mp_bar", "exp_bar"):
    r = app._roi_rect_px(n, False, frame)
    chk(r is not None and len(r) == 4 and r[2] > r[0],
        f"{n} -> {r}")
    chk(0 <= r[0] < 1920 and 0 <= r[2] <= 1920, f"{n} 落在帧内")

print("=== 3) 渲染时 ROI 框真的画上去了 ===")
# 页面没显示时 canvas 是 1x1, 渲染会提前返回 -> 这里给个固定的画布尺寸
app.pv_canvas.winfo_width = lambda: 900
app.pv_canvas.winfo_height = lambda: 505
for _v in ("v_ov_roi", "v_ov_mob", "v_ov_anchor"):
    _var = getattr(app, _v, None)
    if _var is not None:
        _var.set(True)
# _pv_render 内部会另建缩略图, 不会修改传入的 frame -> 直接数 cv2.rectangle 调用
import ui.preview as _pv
_calls = []
_orig_rect = _pv.cv2.rectangle


def _spy(img_, p1, p2, color=None, thickness=1, *a, **k):
    _calls.append((p1, p2, color, thickness))
    return _orig_rect(img_, p1, p2, color, thickness, *a, **k)


_pv.cv2.rectangle = _spy
try:
    app._pv_render(frame.copy(), False)
finally:
    _pv.cv2.rectangle = _orig_rect
chk(len(_calls) >= 4, f"渲染时画了 {len(_calls)} 个矩形(ROI 至少 4 个)")
_roi_colors = set()
try:
    from ui.preview import ROI_COLORS as _RC
    _roi_colors = {tuple(v) for v in _RC.values()}
except Exception:                                 # noqa: BLE001
    pass
_roi_hits = [c for c in _calls if _roi_colors and tuple(c[2]) in _roi_colors]
chk(len(_roi_hits) >= 4, f"其中 ROI 颜色框 {len(_roi_hits)} 个")
chk(getattr(app, "_photo", None) is not None, "画布 PhotoImage 已生成")

print("=== 4) 有锚点时必须优先用锚点基底 ===")


class _Dec:
    box = (100, 50, 1600, 900)


app.preview_dec = _Dec()
b2 = app._roi_basis(frame)
chk(b2 == (100, 50, 1600, 900), f"锚点存在 -> 用锚点基底 {b2}")

root.update()
root.destroy()
print(f"\nROI FALLBACK TEST PASS ({len(OK)} 项)")