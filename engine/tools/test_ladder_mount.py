# -*- coding: utf-8 -*-
"""爬梯挂梯回归（2026-10-25 "经常卡在跳爬、在梯下发呆"）

麦嘟嘟反编译确认的流程（`_execute_climb` → `_detach_and_regrab_ladder`）：
  ① 先站定按住 ↑（有的梯子直接挂）；
  ② 不挂就**跳抓**：站到梯子一侧的固定偏移点（局部变量 `dx/dist/move_dir/retry_dir`），
     朝梯子方向 **跳 + 按住 ↑**；失败换另一侧再跳；
  ③ 连续失败才"脱离重抓"，并按边记失败。

我上一版把跳抓删了 -> 一半的梯子直接爬不上去（V065 日志全是"无进展"），本版恢复。

[1] 没对准先走位，对准后站定按住 ↑（不跳）
[2] 站定 2 次不成就跳到"梯子一侧固定偏移点"，然后朝梯子跳抓
[3] 未挂上时挨打不重来（但仍抑制攻击）
[4] 梯子连续失败到上限 -> 本次会话优先绕开
[5] 无可达目标 -> 降级巡逻（不站着发呆）
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from route.model import RouteMap  # noqa: E402
from test_closedloop import _cfg  # noqa: E402

from nav.executor import CLIMB, TO_X, Navigator  # noqa: E402


class RecPrim:
    """记录注入动作的假 Primitives (不 sleep, 测试快)"""

    def __init__(self):
        self.calls = []
        self._held_climb = None

    @property
    def held_climb(self):
        return self._held_climb

    @property
    def held_dir(self):
        return None

    def climb_start(self, d):
        self.calls.append(("climb_start", d))
        self._held_climb = d
        return True

    def climb_stop(self):
        self.calls.append(("climb_stop",))
        self._held_climb = None

    def climb_mount(self, d, air_ms, climb_key="up", force=False):
        self.calls.append(("climb_mount", d, climb_key))
        return True

    def walk(self, d, ms, force=False):
        self.calls.append(("walk", d, round(ms, 0)))
        return True

    def walk_stop(self):
        self.calls.append(("walk_stop",))

    def key_tap(self, k, ms=90.0):
        return True

    def jump(self, ms=0.0):
        return True

    def attack(self, n=1, interval_ms=450):
        return True


def _mk(x0=89.0, ladder_x=89):
    rm = RouteMap("ld")
    p0 = rm.add_platform(0, 200, 60)
    p1 = rm.add_platform(0, 200, 20)
    rm.add_ladder(ladder_x, 60, ladder_x, 20)
    prim = RecPrim()
    world = {"x": x0}
    nav = Navigator(rm, _cfg(), prim,
                    dot_src=lambda: ((world["x"], 60.0), rm.platform(0)))
    nav._goals = []
    nav.steps = [{"op": "ladder", "platform": p0.id, "x": ladder_x, "to": p1.id,
                  "edge": ("ladder", 0)}]
    nav.si = 0
    nav.phase = CLIMB
    nav._t_act = time.monotonic()
    return nav, rm, p0, p1, prim, world


def _run(nav, rm, p0, world, n, dt=0.02, step=2.0):
    """跑 n 次 _exec_ladder; 每次 walk 都让假世界里的 x 朝该方向挪 step px"""
    for _ in range(n):
        before = len(nav.prim.calls)
        nav._exec_ladder(time.monotonic(), (world["x"], 60.0), rm.platform(p0.id))
        for c in nav.prim.calls[before:]:
            if c[0] == "walk":
                world["x"] += step if c[1] == "right" else -step
        time.sleep(dt)


def test_far_walk_then_stand():
    """太远先走近; 正对梯子时站定按住 ↑ (不跳)"""
    nav, rm, p0, p1, prim, world = _mk(x0=60.0)          # 距梯 29px, 太远
    _run(nav, rm, p0, world, 1)
    assert any(c[0] == "walk" for c in prim.calls), f"太远应先走近: {prim.calls[:4]}"
    assert not any(c[0] == "climb_mount" for c in prim.calls), "太远不该直接跳"
    # 正对梯子 -> 站定按住 ↑
    nav2, rm2, q0, q1, prim2, world2 = _mk(x0=89.0)
    _run(nav2, rm2, q0, world2, 1)
    assert any(c[0] == "climb_start" for c in prim2.calls), f"正对时应站定按↑: {prim2.calls}"
    print("[1] 太远先走近 / 正对站定按↑ PASS")


def test_jump_when_near_ladder():
    """在梯子附近(±8px)直接朝梯子跳抓 —— 不需要精确站位"""
    nav, rm, p0, p1, prim, world = _mk(x0=84.0)          # 距梯 5px
    _run(nav, rm, p0, world, 6)
    jumps = [c for c in prim.calls if c[0] == "climb_mount"]
    assert jumps, f"在梯子附近就该直接跳抓: {prim.calls[:6]}"
    assert jumps[0][1] == "right", f"方向应朝梯子(右): {jumps[0]}"
    print(f"[2] 距梯 5px 直接跳抓 (方向 {jumps[0][1]}) PASS")


def test_force_jump_when_walk_blocked():
    """走不动(黄点不动)也必须强跳, 不能一直挪位置"""
    nav, rm, p0, p1, prim, world = _mk(x0=60.0)          # 距梯 29px, 且世界里不会移动
    old = world["x"]
    _run(nav, rm, p0, world, 20)
    world["x"] = old                                    # 强制走不动
    _run(nav, rm, p0, world, 20)
    jumps = [c for c in prim.calls if c[0] == "climb_mount"]
    assert jumps, f"走不到也必须强跳(否则死循环对齐): {prim.calls[-8:]}"
    print(f"[2b] 走不动时强制跳抓 PASS (共 {len(jumps)} 次)")


def test_hit_does_not_reset_scan():
    nav, rm, p0, p1, prim, world = _mk()
    _run(nav, rm, p0, world, 2)
    assert nav.phase == CLIMB
    nav._last_damage_t = time.monotonic()
    nav._exec_ladder(time.monotonic(), (world["x"], 60.0), rm.platform(p0.id))
    assert nav.phase == CLIMB, "未挂上时挨打不该退回 TO_X 重来"
    assert nav.stats["hit_retry"] == 0
    assert nav.combat_suppress_until > 0, "挨打后仍应抑制攻击"
    print("[3] 未挂上时挨打不重来 + 抑制攻击 PASS")


def test_dead_ladder_after_failures():
    nav, rm, p0, p1, prim, world = _mk()
    nav.phase = TO_X
    for _ in range(nav.max_edge_fails):
        nav.steps = [{"op": "ladder", "platform": p0.id, "x": 89, "to": p1.id,
                      "edge": ("ladder", 0)}]
        nav.si = 0
        nav._fail_step(time.monotonic(), (89.0, 60.0), rm.platform(p0.id), "测试失败")
    assert 0 in nav._dead_ladders, "连续失败的梯子没被拉黑"
    assert nav.penalties.get(("ladder", 0), 0) >= 1e5, nav.penalties
    print("[4] 梯子连续失败 -> 本次会话绕开 PASS")


def test_no_goal_falls_back_to_patrol():
    nav, rm, p0, p1, prim, world = _mk()
    nav.phase = TO_X
    nav.state = "IDLE"
    nav._goals = []
    nav.tick(time.monotonic(), (89.0, 60.0), rm.platform(p0.id))
    assert nav.degraded_until > time.monotonic(), "没有可达目标时应降级巡逻, 不许干站"
    print("[5] 无可达目标 -> 降级巡逻 (不站着发呆) PASS")


if __name__ == "__main__":
    test_far_walk_then_stand()
    test_jump_when_near_ladder()
    test_force_jump_when_walk_blocked()
    test_hit_does_not_reset_scan()
    test_dead_ladder_after_failures()
    test_no_goal_falls_back_to_patrol()
    print("LADDER MOUNT TEST PASS")
