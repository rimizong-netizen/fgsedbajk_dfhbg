# -*- coding: utf-8 -*-
"""射程/高度带「设置了不生效」回归测试（2026-10-24）

用户报：感知页把射程/高度带改小，一开跑就被逐图 attack_range 覆盖回 250/70。
修复：mob.range_explicit = true（感知页保存即置 true）时，路线加载不再覆盖；
      同时感知页「重载」会热更新 band_y（以前只更新射程）。

[1] range_explicit=true -> 逐图 attack_range 不覆盖（射程/高度带保持用户值）
[2] range_explicit=false -> 仍然按逐图 attack_range 覆盖（老行为不变）
[3] route.use_route_attack_range=false -> 任何情况都不覆盖
[4] FarmLoop 从 cfg 读到 mob.range_explicit
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from route.model import Platform, RouteMap  # noqa: E402
from test_loop_pause import _loop  # noqa: E402


def _rmap():
    rm = RouteMap("t")
    rm.platforms = [Platform(0, 0, 100, 50)]
    rm.params = {"attack_range_pixels": 250,
                 "attack_range_height_pixels": 70}
    return rm


def test_explicit_wins():
    lp = _loop()
    lp.range_explicit = True
    lp.use_route_attack_range = True
    lp.combat.engage, lp.combat.band_y = 150.0, 80.0
    chg = lp.apply_route_combat_params({"file": "t"}, _rmap())
    assert chg == [], f"显式设置不该被覆盖: {chg}"
    assert lp.combat.engage == 150.0, lp.combat.engage
    assert lp.combat.band_y == 80.0, lp.combat.band_y
    print("[1] range_explicit=true 不被覆盖 PASS")


def test_route_override_still_works():
    lp = _loop()
    lp.range_explicit = False
    lp.use_route_attack_range = True
    lp.combat.engage, lp.combat.band_y = 150.0, 80.0
    chg = lp.apply_route_combat_params({"file": "t"}, _rmap())
    assert lp.combat.engage == 250.0, lp.combat.engage
    assert lp.combat.band_y == 70.0, lp.combat.band_y
    assert any("横向" in c for c in chg) and any("纵向" in c for c in chg), chg
    print("[2] range_explicit=false 仍按逐图覆盖 PASS")


def test_switch_off():
    lp = _loop()
    lp.range_explicit = False
    lp.use_route_attack_range = False
    lp.combat.engage, lp.combat.band_y = 150.0, 80.0
    chg = lp.apply_route_combat_params({"file": "t"}, _rmap())
    assert chg == [] and lp.combat.engage == 150.0 and lp.combat.band_y == 80.0
    print("[3] use_route_attack_range=false 不覆盖 PASS")


def test_cfg_flag_read():
    from farm.loop import FarmLoop
    import test_loop_pause as T

    def mk(flag):
        cfg = {"potion": {"hp_threshold": 0.5, "mp_threshold": 0.3,
                          "cooldown_ms": 1000},
               "macro": {"attack_interval_ms": 450, "attack_jitter": 0.18,
                         "jump_every_s": [2, 4], "walk_ms": 300,
                         "break_every_s": [600, 900], "break_s": [1, 2]},
               "safety": {}, "features": {}, "route": {}, "watchdog": {},
               "mob": {"range_explicit": flag}}
        return FarmLoop(T.FakeInj(), T.StubCap(), None, cfg)

    assert mk(True).range_explicit is True
    assert mk(False).range_explicit is False
    assert mk(None).range_explicit is False, "缺省应为 False(保持逐图自动框)"
    print("[4] cfg -> range_explicit PASS")


if __name__ == "__main__":
    test_explicit_wins()
    test_route_override_still_works()
    test_switch_off()
    test_cfg_flag_read()
    print("MOB RANGE TEST PASS")
