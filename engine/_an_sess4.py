"""以「运动支持度最大者=真目标」为真值，量 UM 跟踪点 / 我方指针 与真目标的距离。

依据：日志里 decoy_motion_support 恒 ≈0.001、point_motion_support 有 0.9 级别的项，
说明真目标 = 画面里唯一明显运动的图形；假图形是静态诱饵。
"""
import csv
import json
import math
import os

SES = r"C:\Users\Administrator\Downloads\session_20261209_012136_217533_BJT_shapes_g13_0dce313c.json"
TRACE = r"C:\Users\Administrator\Desktop\kingsman\engine\logs\umb_trace_20261209_012139.csv"

d = json.load(open(SES, encoding="utf-8"))
fr = d["frames"]
t0 = fr[0]["source_time"]


def center(b):
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


def frames_with_cands():
    for f in fr:
        cands = f.get("shape_candidates") or []
        if not cands:
            continue
        yield f, cands


print("=== 每帧：候选数 / 最大 motion_support / UM 跟踪点与真目标距离 ===")
rows = []
for f, cands in frames_with_cands():
    best = max(cands, key=lambda c: float(c.get("motion_support") or 0))
    bx, by = center(best["box"])
    ms = float(best.get("motion_support") or 0)
    tr = f.get("shape_track") or {}
    tx, ty = (float(tr.get("x")), float(tr.get("y"))) if tr.get("initialized") else (None, None)
    dist = math.hypot(tx - bx, ty - by) if tx is not None else None
    # UM 跟踪点落在哪个候选里（最近）
    near = min(cands, key=lambda c: math.hypot(center(c["box"])[0] - tx,
                                               center(c["box"])[1] - ty)) if tx is not None else None
    rows.append({
        "t": f["source_time"] - t0, "n": len(cands), "mode": f.get("shape_mode"),
        "best_ms": ms, "best_xy": (bx, by),
        "track": (tx, ty), "dist": dist,
        "near_ms": float(near.get("motion_support") or 0) if near else None,
        "near_decoy": bool(near.get("is_proven_decoy")) if near else None,
    })

tracked = [r for r in rows if r["dist"] is not None]
print(f"  有候选且已有跟踪的帧: {len(tracked)}")
far = [r for r in tracked if r["dist"] > 40]
print(f"  UM 跟踪点离真目标 >40px 的帧: {len(far)} ({len(far)/max(1,len(tracked))*100:.0f}%)")
for thr in (20, 40, 80, 150):
    n = sum(1 for r in tracked if r["dist"] > thr)
    print(f"    >{thr:3d}px: {n:3d} 帧 ({n/max(1,len(tracked))*100:4.1f}%)")

print("\n  UM 跟踪点最近候选的 motion_support 分布（低=跟到静态假图形）:")
buckets = {"<0.05": 0, "0.05-0.3": 0, ">=0.3": 0}
for r in tracked:
    m = r["near_ms"] or 0
    buckets["<0.05" if m < 0.05 else ("0.05-0.3" if m < 0.3 else ">=0.3")] += 1
print("   ", buckets)

print("\n=== 我方指针（trace csv）与真目标距离（按时间就近对齐）===")
tr_rows = []
with open(TRACE, encoding="utf-8") as fh:
    for r in csv.DictReader(fh):
        tr_rows.append((r["iso"][11:], float(r["screen_x"]), float(r["screen_y"])))
base = fr[0]["source_time"]
def iso_to_t(iso):
    h, m, s = iso.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)
offset = None
errs = []
for iso, x, y in tr_rows:
    t = iso_to_t(iso)
    if offset is None:
        # 用第一行对齐到该时刻最近的帧
        pass
    # 找 source_time 对应的帧（用绝对时间差最小）
    best_f = None
    best_dt = 9e9
    abs_t = None
    for f, cands in frames_with_cands():
        if not cands:
            continue
        tsec = f["source_time"]
        # 以 "秒" 小数对齐：source_time 的整数部分与 iso 秒相同
        cand = abs((tsec % 3600) - t)
        if cand < best_dt:
            best_dt = cand
            best_f = f
            abs_t = tsec
    if best_f is None or best_dt > 0.5:
        continue
    cands = best_f["shape_candidates"]
    best = max(cands, key=lambda c: float(c.get("motion_support") or 0))
    bx, by = center(best["box"])
    errs.append(math.hypot(x - bx, y - by))

if errs:
    errs_sorted = sorted(errs)
    print(f"  对齐样本 {len(errs)}")
    print(f"  中位误差 {errs_sorted[len(errs)//2]:.1f}px  均值 {sum(errs)/len(errs):.1f}px")
    for thr in (20, 40, 80, 150):
        n = sum(1 for e in errs if e > thr)
        print(f"    >{thr:3d}px: {n:3d} 条 ({n/max(1,len(errs))*100:4.1f}%)")
else:
    print("  未能对齐（trace 时间基准不匹配）")