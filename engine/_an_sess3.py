import json

P = r"C:\Users\Administrator\Downloads\session_20261209_012136_217533_BJT_shapes_g13_0dce313c.json"
d = json.load(open(P, encoding="utf-8"))
fr = d["frames"]

print("=== input_control（第 140 帧）===")
print(json.dumps(fr[140].get("input_control"), ensure_ascii=False, indent=2)[:1200])

print("\n=== startup_info ===")
si = fr[0].get("startup_info")
print(json.dumps(si, ensure_ascii=False, indent=2)[:900] if si else "None")

print("\n=== layout（ACTIVE 第一帧）===")
for f in fr:
    if f.get("layout"):
        print(json.dumps(f["layout"], ensure_ascii=False)[:600])
        break

print("\n=== 最后 3 帧 input_control / ready_for_input ===")
for f in fr[-3:]:
    print(f"  {f['phase']:7} ready={f.get('ready_for_input')} "
          f"input_control={json.dumps(f.get('input_control'), ensure_ascii=False)[:220]}")

print("\n=== post_game 里 result_confirmation / capture_events 统计 ===")
pgo = d.get("post_game_observations") or []
evs = {}
rc = {}
for o in pgo:
    for e in (o.get("capture_events") or []):
        evs[e] = evs.get(e, 0) + 1
    k = str(o.get("result_confirmation"))
    rc[k] = rc.get(k, 0) + 1
print("  capture_events:", evs)
print("  result_confirmation:", rc)
print("  post_game 时间跨度:",
      round(pgo[-1]["source_time"] - pgo[0]["source_time"], 1), "秒" if pgo else "")