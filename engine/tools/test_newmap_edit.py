# -*- coding: utf-8 -*-
"""P1-4 自检：后端删改 + 前端拾取/删除/微调（dry，不启挂机；临时路线用完即删）"""
import os
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from newmap.mapdata import MapData                       # noqa: E402
from newmap.topology import Topology                     # noqa: E402
from newmap.route import NewRoute                        # noqa: E402
from newmap.adapter import to_route_map                  # noqa: E402

MID = "101040000"
md = MapData(MID)
topo = Topology(md)
plats = [p for p in topo.platforms if p.length >= 6][:5]

# ================= 后端 =================
r = NewRoute(topo, MID)
for p in plats:
    r.add_platform(p.id)
a, b, c = plats[0].id, plats[1].id, plats[2].id
lk1 = r.add_link("walk", a, plats[0].cx0 + 3, b, plats[1].cx0 + 3)
lk2 = r.add_link("jump", b, plats[1].cx1 - 3, c, plats[2].cx0 + 3)
rope = next(x for x in topo.ropes if x.up is not None and x.down is not None)
r.add_rope(rope.id)
for pid in (rope.up, rope.down):
    r.add_platform(pid)
r.patrol = [a, b, c, rope.down]
print(f"[1] 初始: 平台 {len(r.platforms)} 连接 {len(r.links)} 绳索 {len(r.ropes)} 巡逻 {r.patrol}")

# update_link：夹紧 + 改类型
u = r.update_link(lk1["id"], ax=9999, bx=-9999, kind="jump")
pa, pb = topo.plat(a), topo.plat(b)
print(f"[2] update_link → kind={u['kind']} ax={u['ax']}(上限 {pa.cx1}) "
      f"bx={u['bx']}(下限 {pb.cx0})")
assert u["kind"] == "jump" and u["ax"] == round(float(pa.cx1), 1) and u["bx"] == round(float(pb.cx0), 1)
try:
    r.update_link(999, ax=1)
    print("[3] 不存在的连接应抛 KeyError（未抛）")
except KeyError:
    print("[3] 不存在的连接 → KeyError OK")
try:
    r.update_link(lk1["id"], kind="fly")
    print("[4] 非法类型应抛 ValueError（未抛）")
except ValueError:
    print("[4] 非法类型 → ValueError OK")

# del_rope
print("[5] del_rope:", r.del_rope(rope.id), "| 再删:", r.del_rope(rope.id),
      "| 剩余绳索:", len(r.ropes))

# del_platform(cascade=True)
n_links, n_pat = len(r.links), len(r.patrol)
print("[6] del_platform p{}:".format(b), r.del_platform(b),
      f"| 连接 {n_links}→{len(r.links)}  巡逻 {n_pat}→{r.patrol}")
assert all(int(x["a"]) != b and int(x["b"]) != b for x in r.links)
assert b not in r.patrol

# 适配层仍然可用
rm = to_route_map(r, log=print)
print("[7] 适配层: 平台", len(rm.platforms), "连接", len(rm.links), "站桩", [s.platform for s in rm.stations])

# ================= 前端 =================
import queue                                             # noqa: E402
from ui.app import KingsmanUI                            # noqa: E402
from ui_smoke import _grab_tab                           # noqa: E402

app = KingsmanUI(queue.Queue())
app.root.geometry("1400x900")
app.root.update()
app._nav_go(3)
for _ in range(8):
    app.root.update()
    app.root.update_idletasks()

route = app._nm["route"]
route.platforms.clear()
route.links.clear()
route.ropes.clear()
route.patrol.clear()
for p in plats:
    route.add_platform(p.id)
p0, p1, p2 = plats[0], plats[1], plats[2]
l1 = route.add_link("walk", p0.id, p0.cx0 + 3, p1.id, p1.cx0 + 3)
l2 = route.add_link("jump", p1.id, p1.cx1 - 3, p2.id, p2.cx0 + 3)
r2 = route.add_rope(rope.id)
app._nm["saved_snap"] = route.to_dict()
app._nm_draw()

# 拾取：连接中点
mx = (float(l1["ax"]) + float(l1["bx"])) / 2
my = (p0.cy + p1.cy) / 2
pick = app._nm_pick(mx, my)
print("[8] 点击连接中点 → 拾取:", pick)
assert pick == ("link", int(l1["id"])), pick

# 拾取：绳索
if r2 is not None:
    rr = next(x for x in topo.ropes if x.id == r2)
    pick2 = app._nm_pick(rr.cx, (rr.cy_top + rr.cy_bot) / 2)
    print("[9] 点击绳索中段 → 拾取:", pick2)
    assert pick2 == ("rope", int(r2)), pick2

# 拾取：平台（沿平台但避开连接线）
pick3 = app._nm_pick(p2.cx1 - 2, p2.cy)
print("[10] 点击平台 → 拾取:", pick3)

# 选中 + 高亮 + Delete 删除
app._nm_set_sel(("link", int(l1["id"])))
print("[11] 微调行文案:", app.lbl_nm_fix.cget("text"),
      "| ax 输入框:", app.v_nm_ax.get(), "| kind:", app.v_nm_lk_kind.get())
n_before = len(route.links)
app._nm_key_delete()
print("[12] Delete 删除: 连接", n_before, "→", len(route.links), "| 闭环:",
      app.lbl_nm_loop.cget("text"))
assert len(route.links) == n_before - 1

# 撤销恢复
app._nm_undo()
print("[13] 撤销后连接数:", len(app._nm["route"].links))
assert len(app._nm["route"].links) == n_before

# 重新选中并微调
app._nm_set_sel(("link", int(l1["id"])))
app.v_nm_ax.set(str(float(p0.cx0) + 1.0))
app.v_nm_lk_kind.set("drop")
app._nm_apply_link_fix()
lk_now = next(x for x in app._nm["route"].links if int(x["id"]) == int(l1["id"]))
print("[14] 微调后:", lk_now["kind"], lk_now["ax"])
assert lk_now["kind"] == "drop"

# 保存 → JSON 内容核对
import json                                              # noqa: E402
path = app._nm["route"].save_profile("p14test")
data = json.load(open(path, encoding="utf-8"))
saved = next(x for x in data["links"] if int(x["id"]) == int(l1["id"]))
print("[15] 保存 JSON:", os.path.basename(path), "| 该连接:", saved)
assert saved["kind"] == "drop"

out = os.path.join(ROOT, "logs", "p14_edit.png")
print("[16] 截图:", "OK" if _grab_tab(app, 0, out) else "FAIL")

os.remove(path)
print("[17] 清理临时方案:", not os.path.exists(path))
app.root.destroy()
print("[18] P1-4 自检 PASS")