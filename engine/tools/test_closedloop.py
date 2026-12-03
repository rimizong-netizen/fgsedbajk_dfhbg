# -*- coding: utf-8 -*-
"""走步紧循环 + 每条边重新规划 的离线测试 (对齐 Mdd)

Mdd 参考 (反编译确认):
  _walk_to_x: while: 读小地图黄点 -> |x-target|<=tol 就停 -> key_down -> sleep(0.03)
              即 **30ms 走一小步、每步重读坐标**, 循环在函数内部, 不回主循环
  execute_navigation_step: 每条边都 plan_path -> 只执行首条边 -> 重新观察再 plan

我们要的两件事:
  [1] 一次 nav.tick 里就能把人走到位 (期间 dot_src 被重读多次), 不是"走一小段
      就交回主循环(0.6s)再走一小段" —— 后者会过冲->回头->又过冲 = 走路呆傻
  [2] 走到目标后方向键松开 (不冲过目标点)
  [3] 每条边用"当前位置"重算路线 (计划不会过期); 没有 dot_src 时保持老行为

用法: python tools/test_closedloop.py
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from nav.executor import Navigator, TO_X  # noqa: E402
from route.model import Platform, Link  # noqa: E402
from route import RouteMap  # noqa: E402


class FakePrim:
    """会"真的移动"的假注入器: walk_start 按住方向 -> 每次读坐标时按住多久走多远"""
    def __init__(self, sim):
        self.sim = sim
        self.dir = None
        self.ops = []

    def walk_start(self, d):
        if self.dir != d:
            self.dir = d
            self.ops.append(("wstart", d))
        return True

    def walk_stop(self):
        self.dir = None
        self.ops.append(("wstop",))

    def walk_repress(self, d):
        self.dir = d
        self.ops.append(("wrep", d))
        return True

    def walk(self, d, ms):
        self.dir = d
        self.ops.append(("walk", d, ms))
        return True

    def jump(self, ms=0.0):
        self.ops.append(("jump", ms))
        return True

    def jump_move(self, d, ms):
        self.ops.append(("jmove", d, ms))
        return True

    def key_down(self, k):
        self.ops.append(("down", k))
        return True

    def key_up(self, k):
        self.ops.append(("up", k))
        return True

    def key_tap(self, k, ms=90.0):
        self.ops.append(("tap", k))
        return True

    def attack(self, n=1, interval_ms=450.0):
        return True

    def climb(self, d, ms):
        return True

    def key_up_pair(self, *a):
        return True


def _rm():
    rm = RouteMap("cl")
    rm.platforms = [Platform(0, 0, 200, 100)]     # (id, x0, x1, y)
    return rm


def _cfg():
    return {"burst_ms": 100, "air_ms": 520, "tol_px": 5, "step_timeout_s": 3.0,
            "max_retries": 2, "jump_hold_ms": 260, "debug": False}


def test_tight_walk_loop():
    """[1][2] 一次 tick 走到位 + 多次重读 + 到位松方向键"""
    rm = _rm()
    world = {"x": 10.0, "reads": 0}

    def dot_src():
        world["reads"] += 1
        if sim.dir:                       # 按着方向就往前走 (~3px/30ms)
            world["x"] += 3 if sim.dir == "right" else -3
            world["x"] = min(200.0, max(0.0, world["x"]))
        p = rm.snap_point(world["x"], 100.0, marker=True)
        return (world["x"], 100.0), p

    sim = FakePrim(None)
    sim.sim = world
    nav = Navigator(rm, _cfg(), sim, dot_src=dot_src)
    nav.goal = type("G", (), {"platform": 0, "x": 95})()
    nav.goal_i = 0
    nav.steps = [{"op": "walk", "platform": 0, "to_x": 95,
                  "edge": ("walk", 0, 95)}]
    nav.si, nav.state = 0, "WALK"

    t0 = time.monotonic()
    # 一个 tick 走不完也没关系 (预算 0.45s), 关键是每 tick 都在推进且**到位就停**;
    # tick 之间要真睡一下 —— 导航内部按真实时间设了 _t_next 节流(50ms), 忙等会让
    # 后面的 tick 全被节流拦掉
    for i in range(6):
        nav.tick(time.monotonic(), (world["x"], 100.0), rm.platform(0))
        if nav.stats.get("arrive", 0) >= 1:      # 到达后会立刻选下一站 -> 用计数判
            break
        time.sleep(0.08)
    spent = time.monotonic() - t0
    x_arrived = world["x"]

    assert nav.stats.get("arrive", 0) >= 1, f"没走到位 (x={world['x']}, {nav.stats})"
    assert world["reads"] >= 3, f"紧循环应多次重读坐标, 实际 {world['reads']} 次"
    assert abs(x_arrived - 95) <= 6, f"没停在目标点: x={x_arrived:.0f} (目标95)"
    assert sim.dir is None, f"到位后方向键还按着 (会冲过目标点): dir={sim.dir}"
    assert spent < 3.0, f"走到位应 <3s, 实际 {spent:.2f}s"
    print(f"[1][2] 紧循环 PASS  x=10->{x_arrived:.0f} (目标95) 重读{world['reads']}次 "
          f"耗时{spent:.2f}s 到位松键")


def test_tight_walk_no_source_fallback():
    """没有 dot_src -> 走一步就交回主循环 (离线测试/无采集的兼容路径)"""
    rm = _rm()
    sim = FakePrim(None)
    nav = Navigator(rm, _cfg(), sim, dot_src=None)
    nav.goal = type("G", (), {"platform": 0, "x": 95})()
    nav.goal_i = 0
    nav.steps = [{"op": "walk", "platform": 0, "to_x": 95,
                  "edge": ("walk", 0, 95)}]
    nav.si, nav.state = 0, "WALK"
    nav.tick(time.monotonic(), (10.0, 100.0), rm.platform(0))
    assert nav.si == 0, "老路径不该在一个 tick 内走完 (保持交回主循环)"
    assert ("wstart", "right") in sim.ops, "应该按住方向"
    print("[3] 无 dot_src -> 走一步交回主循环 PASS")


def test_edge_replan():
    """[4] 每条边用当前位置重算 (计划不过期); 无 dot_src 时不接管"""
    rm = _rm()
    world = {"x": 70.0}

    def dot_src():
        p = rm.snap_point(world["x"], 100.0, marker=True)
        return (world["x"], 100.0), p

    sim = FakePrim(None)
    nav = Navigator(rm, _cfg(), sim, dot_src=dot_src)
    nav.goal = type("G", (), {"platform": 0, "x": 195})()
    nav.goal_i = 0
    nav.steps = [{"op": "walk", "platform": 0, "to_x": 40,
                  "edge": ("walk", 0, 40)},       # 旧计划的第一条边 (跟新位置无关)
                 {"op": "walk", "platform": 0, "to_x": 195,
                  "edge": ("walk", 0, 195)}]
    nav.si = 0
    ok = nav._replan_edge(time.monotonic(), (70.0, 100.0), rm.platform(0))
    assert ok, "_replan_edge 应成功"
    assert nav.steps[0]["to_x"] != 40, "重算后的首条边不该还是旧位置的边"
    assert nav.steps[0]["platform"] == 0, "首条边应从当前平台出发"
    print(f"[4] 每条边重规划 PASS  首条边 to_x={nav.steps[0]['to_x']} (位置 x=70)")

    nav2 = Navigator(rm, _cfg(), FakePrim(None))    # 无 dot_src -> 老行为
    nav2.goal = nav.goal
    nav2.steps = list(nav.steps)
    nav2.si = 0
    assert nav2._replan_edge(time.monotonic(), (70.0, 100.0), rm.platform(0)) is False, \
        "无 dot_src 时不该接管 (保持老的整条清单执行)"


def test_replan_no_satisfied_walk_livelock():
    """[5] 活锁回归 (2026-10-14 实机 p8→203 "又原地不动了"):

    旧 bug: 执行器到达判定是 |x-to_x| <= tol_px(5), 但 find_route 只有落点与动作
    锚点**精确**相等才省略前置 walk。口径不一致 -> "walk 到位(容差内) -> 每条边
    重规划又算出同一段 walk -> 下一 tick 立刻又到位" 无限循环, 一个方向键都不按,
    日志疯狂刷 到达/换边规划/走, 只能等 watchdog 随机动作碰巧挪到精确锚点才脱困。
    """
    rm = RouteMap("lt")
    rm.platforms = [Platform(0, 0, 200, 100), Platform(1, 100, 200, 80)]
    rm.links = [Link(1, "jump", 0, 190, 1, 195)]
    x = 194.0                       # 距起跳锚点 _takeoff_x=198 差 4px (容差内但不精确)

    def dot_src():
        return (x, 100.0), rm.snap_point(x, 100.0, marker=True)

    nav = Navigator(rm, _cfg(), FakePrim(None), dot_src=dot_src)
    nav.goal = type("G", (), {"platform": 1, "x": 195})()
    nav.goal_i = 0
    nav.steps = [{"op": "walk", "platform": 0, "to_x": 198,
                  "edge": ("walk", 0, 198)},
                 {"op": "jump", "platform": 0, "from_x": 198, "to": 1, "to_x": 195,
                  "edge": ("link", 1)}]
    nav.si = 0
    ok = nav._replan_edge(time.monotonic(), (x, 100.0), rm.platform(0))
    assert ok, "_replan_edge 应成功"
    assert nav.steps[0]["op"] == "jump", \
        f"容差内的前置 walk 应被跳过 (否则活锁), 实际 steps={nav.steps}"
    # 反复重规划也不该把同一段 walk 又算回来 —— 这正是旧 bug 的循环体
    for _ in range(3):
        ok = nav._replan_edge(time.monotonic(), (x, 100.0), rm.platform(0))
        assert ok and nav.steps[0]["op"] == "jump", \
            f"重规划把容差内的 walk 又算回来了 (活锁复发): {nav.steps}"
    print("[5] 活锁回归 PASS  容差内前置 walk 被跳过 -> 首条边=jump (循环体消除)")


def test_goal_walk_within_tol_finishes():
    """[6] 同平台目标已在容差内 -> 重规划应直接到站, 而不是无限走同一段"""
    rm = _rm()
    world = {"x": 94.0}

    def dot_src():
        return (world["x"], 100.0), rm.snap_point(world["x"], 100.0, marker=True)

    nav = Navigator(rm, _cfg(), FakePrim(None), dot_src=dot_src)
    nav.goal = type("G", (), {"platform": 0, "x": 96})()   # 距 94 差 2px <= tol 5
    nav.goal_i = 0
    nav.steps = [{"op": "walk", "platform": 0, "to_x": 40, "edge": ("walk", 0, 40)}]
    nav.si = 0
    ok = nav._replan_edge(time.monotonic(), (94.0, 100.0), rm.platform(0))
    assert ok, "_replan_edge 应成功"
    assert nav.goal is None and nav.stats.get("arrive", 0) >= 1, \
        "容差内的 goal walk 应直接到站 (goal 清空 + arrive+1)"
    print("[6] 容差内 goal walk 直接到站 PASS")


def test_link_no_arrive_replan_livelock():
    """[8] 平接(link) 活锁回归 (2026-10-14 实机 "平接p2→p3 (152→154)" 卡死):

    执行器对 link 的到达判定带 ±1 台阶容差 (x=152 落在 p3.x0-1), 重规划若只跳 walk
    不跳 link -> 又推出同一条 link -> 无限刷 到达/换边规划, 一个键都不按, 只能靠打怪
    把角色挤过去。修法: 两边共用 _step_arrived。
    """
    rm = RouteMap("lk")
    p2 = rm.add_platform(145, 153, 100)
    p3 = rm.add_platform(153, 170, 100)
    rm.add_link("walk", 152, 100, 154, 100)      # 平接 p2→p3 (152→154)

    def dot_src():
        return (152.0, 100.0), rm.snap_point(152.0, 100.0, marker=True)

    nav = Navigator(rm, _cfg(), FakePrim(None), dot_src=dot_src)
    nav.goal = type("G", (), {"platform": p3.id, "x": 160})()
    nav.goal_i = 0
    nav.steps = [{"op": "link", "platform": p2.id, "from_x": 152, "to": p3.id,
                  "to_x": 154, "edge": ("link", 1)},
                 {"op": "walk", "platform": p3.id, "to_x": 160,
                  "edge": ("walk", 0, 160)}]
    nav.si = 0
    ok = nav._replan_edge(time.monotonic(), (152.0, 100.0), rm.platform(p2.id))
    assert ok, "_replan_edge 应成功"
    assert nav.steps[0]["op"] != "link", \
        f"平接已在容差内 -> 必须跳过, 否则活锁; 实际 steps={nav.steps}"
    # 反复重规划也不该把 link 又算回来 (旧 bug 的循环体)
    for _ in range(3):
        ok = nav._replan_edge(time.monotonic(), (152.0, 100.0), rm.platform(p2.id))
        assert ok and nav.steps[0]["op"] != "link", f"平接活锁复发: {nav.steps}"
    print("[8] 平接活锁回归 PASS  容差内 link 被跳过 -> 首条边不是 link")


def test_ladder_wrong_platform_soft_fail():
    """[9] 爬梯前站错平台 -> 软失败重寻路 (不再朝梯位怼墙)

    2026-10-14 实机: 计划是 p8 的梯子 (x=201), 人被怪打退到 p6 -> `_exec_ladder` 的
    对位阶段一直朝 201 按右, p6 尽头是墙 -> 3.6s 一动不动, 只能等"卡死"超时。
    """
    rm = RouteMap("ld")
    lo = rm.add_platform(0, 200, 100)          # 梯子所在平台 (下层)
    hi = rm.add_platform(0, 200, 60)           # 上层
    rm.add_ladder(100, 60, 100, 100)
    other = rm.add_platform(210, 260, 100)     # 被怪打退到的别的平台

    nav = Navigator(rm, _cfg(), FakePrim(None),
                    dot_src=lambda: ((220.0, 100.0), rm.platform(other.id)))
    nav.goal = None
    nav.steps = [{"op": "ladder", "platform": lo.id, "to": hi.id, "x": 100,
                  "edge": ("ladder", 0)}]
    nav.si = 0
    nav.phase = TO_X
    for _ in range(5):                          # 需持续 0.3s 才认 -> 多跑几拍
        if not nav.steps:                       # 软失败后 _replan 清了清单 (goal=None)
            break
        nav._exec_ladder(time.monotonic(), (220.0, 100.0), rm.platform(other.id))
        time.sleep(0.12)
    assert nav.stats["step_fail"] >= 1, f"站错平台应软失败: {nav.stats}"
    assert nav._edge_fails == {}, f"软失败不该给边记账: {nav._edge_fails}"
    print("[9] 爬梯前站错平台软失败 PASS (不记账, 不怼墙)")


if __name__ == "__main__":
    test_tight_walk_loop()
    test_tight_walk_no_source_fallback()
    test_edge_replan()
    test_replan_no_satisfied_walk_livelock()
    test_goal_walk_within_tol_finishes()
    test_link_no_arrive_replan_livelock()
    test_ladder_wrong_platform_soft_fail()
    print("CLOSED-LOOP TEST PASS")
