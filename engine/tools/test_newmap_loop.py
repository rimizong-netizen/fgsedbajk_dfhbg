# -*- coding: utf-8 -*-
"""P1-7 自检（修正版）：单向环 + 删除环边后断点定位 + UI 同帧刷新/画布红虚线/面板/自检"""
import json
import os
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from newmap.mapdata import MapData                        # noqa: E402
from newmap.topology import Topology                      # noqa: E402
from newmap.route import NewRoute                         # noqa: E402
from newmap.plan import RoutePlanner                      # noqa: E402

MID = "101040000"
topo = Topology(MapData(MID))
plats = [p for p in topo.platforms if p.length >= 6][:3]
p0, p1, p2 = plats
ids = [p0.id, p1.id, p2.id]
cx = [(p.cx0 + p.cx1) / 2 for p in plats]

def build_ring():
    r = NewRoute(topo, MID)
    for p in (p0, p1, p2):
        r.add_platform(p.id)
    r.add_link("walk", p0.id, cx[0], p1.id, cx[1])      # 0→1
    r.add_link("jump", p1.id, cx[1], p2.id, cx[2])      # 1→2
    r.add_link("walk", p2.id, cx[2], p0.id, cx[0])      # 2→0  ← 回环段
    r.patrol = ids
    return r

# ---------- 1. 单向三角环：ok=True，末段是 末点→首点 ----------
r = build_ring()
pl = RoutePlanner(r)
res = pl.plan_patrol(r.patrol, closed=True)
print(f"[1] 单向环: ok={res['ok']} 段数={len(res['segments'])} 断点={res['broken']} "
      f"步伐={len(res['full_path'])}")
assert res["ok"] and not res["broken"] and len(res["segments"]) == 3
print(f"[2] 摘要: {pl.describe_patrol(res)}")
segs = [(s['a'], s['b'], s['ok']) for s in res['segments']]
print(f"[3] 段列表: {segs}")
assert segs[-1] == (p2.id, p0.id, True), "末段必须是 末点→首点（回环）"

# ---------- 2. 删掉回环边 -> 断点必须正好是 (p2, p0) ----------
r2 = NewRoute.from_dict(topo, json.loads(json.dumps(r.to_dict())))
closing = next(lk for lk in r2.links if lk["a"] == p2.id and lk["b"] == p0.id)
r2.del_link(closing["id"])
pl2 = RoutePlanner(r2)
res2 = pl2.plan_patrol(r2.patrol, closed=True)
print(f"[4] 删回环边 p{p2.id}→p{p0.id}: ok={res2['ok']} broken={res2['broken']} "
      f"摘要={pl2.describe_patrol(res2)}")
assert (not res2["ok"]) and res2["broken"] == [(p2.id, p0.id)], res2["broken"]
print(f"[5] 其余段仍可达: "
      f"{[(s['a'], s['b'], s['ok']) for s in res2['segments']]}")
assert [s["ok"] for s in res2["segments"]] == [True, True, False]

# ---------- 3. 边界：0 点 / 1 点 ----------
r3 = NewRoute(topo, MID)
print(f"[6] 空巡逻: {RoutePlanner(r3).plan_patrol([], True)}")
r3.add_platform(p0.id)
res4 = RoutePlanner(r3).plan_patrol([p0.id], closed=True)
print(f"[7] 单点巡逻: ok={res4['ok']} 段数={len(res4['segments'])}")
assert res4["ok"] is False and res4["segments"] == []

# ---------- 4. UI：同帧刷新 / 画布橙线与红虚线 / 面板 / 自检 ----------
import queue                                              # noqa: E402
from ui.app import KingsmanUI                             # noqa: E402
from ui_smoke import _grab_tab                            # noqa: E402

app = KingsmanUI(queue.Queue())
app.root.geometry("1400x900")
app.root.update()
app._nav_go(3)
for _ in range(8):
    app.root.update()
    app.root.update_idletasks()

route = app._nm["route"]
route.platforms.clear(); route.links.clear(); route.ropes.clear()
route.patrol.clear(); route.stations.clear()
for p in (p0, p1, p2):
    route.add_platform(p.id)
route.add_link("walk", p0.id, cx[0], p1.id, cx[1])
route.add_link("jump", p1.id, cx[1], p2.id, cx[2])
route.add_link("walk", p2.id, cx[2], p0.id, cx[0])
route.patrol = ids
app._nm["planner"] = None
app._nm_after_edit("测试：单向三角环")
print(f"[8] 编辑后同帧: 段数={len(app._nm['plan_segs'])} 断点={app._nm['broken']} "
      f"顶栏={app.lbl_nm_loop.cget('text')}")
assert len(app._nm["plan_segs"]) == 3 and app._nm["broken"] == []

def _lines(color):
    return [i for i in app.nm_cv.find_all()
            if app.nm_cv.type(i) == "line" and app.nm_cv.itemcget(i, "fill") == color]

print(f"[9] 画布橙色箭头 {len(_lines('#f97316'))} 条 / 红色 {len(_lines('#ef4444'))} 条")

closing = next(lk for lk in route.links if lk["a"] == p2.id and lk["b"] == p0.id)
app._nm_push_undo(); route.del_link(closing["id"])
app._nm_after_edit(f"删除回环边 p{p2.id}→p{p0.id}")
txts = [app.nm_cv.itemcget(i, "text") for i in app.nm_cv.find_all()
        if app.nm_cv.type(i) == "text"]
marks = [t for t in txts if t and t.startswith("断 p")]
print(f"[10] 删后: 断点={app._nm['broken']} 画布红线={len(_lines('#ef4444'))} "
      f"标注={marks[:2]}")
assert app._nm["broken"] == [(p2.id, p0.id)] and _lines("#ef4444") and marks

panel = app.nm_info.get("1.0", "end")
seg_lines = [x.strip() for x in panel.splitlines() if x.strip().startswith("[")]
print(f"[11] 面板摘要={('整圈规划' in panel)} 断点行={('无路' in panel)} 段行数={len(seg_lines)}")
print(f"     {seg_lines}")

app._nm_selftest()
logs = "\n".join(app._nm["log"][-10:])
print("[12] 自检日志含断点:", f"断点: p{p2.id}→p{p0.id}" in logs)
assert f"p{p2.id}→p{p0.id}" in logs
app._nm_undo()
print(f"[13] 撤销后断点={app._nm['broken']} 段数={len(app._nm['plan_segs'])}")

app.root.update()
out = os.path.join(ROOT, "logs", "p17_loop.png")
print("[14] 截图:", "OK" if _grab_tab(app, 0, out) else "FAIL")
app.root.destroy()
print("[15] P1-7 自检 PASS")