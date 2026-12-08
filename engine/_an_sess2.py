import json
import math

P = r"C:\Users\Administrator\Downloads\session_20261209_012136_217533_BJT_shapes_g13_0dce313c.json"
d = json.load(open(P, encoding="utf-8"))
fr = d["frames"]
t0 = fr[0]["source_time"]

pts = []
for f in fr:
    tr = f.get("shape_track") or {}
    if isinstance(tr, dict) and tr.get("initialized"):
        pts.append((f["source_time"] - t0, float(tr["x"]), float(tr["y"]),
                    float(tr.get("confidence") or 0), str(f.get("shape_mode"))))

print(f"有跟踪的帧 {len(pts)} / {len(fr)}")
print("\n=== 逐帧位置与速度（每 10 帧）===")
prev = None
jumps = []
for i, (t, x, y, c, m) in enumerate(pts):
    if prev:
        dt = max(1e-3, t - prev[0])
        dxy = math.hypot(x - prev[1], y - prev[2])
        v = dxy / dt
        if dxy > 60:
            jumps.append((t, dxy, v, m, c))
        if i % 10 == 0:
            print(f"  t={t:6.2f} ({x:7.1f},{y:7.1f}) conf={c:.2f} {m:<6} "
                  f"步长={dxy:6.1f}px 速度={v:7.1f}px/s")
    prev = (t, x, y)

print(f"\n=== 大跳变(>60px) {len(jumps)} 次 ===")
for t, dxy, v, m, c in jumps[:12]:
    print(f"  t={t:6.2f} 跳 {dxy:6.1f}px 速度 {v:8.1f}px/s mode={m} conf={c:.2f}")

xs = [p[1] for p in pts]
ys = [p[2] for p in pts]
print(f"\nX 范围 [{min(xs):.0f}, {max(xs):.0f}]  Y 范围 [{min(ys):.0f}, {max(ys):.0f}]")
cs = [p[3] for p in pts]
print(f"conf 中位 {sorted(cs)[len(cs)//2]:.2f}  最低 {min(cs):.2f}  <0.5 的帧 {sum(1 for c in cs if c < 0.5)}")

modes = {}
for p in pts:
    modes[p[4]] = modes.get(p[4], 0) + 1
print("mode 分布:", modes)

# 分阶段：0-5s / 5-10s / 10-15s 的平均速度
for lo, hi in ((0, 5), (5, 10), (10, 15)):
    seg = [p for p in pts if lo <= p[0] < hi]
    if len(seg) > 1:
        dist = sum(math.hypot(seg[i][1] - seg[i - 1][1], seg[i][2] - seg[i - 1][2])
                   for i in range(1, len(seg)))
        dur = seg[-1][0] - seg[0][0]
        print(f"  {lo}-{hi}s: 帧 {len(seg)} 总位移 {dist:.0f}px 平均速度 "
              f"{dist / max(dur, 1e-3):.1f}px/s")