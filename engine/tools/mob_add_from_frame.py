# -*- coding: utf-8 -*-
"""从实机画面裁一块当模板加进库 (补"库里没有的姿态")

为什么需要: mob.wz 的动作帧只有 stand/move/hit/jump。
           画面里趴着/躺着的姿态如果没有对应帧, 纯模板匹配**永远认不出来**
           (实测: 16 只里 9 只漏检, 全是大个/趴着的)。

用法:
    python tools/mob_add_from_frame.py --frame frames/test_last.png \
        --box 505,745,135,95 --lib <库根目录> --mob 野猪 [--name lie1]

产物: <库根目录>/<mob目录>/shot__<name>.png
      (shot__ 前缀会让管线的 SHOT_RE 命中 -> 按 1:1 处理, 不再放大)
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2  # noqa: E402
import numpy as np  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frame", required=True)
    ap.add_argument("--box", required=True, help="x,y,w,h (全图坐标)")
    ap.add_argument("--lib", required=True, help="库根目录")
    ap.add_argument("--mob", required=True, help="怪物目录名 (如 野猪 或 2230102_野猪)")
    ap.add_argument("--name", default="add1", help="模板名后缀")
    ap.add_argument("--pad", type=int, default=0, help="四周额外留多少背景(px)")
    a = ap.parse_args()

    frame = cv2.imdecode(np.fromfile(a.frame, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise SystemExit(f"帧读不出来: {a.frame}")
    try:
        x, y, w, h = [int(v) for v in a.box.split(",")]
    except ValueError:
        raise SystemExit("--box 要写成 x,y,w,h")
    x -= a.pad
    y -= a.pad
    w += 2 * a.pad
    h += 2 * a.pad
    x, y = max(0, x), max(0, y)
    w = min(w, frame.shape[1] - x)
    h = min(h, frame.shape[0] - y)
    crop = frame[y:y + h, x:x + w]

    # 找目标目录: 精确名 -> 含名字的目录 -> 目录名里的编号前缀
    cands = [a.mob]
    for d in sorted(os.listdir(a.lib)):
        p = os.path.join(a.lib, d)
        if ds_ok(p) and (a.mob in d or d.endswith("_" + a.mob)):
            cands.append(d)
    dst_dir = None
    for c in cands:
        p = os.path.join(a.lib, c)
        if ds_ok(p):
            dst_dir = p
            break
    if dst_dir is None:
        dst_dir = os.path.join(a.lib, a.mob)
        os.makedirs(dst_dir, exist_ok=True)

    name = f"shot__{a.name}.png"
    out = os.path.join(dst_dir, name)
    ok, buf = cv2.imencode(".png", crop)
    if not ok:
        raise SystemExit("编码失败")
    buf.tofile(out)
    print(f"已加模板 {w}x{h} -> {out}")
    print("  命名带 shot__ 前缀 -> 管线按 1:1 处理 (不放大)")
    print("  下一步: python tools/mob_eval.py  看召回有没有提升")


def ds_ok(p):
    if not os.path.isdir(p):
        return False
    for f in os.listdir(p)[:80]:
        if f.lower().endswith((".png", ".bmp")):
            return True
    return False


if __name__ == "__main__":
    main()