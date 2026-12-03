"""预览渲染的无头回归: 真实 App + 合成帧，验证"挂机态/独立态"两条渲染路径都不抛异常

为什么需要: 预览一抛异常就会 _pv_close() -> 用户看到"预览打不开/打开就没了"。
2026-11-24 改了叠加层(_draw_box/_draw_name/_ov_style)后必须先跑这个。

用法: .venv\\Scripts\\python.exe tools\\test_preview_render.py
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


print("=== 建 App ===")
from ui import app as A                                   # noqa: E402

root = tk.Tk()
app = A.KingsmanUI(root)
root.update()
chk(True, "App 构建完成")

frame = np.full((1080, 1920, 3), 50, np.uint8)
cv2.rectangle(frame, (700, 300), (1200, 800), (120, 140, 160), -1)
cv2.circle(frame, (950, 550), 40, (255, 255, 255), -1)

print("\n=== 独立预览态渲染（live=False）===")
try:
    app.preview_on = True
    app.preview_own = True
    app.preview_dec = None
    app.preview_det = None
    app._pv_render(frame, False)
    chk(True, "live=False 渲染不抛异常")
except Exception as e:                            # noqa: BLE001
    import traceback
    traceback.print_exc()
    chk(False, f"live=False 渲染抛异常: {e!r}")

print("\n=== 挂机态渲染（live=True, 带假 loop）===")


class _FakeCombat:
    engage = 260.0
    band_y = 180.0

    def perception_snapshot(self):
        return {"anchor": {"xy": (960.0, 540.0), "score": 0.91,
                           "box": (900, 500, 80, 40)},
                "mobs_all": [{"x": 1000, "y": 520, "w": 60, "h": 60,
                              "name": "石面怪人", "conf": 0.88,
                              "confirmed": True},
                             {"x": 780, "y": 420, "w": 50, "h": 50,
                              "name": "石面怪人", "conf": 0.42,
                              "confirmed": False}]}


class _FakeDec:
    box = (700, 300, 500, 500)


class _FakeLoop:
    st = {"conf": 0.77, "state": "hunt", "map": 0.93}
    combat = _FakeCombat()
    dec = _FakeDec()

    def _get_facing(self):
        return "right"


sess = types.SimpleNamespace(cap=None, loop=_FakeLoop())
app.session = sess
app.preview_on = True
app.preview_own = False
for v in ("v_ov_mob", "v_ov_anchor", "v_ov_name", "v_ov_roi"):
    var = getattr(app, v, None)
    if var is not None:
        var.set(True)
try:
    app._pv_render(frame, True)
    chk(True, "live=True 渲染不抛异常（全部叠加层打开）")
except Exception as e:                            # noqa: BLE001
    import traceback
    traceback.print_exc()
    chk(False, f"live=True 渲染抛异常: {e!r}")

print("\n=== 挂机态 tick 循环（真跑 3 次）===")


class _StubCap:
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


app.session = types.SimpleNamespace(cap=_StubCap(frame), loop=_FakeLoop())
app.preview_on = True
app.preview_own = False
app._pv_cancel_tick()
for _ in range(3):
    app._pv_tick()
    root.update()
    time.sleep(0.05)
chk(app.preview_on is True, "挂机态跑 tick 后预览仍然开着（不再被异常关掉）")
_cw = 0
try:
    _cw = int(app.pv_canvas.winfo_width())
except Exception:                                 # noqa: BLE001
    _cw = 0
if _cw > 100:
    chk(getattr(app, "_photo", None) is not None, f"画布已布局({_cw}px) -> 有画面")
else:
    print(f"  [跳过] 画布未布局(width={_cw}) -> 本环境不出 PhotoImage")
if _cw > 100:
    chk(getattr(app, "_pv_geom", None) is not None, "几何信息已建立（截取/框选可用）")
else:
    print("  [跳过] 画布未布局 -> 不校验 _pv_geom")

print("\n=== 渲染异常不再关闭预览 ===")
src = open(os.path.join("ui", "preview.py"), encoding="utf-8").read()
chk("渲染异常" in src, "有渲染异常处理分支")
chk("self._pv_close()" not in src.split("渲染异常")[1][:400],
    "渲染异常时**不再**立即 _pv_close()（只跳过这一帧）")

print("\n=== 采集状态文案 ===")
hint = app._pv_cap_hint()
chk(isinstance(hint, str), f"状态提示能生成: {hint!r}")

root.update()
root.destroy()
print(f"\nPREVIEW RENDER TEST PASS ({len(OK)} 项)")