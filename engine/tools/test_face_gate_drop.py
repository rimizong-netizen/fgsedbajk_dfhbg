"""验证：DROP/edge 与「下跳没穿透退回边缘」期间不再反向出刀

用 FarmLoop.__new__ 造轻量对象，只喂 _do_attack 需要的字段，
nav/combat/prim 用打桩，检查"是否调用 attack / 是否先转身"。
"""
import os
import sys
import threading

sys.path.insert(0, r"C:\Users\Administrator\Desktop\kingsman\engine")
os.chdir(r"C:\Users\Administrator\Desktop\kingsman\engine")

from farm.loop import FarmLoop  # noqa: E402
from nav import executor as exec_mod  # noqa: E402

fails = []


def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c:
        fails.append(m)


class Prim:
    def __init__(self):
        self.walks = []
        self.attacks = 0

    def walk_tap(self, d, ms):
        self.walks.append((d, ms))
        return True

    def attack(self, n=1):
        self.attacks += 1
        return True

    def walk(self, d, ms=0):
        return True

    def walk_stop(self):
        return True


class Combat:
    attack_on_mob = True
    target_turn_guard_s = 0.3
    reverse_hold_ms = 120
    engage = 250
    route_first_attack = True
    owns_movement = False
    attack_min_mobs = 1

    def __init__(self, dx):
        self._dx = dx

    def n_mobs_in_range(self, frame):
        return 1

    def tick_unreachable(self, frame, now):
        return None

    def target_snapshot(self):
        return {"target": {"cx": 500, "cy": 500, "bbox": [0, 0, 10, 10]},
                "actionable": True, "lock_serial": 7}

    def ensure_target(self, frame, facing, now, target=None):
        return True

    def target_delta(self, frame, target=None):
        return (self._dx, 0)

    def target_dir(self, frame, target=None):
        return "left" if self._dx < 0 else "right"

    def next_attack_ms(self):
        return 0

    def note_attack(self, now, frame, facing, target=None):
        return None

    def facing_snapshot(self):
        return {"locked": False, "valid": False, "facing": None}


class Nav:
    def __init__(self, state, phase, air, ge):
        self.state = state
        self.phase = phase
        self._air = air
        self._ge = ge
        self.last_dir = None
        self.mid_air = air
        self.in_transition = state in ("JUMP", "DROP")
        self.action_point_x = None
        self.combat_hold_until = 0.0
        self.degraded_until = 0.0

    def note_attack(self, now):
        return None

    def intent(self):
        from nav.intent import NavIntent
        return NavIntent(
            state=str(self.state or "IDLE"), phase=self.phase,
            in_transition=bool(self.in_transition),
            mid_air=bool(self.mid_air),
            airborne=bool(self.mid_air and str(self.state) in ("JUMP", "DROP")
                          and not self._ge),
            ground_edge=bool(self._ge),
            edge_critical=bool(self._ge and str(self.phase).upper()
                               in ("EDGE", "WAIT")),
            last_dir=getattr(self, "last_dir", None))

    def __getattr__(self, name):
        if name == "ground_edge_move":
            return self._ge
        if name == "drop_critical":
            # 与产品语义一致: 走出边缘(EDGE) / WAIT 起跳宽限 = 关键瞬间
            return bool(self._ge) and str(self.phase).upper() in ("EDGE", "WAIT")
        raise AttributeError(name)


def build(nav, dx=-300, facing="right"):
    lp = FarmLoop.__new__(FarmLoop)
    lp._atk_lock = threading.RLock()
    lp.nav = nav
    lp.combat = Combat(dx)
    lp.prim = Prim()
    lp._facing = facing
    lp._facing_lock = threading.RLock()
    lp._turn_guard_until = 0.0
    lp._face_try_dir = None
    lp._face_try_t = 0.0
    lp._face_log_t = 0.0
    lp.face_turn_ms = 140
    lp.face_dead_zone_px = 4.0
    lp.face_retry_s = 0.12
    lp.facing_lock_s = 0.45
    lp.stand_and_attack = True
    lp.combat_nav_hold = 0.15
    lp._stand_until = 0.0
    lp._stand_logged = False
    lp._hold_t = 0.0
    lp._last_lock_serial = 7
    lp._deadlines = {"atk": 0.0}
    lp.stats = {"atk": 0}
    lp._last_atk_t = 0.0
    lp._feat = {"attack": True}
    lp.transition_suppress_px = 0
    lp._dot = None
    lp._supp_n = 0
    lp._supp_log_t = 0.0
    lp.aoe_key = None
    lp._next_aoe = 0.0
    lp._lock_facing_during_attack = lambda *a, **k: None

    def _no_attack():
        return False
    lp._nav_no_attack = _no_attack

    def _supp(now, has_mobs=False):
        return False
    lp._nav_combat_suppressed = _supp

    def _aoe(now, n):
        return False
    lp._aoe_due = _aoe
    lp._combat_hold = lambda now, s, allow_stop=True: None
    lp._set_facing = lambda d: setattr(lp, "_facing", d) if d in ("left", "right") else None
    lp._get_facing = lambda: lp._facing
    lp._guard_turn = lambda s, now=None: None
    return lp


def frame():
    return {"frame": "x"}


def case_ground_edge():
    print("① DROP/edge（未起跳，仍在地面）— 怪在身后：必须不出刀")
    nav = Nav("DROP", exec_mod.EDGE, air=True, ge=True)
    lp = build(nav)
    lp._do_attack(100.0, frame())
    chk(lp.prim.attacks == 0, f"许不出刀（attack={lp.prim.attacks}）")
    chk(lp._stand_until == 0.0, "没有抢移动权（不打断走位）")

    print("② DROP/edge（下跳没穿透 -> 退回走出边缘）：同样不出刀")
    nav2 = Nav("DROP", exec_mod.EDGE, air=True, ge=True)
    lp2 = build(nav2)
    lp2._do_attack(100.0, frame())
    chk(lp2.prim.attacks == 0, f"不出刀（attack={lp2.prim.attacks}）")

    print("③ DROP/to_x（走向边缘）同样不出刀")
    nav3 = Nav("DROP", exec_mod.TO_X, air=False, ge=True)
    lp3 = build(nav3)
    lp3._do_attack(100.0, frame())
    chk(lp3.prim.attacks == 0, f"不出刀（attack={lp3.prim.attacks}）")


def case_real_air():
    print("④ DROP（真空中 phase=WAIT, plat=None）：照常打但不转身")
    nav = Nav("DROP", exec_mod.WAIT, air=True, ge=False)
    lp = build(nav)
    lp._do_attack(100.0, frame())
    chk(lp.prim.attacks == 1, f"空中照常出刀（attack={lp.prim.attacks}）")
    chk(not lp.prim.walks, f"不转身（walks={lp.prim.walks}）")


def case_ground_walk():
    print("⑤ 平地 WALK 怪在身后：先转身，本帧不出刀；下一帧才打")
    nav = Nav("WALK", None, air=False, ge=False)
    lp = build(nav)
    lp._do_attack(100.0, frame())
    chk(lp.prim.attacks == 0, f"本帧只转身不出刀（attack={lp.prim.attacks}）")
    chk(lp.prim.walks and lp.prim.walks[-1][0] == "left",
        f"已朝怪转身 left（walks={lp.prim.walks}）")
    lp._do_attack(100.05, frame())
    chk(lp.prim.attacks == 1, f"转身后下一帧出刀（attack={lp.prim.attacks}）")


def case_derived_prop():
    print("⑥ ground_edge_move 派生逻辑（不同 phase/起跳组合）")
    class X:
        state = "DROP"
        phase = exec_mod.EDGE
        _drop_jumped = False
        _drop_walk_fb = False
    g = exec_mod.Navigator.ground_edge_move
    x = X()
    chk(g.fget(x) is True, "EDGE 未起跳 -> 地面")
    x._drop_jumped = True
    chk(g.fget(x) is False, "EDGE 已按↓+跳 -> 真空中")
    x._drop_walk_fb = True
    chk(g.fget(x) is True, "下跳没穿透退回边缘 -> 又回到地面")
    x.phase = exec_mod.TO_X
    x._drop_jumped = True
    chk(g.fget(x) is True, "TO_X 走向边缘 -> 地面")
    x.state = "WALK"
    chk(g.fget(x) is False, "非 JUMP/DROP -> 不是边缘段")


def main():
    case_ground_edge()
    case_real_air()
    case_ground_walk()
    case_derived_prop()
    print()
    if fails:
        print(f"face-gate 验收 FAIL ({len(fails)} 项)")
        return 1
    print("face-gate 验收 PASS（地面边缘段不出刀 / 真空中照打 / 平地先转身再打）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
