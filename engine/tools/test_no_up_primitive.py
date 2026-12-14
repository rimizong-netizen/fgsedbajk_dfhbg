# -*- coding: utf-8 -*-
"""验证：禁↑区在 **Primitives 最底层** 拦截（climb_start / climb_mount / key_tap），
包括"跳抓方向是 left/right 但 climb_key=up"这条以前漏掉的路径。"""
import os
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
sys.path.insert(0, ROOT)

import yaml                                            # noqa: E402
from newmap.mapdata import MapData                     # noqa: E402
from newmap.topology import Topology                   # noqa: E402
from newmap.route import NewRoute                      # noqa: E402
from newmap.adapter import to_route_map                # noqa: E402


class _Inj:
    """记录按键的最小注入桩"""
    def __init__(self):
        self.downs = []
        self.ups = []
        self.taps = []

    def key_down(self, k):
        self.downs.append(k)
        return True

    def key_up(self, k):
        self.ups.append(k)
        return True

    def tap(self, k, ms):
        self.taps.append(k)
        return True


def make_prim():
    import core.primitives as PM
    return PM.Primitives(_Inj(), lambda: (True, 1.0))   # gate_fn 返回 (ok, conf)


prim = make_prim()
prim.inj = _Inj()
# 关掉 jitter 等随机，便于断言
for attr, val in (("jitter", 0.0), ("_jitter", None)):
    if hasattr(prim, attr) and val is not None:
        try:
            setattr(prim, attr, val)
        except Exception:                              # noqa: BLE001
            pass

blocked = {"on": True}
prim.up_guard = lambda: blocked["on"]

print("[1] 区内 climb_start('up'):", prim.climb_start("up"), " inj下键:", prim.inj.downs)
assert prim.climb_start("up") is False and "up" not in prim.inj.downs

print("[2] 区内 climb_mount(jump_dir='left', climb_key 默认 up):",
      prim.climb_mount("left", 260.0))
assert prim.climb_mount("left", 260.0) is False

print("[3] 区内 key_tap('up'):", prim.key_tap("up"))
assert prim.key_tap("up") is False and "up" not in prim.inj.taps

blocked["on"] = False
print("[4] 区外 climb_start('up'):", prim.climb_start("up"), " 下键:", prim.inj.downs)
assert prim.climb_start("up") is True and "up" in prim.inj.downs

# 按住 ↑ 后进入禁区 -> 应主动松开
blocked["on"] = True
print("[5] 进入禁区后再次 climb_start('up'):", prim.climb_start("up"),
      " 抬键记录:", prim.inj.ups, " held:", getattr(prim, "_held_climb", None))
assert "up" in prim.inj.ups and getattr(prim, "_held_climb", None) is None

# ---------------- 主循环判定方法 ----------------
from farm.loop import FarmLoop                          # noqa: E402

topo = Topology(MapData("101040000"))
r = NewRoute(topo, "101040000")
r.lit_add(topo.platforms[0].id)
r.add_no_up_zone(120.0, 60.0)
rm = to_route_map(r)

class _Shim:
    route_map = rm
    st = {"wc": (120.0, 60.0)}
    _dot_route = (120.0, 60.0)

print("[6] loop._up_blocked_now(区内):", FarmLoop._up_blocked_now(_Shim()))
assert FarmLoop._up_blocked_now(_Shim()) is True

sh2 = _Shim()
sh2.st = {"wc": (200.0, 60.0)}
sh2._dot_route = (200.0, 60.0)
print("[7] loop._up_blocked_now(区外):", FarmLoop._up_blocked_now(sh2))
assert FarmLoop._up_blocked_now(sh2) is False

# ---------------- 配置/路线里确实带了区 ----------------
cfg = yaml.safe_load(open(os.path.join(ROOT, "config", "farm.yaml"), encoding="utf-8"))
print("[8] farm.yaml route.source:", (cfg.get("route") or {}).get("source"),
      " newmap_file:", (cfg.get("route") or {}).get("newmap_file"))
route_file = os.path.join(ROOT, "config", "routes_new",
                          f"{(cfg.get('route') or {}).get('newmap_file')}.json")
import json                                            # noqa: E402
d = json.load(open(route_file, encoding="utf-8")) if os.path.exists(route_file) else {}
print("[9] 当前路线文件禁↑区:", d.get("no_up_zones"))
print("[10] 验证完成（底层拦截覆盖 climb_start/climb_mount/key_tap）")