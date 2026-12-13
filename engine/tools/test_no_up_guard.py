# -*- coding: utf-8 -*-
"""防误按 ↑ 三项改造的自检：
 ① 爬梯参数收紧（默认 2.5 / 3.0 / 4.5，可从 farm.yaml 覆盖）
 ② 禁↑区：数据/透传/执行层拦截（climb + portal）+ UI 交互与渲染
 ③ 意外切图兜底：_tick_map_guard 触发后松键 + 冻结导航
"""
import json
import os
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import yaml                                            # noqa: E402
from newmap.mapdata import MapData                     # noqa: E402
from newmap.topology import Topology                   # noqa: E402
from newmap.route import NewRoute                      # noqa: E402
from newmap.adapter import to_route_map                # noqa: E402

# ---------------- ① 参数默认值 ----------------
import nav.executor as EX                              # noqa: E402
print(f"[1] 常量: ladder_trigger_px={EX._LADDER_TRIGGER_PX} "
      f"climb_jump_range={EX._CLIMB_JUMP_RANGE} climb_rise_px={EX._CLIMB_RISE_PX}")
assert EX._LADDER_TRIGGER_PX <= 3.0 and EX._CLIMB_JUMP_RANGE <= 3.5 and EX._CLIMB_RISE_PX >= 4.0
cfg = yaml.safe_load(open(os.path.join(ROOT, "config", "farm.yaml"), encoding="utf-8"))
r_cfg = cfg.get("route") or {}
print(f"[2] farm.yaml route: ladder_trigger_px={r_cfg.get('ladder_trigger_px')} "
      f"ladder_jump_range={r_cfg.get('ladder_jump_range')} "
      f"climb_rise_px={r_cfg.get('climb_rise_px')}")
assert r_cfg.get("ladder_trigger_px") == 2.5 and r_cfg.get("ladder_jump_range") == 3.0

# ---------------- ② 禁↑区 ----------------
topo = Topology(MapData("101040000"))
r = NewRoute(topo, "101040000")
r.lit_add(topo.platforms[0].id)
z = r.add_no_up_zone(120.0, 60.0)
print(f"[3] 加禁↑区: {z}  命中(120,60)={r.in_no_up_zone(120, 60) is not None} "
      f"不命中(200,60)={r.in_no_up_zone(200, 60) is None}")
assert r.in_no_up_zone(120, 60) and not r.in_no_up_zone(200, 60)
r2 = NewRoute.from_dict(topo, json.loads(json.dumps(r.to_dict())))
print(f"[4] 序列化往返: {r2.no_up_zones}")
assert r2.no_up_zones == r.no_up_zones
rm = to_route_map(r)
print(f"[5] 透传到 RouteMap.params: {rm.params.get('no_up_zones')}")
assert rm.params.get("no_up_zones") == r.no_up_zones

# 旧 JSON（无该字段）兼容
d = json.loads(json.dumps(r.to_dict()))
d.pop("no_up_zones")
r3 = NewRoute.from_dict(topo, d)
print(f"[6] 旧 JSON 缺字段 -> 默认空: {r3.no_up_zones}")
assert r3.no_up_zones == []

# 执行层拦截
class _Map:
    params = {"no_up_zones": r.no_up_zones}

class _Shim:
    map = _Map()

from nav.executor import Navigator                      # noqa: E402
print(f"[7] _zone_block_up(在区内)={Navigator._zone_block_up(_Shim(), (120, 60))} "
      f"(区外)={Navigator._zone_block_up(_Shim(), (200, 60))}")
assert Navigator._zone_block_up(_Shim(), (120.0, 60.0)) is True
assert Navigator._zone_block_up(_Shim(), (200.0, 60.0)) is False

from nav.actions.climb import _blocked_up               # noqa: E402
print(f"[8] climb._blocked_up(在区内)={_blocked_up(_Shim(), 120.0, 60.0)} "
      f"(区外)={_blocked_up(_Shim(), 200.0, 60.0)}")
assert _blocked_up(_Shim(), 120.0, 60.0) and not _blocked_up(_Shim(), 200.0, 60.0)

# ---------------- ③ 意外切图兜底 ----------------
from farm.loop import FarmLoop                          # noqa: E402


class _Prim:
    def __init__(self):
        self.released = 0
    def release_all(self):
        self.released += 1


class _PP:
    def __init__(self, wh):
        self.wh = wh
    def map_rect_info(self):
        return (6, 72, self.wh[0], self.wh[1], 6)


class _LoopShim:
    def __init__(self):
        self.st = {"map": 0.9, "wc": (100.0, 60.0)}
        self.prim = _Prim()
        self.ppoint = _PP((248, 100))
        self._map_guard_sig = (248, 100)
        self._map_guard_miss = 0
        self._dot_prev_y = 60.0
        self._nav_freeze_until = 0.0
        self._map_guard_log_t = 0.0
        self.nav = None


sh = _LoopShim()
hit1 = FarmLoop._tick_map_guard(sh, 100.0, None)
print(f"[9] 正常帧: hit={hit1} miss={sh._map_guard_miss}")
assert hit1 is False

# 小地图尺寸变了（换图）-> 连续 2 次触发
sh.ppoint = _PP((320, 140))
h1 = FarmLoop._tick_map_guard(sh, 101.0, None)
h2 = FarmLoop._tick_map_guard(sh, 101.1, None)
print(f"[10] 尺寸变化: 第1次={h1} 第2次={h2} 松键次数={sh.prim.released} "
      f"冻结到={sh._nav_freeze_until - 101.1:.1f}s")
assert h2 is True and sh.prim.released >= 1 and sh._nav_freeze_until > 101.1

# 黄点瞬移（同尺寸、置信度正常）
sh2 = _LoopShim()
sh2.st = {"map": 0.9, "wc": (100.0, 60.0)}
a = FarmLoop._tick_map_guard(sh2, 200.0, None)
sh2.st["wc"] = (100.0, 80.0)             # 纵向跳 20 canvas px
b = FarmLoop._tick_map_guard(sh2, 200.1, None)
c = FarmLoop._tick_map_guard(sh2, 200.2, None)
print(f"[11] 黄点瞬移: {a},{b},{c} 松键={sh2.prim.released} 冻结={sh2._nav_freeze_until > 200.2}")
assert (b or c) is True and sh2.prim.released >= 1

# ---------------- UI：工具/加区/渲染/清空 ----------------
import queue                                            # noqa: E402
from ui.app import KingsmanUI                           # noqa: E402
from ui_smoke import _grab_tab                          # noqa: E402

app = KingsmanUI(queue.Queue())
app.root.geometry("1400x900")
app.root.update()
app._nav_go(3)
for _ in range(10):
    app.root.update()
    app.root.update_idletasks()

route = app._nm["route"]
route.clear_no_up_zones()
app._nm_draw()
print(f"[12] 工具含「禁↑」: {'禁↑' in __import__('ui.newmap_page', fromlist=['TOOLS']).TOOLS}")

app.v_nm_tool.set("禁↑")
ox, oy, sc = app._nm_origin()
target = app._nm["topo"].platforms[5]
cx, cy = (target.cx0 + target.cx1) / 2, target.cy
ev = type("E", (), {"x": int(ox + cx * sc), "y": int(oy + cy * sc),
                    "delta": 0, "state": 0})()
app._nm_click(ev)
print(f"[13] 点击加区: {route.no_up_zones}")
assert len(route.no_up_zones) == 1
items = app.nm_cv.find_withtag("nm_no_up")
print(f"[14] 画布红框图元数: {len(items)}（应 >=2：框+图标）")
assert len(items) >= 2
app._nm_click(ev)      # 再点同一处 -> 删除
print(f"[15] 再点移除: {route.no_up_zones}")
assert route.no_up_zones == []

app._nm_no_up_clear()
print("[16] 清空按钮 OK")

app.root.update()
out = os.path.join(ROOT, "logs", "p_no_up.png")
print("[17] 截图:", "OK" if _grab_tab(app, 0, out) else "FAIL")
app.root.destroy()
print("[18] 防误按↑ 自检 PASS")