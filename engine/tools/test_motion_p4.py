# -*- coding: utf-8 -*-
"""V4/05 P4: safe margin / down_jump 六阶段 / 卡死第三级自检"""
import os
import sys
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

from nav.actions.walk import clamp_walk_target, should_clamp_walk  # noqa: E402
from core.primitives import Primitives               # noqa: E402


class Inj:
    def __init__(self):
        self.events = []

    def key_down(self, name):
        self.events.append(("down", name))
        return True

    def key_up(self, name):
        self.events.append(("up", name))
        return True

    def hold(self, *a, **k):
        return True

    def tap(self, *a, **k):
        return True


def main():
    plat = SimpleNamespace(x0=0.0, x1=300.0)
    nav = SimpleNamespace(safe_margin_px=25.0)
    assert clamp_walk_target(nav, plat, 100.0) == 100.0
    assert clamp_walk_target(nav, plat, 290.0) == 275.0
    assert clamp_walk_target(nav, plat, 10.0) == 25.0
    assert clamp_walk_target(nav, plat, 290.0, final=True) == 290.0
    _n1 = SimpleNamespace(si=0, steps=[{"op": "walk"}, {"op": "drop"}])
    _n2 = SimpleNamespace(si=0, steps=[{"op": "walk"}, {"op": "walk"}])
    _n3 = SimpleNamespace(si=0, steps=[{"op": "walk"}, {"op": "link"}])
    assert should_clamp_walk(_n1, _n1.steps[0]) is False
    assert should_clamp_walk(_n2, _n2.steps[0]) is True
    assert should_clamp_walk(_n3, _n3.steps[0]) is False
    print("[1] safe_margin 中间走位夹紧/终点站不夹 PASS")

    import core.primitives as P
    orig_sleep = P.time.sleep
    sleeps = []
    P.time.sleep = lambda s: sleeps.append(round(float(s), 4))
    try:
        inj = Inj()
        prim = Primitives(inj, lambda: (True, 1.0))
        ok = prim.down_jump(
            down_ms=50, jump_ms=210, tail_ms=200,
            pre_neutral_ms=50, retry_enabled=False,
            post_neutral_ms=100, wait_land_ms=350)
        assert ok, "down_jump 应成功"
        assert sleeps == [0.05, 0.05, 0.21, 0.2, 0.1, 0.35], sleeps
        downs = [n for k, n in inj.events if k == "down"]
        ups = [n for k, n in inj.events if k == "up"]
        assert downs.count("jump") == 1 and "down" in downs
        assert ups.count("jump") >= 1 and ups.count("down") >= 1
        print(f"[2] down_jump 六阶段时序 PASS sleeps={sleeps}")

        # raw Y 未下降超过 3px -> 补跳一次
        sleeps2 = []
        P.time.sleep = lambda s: sleeps2.append(round(float(s), 4))
        inj2 = Inj()
        prim2 = Primitives(inj2, lambda: (True, 1.0))
        prim2.down_jump(
            down_ms=50, jump_ms=210, tail_ms=200,
            retry_enabled=True, retry_jump_hold_ms=100,
            raw_y_fn=lambda: 100.0, baseline_y=100.0, drop_px=3.0)
        jumps2 = [n for k, n in inj2.events if k == "down" and n == "jump"]
        assert jumps2.count("jump") == 2, inj2.events
        assert 0.1 in sleeps2, sleeps2
        print(f"[3] raw Y 未下降 -> 补跳一次 PASS jumps={len(jumps2)}")
    finally:
        P.time.sleep = orig_sleep

    # 4) 第三级：解卡跳无效时强制下跳（用 test_navigator 的合成世界）
    import test_navigator as tn
    rm = tn.map_stuck()
    rt = dict(tn.RT, force_down_alt_enabled=True, station_dwell_s=0.0)
    nav2, world = tn.mk(rm, (10, 100), rt=rt)
    calls = []
    nav2.prim.down_jump = lambda *a, **k: (calls.append(1), True)[1]
    world.blocked_walk = True
    world.blocked_jump = True
    t = 0.0
    while t < 20.0 and not calls:
        t += 0.02
        world.advance(0.02)
        nav2.tick(t, (world.x, world.y), rm.snap_point(world.x, world.y))
    assert calls, "解卡跳无效后未触发强制下跳"
    print(f"[4] 卡死第三级强制下跳触发 PASS at t={t:.1f}s")
    print("MOTION P4 PASS")


if __name__ == "__main__":
    main()
