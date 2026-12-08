"""核验丢帧窗口：8.2~9.4s 期间画面上是否仍有"在动的图形"（有 -> 就是跟丢，不是没目标）。"""
import json
import math

SES = r"C:\Users\Administrator\Downloads\session_20261209_012136_217533_BJT_shapes_g13_0dce313c.json"
d = json.load(open(SES, encoding="utf-8"))
fr = d["frames"]
t0 = fr[0]["source_time"]


def center(b):
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


for lo, hi, tag in ((7.6, 9.6, "丢帧窗口 7.6~9.6s"), (16.6, 17.6, "收尾窗口 16.6~17.6s")):
    print(f"\n=== {tag} ===")
    print("   t      mode    conf  track          cand  motion>=0.3  max_ms  best_ms_xy      dist")
    last = None
    for f in fr:
        t = f["source_time"] - t0
        if not (lo <= t <= hi):
            continue
        tr = f.get("shape_track") or {}
        if not tr.get("initialized"):
            continue
        tx, ty = float(tr["x"]), float(tr["y"])
        c = float(tr.get("confidence") or 0)
        cands = f.get("shape_candidates") or []
        movers = [x for x in cands if float(x.get("motion_support") or 0) >= 0.3]
        best = max(cands, key=lambda x: float(x.get("motion_support") or 0)) if cands else None
        bx, by = center(best["box"]) if best else (0, 0)
        dist = math.hypot(tx - bx, ty - by) if best else 0
        step = 0.0 if last is None else math.hypot(tx - last[0], ty - last[1])
        last = (tx, ty)
        print(f"  {t:6.2f} {str(f.get('shape_mode')):<7} {c:.2f} ({tx:6.0f},{ty:6.0f}) "
              f"{len(cands):3d}  {len(movers):3d}          "
              f"{float(best.get('motion_support') or 0) if best else 0:.2f}   "
              f"({bx:6.0f},{by:6.0f})  {dist:6.0f}  step={step:5.1f}")