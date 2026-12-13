# -*- coding: utf-8 -*-
"""P0-1 自检：NewRoute -> RouteMap 适配 + 旧 find_route 能规划 + Navigator 可装配

用法: python tools/test_newmap_adapter.py
不碰采集卡/注入/挂机，不落盘用户路线（内存构造 NewRoute）。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")

from newmap.mapdata import MapData                    # noqa: E402
from newmap.topology import Topology                  # noqa: E402
from newmap.route import NewRoute                     # noqa: E402
from newmap.adapter import to_route_map               # noqa: E402
from route.pathfind import find_route                 # noqa: E402

MAP_ID = "101040000"


def main() -> int:
    md = MapData(MAP_ID)
    topo = Topology(md)
    print(f"[1] 官方图 {MAP_ID}: 平台 {len(topo.platforms)} 绳索 {len(topo.ropes)} "
          f"传送门 {len(topo.portals)} canvas {md.canvas_w}x{md.canvas_h}")

    # ---- 构造一份"像手绘"的路线：挑几个平台 + 两条连接 + 一条绳索 + 3 点巡逻 ----
    cands = [p for p in topo.platforms if p.length >= 6.0]
    a, b, c = cands[0].id, cands[1].id, cands[2].id
    nr = NewRoute(topo, MAP_ID)
    for pid in (a, b, c):
        nr.add_platform(pid)
    xa = (topo.plat(a).cx0 + topo.plat(a).cx1) / 2
    xb = (topo.plat(b).cx0 + topo.plat(b).cx1) / 2
    xc = (topo.plat(c).cx0 + topo.plat(c).cx1) / 2
    nr.add_link("walk", a, xa, b, xb)
    nr.add_link("jump", b, xb, c, xc)
    rope = next((r for r in topo.ropes if r.up is not None and r.down is not None), None)
    if rope is not None:
        nr.add_rope(rope.id)
        for pid in (rope.up, rope.down):
            if pid not in nr.platforms:
                nr.add_platform(pid)
    nr.patrol = [a, b, c]
    print(f"[2] NewRoute: 平台 {nr.platforms} 连接 {len(nr.links)} "
          f"绳索 {nr.ropes} 巡逻 {nr.patrol}")

    # ---- 序列化往返（等价于保存/载入） ----
    rt2 = NewRoute.from_dict(topo, nr.to_dict())
    assert rt2.to_dict() == nr.to_dict(), "NewRoute 序列化往返不一致"
    print("[3] NewRoute 序列化往返 OK")

    # ---- 适配层 ----
    rm = to_route_map(nr, snap=10, walk_tol=14, name="adapter-test", log=print)
    assert rm.coord_size == (md.canvas_w, md.canvas_h), rm.coord_size
    print(f"[4] RouteMap: 平台 {len(rm.platforms)} 连接 {len(rm.links)} "
          f"绳索 {len(rm.ladders)} 站桩 {len(rm.stations)} coord={rm.coord_size} "
          f"auto_reverse={rm.params.get('auto_reverse')}")

    # 平台坐标一致性
    for pid in nr.platforms:
        p_src, p_dst = topo.plat(pid), rm.platform(pid)
        assert p_dst is not None, f"平台 {pid} 丢失"
        assert p_dst.x0 == int(round(p_src.cx0)) and p_dst.x1 == int(round(p_src.cx1)) \
            and p_dst.y == int(round(p_src.cy)), f"平台 {pid} 坐标不一致"
    print("[5] 平台坐标一一对应 OK")

    # 巡逻顺序一致性
    assert [s.platform for s in rm.stations] == list(nr.patrol), \
        ([s.platform for s in rm.stations], nr.patrol)
    print(f"[6] 站桩顺序 = 巡逻顺序 OK: {[s.platform for s in rm.stations]}")

    # ---- 旧规划能在这张 RouteMap 上出路径 ----
    x0 = (rm.platform(rm.stations[0].platform).x0
          + rm.platform(rm.stations[0].platform).x1) / 2
    x1 = (rm.platform(rm.stations[1].platform).x0
          + rm.platform(rm.stations[1].platform).x1) / 2
    res = find_route(rm, rm.stations[0].platform, x0,
                     rm.stations[1].platform, x1)
    assert res and res.get("steps"), "find_route 在新 RouteMap 上规划失败"
    print(f"[7] find_route OK: cost={res['cost']:.1f} steps={len(res['steps'])}")
    for st in res["steps"]:
        print("      ", dict(st))

    # ---- Navigator 能否装配（干跑，不注入）----
    from nav.executor import Navigator

    class _Prim:
        def __getattr__(self, _n):
            return lambda *a, **k: True

    class _Rt(dict):
        def get(self, k, d=None):
            return dict.get(self, k, d)

    nav = Navigator(rm, _Rt({"burst_ms": 100, "air_ms": 260, "tol_px": 10}),
                    _Prim(), dot_src=None, can_move=None)
    print(f"[8] Navigator 装配 OK: 目标数 {len(getattr(nav, '_goals', []))} "
          f"状态 {nav.state}")
    # ---- FarmLoop 加载分支（影子对象，不启挂机）----
    from farm.loop import FarmLoop
    from newmap.route import NewRoute as _NR

    tmp_name = "__selftest_p01__"
    tmp_route = _NR(topo, MAP_ID)
    for pid in (a, b, c):
        tmp_route.add_platform(pid)
    tmp_route.add_link("walk", a, xa, b, xb)
    tmp_route.add_link("jump", b, xb, c, xc)
    tmp_route.patrol = [a, b, c]
    saved = tmp_route.save(tmp_name)

    class _Prim2:
        def __getattr__(self, _n):
            return lambda *arg, **kw: True

    class _Shim:
        _world_map_id = MAP_ID
        _world_dir = "data/world"
        _single_src = False
        use_route_minimap_rect = True
        ppoint = None
        mapgate = None
        prim = _Prim2()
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
    rt_cfg = {"source": "newmap", "newmap_file": tmp_name,
              "snap_dist": 10, "walk_tol": 14, "burst_ms": 100,
              "air_ms": 260, "tol_px": 10}
    ok = FarmLoop._load_newmap_route(shim, rt_cfg)
    assert ok is True, "FarmLoop 未加载新路线"
    assert shim.route_map is not None and shim.route_map.platforms, "route_map 未装配"
    assert shim.nav is not None, "Navigator 未装配"
    assert shim._single_src is True, "未切到单源坐标"
    print(f"[10] FarmLoop 加载分支 OK: 平台 {len(shim.route_map.platforms)} "
          f"连接 {len(shim.route_map.links)} 站桩 {len(shim.route_map.stations)} "
          f"nav.state={shim.nav.state}")

    # 清理临时路线文件
    try:
        os.remove(saved)
        print(f"[11] 临时文件已清理: {os.path.basename(saved)}")
    except OSError as e:                                # noqa: BLE001
        print(f"[11] 临时文件清理失败: {e!r}")

    print("[12] P0-1 自检 PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())