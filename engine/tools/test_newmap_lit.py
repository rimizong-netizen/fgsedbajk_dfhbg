# -*- coding: utf-8 -*-
"""自检：点亮平台 -> 自动并入巡逻；单平台可挂机（adapter/Navigator/FarmLoop）；
多平台点亮也能直接跑（巡逻=点亮顺序）"""
import json
import os
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
sys.path.insert(0, ROOT)

# 隔离路线目录：UI 会把真实 routes_new/101040000.json（含 lit_platforms）读进来，
# 点击会变成“熄灭”或把自检路线写回用户文件。
import atexit                                                   # noqa: E402
import shutil                                                   # noqa: E402
import tempfile                                                 # noqa: E402

_TEST_ROOT = tempfile.mkdtemp(prefix="kingsman_lit_test_")
_TEST_ROUTES = os.path.join(_TEST_ROOT, "config", "routes_new")
os.makedirs(_TEST_ROUTES, exist_ok=True)
atexit.register(shutil.rmtree, _TEST_ROOT, True)

from newmap.mapdata import MapData                      # noqa: E402
from newmap.topology import Topology                    # noqa: E402
from newmap.route import NewRoute                       # noqa: E402
from newmap.adapter import to_route_map                 # noqa: E402

NewRoute.dir_path = staticmethod(lambda: _TEST_ROUTES)

MID = "101040000"
topo = Topology(MapData(MID))
plats = [p for p in topo.platforms if p.length >= 6]
p0 = plats[0]

# ---------- 1. 单平台 ----------
r = NewRoute(topo, MID)
print(f"[1] 新路线 patrol_auto={r.patrol_auto} patrol={r.patrol}")
assert r.patrol_auto is True and r.patrol == []

on = r.toggle_platform(p0.id)
print(f"[2] 点亮 p{p0.id}: on={on} platforms={r.platforms} patrol={r.patrol}")
assert on and r.platforms == [p0.id] and r.patrol == [p0.id]

rm = to_route_map(r, log=print)
print(f"[3] 转 RouteMap: 平台 {len(rm.platforms)} 站桩 {[(s.platform, s.x) for s in rm.stations]}")
assert len(rm.stations) == 1 and rm.stations[0].platform == p0.id

# 单平台不需要闭环（体检/闭环判定不应报错）
ok, nodes = r.closed_loop()
print(f"[4] 闭环判定(单平台): ok={ok}（False 正常，不应影响挂机）")

# round-trip
r2 = NewRoute.from_dict(topo, json.loads(json.dumps(r.to_dict())))
print(f"[5] 序列化往返: patrol_auto={r2.patrol_auto} patrol={r2.patrol}")
assert r2.patrol_auto is True and r2.patrol == [p0.id]

# ---------- 2. 再点亮几个 -> 自动并入巡逻 ----------
for pid in (plats[1].id, plats[2].id):
    r.toggle_platform(pid)
print(f"[6] 点亮 3 个: platforms={r.platforms} patrol={r.patrol}")
assert r.patrol == [plats[0].id, plats[1].id, plats[2].id] and len(r.patrol) == 3
assert set(r.patrol) <= set(r.platforms)      # 自动串联会额外引入中间平台
rm3 = to_route_map(r, log=print)
print(f"[7] 3 平台 -> 站桩 {[s.platform for s in rm3.stations]}")
assert [s.platform for s in rm3.stations] == r.patrol

# ---------- 3. 熄灭一个 ----------
off = r.toggle_platform(plats[1].id)
print(f"[8] 熄灭 p{plats[1].id}: on={off} platforms={r.platforms} patrol={r.patrol}")
assert off is False and plats[1].id not in r.platforms and plats[1].id not in r.patrol

# ---------- 4. 手动巡逻关闭自动 ----------
r.set_patrol_manual([p0.id])
print(f"[9] 手排后: patrol_auto={r.patrol_auto} patrol={r.patrol}")
assert r.patrol_auto is False and r.patrol == [p0.id]
_new = next(p for p in plats if p.id not in r.platforms)
r.toggle_platform(_new.id)         # 自动关闭后不再自动入巡逻
print(f"[10] 自动关闭后再点亮 p{_new.id}: patrol={r.patrol} platforms={r.platforms}")
assert _new.id in r.platforms and _new.id not in r.patrol

# ---------- 5. FarmLoop 单平台能装配 ----------
from farm.loop import FarmLoop                           # noqa: E402

r_single = NewRoute(topo, MID)
r_single.toggle_platform(p0.id)
saved = r_single.save("__p_lit_single__")

class _Prim:
    def __getattr__(self, _n):
        return lambda *a, **k: True

class _Shim:
    _world_map_id = MID
    _world_dir = "data/world"
    _single_src = False
    use_route_minimap_rect = True
    ppoint = None
    mapgate = None
    prim = _Prim()
    nav = None
    route_map = None
    route_base = None
    _mm_pad = 0
    def _fresh_route_dot(self):
        return None, None
    def _nav_can_move(self, now=None):
        return True
    def _set_facing(self, _d):
        return None
    def apply_route_combat_params(self, _rt, _rm):
        return None

sh = _Shim()
okload = FarmLoop._load_newmap_route(sh, {"source": "newmap", "newmap_file": "__p_lit_single__",
                                          "snap_dist": 10, "walk_tol": 14})
print(f"[11] FarmLoop 单平台加载: {okload} 站桩="
      f"{[s.platform for s in (sh.route_map.stations if sh.route_map else [])]} "
      f"nav={'有' if sh.nav else '无'}")
assert okload and sh.route_map and len(sh.route_map.stations) == 1 and sh.nav is not None

os.remove(saved)

# ---------- 6. UI：工具列表 + 点击点亮 ----------
import queue                                              # noqa: E402
from ui.app import KingsmanUI                             # noqa: E402
import ui.newmap_page as _np                              # noqa: E402

print(f"[12] TOOLS 含「平台」: {'平台' in _np.TOOLS}  {_np.TOOLS}")
assert "平台" in _np.TOOLS

app = KingsmanUI(queue.Queue())
app.root.geometry("1400x900")
app.root.update()
app._nav_go(3)
for _ in range(8):
    app.root.update(); app.root.update_idletasks()
route = app._nm["route"]
route.platforms.clear(); route.links.clear(); route.ropes.clear()
route.patrol.clear(); route.stations.clear(); route.patrol_auto = True
app._nm_draw()

app.v_nm_tool.set("平台")
ox, oy, sc = app._nm_origin()
target = plats[0]
ev = type("E", (), {"x": int(ox + (target.cx0 + target.cx1) / 2 * sc),
                    "y": int(oy + target.cy * sc), "delta": 0, "state": 0})()
app._nm_click(ev)
print(f"[13] UI 点击点亮: platforms={route.platforms} patrol={route.patrol} "
      f"闭环标签={app.lbl_nm_loop.cget('text')}")
assert route.platforms == [target.id] and route.patrol == [target.id]

app._nm_click(ev)   # 再点 = 熄灭
print(f"[14] 再点熄灭: platforms={route.platforms} patrol={route.patrol}")
assert route.platforms == [] and route.patrol == []
app.root.destroy()

print("[15] 点亮平台自检 PASS")
