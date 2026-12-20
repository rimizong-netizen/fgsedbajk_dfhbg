# -*- coding: utf-8 -*-
"""P0-3 自检：多方案命名/列表/互不覆盖/旧格式兼容/FarmLoop 按方案加载（全程 dry，临时文件用完即删）"""
import json
import os
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
sys.path.insert(0, ROOT)

# 隔离路线目录：这个自检会写/删 default 方案（<map_id>.json），
# 不隔离就会把用户的真实路线删掉。
import atexit                                                   # noqa: E402
import shutil                                                   # noqa: E402
import tempfile                                                 # noqa: E402

_TEST_ROOT = tempfile.mkdtemp(prefix="kingsman_profiles_test_")
_TEST_ROUTES = os.path.join(_TEST_ROOT, "config", "routes_new")
os.makedirs(_TEST_ROUTES, exist_ok=True)
atexit.register(shutil.rmtree, _TEST_ROOT, True)

from newmap.mapdata import MapData                      # noqa: E402
from newmap.topology import Topology                    # noqa: E402
from newmap.route import NewRoute                       # noqa: E402
from newmap.adapter import to_route_map                 # noqa: E402

NewRoute.dir_path = staticmethod(lambda: _TEST_ROUTES)

MID = "101040000"
md = MapData(MID)
topo = Topology(md)
plats = [p for p in topo.platforms if p.length >= 6][:4]

# ---------- 1. 命名规则 ----------
assert NewRoute.profile_filename(MID, "") == MID
assert NewRoute.profile_filename(MID, "default") == MID
assert NewRoute.profile_filename(MID, "默认") == MID
assert NewRoute.profile_filename(MID, "全图刷怪") == f"{MID}__全图刷怪"
evil = NewRoute.profile_filename(MID, "../../etc/passwd")
print("[1] 命名：", NewRoute.profile_filename(MID, "全图刷怪"), "| 非法名处理后:", evil)
assert "/" not in evil and ".." not in evil

# ---------- 2. 造两套方案 + 旧式默认方案 ----------
def mk(patrol, kinds):
    r = NewRoute(topo, MID)
    for p in plats:
        r.add_platform(p.id)
    for i, k in enumerate(kinds):
        a, b = plats[i % len(plats)], plats[(i + 1) % len(plats)]
        r.add_link(k, a.id, a.cx0 + 2, b.id, b.cx0 + 2)
    r.patrol = list(patrol)
    return r

rA = mk([plats[0].id, plats[1].id], ["walk"])
rB = mk([plats[2].id, plats[3].id, plats[0].id], ["walk", "jump"])
rD = mk([plats[0].id], ["walk", "walk"])

pA = rA.save_profile("全图刷怪")
pB = rB.save_profile("定点挂机")
pD = rD.save_profile("default")
print("[2] 已保存 3 份:", [os.path.basename(x) for x in (pA, pB, pD)])
assert os.path.basename(pD) == f"{MID}.json", os.path.basename(pD)

profs = NewRoute.list_profiles(MID)
print("[3] list_profiles =", profs)
assert profs[0] == "default" and set(profs) >= {"default", "全图刷怪", "定点挂机"}

# ---------- 3. 各方案互不覆盖 ----------
a2 = NewRoute.load_profile(topo, MID, "全图刷怪")
b2 = NewRoute.load_profile(topo, MID, "定点挂机")
d2 = NewRoute.load_profile(topo, MID, "default")
print("[4] A: patrol", a2.patrol, "links", [x["kind"] for x in a2.links],
      "| B: patrol", b2.patrol, "links", [x["kind"] for x in b2.links],
      "| default: patrol", d2.patrol, "links", [x["kind"] for x in d2.links])
assert a2.patrol != b2.patrol and a2.patrol == rA.patrol and b2.patrol == rB.patrol
assert [x["kind"] for x in a2.links] != [x["kind"] for x in b2.links]
assert a2.profile == "全图刷怪" and d2.profile == "default"

# ---------- 4. 旧格式 <map_id>.json 兼容 ----------
with open(pD, encoding="utf-8") as f:
    raw = json.load(f)
assert "profile" in raw, "to_dict 应记录 profile"
print("[5] 旧格式兼容：", os.path.basename(pD), "platforms", len(raw["platforms"]),
      "links", len(raw["links"]), "profile", raw.get("profile"))

# ---------- 5. 转换仍可用 ----------
rm = to_route_map(b2, name="B", log=print)
print("[6] B 转 RouteMap: 平台", len(rm.platforms), "连接", len(rm.links),
      "站桩", [s.platform for s in rm.stations])

# ---------- 6. FarmLoop 按方案加载 ----------
from farm.loop import FarmLoop                          # noqa: E402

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

shim = _Shim()
ok = FarmLoop._load_newmap_route(shim, {"source": "newmap", "newmap_profile": "定点挂机",
                                        "snap_dist": 10, "walk_tol": 14,
                                        "burst_ms": 100, "air_ms": 260, "tol_px": 10})
print("[7] FarmLoop 按方案加载:", ok, "站桩 =",
      [s.platform for s in (shim.route_map.stations if shim.route_map else [])],
      "| 期望", rB.patrol)
assert ok and [s.platform for s in shim.route_map.stations] == rB.patrol

# 缺失方案 -> 回退默认
shim2 = _Shim()
ok2 = FarmLoop._load_newmap_route(shim2, {"source": "newmap", "newmap_profile": "不存在的方案",
                                          "snap_dist": 10, "walk_tol": 14})
print("[8] 缺失方案回退默认:", ok2, "站桩 =",
      [s.platform for s in (shim2.route_map.stations if shim2.route_map else [])])
assert ok2 and [s.platform for s in shim2.route_map.stations] == rD.patrol

# ---------- 7. 删除 + 防穿越 ----------
print("[9] 删除方案 全图刷怪:", NewRoute.delete_profile(MID, "全图刷怪"),
      "| 再删:", NewRoute.delete_profile(MID, "全图刷怪"))
_evil = NewRoute.profile_filename(MID, "../../evil")
_root = os.path.realpath(NewRoute.dir_path())
_target = os.path.realpath(os.path.join(_root, f"{_evil}.json"))
print("[10] 防穿越:", os.path.basename(_evil), "→ 仍在目录内 =",
      os.path.dirname(_target) == _root)
assert os.path.dirname(_target) == _root

# ---------- 8. 清理 ----------
for prof in ("定点挂机", "default"):
    NewRoute.delete_profile(MID, prof)
print("[11] 清理后剩余方案:", NewRoute.list_profiles(MID))
print("[12] P0-3 自检 PASS")
