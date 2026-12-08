import json
import statistics as st

P = r"C:\Users\Administrator\Downloads\session_20261209_012136_217533_BJT_shapes_g13_0dce313c.json"
d = json.load(open(P, encoding="utf-8"))
fr = d["frames"]
t0 = fr[0]["source_time"]


def track_info(f):
    tr = f.get("shape_track") or {}
    if not isinstance(tr, dict):
        return None
    return tr


print("=== 每秒聚合 ===")
buckets = {}
for f in fr:
    sec = int(f["source_time"] - t0)
    b = buckets.setdefault(sec, {"mode": set(), "conf": [], "unseen": [], "nc": [],
                                 "dup": 0, "flock": 0, "pos": []})
    tr = track_info(f)
    b["mode"].add(str(f.get("shape_mode")))
    if tr:
        c = tr.get("confidence")
        if c is not None:
            b["conf"].append(float(c))
        u = tr.get("unseen_frames") or tr.get("unseen_seconds") or 0
        b["unseen"].append(float(u) if isinstance(u, (int, float)) else 0.0)
        p = tr.get("point") or tr.get("position") or tr.get("center")
        if isinstance(p, (list, tuple)) and len(p) >= 2:
            b["pos"].append((float(p[0]), float(p[1])))
    idg = f.get("identity_diagnostics") or {}
    if idg.get("mode"):
        b["mode"].add("idg=" + str(idg["mode"]))
    b["nc"].append(len(f.get("shape_candidates") or []))
    if f.get("shape_duplicate_frame"):
        b["dup"] += 1
    if (f.get("false_lock") or {}).get("active"):
        b["flock"] += 1

for sec in sorted(buckets):
    b = buckets[sec]
    conf = f"{st.mean(b['conf']):.2f}" if b["conf"] else "-"
    un = f"{max(b['unseen']):.2f}" if b["unseen"] else "-"
    pos = ""
    if b["pos"]:
        xs = [p[0] for p in b["pos"]]
        ys = [p[1] for p in b["pos"]]
        pos = f"pos x[{min(xs):.0f},{max(xs):.0f}] y[{min(ys):.0f},{max(ys):.0f}]"
    print(f"  t={sec:2d}s mode={'/'.join(sorted(b['mode'])):<28} conf={conf} unseen_max={un} "
          f"cand={st.mean(b['nc']):.1f} dup={b['dup']} false_lock={b['flock']} {pos}")

print()
print("=== track 对象键（第 140 帧）===")
tr = track_info(fr[140])
if tr:
    for k, v in tr.items():
        s = str(v)
        print(f"  {k:24} {s[:110]}")
print()
print("=== 最后 6 帧 result_confirmation / message / completed ===")
for f in fr[-6:]:
    print(f"  t={f['source_time'] - t0:7.3f} {f['phase']:7} msg={str(f.get('message'))[:60]!r} "
          f"rc={f.get('result_confirmation')} completed={f.get('shape_session_completed')}")
print()
print("=== post_game_observations 摘要 ===")
pgo = d.get("post_game_observations") or []
print(f"  样本 {len(pgo)}")
if pgo:
    print("  首项:", json.dumps(pgo[0], ensure_ascii=False)[:300])
    print("  末项:", json.dumps(pgo[-1], ensure_ascii=False)[:300])