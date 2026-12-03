# -*- coding: utf-8 -*-
"""怪物识别自测系统 (评测/回归用; 上架前可整目录删除)

用法:
    python tools/mob_eval.py                     # 用 farm.yaml 当前参数评测所有已标定帧
    python tools/mob_eval.py --engine mimi       # 指定引擎 mimi/yolo/hybrid
    python tools/mob_eval.py --set mob.detect_conf=0.60 --set mob.edge_min=0
    python tools/mob_eval.py --sweep mob.detect_conf=0.30:0.95:0.05
    python tools/mob_eval.py --dump              # 画 TP/FP/FN 到 frames/_eval_*.png

指标口径:
    命中(TP)  = 检测中心落在标注框内, 或与标注框 IoU >= 0.25
    漏检(FN)  = 标注框没有任何检测对上
    误报(FP)  = 检测没有对上任何标注框
    召回(R)   = TP / 标注数      ← "识别率"就是这个
    精确(P)   = TP / 检测数
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import yaml  # noqa: E402

LABEL_DIR = os.path.join(ROOT, "eval", "labels")


def _load_cfg():
    c = yaml.safe_load(open("config/farm.yaml", encoding="utf-8"))
    c["mob"] = dict(c.get("mob") or {})
    c["route"] = dict(c.get("route") or {})
    c["route"]["file"] = ""          # 评测不吃逐图覆盖, 保证可比
    return c


def _apply(cfg, sets):
    """--set mob.xxx=yyy -> 就地改子 dict; 值自动转 int/float/bool/str"""
    for item in sets or []:
        if "=" not in item:
            raise SystemExit(f"--set 需要 k=v 形式: {item!r}")
        k, v = item.split("=", 1)
        sec, _, key = k.partition(".")
        if not key:
            sec, key = "mob", sec
        v = v.strip()
        if v.lower() in ("true", "false"):
            v = v.lower() == "true"
        else:
            try:
                v = int(v)
            except ValueError:
                try:
                    v = float(v)
                except ValueError:
                    pass
        cfg.setdefault(sec, {})[key] = v
    return cfg


def _iou(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    u = aw * ah + bw * bh - inter
    return inter / u if u else 0.0


def _center_in(c, box):
    x, y, w, h = box
    return x <= c[0] <= x + w and y <= c[1] <= y + h


def match(dets, labels):
    """-> (tp 对, fp 列表, fn 列表)  一对一贪心, 按分数从高到低"""
    used = [False] * len(labels)
    tps, fps = [], []
    for d in sorted(dets, key=lambda z: -float(z.get("conf", 0))):
        cx = d["x"] + d["w"] / 2.0
        cy = d["y"] + d["h"] / 2.0
        best, bi = 0.0, -1
        for i, lb in enumerate(labels):
            if used[i]:
                continue
            box = lb["box"]
            if _center_in((cx, cy), box) or _iou((d["x"], d["y"], d["w"], d["h"]),
                                                 box) >= 0.25:
                iou = _iou((d["x"], d["y"], d["w"], d["h"]), box)
                if iou >= best:
                    best, bi = iou, i
        if bi >= 0:
            used[bi] = True
            tps.append((d, labels[bi], best))
        else:
            fps.append(d)
    fns = [lb for i, lb in enumerate(labels) if not used[i]]
    return tps, fps, fns


def eval_one(frame_path, label_path, cfg, dump=False):
    frame = cv2.imdecode(np.fromfile(frame_path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        return None
    labels = json.load(open(label_path, encoding="utf-8"))["mobs"]
    from vision import moblib
    det = moblib.make_detector(cfg, verbose=False)
    if det is None:
        return {"frame": frame_path, "n_lab": len(labels), "det": [],
                "err": "检测器未装载"}
    dets = det.detect(frame) or []
    tps, fps, fns = match(dets, labels)
    if dump:
        vis = frame.copy()
        for d, lb, _iou_v in tps:
            cv2.rectangle(vis, (d["x"], d["y"]), (d["x"] + d["w"], d["y"] + d["h"]),
                          (0, 220, 0), 2)
        for d in fps:
            cv2.rectangle(vis, (d["x"], d["y"]), (d["x"] + d["w"], d["y"] + d["h"]),
                          (0, 0, 255), 2)
        for lb in fns:
            x, y, w, h = lb["box"]
            cv2.rectangle(vis, (x, y), (x + w, y + h), (255, 0, 255), 2)
            cv2.putText(vis, "MISS", (x, max(12, y - 4)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 0, 255), 1, cv2.LINE_AA)
        tag = os.path.splitext(os.path.basename(frame_path))[0]
        out = f"frames/_eval_{tag}.png"
        cv2.imencode(".png", vis)[1].tofile(out)
    return {"frame": frame_path, "n_lab": len(labels), "n_det": len(dets),
            "tp": len(tps), "fp": len(fps), "fn": len(fns),
            "fns": [lb["box"] for lb in fns],
            "box_err": [round(abs(d["w"] - lb["box"][2]) / max(1, lb["box"][2]), 2)
                        for d, lb, _i in tps],
            "dump": out if dump else None}


def report(res):
    n_lab = sum(r["n_lab"] for r in res)
    tp = sum(r["tp"] for r in res)
    fp = sum(r["fp"] for r in res)
    fn = sum(r["fn"] for r in res)
    rec = tp / n_lab if n_lab else 0
    pre = tp / (tp + fp) if (tp + fp) else 0
    f1 = 2 * pre * rec / (pre + rec) if (pre + rec) else 0
    print(f"    标注 {n_lab:3d}  检出 {tp + fp:3d}  TP {tp:3d}  "
          f"FP {fp:3d}  FN {fn:3d}   召回 {rec * 100:5.1f}%  "
          f"精确 {pre * 100:5.1f}%  F1 {f1 * 100:5.1f}%")
    return rec, pre, f1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default=None, help="mimi / yolo / hybrid")
    ap.add_argument("--set", action="append", default=[], metavar="K=V")
    ap.add_argument("--sweep", default=None, metavar="K=lo:hi:step")
    ap.add_argument("--dump", action="store_true")
    ap.add_argument("--frame", default=None)
    a = ap.parse_args()

    if not os.path.isdir(LABEL_DIR):
        raise SystemExit(f"没有标定目录 {LABEL_DIR}")
    labs = sorted(f for f in os.listdir(LABEL_DIR) if f.endswith(".json"))
    if a.frame:
        tag = os.path.splitext(os.path.basename(a.frame))[0]
        labs = [f for f in labs if f.startswith(tag)]
    if not labs:
        raise SystemExit("没有标定文件")

    base = _load_cfg()
    if a.engine:
        base["mob"]["engine"] = a.engine
    _apply(base, a.set)

    print(f"引擎 {base['mob'].get('engine')}  阈值 {base['mob'].get('detect_conf')}"
          f"  标定帧 {len(labs)} 张")

    if a.sweep:
        k, _, spec = a.sweep.partition("=")
        parts = [float(x) for x in spec.split(":")]
        lo, hi = parts[0], parts[1]
        step = parts[2] if len(parts) > 2 else 0.05
        vals = []
        v = lo
        while v <= hi + 1e-9:
            vals.append(round(v, 3))
            v += step
        print(f"\n=== 扫 {k} ===")
        best = None
        for v in vals:
            cfg = _load_cfg()
            if a.engine:
                cfg["mob"]["engine"] = a.engine
            _apply(cfg, a.set)
            _apply(cfg, [f"{k}={v}"])
            print(f"  {k}={v:.2f}")
            res = [eval_one(os.path.join(ROOT, json.load(
                open(os.path.join(LABEL_DIR, lf), encoding="utf-8"))["frame"]),
                os.path.join(LABEL_DIR, lf), cfg) for lf in labs]
            res = [r for r in res if r]
            rec, pre, f1 = report(res)
            if best is None or f1 > best[1]:
                best = (v, f1, rec, pre)
        print(f"\n最优 {k}={best[0]:.2f}  F1 {best[1] * 100:.1f}%  "
              f"召回 {best[2] * 100:.1f}%  精确 {best[3] * 100:.1f}%")
        return

    res = []
    for lf in labs:
        meta = json.load(open(os.path.join(LABEL_DIR, lf), encoding="utf-8"))
        r = eval_one(os.path.join(ROOT, meta["frame"]),
                     os.path.join(LABEL_DIR, lf), base, dump=a.dump)
        if not r:
            continue
        res.append(r)
        print(f"  {os.path.basename(meta['frame'])}")
        report([r])
        if r.get("err"):
            print(f"    !! {r['err']}")
        if r.get("box_err"):
            be = sorted(r["box_err"])
            print(f"    框宽相对误差 中位 {be[len(be) // 2] * 100:.0f}%")
        if r["fn"]:
            print(f"    漏检框: {r['fns']}")
    print("  ---")
    report(res)


if __name__ == "__main__":
    main()