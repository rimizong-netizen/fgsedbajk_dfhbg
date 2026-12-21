# -*- coding: utf-8 -*-
"""新路线地图身份一致性自检（不碰采集卡）

回归 2026-12-21 实机问题：
  - route.source=newmap / world.map_id=101030103 时，route.file 与 mob.map 仍是旧图名
    “勇士部落东部入口”，按图选怪加载错图模板（识别不到怪）
  - world/mapdata.load_map 只认 data/world，101030103 的官方几何加载失败 -> 视口/pad
    失效，黄点坐标偏 6px（不在平台上）
"""
import os
import sys
import tempfile
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ.setdefault("KINGSMAN_MAP_DATA", r"C:\mxd-map-full")

ok = []


def chk(cond, msg):
    print(("  [OK] " if cond else "  [!!] ") + msg)
    ok.append(bool(cond))


print("=== 1) 官方名/代号互查 ===")
from vision.mapmobs import map_name_by_id, map_id_for_name      # noqa: E402
chk(map_name_by_id("101030103") == "遗迹发掘地Ⅲ",
    f"map_name_by_id(101030103) = {map_name_by_id('101030103')!r}")
chk(map_id_for_name("遗迹发掘地Ⅲ") == "101030103",
    f"map_id_for_name(遗迹发掘地Ⅲ) = {map_id_for_name('遗迹发掘地Ⅲ')!r}")

print("=== 2) newmap 配置归一：route.file / mob.map 跟随 world.map_id ===")
from farm.runner import load_config                              # noqa: E402
from vision import moblib                                       # noqa: E402
tmp = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False,
                                  encoding="utf-8")
tmp.write(
    "route:\n"
    "  source: newmap\n"
    "  newmap_file: '101030103'\n"
    "  file: 勇士部落东部入口\n"
    "mob:\n"
    "  map: 勇士部落东部入口\n"
    "world:\n"
    "  map_id: '101030103'\n"
    "  data_dir: data/world\n")
tmp.close()
try:
    cfg = load_config(tmp.name)
    chk(cfg["route"]["file"] == "遗迹发掘地Ⅲ", f"route.file -> {cfg['route']['file']}")
    chk(cfg["mob"]["map"] == "遗迹发掘地Ⅲ", f"mob.map -> {cfg['mob']['map']}")
    chk(moblib.resolve_map_key(cfg) == "遗迹发掘地Ⅲ",
        f"resolve_map_key -> {moblib.resolve_map_key(cfg)}")
finally:
    os.unlink(tmp.name)

print("=== 3) world 官方几何回退到完整数据集 ===")
from world import mapdata as wm                                 # noqa: E402
omap = wm.load_map("data/world", "101030103")
chk(omap is not None and omap.calibratable,
    f"load_map(data/world,101030103) = {'OK' if omap is not None else 'None'}")
chk(omap is not None and (omap.canvas_w, omap.canvas_h) == (115, 92),
    f"canvas = {None if omap is None else (omap.canvas_w, omap.canvas_h)}")

print("=== 4) pad 生效：黄点裁剪坐标减 pad 后落回平台 ===")
from newmap.mapdata import MapData                              # noqa: E402
from newmap.topology import Topology                            # noqa: E402
from newmap.route import NewRoute                               # noqa: E402
from newmap.adapter import to_route_map                         # noqa: E402
from farm.loop import FarmLoop                                  # noqa: E402

rm = to_route_map(NewRoute.load(Topology(MapData("101030103")), "101030103"))
rm.minimap_rect = (6, 72, 115, 92)
h = SimpleNamespace(
    route_map=rm, _world_omap=omap, _mm_pad=6, _world_pad=None,
    _world_pad_locked=False, _world_geom_t=0.0, _world_view=None,
    _world_view_matched=False, _world_locate_retry=lambda: {},
    _world_chain_sig=None, _world_scale=(1.0, 1.0))
h._world_geom = lambda: FarmLoop._world_geom(h)
h._world_pad_from_view = lambda: FarmLoop._world_pad_from_view(h)
h._world_route_from_crop = lambda px, py: FarmLoop._world_route_from_crop(h, px, py)
h._world_route_of = lambda cx, cy: FarmLoop._world_route_of(h, cx, cy)
chk(h._world_geom(), "_world_geom 返回 True")
chk(tuple(h._world_pad) == (6, 6), f"pad = {h._world_pad}（应为 (6, 6)）")
rx, ry = h._world_route_from_crop(44, 76)
p0 = next(p for p in rm.platforms if p.id == 0)
chk(abs(rx - 38.0) < 1e-6 and abs(ry - 70.0) < 1e-6,
    f"crop(44,76) -> route({rx:.1f},{ry:.1f})，p0 y={p0.y}")
chk(abs(ry - p0.y) <= 1.0 and p0.x0 <= rx <= p0.x1,
    f"减 pad 后黄点落在平台 p0 上（Δy={ry - p0.y:+.1f}）")

print(f"\nMAP IDENTITY TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)
