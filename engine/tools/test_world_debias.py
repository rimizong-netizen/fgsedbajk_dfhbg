# -*- coding: utf-8 -*-
"""验证：视口实测 pad/scale 自动消偏 + 静止也喂 Kalman

① 用官方 canvas 贴到黑帧已知位置，跑 locate_view_by_canvas 得到 box；
   再喂给 FarmLoop._world_pad_from_view（影子对象）看 pad/scale 是否按实测修正。
② 检查 _world_geom 在"未匹配"时回退配置值，匹配后重算。
③ 静止喂 Kalman：dirn=None 时 InputAwareHorizontalKalman.update 仍产出 x。
"""
import os
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
sys.path.insert(0, ROOT)

import cv2                                              # noqa: E402
import numpy as np                                      # noqa: E402
from world.mapdata import load_map                      # noqa: E402
from world.minimap import locate_view_by_canvas          # noqa: E402
from world.kalman import InputAwareHorizontalKalman      # noqa: E402

omap = load_map("data/world", "101040000")
print(f"[1] 官方 canvas {omap.canvas_w}x{omap.canvas_h} calibratable={omap.calibratable}")

def make_frame(off_x, off_y, scale=1.0):
    fr = np.zeros((1080, 1920, 3), np.uint8)
    t = omap.canvas if abs(scale - 1) < 1e-6 else cv2.resize(
        omap.canvas, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    th, tw = t.shape[:2]
    fr[off_y:off_y + th, off_x:off_x + tw] = t
    return fr

# ---------- 场景 A：视口正好在 (6,72)（与配置 pad=6 一致）----------
frA = make_frame(6, 72)
vA = locate_view_by_canvas(frA, omap.canvas)
print(f"[2] 场景A(视口 6,72): box={vA['box']} scale={vA['scale']:.3f} "
      f"score={vA['score']:.3f} matched={vA['matched']}")

# ---------- 场景 B：视口实际在 (0,66)（真实 pad=0，被配置 6 减错）----------
frB = make_frame(0, 66)
vB = locate_view_by_canvas(frB, omap.canvas)
print(f"[3] 场景B(视口 0,66): box={vB['box']} scale={vB['scale']:.3f} "
      f"score={vB['score']:.3f} matched={vB['matched']}")

# ---------- 场景 C：视口带 2% 缩放 ----------
frC = make_frame(10, 80, scale=1.02)
vC = locate_view_by_canvas(frC, omap.canvas)
print(f"[4] 场景C(视口 10,80, +2%): box={vC['box']} scale={vC['scale']:.3f} "
      f"score={vC['score']:.3f} matched={vC['matched']}")

# ---------- 影子 FarmLoop 跑 _world_pad_from_view ----------
from farm.loop import FarmLoop                           # noqa: E402

class _RM:
    minimap_rect = (6, 72, 248, 100)

class _Shim:
    route_map = _RM()
    _world_omap = omap
    _mm_pad = 6
    _frame = None
    _world_view = None
    _world_pad = None
    _world_pad_locked = False

import types


def _mk_shim():
    sh = _Shim()
    sh._world_pad_from_view = types.MethodType(FarmLoop._world_pad_from_view, sh)
    sh._world_locate_retry = types.MethodType(lambda self: {}, sh)
    return sh


for tag, fr, v in (("A 一致", frA, vA), ("B 偏 6px", frB, vB), ("C 偏 4/-6px+2%", frC, vC)):
    sh = _mk_shim()
    sh._world_view = dict(v)
    sh._frame = fr
    pad, extra = FarmLoop._world_pad_from_view(sh)
    scale, src, mxy, bwh = extra
    print(f"[5-{tag}] rect-box={mxy} pad={pad} 来源={src} "
          f"scale={None if scale is None else tuple(round(x,4) for x in scale)} box={bwh}")

# ---------- 未匹配 -> 回退配置 ----------
sh = _mk_shim()
sh._world_view = {"matched": False, "box": None, "scale": 1.0, "score": 0.1}
sh._frame = None
pad, extra = FarmLoop._world_pad_from_view(sh)
print(f"[6] 未匹配视口: pad={pad}（应为 None -> _world_geom 回退配置 6）")
assert pad is None

# ---------- _world_geom 端到端（用影子对象，验证两种路径）----------
sh = _mk_shim()
sh._world_view = {"matched": False, "box": None, "scale": 1.0, "score": 0.1}
ok = FarmLoop._world_geom(sh)
print(f"[7] 未匹配时 _world_geom: ok={ok} pad={sh._world_pad} "
      f"scale={tuple(round(x,4) for x in sh._world_scale)}（应 pad=(6,6)）")
assert sh._world_pad == (6, 6)          # 未匹配 -> 回退配置 pad

sh = _mk_shim()
sh._world_view = dict(vB)
sh._frame = frB
ok = FarmLoop._world_geom(sh)
print(f"[8] 实测视口(0,66) 时 _world_geom: pad={sh._world_pad} "
      f"scale={tuple(round(x,4) for x in sh._world_scale)}（pad 应=(0,0)=6+δ）")
assert sh._world_pad == (0, 0), sh._world_pad
print(f"    locked={getattr(sh, '_world_pad_locked', None)}")

# ---------- 静止也喂 Kalman ----------
kf = InputAwareHorizontalKalman()
import time                                              # noqa: E402
xs = []
for i in range(6):
    xs.append(round(kf.update(100.0, time.monotonic(), None), 2))
    time.sleep(0.03)
print(f"[9] dirn=None 连续 6 帧: x={xs[:6]} vx={kf.vx:+.2f} 保持{kf.holds} "
      f"校正{updated} 重锚{kf.anchors}" if False else
      f"[9] dirn=None 连续 6 帧: x={xs} vx={kf.vx:+.2f} 保持{kf.holds} "
      f"校正{kf.updated} 重锚{kf.anchors}")
assert kf.x is not None and abs(kf.x - 100.0) < 2.0
print("[10] 验证完成")