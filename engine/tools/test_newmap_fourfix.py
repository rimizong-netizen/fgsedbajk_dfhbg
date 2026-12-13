# -*- coding: utf-8 -*-
"""4 项修复的验收自检"""
import json
import os
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from newmap.mapdata import MapData                  # noqa: E402
from newmap.topology import Topology                # noqa: E402
from newmap.route import NewRoute                   # noqa: E402
from newmap.plan import RoutePlanner                # noqa: E402

MID = "101040000"
topo = Topology(MapData(MID))
plats = [p for p in topo.platforms if p.length >= 6]

# ---------- ① 不可达时不补假边 ----------
r = NewRoute(topo, MID)
r.lit_add(plats[0].id)
_orig = r._topo_edges
r._topo_edges = lambda: {}                            # 模拟拓扑串不通
r.lit_add(plats[1].id)
n_links = len(r.links)
print(f"[1] 拓扑不通时: unreachable={r.unreachable} 新增边={n_links}（应为 0 条假边）")
assert r.unreachable and n_links == 0, (r.unreachable, n_links)
res = RoutePlanner(r).plan_patrol(r.patrol, True)
print(f"[2] 规划: ok={res['ok']} 断点={res['broken']}（应为断点，而不是假连通）")
assert (not res["ok"]) and res["broken"]
r._topo_edges = _orig

# 正常情况仍能自动串联
r2 = NewRoute(topo, MID)
for p in plats[:3]:
    r2.lit_add(p.id)
res2 = RoutePlanner(r2).plan_patrol(r2.patrol, True)
print(f"[3] 正常三平台: ok={res2['ok']} links={len(r2.links)} unreach={r2.unreachable}")
assert res2["ok"] and not r2.unreachable

# ---------- ④ update_link 支持 portal/teleport ----------
lk = r2.add_link("walk", plats[0].id, plats[0].cx0 + 3, plats[1].id, plats[1].cx0 + 3)
up = r2.update_link(lk["id"], kind="portal")
print(f"[4] update_link -> portal: {up['kind']}")
assert up["kind"] == "portal"
up2 = r2.update_link(lk["id"], kind="teleport")
print(f"[5] update_link -> teleport: {up2['kind']}")
assert up2["kind"] == "teleport"
try:
    r2.update_link(lk["id"], kind="fly")
    print("[6] 非法类型未抛异常（应抛）")
except ValueError:
    print("[6] 非法类型仍被拒: ValueError OK")

# ---------- ②③ UI ----------
import queue                                         # noqa: E402
from ui.app import KingsmanUI                        # noqa: E402

app = KingsmanUI(queue.Queue())
app.root.geometry("1400x900")
app.root.update()
app._nav_go(3)
for _ in range(10):
    app.root.update()
    app.root.update_idletasks()

print(f"[7] _nm['frame'] 为真实页面帧: {app._nm.get('frame') is not None}")
assert app._nm.get("frame") is not None
print(f"[8] _nm_visible(): {app._nm_visible()}（应为 True）")
assert app._nm_visible() is True

route = app._nm["route"]
route.lit_clear()
route.lit_add(plats[0].id)
app._nm_after_edit("单平台")
panel = app.nm_info.get("1.0", "end")
print(f"[9] 单平台(点亮1) 面板含单平台提示: {'单平台挂机' in panel}")
assert "单平台挂机" in panel

# 多平台时把过渡平台也放进 platforms，但 lit 只有 2 个 -> 不能误判单平台
route.lit_add(plats[1].id)
app._nm_after_edit("多平台")
panel2 = app.nm_info.get("1.0", "end")
print(f"[10] 多平台(lit=2, platforms={len(route.platforms)}) 面板仍含单平台字样: "
      f"{'单平台挂机' in panel2}（应为 False）")
assert "单平台挂机" not in panel2

fs = app._nm_audit()
lit_line = [f for f in fs if "点亮" in f["text"]][0]
print(f"[11] 体检点亮条目: {lit_line['level']} {lit_line['text'][:50]}")
assert "点亮 2 个平台" in lit_line["text"]

# ④ 下拉 values
vals = list(app.cb_nm_lk_kind.cget("values"))
print(f"[12] 微调类型下拉: {vals}")
assert vals == ["walk", "jump", "drop", "portal", "teleport"]

app.root.update()
from ui_smoke import _grab_tab                        # noqa: E402

out = os.path.join(ROOT, "logs", "p_four_fixes.png")
print("[13] 截图:", "OK" if _grab_tab(app, 0, out) else "FAIL")
app.root.destroy()
print("[14] 四项修复自检 PASS")