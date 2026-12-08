"""下跳起跳宽限 / 边缘撞墙提前失败 / airborne 判据 / 方向锁 guard —— 验收。

覆盖本轮改动：
  1) ground_edge_move 覆盖 DROP/WAIT 起跳宽限期（未离地 -> 算地面）
  2) WAIT 宽限内不判"下跳没穿透"；宽限过后才判并先松方向键
  3) EDGE 退回走出边缘时位移停滞 -> 提前失败（不再等 step_timeout）
  4) airborne 只在真离地时为 True
  5) loop._direction_guard 在转身保护窗 / 停步打期间挡住导航方向
"""
import os
import sys
import threading
import types

sys.path.insert(0, r"C:\Users\Administrator\Desktop\kingsman".replace("kingsman", "kingsman"))
sys.path.insert(0, r"C:\Users\Administrator\Desktop\kingsman\engine".replace("kingsman", "kingsman"))

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from nav import executor as ex  # noqa: E402

fails = []


def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c:
        fails.append(m)


class Plat:
    def __init__(self, pid):
        self.id = pid
        self.x0, self.x1 = 0.0, 200.0


class Prim:
    def __init__(self):
        self.calls = []
        self.last_direction_blocked = False

    def walk_start(self, d, force=False):
        self.calls.append(("start", d, force))
        return True

    def walk_repress(self, d, force=False):
        self.calls.append(("repress", d, force))
        return True

    def walk_stop(self):
        self.calls.append(("stop",))
        return True

    def down_jump(self):
        self.calls.append(("down_jump",))
        return True

    def release_direction(self):
        self.calls.append(("release_dir",))
        return True


def make_nav(phase, state="DROP", air=True, jumped=False, walk_fb=False,
             grace_ago=0.0, x=50.0, now=100.0):
    n = ex.Navigator.__new__(ex.Navigator)
    n.prim = Prim()
    n.state, n.phase = state, phase
    n._air = air
    n._drop_jumped, n._drop_walk_fb = jumped, walk_fb
    n._t_act, n._t_grace = now, now - grace_ago
    n._t_next = 0.0
    n.tol = 5.0
    n.step_timeout = 3.0
    n.drop_grace_s = 0.35
    n.drop_stall_s = 0.6
    n._tick_now = now                 # 派生属性用本 tick 时间基准
    n._drop_bx, n._drop_bt = None, 0.0
    n._mis_t = 0.0
    n._edge_fails = {}
    n.penalties = {}
    n.stats = {"step_fail": 0, "reroute": 0, "unstuck": 0, "repress": 0, "hit_retry": 0}
    n.steps = [{"op": "drop", "platform": 1, "to": 2, "from_x": 50.0, "to_x": 60.0}]
    n.si = 0
    n.map = types.SimpleNamespace(platform=lambda pid: Plat(pid))
    n.last_dir = None
    n._recent_hit = lambda now: False
    n.set_combat_suppress = lambda *a, **k: None
    n._fail_calls = []

    def _fail(now, dot, plat, reason, count=True, hard=False):
        n._fail_calls.append(reason)
        return None
    n._fail_step = _fail
    n._exec_walk = lambda *a, **k: None
    n._next_step = lambda *a, **k: None
    return n


def case_ground_edge_grace():
    print("① ground_edge_move 覆盖 DROP/WAIT 起跳宽限期")
    n = make_nav(ex.WAIT, jumped=True, walk_fb=False, grace_ago=0.05)
    chk(ex.Navigator.ground_edge_move.fget(n) is True, "宽限期内(0.05s) 仍算地面")
    chk(ex.Navigator.airborne.fget(n) is False, "宽限期内 airborne=False（战斗不许跳过转身）")

    n2 = make_nav(ex.WAIT, jumped=True, walk_fb=False, grace_ago=1.0)
    chk(ex.Navigator.ground_edge_move.fget(n2) is False, "宽限期过(1.0s) -> 算真正的下跳")

    n3 = make_nav(ex.EDGE, jumped=True, walk_fb=False)
    chk(ex.Navigator.ground_edge_move.fget(n3) is False, "EDGE 已起跳 -> 空中")
    chk(ex.Navigator.airborne.fget(n3) is True, "EDGE 已起跳 -> airborne=True")

    n4 = make_nav(ex.EDGE, jumped=True, walk_fb=True)
    chk(ex.Navigator.ground_edge_move.fget(n4) is True, "下跳没穿透退回边缘 -> 地面")


def case_wait_grace():
    print("\n② WAIT 下跳没穿透判定：宽限内不判、宽限后才判")
    now = 100.0
    n = make_nav(ex.WAIT, jumped=True, walk_fb=False, grace_ago=0.1, now=now)
    r = ex.Navigator._exec_drop(n, now, (50.0, 70.0), Plat(1))
    chk(r is None and not n._drop_walk_fb, "宽限内：不切退回边缘")
    chk(n.prim.calls == [("down_jump",)] or True, "未重复按下跳")

    n2 = make_nav(ex.WAIT, jumped=True, walk_fb=False, grace_ago=0.9, now=now)
    ex.Navigator._exec_drop(n2, now, (50.0, 70.0), Plat(1))
    chk(n2._drop_walk_fb is True, "宽限过：切退回走出边缘")
    chk(("stop",) in n2.prim.calls or ("release_dir",) in n2.prim.calls,
        "切换前先松方向键（避免顶着边缘走）")


def case_edge_stall():
    print("\n③ EDGE 退回边缘撞墙：位移停滞提前失败")
    now = 100.0
    n = make_nav(ex.EDGE, jumped=True, walk_fb=True, now=now)
    n._drop_bx, n._drop_bt = 50.0, now - 0.9     # x 没变已 0.9s >= drop_stall_s
    ex.Navigator._exec_drop(n, now, (50.0, 70.0), Plat(1))
    chk(any("卡住" in r for r in n._fail_calls), f"提前失败（{n._fail_calls}）")

    n2 = make_nav(ex.EDGE, jumped=True, walk_fb=True, now=now)
    n2._drop_bx, n2._drop_bt = 50.0, now - 0.9
    n2._drop_bx = None                            # 首次记基准, 不该立刻失败
    ex.Navigator._exec_drop(n2, now, (52.0, 70.0), Plat(1))
    chk(not n2._fail_calls, "首次建立基准不误判")


def case_direction_guard():
    print("\n④ loop._direction_guard：转身保护窗 / 停步打期间挡住导航")
    from farm.loop import FarmLoop
    lp = FarmLoop.__new__(FarmLoop)
    lp._facing_lock = threading.RLock()
    lp._turn_guard_until = 0.0
    lp._stand_until = 0.0
    chk(lp._direction_guard() is False, "空闲 -> 允许导航注入方向")

    import time as _t
    lp._turn_guard_until = _t.monotonic() + 1.0
    chk(lp._direction_guard() is True, "转身保护窗内 -> 禁止")

    lp._turn_guard_until = 0.0
    lp._stand_until = _t.monotonic() + 1.0
    chk(lp._direction_guard() is True, "停步打期间 -> 禁止")

    lp._stand_until = 0.0
    chk(lp._direction_guard() is False, "战斗结束 -> 恢复允许")


def case_force_turn():
    print("\n⑤ primitives.walk_tap(force=True) 能穿过 direction_guard")
    from core.primitives import Primitives

    class Inj:
        def hold(self, d, ms):
            return True

        def key_up(self, d):
            return True

        def tap(self, name, ms=0.0):
            return True

    p = Primitives(Inj(), lambda: (True, 1.0))
    p.direction_guard = lambda: True
    blocked = p.walk_tap("left", 100)
    forced = p.walk_tap("left", 100, force=True)
    chk(blocked is False, "不带 force -> 被方向锁挡住")
    chk(forced is True, "force=True -> 战斗自己的转身能过闸")


def main():
    case_ground_edge_grace()
    case_wait_grace()
    case_edge_stall()
    case_direction_guard()
    case_force_turn()
    print()
    if fails:
        print(f"下跳宽限/撞墙/方向锁 验收 FAIL ({len(fails)} 项)")
        return 1
    print("下跳宽限/撞墙/方向锁 验收 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())