# -*- coding: utf-8 -*-
"""点亮平台模式自检：lit_platforms 持久化 / 单平台双端点 / 多平台自动串联闭环 /
不可达标红 + 体检提示 / UI 点击与渲染 / FarmLoop 单平台加载"""
import json
import os
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from newmap.mapdata import MapData                    # noqa: E402
from newmap.topology import Topology                  # noqa: E402
from newmap.route import NewRoute                     # noqa: E402
from newmap.adapter import to_route_map               # noqa: E402
from newmap.plan import RoutePlanner                  # noqa: E402

MID = "101040000"
topo = Topology(MapData(MID))
plats = [p for p in topo.platforms if p.length >= 6]
print(f"[1] 官方平台 {len(plats)} 个（长>=6px）")

# ---------- 单平台 ----------
r = NewRoute(topo, MID)
r.lit_add(plats[0].id)
print(f"[2] 单平台: lit={r.lit_platforms} mode={r.lit_mode()} patrol={r.patrol}")
span = r.single_span()
print(f"    端点 span={span} 平台范围 x=[{plats[0].cx0:.1f},{plats[0].cx1:.1f}]")
assert r.lit_mode() == "single" and span and span[0] > plats[0].cx0 and span[1] < plats[0].cx1
rm = to_route_map(r)
print(f"[3] 适配层站桩: {[(s.platform, s.x) for s in rm.stations]}")
assert len(rm.stations) == 2 and all(s.platform == plats[0].id for s in rm.stations)

# ---------- 持久化（lit_platforms 顺序） ----------
r2 = NewRoute.from_dict(topo, json.loads(json.dumps(r.to_dict())))
print(f"[4] 往返: lit={r2.lit_platforms}（顺序应保持）")
assert r2.lit_platforms == [str(plats[0].id)]

# ---------- 多平台：自动串联 ----------
r3 = NewRoute(topo, MID)
for p in plats[:3]:
    r3.lit_add(p.id)
print(f"[5] 多平台: lit={r3.lit_platforms} patrol={r3.patrol} "
      f"links={len(r3.links)} ropes={len(r3.ropes)} unreach={r3.unreachable}")
ok, nodes = r3.closed_loop()
res = RoutePlanner(r3).plan_patrol(r3.patrol, True)
print(f"[6] 闭环={ok}  整圈规划 ok={res['ok']} 段数={len(res['segments'])} "
      f"断点={res['broken']}")
assert ok and res["ok"]
rm3 = to_route_map(r3)
print(f"[7] 适配层站桩顺序: {[s.platform for s in rm3.stations]}")
assert [s.platform for s in rm3.stations] == r3.patrol

# ---------- 远距两平台（正常应能自动串联）----------
far = sorted(plats, key=lambda p: p.cx0)
a, b = far[0], far[-1]
r4 = NewRoute(topo, MID)
r4.lit_add(a.id)
r4.lit_add(b.id)
res4 = RoutePlanner(r4).plan_patrol(r4.patrol, True)
print(f"[8] 远距两平台 p{a.id} 与 p{b.id}: links={len(r4.links)} "
      f"unreach={r4.unreachable} 整圈 ok={res4['ok']}")

# ---------- 不可达场景：把拓扑邻接清空（模拟孤立平台）----------
r6 = NewRoute(topo, MID)
_orig = r6._topo_edges
r6._topo_edges = lambda: {}          # 没有任何拓扑邻接
r6.lit_add(plats[0].id)
r6.lit_add(plats[1].id)
print(f"[8b] 拓扑清空后: unreach={r6.unreachable} links={len(r6.links)}")
assert r6.unreachable, "应记录不可达对"
r6._topo_edges = _orig

# ---------- 清空点亮 ----------
r5 = NewRoute.from_dict(topo, json.loads(json.dumps(r3.to_dict())))
r5.lit_clear()
print(f"[9] 清空点亮后: lit={r5.lit_platforms} platforms={r5.platforms} "
      f"links={len(r5.links)} unreach={r5.unreachable}")
assert r5.lit_platforms == [] and r5.platforms == [] and not r5.links

# ---------- UI：点击点亮 / 渲染图元 / 体检 / 清空按钮 ----------
import queue                                          # noqa: E402
from ui.app import KingsmanUI                         # noqa: E402
from ui_smoke import _grab_tab                        # noqa: E402

app = KingsmanUI(queue.Queue())
app.root.geometry("1400x900")
app.root.update()
app._nav_go(3)
for _ in range(10):
    app.root.update()
    app.root.update_idletasks()

route = app._nm["route"]
route.lit_clear()
app._nm_draw()
app.v_nm_tool.set("平台")
ox, oy, sc = app._nm_origin()

def click(plat):
    ev = type("E", (), {"x": int(ox + (plat.cx0 + plat.cx1) / 2 * sc),
                        "y": int(oy + plat.cy * sc), "delta": 0, "state": 0})()
    app._nm_click(ev)

click(plats[0])
print(f"[10] UI 点亮 1 个: lit={route.lit_platforms} patrol={route.patrol} "
      f"站桩(适配)={[(s.platform, s.x) for s in to_route_map(route).stations]}")
assert route.lit_platforms == [str(plats[0].id)]

click(plats[1]); click(plats[2])
app._nm_draw()
gold = [i for i in app.nm_cv.find_all()
        if app.nm_cv.type(i) == "rectangle"
        and app.nm_cv.itemcget(i, "outline") == "#fbbf24"]
badges = [app.nm_cv.itemcget(i, "text") for i in app.nm_cv.find_all()
          if app.nm_cv.type(i) == "text"
          and app.nm_cv.itemcget(i, "fill") == "#111"]
nums = [t for t in badges if t in ("1", "2", "3")]
preview = len(app.nm_cv.find_withtag("nm_lit_preview"))
print(f"[11] 画布: 金色描边 {len(gold)} 条 / 序号角标 {nums[:3]} / 虚线预览 {preview} 段")
assert gold and nums[:3] == ["1", "2", "3"] and preview >= 2

fs = app._nm_audit()
lit_lines = [f for f in fs if "点亮" in f["text"] or "不可达" in f["text"]]
assert any("点亮" in f["text"] for f in fs)
print(f"[12] 体检点亮条目: {[f['level'] + ':' + f['text'][:40] for f in lit_lines]}")

# 清空点亮按钮
app._nm_lit_clear()
print(f"[13] 清空点亮按钮: lit={route.lit_platforms} platforms={route.platforms}")
assert route.lit_platforms == []

app.root.update()
out = os.path.join(ROOT, "logs", "p_lit_mode.png")
print("[14] 截图:", "OK" if _grab_tab(app, 0, out) else "FAIL")
app.root.destroy()
print("[15] 点亮平台模式自检 PASS")