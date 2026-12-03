# -*- coding: utf-8 -*-
"""生成候选框编号图, 用于人工标定真值 (ground truth)

跑 MIMI(低阈值) + YOLO(低阈值), 去重后按编号画在帧上, 人工看图挑出真怪编号。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

import _guard  # noqa: E402,F401

_guard.install()

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import yaml  # noqa: E402

FRAME = sys.argv[1] if len(sys.argv) > 1 else "frames/test_last.png"
TAG = os.path.splitext(os.path.basename(FRAME))[0]

frame = cv2.imdecode(np.fromfile(FRAME, dtype=np.uint8), cv2.IMREAD_COLOR)
print(f"帧 {FRAME} {frame.shape}")

cfg = yaml.safe_load(open("config/farm.yaml", encoding="utf-8"))
cfg["mob"] = dict(cfg["mob"])
cfg["route"] = dict(cfg.get("route") or {})
cfg["route"]["file"] = ""

from vision import moblib  # noqa: E402

cands = []

# ---- MIMI 低阈值 ----
c = {k: (dict(v) if isinstance(v, dict) else v) for k, v in cfg.items()}
c["mob"] = dict(cfg["mob"], engine="mimi", detect_conf=0.45, confirm_frames=0,
                edge_min=0.0, color_dist=0.0, mimi_scan_split=1)
det = moblib.make_detector(c, verbose=False)
for h in det.detect(frame):
    cands.append({"src": "mimi", "conf": h["conf"], "box": h["box"], "name": h["name"]})
print(f"MIMI@0.45: {len(cands)} 条")

# ---- YOLO 低阈值 ----
n0 = len(cands)
try:
    from vision.yolo_mob import YoloMobDetector, find_model
    mo = cfg["mob"]
    y = YoloMobDetector(find_model(), conf=0.12, iou=0.45,
                        imgsz=int(mo.get("yolo_imgsz", 320)),
                        tiles=int(mo.get("yolo_tiles", 2)),
                        exclude=det.exclude if det else None, verbose=False)
    for h in (y.detect(frame) or []):
        cands.append({"src": "yolo", "conf": h["conf"], "box": h["box"],
                      "name": h.get("name") or h.get("cls") or "mob"})
    print(f"YOLO@0.12: {len(cands) - n0} 条")
except Exception as e:  # noqa: BLE001
    print(f"YOLO 不可用: {e!r}")

# ---- 去重合并 (IoU>0.4 视为同一候选, 保留分数高的) ----
def iou(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    u = aw * ah + bw * bh - inter
    return inter / u if u else 0.0


cands.sort(key=lambda z: -z["conf"])
merged = []
for z in cands:
    if any(iou(z["box"], m["box"]) > 0.35 for m in merged):
        continue
    merged.append(z)
merged.sort(key=lambda z: (z["box"][1], z["box"][0]))
print(f"合并后 {len(merged)} 个候选")

vis = frame.copy()
for i, z in enumerate(merged):
    x, y, w, h = [int(v) for v in z["box"]]
    col = (60, 220, 60) if z["src"] == "yolo" else (0, 165, 255)
    cv2.rectangle(vis, (x, y), (x + w, y + h), col, 2)
    cv2.putText(vis, f"{i}", (x + 2, y - 4), cv2.FONT_HERSHEY_SIMPLEX,
                0.75, (255, 255, 255), 3, cv2.LINE_AA)
    cv2.putText(vis, f"{i}", (x + 2, y - 4), cv2.FONT_HERSHEY_SIMPLEX,
                0.75, col, 1, cv2.LINE_AA)
out = f"frames/_cand_{TAG}.png"
cv2.imencode(".png", vis)[1].tofile(out)
print(f"候选图 -> {out}   (绿=YOLO, 橙=MIMI, 数字=编号)")

os.makedirs("eval/cands", exist_ok=True)
with open(f"eval/cands/{TAG}.json", "w", encoding="utf-8") as f:
    json.dump({"frame": FRAME, "cands": merged}, f, ensure_ascii=False, indent=1)
print(f"候选数据 -> eval/cands/{TAG}.json")