# -*- coding: utf-8 -*-
"""YOLO 误报自检: 给一张游戏画面, 逐框列出置信度/尺寸/位置, 并画出排除区

用法:
    python tools/yolo_fp_check.py                      # 用 frames/now.png 或 test_last.png
    python tools/yolo_fp_check.py frames/xx.png 0.25   # 指定帧和置信度

产物: frames/_yolo_fpcheck.png (红框=低置信, 绿框=高置信, 蓝框=排除区)
"""
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from vision import moblib  # noqa: E402
from vision.yolo_mob import YoloMobDetector  # noqa: E402


def main(argv):
    cands = [a for a in argv[1:] if not a.replace(".", "").isdigit()]
    path = cands[0] if cands else ("frames/now.png"
                                   if os.path.exists("frames/now.png")
                                   else "frames/test_last.png")
    conf = float(argv[2]) if len(argv) > 2 else 0.25
    fr = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if fr is None:
        print("读不到画面:", path)
        return 1
    ex = moblib.auto_exclude_rects()
    print(f"画面 {fr.shape[1]}x{fr.shape[0]}  排除区 {len(ex)} 个: {ex}")

    d = YoloMobDetector("weights/best.onnx", conf=conf, tiles=2,
                        exclude=ex, verbose=False)
    d.detect(fr)
    hits = d.detect(fr)
    d.close()
    print(f"\nconf>={conf}: {len(hits)} 个框")
    for h in sorted(hits, key=lambda z: -z["conf"]):
        cx = h["x"] + h["w"] / 2
        cy = h["y"] + h["h"] / 2
        print(f"   conf={h['conf']:.2f}  {h['w']:3d}x{h['h']:3d}  @({cx:.0f},{cy:.0f})")

    print("\n不同 conf 下的数量 (同一帧):")
    for c in (0.20, 0.25, 0.30, 0.35, 0.40, 0.50, 0.60):
        dd = YoloMobDetector("weights/best.onnx", conf=c, tiles=2,
                             exclude=ex, verbose=False)
        dd.detect(fr)
        n = len(dd.detect(fr))
        dd.close()
        print(f"   conf>={c:.2f} -> {n} 个")

    vis = fr.copy()
    for x1, y1, x2, y2 in ex:
        cv2.rectangle(vis, (x1, y1), (x2, y2), (255, 0, 0), 1)
    for h in hits:
        col = (0, 200, 0) if h["conf"] >= 0.35 else (0, 0, 255)
        cv2.rectangle(vis, (h["x"], h["y"]),
                      (h["x"] + h["w"], h["y"] + h["h"]), col, 2)
        cv2.putText(vis, f"{h['conf']:.2f}", (h["x"], max(14, h["y"] - 4)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, col, 2)
    out = "frames/_yolo_fpcheck.png"
    cv2.imencode(".png", vis)[1].tofile(out)
    print("\n已画出:", out, "(绿>=0.35 红<0.35, 蓝框=被排除的区域)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
