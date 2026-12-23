# -*- coding: utf-8 -*-
"""V4/05 P3: 目标新鲜度 + 运动内优先攻击中断自检"""
import os
import sys
import time
import random
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

from combat.controller import CombatController     # noqa: E402


class FakeInj:
    def tap(self, *a, **k):
        return True


def _cc():
    cfg = {"macro": {"attack_interval_ms": 450, "attack_jitter": 0.18},
           "features": {}, "mob": {
               "target_acquire_frames": 1, "target_lost_frames": 5,
               "route_first_attack": True,
               "tracker_buffer_time_s": 0.35,
               "target_max_scan_misses": 2}}
    cc = CombatController(cfg, FakeInj(), None, random.Random(0))
    cc._center_coords = False
    cc.engage, cc.band_y = 170.0, 80.0
    return cc


def main():
    cc = _cc()
    anchor = (100.0, 100.0)

    def mob(seen, carry=0, x=120):
        return {"x": x, "y": 90, "w": 30, "h": 30, "name": "m",
                "conf": 0.9, "_seen_t": seen, "_carry_n": carry}

    now = time.monotonic()
    t = cc._update_target_from_scan([mob(now)], anchor, 1)
    assert t is not None and cc._target_status == "locked", cc._target_status
    ts = cc.target_snapshot()
    assert ts["actionable"] is True and ts["fresh"] is True, ts
    print(f"[1] 新鲜目标可攻击 age={ts['age_s']:.3f}s PASS")

    stale = mob(time.monotonic() - 1.0)
    cc2 = _cc()
    cc2._update_target_from_scan([stale], anchor, 1)
    ts = cc2.target_snapshot()
    assert ts["actionable"] is False and ts["fresh"] is False, ts
    print(f"[2] 过期目标禁止出刀 age={ts['age_s']:.3f}s PASS")

    carried = mob(time.monotonic(), carry=2)
    cc3 = _cc()
    cc3._update_target_from_scan([carried], anchor, 1)
    ts = cc3.target_snapshot()
    assert ts["fresh"] is False and ts["actionable"] is False, ts
    print(f"[3] carry_n>=max_scan_misses 不新鲜 carry={ts['carry_n']} PASS")

    cc4 = _cc()
    cc4._update_target_from_scan([mob(time.monotonic())], anchor, 1)
    cc4._update_target_from_scan([], anchor, 2)
    ts = cc4.target_snapshot()
    assert ts["actionable"] is True and ts["target"] is not None, ts
    cc4._update_target_from_scan([], anchor, 3)
    ts = cc4.target_snapshot()
    assert ts["actionable"] is False and ts["target"] is None, ts
    print("[4] 单次漏检在新鲜缓冲内可继续攻击；超 miss 后禁止 PASS")

    # FarmLoop 优先攻击检查器（纯只读桩）
    from farm.loop import FarmLoop
    lp = FarmLoop.__new__(FarmLoop)
    lp._feat = {"attack": True}
    lp.holds = SimpleNamespace(is_paused=lambda: False)
    lp._nav_no_attack = lambda: False
    lp._turn_guard_active = lambda now=None: False
    lp._nav_combat_suppressed = lambda now, has_mobs=False: False
    lp._deadlines = {}
    lp.nav = SimpleNamespace(mid_air=False, drop_critical=False)
    lp._frame = object()
    lp._get_facing = lambda: "right"
    target = {"name": "m"}
    state = {"actionable": True, "target": target}
    lp.combat = SimpleNamespace(target_snapshot=lambda: dict(state),
                                in_attack_box=lambda t, f, d: True)
    assert lp._priority_attack_pending() is True
    state["actionable"] = False
    assert lp._priority_attack_pending() is False
    state["actionable"] = True
    lp.nav.mid_air = True
    assert lp._priority_attack_pending() is False
    lp.nav.mid_air = False
    print("[5] 优先攻击检查器（新鲜/可行动 + 空中不打断）PASS")

    # 运动紧循环内中断：checker 为真 -> 不开始按住方向键
    import test_navigator as tn
    rm = tn.map_walk()
    rt = dict(tn.RT, station_dwell_s=0.0)
    nav, world = tn.mk(rm, (10, 100), rt=rt)
    nav.priority_interrupt_checker = lambda: True
    plat = rm.snap_point(world.x, world.y)
    nav.tick(0.01, (world.x, world.y), plat)
    assert world.held_dir is None, f"中断后不应按住方向键: {world.held_dir}"
    assert abs(world.x - 10.0) < 1e-6, world.x
    assert nav.priority_interrupt_checker is not None
    print("[6] exec_walk 紧循环优先中断（先松方向键、不走）PASS")
    print("FRESHNESS + PRIORITY INTERRUPT PASS")


if __name__ == "__main__":
    main()
