"""定位"跟丢"的具体时间窗：COAST 期间指针停滞、以及大跳变重捕。"""
import json
import math

SES = r"C:\Users\Administrator\Downloads\session_20261209_012136_217533_BJT_shapes_g13_0dce313c.json"
d = json.load(open(SES, encoding="utf-8"))
fr = d["frames"]
t0 = fr[0]["source_time"]

seq = []
for f in fr:
    tr = f.get("shape_track") or {}
    if isinstance(tr, dict) and tr.get("initialized"):
        seq.append((f["source_time"] - t0, float(tr["x"]), float(tr["y"]),
                    float(tr.get("confidence") or 0), str(f.get("shape_mode"))))

print(f"跟踪帧 {len(seq)}")

# 停滞窗（相邻帧位移 <1px）
stalls = []
cur = None
for i in range(1, len(seq)):
    t, x, y, c, m = seq[i]
    pt, px, py, pc, pm = seq[i - 1]
    dxy = math.hypot(x - px, y - py)
    if dxy < 1.0:
        if cur is None:
            cur = [pt, t, 0.0, pm]
        cur[1] = t
        cur[2] += dxy
    else:
        if cur and cur[1] - cur[0] >= 0.3:
            stalls.append(tuple(cur))
        cur = None
if cur and cur[1] - cur[0] >= 0.3:
    stalls.append(tuple(cur))

print("\n=== 指针停滞窗（>=0.3s，期间位移 <1px/帧）===")
tot = 0.0
for a, b, _, m in stalls:
    tot += b - a
    print(f"  t={a:6.2f}~{b:6.2f}  时长 {b - a:5.2f}s  mode={m}")
print(f"  合计停滞 {tot:.2f}s / {seq[-1][0] - seq[0][0]:.2f}s "
      f"= {tot / max(1e-3, seq[-1][0] - seq[0][0]) * 100:.0f}%")

print("\n=== 大跳变（重捕）===")
for i in range(1, len(seq)):
    t, x, y, c, m = seq[i]
    pt, px, py, pc, pm = seq[i - 1]
    dxy = math.hypot(x - px, y - py)
    if dxy > 40:
        print(f"  t={pt:6.2f}->{t:6.2f}  跳 {dxy:6.1f}px  "
              f"({px:.0f},{py:.0f}) -> ({x:.0f},{y:.0f})  mode {pm}->{m}")

print("\n=== conf 低谷窗（<0.45 连续 >=0.5s）===")
low = None
for t, x, y, c, m in seq:
    if c < 0.45:
        if low is None:
            low = [t, t]
        low[1] = t
    else:
        if low and low[1] - low[0] >= 0.5:
            print(f"  t={low[0]:6.2f}~{low[1]:6.2f} 低置信 {low[1] - low[0]:.2f}s")
        low = None
if low and low[1] - low[0] >= 0.5:
    print(f"  t={low[0]:6.2f}~{low[1]:6.2f} 低置信 {low[1] - low[0]:.2f}s")