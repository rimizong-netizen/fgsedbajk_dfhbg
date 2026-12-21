# -*- coding: utf-8 -*-
"""V4/05 P2: PlatformPatrol 高层阶段 + 到站 DWELLING 自检"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

from nav.patrol_fsm import PatrolPhase, DegradedPatrol  # noqa: E402
import test_navigator as tn                    # noqa: E402


def main():
    names = {p.value for p in PatrolPhase}
    assert names == {"OBSERVE", "PLAN", "EXECUTE", "VERIFY", "RECOVER",
                     "ARRIVED", "POSITIONING", "DWELLING"}, names
    print("[1] PatrolPhase 八阶段枚举 PASS")

    # 2) 到站后进入 DWELLING，期间不移动，驻留结束回 OBSERVE
    rm = tn.map_walk()
    rt = dict(tn.RT, station_dwell_s=3.0)
    nav, world = tn.mk(rm, (10, 100), rt=rt)
    t, _ = tn.drive(nav, world, rm, 15.0,
                    stop=lambda n, w: n.stats["arrive"] >= 1)
    assert nav.stats["arrive"] >= 1, f"未到达 ({t:.1f}s)"
    assert nav.patrol_phase is PatrolPhase.DWELLING, nav.patrol_phase
    assert nav._dwell_until > t, (nav._dwell_until, t)
    x0 = world.x
    plat = rm.snap_point(world.x, world.y)
    nav.tick(t + 1.0, (world.x, world.y), plat)
    assert nav.patrol_phase is PatrolPhase.DWELLING, nav.patrol_phase
    assert abs(world.x - x0) < 1e-6, (world.x, x0)
    print(f"[2] 到站 DWELLING 3s（1s 后仍不动） PASS x={world.x:.0f}")

    # 驻留结束
    nav.tick(nav._dwell_until + 0.05, (world.x, world.y), plat)
    assert nav._dwell_until == 0.0, nav._dwell_until
    assert nav.patrol_phase is not PatrolPhase.DWELLING, nav.patrol_phase
    print(f"[3] 驻留结束释放 -> {nav.patrol_phase.value} PASS")

    # 4) dwell=0 保持旧的“到站立刻下一站”
    rm2 = tn.map_walk()
    rt0 = dict(tn.RT, station_dwell_s=0.0)
    nav2, world2 = tn.mk(rm2, (10, 100), rt=rt0)
    t2, _ = tn.drive(nav2, world2, rm2, 15.0,
                     stop=lambda n, w: n.stats["arrive"] >= 1)
    assert nav2.stats["arrive"] >= 1, f"未到达 ({t2:.1f}s)"
    assert nav2._dwell_until == 0.0
    assert nav2.patrol_phase is not PatrolPhase.DWELLING, nav2.patrol_phase
    print(f"[4] dwell=0 旧行为（到站立即下一站） PASS {nav2.patrol_phase.value}")

    # 5) 旧 loop._patrol_tick 已迁入 nav.patrol_fsm.DegradedPatrol
    class _H:
        def __init__(self):
            self.face = None
            self.combat = type("C", (), {
                "owns_movement": False,
                "ref_pt": lambda self_, frame: (10.0, 0.0),
            })()

        def _set_facing(self, d):
            self.face = d

        def _turn_guard_active(self, now):
            return False

    class _P:
        def __init__(self):
            self.moves = []
            self.jumps = 0

        def walk_start(self, d):
            self.moves.append(d)
            return True

        def jump(self):
            self.jumps += 1

        def walk(self, d, ms):
            self.moves.append((d, ms))

    import random
    _h, _p = _H(), _P()
    _dp = DegradedPatrol({"range": [0.28, 0.72], "turn_thres": 2,
                          "max_leg_s": 60.0, "stuck_s": 0.0,
                          "jump_every_s": None}, _p, random.Random(0))
    _frame = type("F", (), {"shape": (1080, 100, 3)})()
    for _t in (1.0, 2.0, 3.0):
        assert _dp.tick(_h, _t, _frame) is True
    assert _p.moves[:2] == ["left", "left"] and _p.moves[2] == "right", _p.moves
    assert _h.face == "right", _h.face
    print("[5] DegradedPatrol 从 loop 迁出且掉头行为一致 PASS")
    print("PATROL PHASE PASS")


if __name__ == "__main__":
    main()
