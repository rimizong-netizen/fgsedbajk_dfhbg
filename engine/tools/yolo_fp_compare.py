# -*- coding: utf-8 -*-
"""误报压制的量化对比: 旧参数 vs 新参数 (同一批真实帧)

指标 (以"高置信模板命中"为伪真值, 模板 conf>=0.80):
    hit  = YOLO 框内包含一个高置信模板中心           (基本可判为真怪)
    dup  = 与模板重复 (hybrid 会去重, 这里看重复率)
    lone = 没有对应模板的 YOLO 框 (可能是真怪模板漏了, 也可能是误报 -> 人工看)
"""
import glob
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from farm.runner import load_config  # noqa: E402
from vision import moblib  # noqa: E402


def centers(ds):
    return [(d["x"] + d["w"] / 2.0, d["y"] + d["h"] / 2.0) for d in ds]


def inside(px, py, d, pad=8.0):
    return (d["x"] - pad <= px <= d["x"] + d["w"] + pad
            and d["y"] - pad <= py <= d["y"] + d["h"] + pad)


def run(frames, overrides, tag):
    cfg = load_config("config/farm.yaml")
    cfg["mob"].update(overrides)
    tot = {"yolo": 0, "hit": 0, "lone": 0}
    for p in frames:
        fr = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
        if fr is None:
            continue
        c1 = load_config("config/farm.yaml")
        c1["mob"]["engine"] = "mimi"
        mimi = moblib.make_detector(c1, verbose=False)
        truth = [d for d in mimi.detect(fr) if d["conf"] >= 0.80]
        mimi.close()

        c2 = load_config("config/farm.yaml")
        c2["mob"]["engine"] = "yolo"
        c2["mob"].update(overrides)
        y = moblib.make_detector(c2, verbose=False)
        # 时间确认需要多帧: 同一帧喂 2 次模拟"上一帧见过"
        y.detect(fr)
        ys = y.detect(fr)
        y.close()

        txt = list(centers(truth))
        for d in ys:
            tot["yolo"] += 1
            ok = any(inside(px, py, d) for px, py in txt)
            tot["hit" if ok else "lone"] += 1
    n = max(1, tot["yolo"])
    print(f"{tag:28s} YOLO {tot['yolo']:3d} 只 | 对上模板 {tot['hit']:3d} "
          f"({100.0 * tot['hit'] / n:4.1f}%) | 无对应 {tot['lone']:3d} "
          f"({100.0 * tot['lone'] / n:4.1f}%)")
    return tot


def main():
    frames = ["frames/test_last.png"] + sorted(glob.glob("frames/livecheck_[0-9]*.png"))[:8]
    print(f"帧数 {len(frames)}\n")
    run(frames, {"yolo_conf": 0.12, "yolo_persist": 0}, "旧: conf0.12 无确认")
    run(frames, {"yolo_conf": 0.25, "yolo_persist": 0}, "conf0.25 无确认")
    run(frames, {"yolo_conf": 0.25, "yolo_persist": 2}, "新: conf0.25 + 2帧确认")
    run(frames, {"yolo_conf": 0.35, "yolo_persist": 2}, "更严: conf0.35 + 2帧确认")


if __name__ == "__main__":
    main()
