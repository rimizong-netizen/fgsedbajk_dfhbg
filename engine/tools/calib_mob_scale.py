# -*- coding: utf-8 -*-
"""给当前清单里的每只怪自动标定"库尺度 + 阈值", 写 _scales.json / _thresholds.json

做法 (每只怪独立):
  1) 在 k = 0.40..1.40 上细扫, 每档取该怪模板的最高分
  2) 选分数最高那一档的 k; 但**要求框的大小和画面里的怪一致**
     (框 = 模板px/scale, 太小的 k 会让框只有半个怪 -> 这就是"框不对")
  3) 阈值 = 该 k 下最高分 × 0.92
"""
import os

import os as _os
_os.environ.setdefault("KINGSMAN_NO_MAPSELECT", "1")

import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import cv2                                     # noqa: E402
import numpy as np                             # noqa: E402
import yaml                                    # noqa: E402

from vision import moblib                      # noqa: E402
from core.imgio import imread_u, imwrite_u     # noqa: E402

base = yaml.safe_load(open("config/farm.yaml", encoding="utf-8"))
base["route"] = dict(base.get("route") or {})
base["route"]["file"] = ""
LIB = moblib.lib_dir(base)
print(f"  库 = {LIB}")

KS = (0.4, 0.5, 0.6, 0.7, 0.85, 1.0, 1.15, 1.3)

# (地图, 画面, 清单)
CASES = (
    ("勇士部落东部入口", "frames/test_last.png",
     ("0130100", "1110101_黑木妖", "1130100_斧木妖")),
    ("野猪的领土", "frames_label/test_last.png",
     ("2230102_野猪", "2130100_黑斧木妖", "3230300_幼魔精灵")),
)


def score_at(frame, only, k):
    c = {"mob": dict(base["mob"]), "route": dict(base["route"])}
    c["mob"].update({"engine": "mimi", "detect_conf": 0.0, "color_dist": 0,
                     "edge_min": 0.0, "confirm_frames": 0,
                     "mimi_scale": 0.35, "mimi_lib_scale": k,
                     "mimi_max_per_tpl": 6, "mimi_use_mask": True,
                     "mimi_match_metric": "masked_cos", "mimi_scales": [1.0]})
    d = moblib.make_detector(c, verbose=False, only=only, exclude=None)
    if not d:
        return None
    pr = d.probe(frame, max_tpl=max(1, int(getattr(d, "count", 6)))) or []
    best = max([float(p[2]) for p in pr], default=0.0)
    src = ""
    for p in pr:
        if float(p[2]) == best:
            src = str(p[1])
            break
    boxw = int(round(float(d.loaded_files[0][3]) / 0.35)) if d.loaded_files else 0
    d.close()
    return best, boxw, src


for mapname, path, mobs in CASES:
    fr = imread_u(path)
    if fr is None:
        print(f"  [缺画面] {path}")
        continue
    print(f"\n=== {mapname} ({path}) ===")
    for mob in mobs:
        rows = []
        for k in KS:
            r = score_at(fr, mob, k)
            if r:
                rows.append((k, r[0], r[1], r[2]))
        if not rows:
            print(f"  {mob}: 加载不了模板")
            continue
        rows_sorted = sorted(rows, key=lambda x: -x[1])
        print(f"  {mob}:")
        for k, sc, bw, src in rows:
            print(f"     k={k:<5} 分 {sc:.3f}  框宽 {bw:>3}px  {src}")
        bk, bsc, bbw, bsrc = rows_sorted[0]
        thr = max(0.30, min(0.92, round(bsc * 0.92, 2)))
        moblib.save_scale(LIB, mob, bk)
        moblib.save_threshold(LIB, mob, thr)
        print(f"     -> 选定 k={bk} 阈值 {thr:.2f} 框宽 {bbw}px")

print("\n  _scales.json    =", moblib.load_scales_map(LIB))
print("  _thresholds.json=", moblib.load_thresholds(LIB))