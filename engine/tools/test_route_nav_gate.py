# -*- coding: utf-8 -*-
"""V510 gate: 爬梯/空中/下跳关键段不允许战斗 hold 暂停路线导航"""
import os
import sys
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from farm.loop import FarmLoop          # noqa: E402


def main():
    lp = FarmLoop.__new__(FarmLoop)
    lp.prim = SimpleNamespace(held_climb=None)
    lp._feat = {"walk": True, "attack": False}
    lp.monster_clear = False
    lp.combat = SimpleNamespace(owns_movement=False)
    lp._frame = object()
    lp._fight_until = 0.0
    lp._stand_until = 0.0
    lp._nav_can_move = lambda now: True
    lp.nav = SimpleNamespace(state="WALK", phase=None, mid_air=False,
                             drop_critical=False, ground_edge_move=False)

    assert lp._route_nav_allowed(10.0) is True
    lp._fight_until = 1e9
    assert lp._route_nav_allowed(10.0) is False, "普通走路应被战斗 hold 暂停"
    # 下跳关键/空中/爬梯: 战斗不能暂停导航，否则和禁刀互锁原地干站
    lp.nav.drop_critical = True
    assert lp._route_nav_allowed(10.0) is True
    assert lp._nav_transition_priority() is True
    lp.nav.drop_critical = False
    lp.nav.mid_air = True
    assert lp._route_nav_allowed(10.0) is True
    lp.nav.mid_air = False
    lp.nav.state = "LADDER"
    lp.nav.phase = "climb"
    assert lp._nav_climbing() is True
    assert lp._route_nav_allowed(10.0) is True
    lp.nav.mid_air = True

    # 战斗 hold 期间延长 nav.combat_hold_until（避免恢复后被误判卡死跳）
    lp.nav.mid_air = False
    lp.nav.drop_critical = False
    lp.nav.ground_edge_move = False
    lp.nav.state = "WALK"
    lp.nav.phase = None
    lp._stand_until = 0.0
    lp._fight_until = 10.5
    lp.nav.combat_hold_until = 0.0
    lp._mark_nav_combat_hold(10.0)
    assert lp.nav.combat_hold_until >= 10.35, lp.nav.combat_hold_until
    lp.nav.combat_hold_until = 0.0
    lp.nav.mid_air = True
    lp._mark_nav_combat_hold(10.0)
    assert lp.nav.combat_hold_until == 0.0, "过渡优先级段不应被 hold 拉伸"
    print("ROUTE NAV GATE PASS")


if __name__ == "__main__":
    main()
