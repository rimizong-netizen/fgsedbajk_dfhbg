# -*- coding: utf-8 -*-
"""YOLO 误报诊断: 统计不同 conf 下的命中数 / 分数分布 / 落在 UI 区域的比例

用法: python tools/yolo_eval.py [帧目录或文件...]
"""
import glob
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from vision.yolo_mob import YoloMobDetector  # noqa: E402


def load_ui_rects():
    """读 config/rois.yaml 里的 minimap / hud 区域 (归一化 -> 像素)"""
    try:
        import yaml
        d = yaml.safe_load(open("config/rois.yaml", encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return []
    out = []
    for k in ("minimap", "hud", "hp", "mp", "exp", "chat"):
        r = d.get(k)
        if isinstance(r, (list, tuple)) and len(r) == 4:
            out.append((k, tuple(float(v) for v in r)))
    return out


def main(argv):
    files = []
    for a in argv[1:]:
        files += sorted(glob.glob(a))
    if not files:
        files = ["frames/test_last.png"] + sorted(glob.glob("frames/livecheck_[0-9]*.png"))[:8]
    rects = load_ui_rects()
    det = YoloMobDetector("weights/best.onnx", conf=0.05, tiles=2, verbose=False)

    rows = []
    for p in files:
        fr = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
        if fr is None:
            continue
        H, W = fr.shape[:2]
        ds = det.detect(fr)
        rows.append((os.path.basename(p), W, H, ds))

    print(f"帧数 {len(rows)}；conf 阈值扫描（同一批帧）")
    for thr in (0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50):
        tot = sum(1 for _n, _w, _h, ds in rows for d in ds if d["conf"] >= thr)
        ui = 0
        for _n, w, h, ds in rows:
            for d in ds:
                if d["conf"] < thr:
                    continue
                cx = (d["x"] + d["w"] / 2) / w
                cy = (d["y"] + d["h"] / 2) / h
                for _k, r in rects:
                    if r[0] <= cx <= r[0] + r[2] and r[1] <= cy <= r[1] + r[3]:
                        ui += 1
                        break
        print(f"  conf>={thr:.2f}: {tot:3d} 只  其中落在 UI 区 {ui} 只")

    print("\n各帧明细 (conf>=0.25)")
    for n, w, h, ds in rows:
        keep = [d for d in ds if d["conf"] >= 0.25]
        szs = [(d["w"], d["h"]) for d in keep]
        print(f"  {n:24s} {len(keep):2d} 只  尺寸 {szs[:6]}")
    det.close()


if __name__ == "__main__":
    main(sys.argv)
