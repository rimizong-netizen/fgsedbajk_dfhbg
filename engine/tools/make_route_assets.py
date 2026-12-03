# -*- coding: utf-8 -*-
"""生成路线运行资产: 底图(缩放到路线坐标空间) + rois.minimap ROI

用法: python tools/make_route_assets.py [帧=frames/rt_test_0.png]

坐标模型 (与麦嘟嘟一致, 2026-10-08 定稿):
  - 路线坐标空间 = 该图 minimap_rect 的 (w,h) (麦嘟嘟录制分辨率下的像素尺寸)。
  - 本机游戏分辨率可能不同 -> 本机小地图区域实测 (Lw,Lh) 后, 底图 = 该区域
    缩放到 (w,h); 运行期同样把裁剪缩放到 (w,h)。坐标本身不做缩放。
只读静态帧; 不碰采集/不碰 kmbox。
"""
import io
import json
import os
import re
import sys

import cv2
import numpy as np
import yaml

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from farm.decision import Decision          # noqa: E402
from vision.anchor import WindowAnchor     # noqa: E402
from vision.extractor import Extractor     # noqa: E402

FRAME = sys.argv[1] if len(sys.argv) > 1 else r"frames\rt_test_0.png"
VIEW_X, VIEW_Y = 5, 103       # 小地图区域左上角 (窗口基准; 全图包恒为 5,103)
ROUTE = os.path.join("routes", "射手村东部草丛.json")


def _edge(f, wy, wx, fixed, lo, hi, axis, run=3):
    """从 lo 起沿 axis 扫描, 连续 run 个近白像素处判为边框 -> 返回内容边界"""
    vals = []
    for k in fixed:
        i = lo
        cnt = 0
        while i < hi:
            y, x = (k, i) if axis == "x" else (i, k)
            b, g, r = f[wy + y, wx + x]
            if b > 235 and g > 235 and r > 235:
                cnt += 1
                if cnt >= run:
                    i -= (run - 1)
                    break
            else:
                cnt = 0
            i += 1
        vals.append(i)
    return int(np.median(vals))


def main() -> None:
    from core.imgio import imread_u, imwrite_u
    f = imread_u(FRAME)
    assert f is not None, f"帧读取失败: {FRAME}"
    with open("config/farm.yaml", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    dec = Decision(WindowAnchor(), Extractor(), cfg)
    st = dec.update(f)
    box = dec.box
    print(f"[win] state={st['state']} conf={st['conf']:.3f} box={box}")
    assert box is not None, "窗口锚点失败"
    wx, wy, ww, wh = (int(v) for v in box[:4])

    data = json.load(io.open(ROUTE, encoding="utf-8"))
    # 坐标空间由下方检测出的原生小地图尺寸决定 (不再依赖预置 coord_size)

    # 自动检测小地图内容区: 窗口左上角最大暗色连通域 (换分辨率/全屏不用写死原点)
    reg = f[wy:wy + 260, wx:wx + 340]
    V = cv2.cvtColor(reg, cv2.COLOR_BGR2HSV)[:, :, 2]
    mask = (V < 100).astype(np.uint8)
    _n, _, _st, _ = cv2.connectedComponentsWithStats(mask, 8)
    best = None
    for _i in range(1, _n):
        _x, _y, _w, _h, _a = _st[_i]
        if _a > 1200 and (best is None or _a > best[4]):
            best = (_x, _y, _w, _h, _a)
    assert best is not None, "未找到小地图内容 (左上暗色连通域) — 小地图是否展开?"
    ox, oy, lw, lh = (int(best[0]), int(best[1]), int(best[2]), int(best[3]))
    cw, ch = lw, lh                 # 坐标空间 = 小地图原生尺寸 (不再缩放)
    print(f"[view] 小地图原生 ({ox},{oy}) {lw}x{lh} = 坐标空间 {cw}x{ch}")

    region = f[wy + oy:wy + oy + lh, wx + ox:wx + ox + lw]
    base = region.copy()            # 原生尺寸 (与运行期裁剪一致)

    bname = "射手村东部草丛_base.png"
    imwrite_u(os.path.join("routes", bname), base)
    data["base_image"] = bname
    data["coord_size"] = [int(cw), int(ch)]
    with io.open(ROUTE, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    print(f"[base] {bname} {cw}x{ch} (路线坐标空间)")

    # rois.minimap ROI = 本机小地图区域 (运行期裁剪后按 coord_size 缩放)
    rx, ry = ox / ww, oy / wh
    rw, rh = lw / ww, lh / wh
    line = (f"  minimap: {{x: {rx:.4f}, y: {ry:.4f}, w: {rw:.4f}, "
            f"h: {rh:.4f}}}      # auto {os.path.basename(FRAME)} "
            f"@{lw}x{lh}->{cw}x{ch}")
    with io.open("config/rois.yaml", encoding="utf-8") as fh:
        txt = fh.read()
    txt2, n = re.subn(r"  minimap: \{[^}]*\}[^\n]*", line, txt, count=1)
    assert n == 1, "rois.yaml minimap 行没匹配到"
    with io.open("config/rois.yaml", "w", encoding="utf-8", newline="\n") as fh:
        fh.write(txt2)
    print(f"[roi] 本机区域 window-basis x={rx:.4f} y={ry:.4f} "
          f"w={rw:.4f} h={rh:.4f} -> {lw}x{lh}")
    print("DONE — 下一步: python tools/routecheck.py")


if __name__ == "__main__":
    main()
