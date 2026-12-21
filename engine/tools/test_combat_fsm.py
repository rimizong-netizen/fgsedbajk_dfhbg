# -*- coding: utf-8 -*-
"""V4/05 P1: CombatFSM/BotState 只读聚合与 FarmLoop 接线自检"""
import os
import sys
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from combat.fsm import BotState, CombatFSM      # noqa: E402


def main():
    logs = []
    fsm = CombatFSM(log=logs.append)
    base = dict(running=True, paused=False, unstuck=False, loot=False,
                attack_only=False, target_fresh=False, in_attack_box=False,
                approach=False, target_status="", nav_phase="IDLE/-")

    def ob(now, **kw):
        d = dict(base)
        d.update(kw)
        return fsm.observe(now, **d)

    s = ob(1.0, running=False)
    assert s.state is BotState.IDLE and s.reason == "stopped", s
    s = ob(2.0)
    assert s.state is BotState.PATROLLING, s
    s = ob(3.0, target_fresh=True, in_attack_box=True, target_status="locked")
    assert s.state is BotState.ATTACKING and s.attack_box, s
    s = ob(3.1, target_fresh=True, in_attack_box=False, target_status="locked")
    assert s.state is BotState.ATTACKING and s.reason == "attack_reacquire_grace", s
    s = ob(4.0, target_fresh=True, in_attack_box=False, target_status="locked")
    assert s.state is BotState.PATROLLING, s
    s = ob(5.0, target_fresh=True, approach=True)
    assert s.state is BotState.APPROACHING, s
    s = ob(6.0, attack_only=True)
    assert s.state is BotState.ATTACK_ONLY_WAIT, s
    s = ob(7.0, loot=True)
    assert s.state is BotState.LOOTING, s
    s = ob(8.0, unstuck=True)
    assert s.state is BotState.UNSTUCK, s
    s = ob(9.0, paused=True)
    assert s.state is BotState.IDLE and s.reason == "paused", s
    s = ob(10.0)
    assert s.state is BotState.PATROLLING, s
    # 状态不变时不重复写 since，但 updated_at 更新
    s2 = ob(11.0)
    assert s2.since == s.since and s2.updated_at == 11.0, (s, s2)
    # 每次真正迁移都应有一条 [fsm] 日志
    assert logs and all(x.startswith("[fsm] ") for x in logs), logs
    print(f"[1] BotState 七态迁移/日志 PASS logs={len(logs)}")

    # FarmLoop._collect_combat_signals / _observe_combat_fsm 接线
    from farm.loop import FarmLoop
    lp = FarmLoop.__new__(FarmLoop)
    lp.fsm = CombatFSM(log=logs.append)
    lp.holds = SimpleNamespace(is_paused=lambda: False)
    target = {"name": "m", "x": 100, "y": 100, "w": 20, "h": 20}
    ts_holder = {"target": target, "status": "locked", "actionable": True}
    lp.nav = SimpleNamespace(state="WALK", phase=None, _unstuck=False)
    lp.combat = SimpleNamespace(
        target_snapshot=lambda: dict(ts_holder),
        in_attack_box=lambda target, frame, facing: True,
        route_first_attack=True,
        _center_in_range=lambda target, frame: True)
    lp._frame = object()
    lp._feat = {"stand_farm": False}
    lp.patrol_on = True
    lp._pickup_on = False
    lp._get_facing = lambda: "right"
    sp = lp._observe_combat_fsm(20.0)
    assert sp.state is BotState.ATTACKING, sp
    assert lp.state_snapshot()["state"] == "ATTACKING"
    assert sp.nav_phase == "WALK/-" and sp.target_status == "locked" and sp.attack_box
    ts_holder.update({"target": None, "status": "killed", "actionable": False})
    lp._pickup_on = True
    sp = lp._observe_combat_fsm(21.0)
    assert sp.state is BotState.LOOTING, sp
    lp._pickup_on = False
    lp.nav._unstuck = True
    sp = lp._observe_combat_fsm(22.0)
    assert sp.state is BotState.UNSTUCK, sp
    lp.nav._unstuck = False
    lp.holds = SimpleNamespace(is_paused=lambda: True)
    sp = lp._observe_combat_fsm(23.0)
    assert sp.state is BotState.IDLE and sp.reason == "paused", sp
    print("[2] FarmLoop 只读信号 -> BotState 接线 PASS")
    print("COMBAT FSM PASS")


if __name__ == "__main__":
    main()
