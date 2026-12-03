# -*- coding: utf-8 -*-
"""起跳对位回归: 到不了 ±3px 也必须能起跳 (贴边沿 / 无进展就地起跳)

三条铁律 (2026-10-13 "寻路怎么又变蠢了" 回归):
  1. 贴住/已过/贴到平台边沿 -> 立刻起跳
  2. **离起跳点还远(>6px)时不许"就地起跳"** —— 以前 10px 就硬跳, 从错位置跳出去
     必落错平台 -> 这条边被罚 -> "无可达目标 -> 本平台来回蹭"(= 变蠢)
  3. **没站在起跳平台上就不许跳** (x 已到位也不行): 台阶重叠处 1px 就是另一个平台,
     从邻台起跳必落错平台 -> 软失败重找路, 且不给这条边记账

用法: python tools/test_jump_align.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from nav.executor import Navigator, TO_X, WAIT   # noqa: E402
from route.model import RouteMap                 # noqa: E402


class FakePrim:
    def __init__(self):
        self.ops = []

    def walk_start(self, d):
        self.ops.append(("wstart", d))
        return True

    def walk_stop(self):
        self.ops.append(("wstop",))
        return True

    def walk_repress(self, d):
        self.ops.append(("wrep", d))
        return True

    def jump(self, ms):
        self.ops.append(("jump", ms))
        return True

    def jump_move(self, d, ms):
        self.ops.append(("jmove", d, ms))
        return True

    def jump_drop(self, ms):
        self.ops.append(("jdrop", ms))
        return True

    def climb(self, d, ms):
        self.ops.append(("climb", d, ms))
        return True

    def walk(self, d, ms):
        self.ops.append(("walk", d, ms))
        return True

    def key_tap(self, k):
        self.ops.append(("key", k))
        return True


def _rm():
    from route.model import Link, Platform
    rm = RouteMap("t")
    rm.platforms = [Platform(0, 0, 100, 100), Platform(1, 110, 200, 96)]
    rm.links = [Link(0, "jump", 0, 100, 1, 112)]
    return rm


def _fire(rm, plat_id, to_id, from_x, to_x, xs, on_plat=None):
    """把角色钉在 xs 上连续 tick -> 返回起跳时的 tick 下标 (None=没跳)

    on_plat: 角色"实际站在"的平台 id (默认=起跳平台); 用来造"站错平台"的场景。
    """
    prim = FakePrim()
    nav = Navigator(rm, {"burst_ms": 100, "air_ms": 520, "tol_px": 5,
                         "step_timeout_s": 3.0, "max_retries": 2,
                         "jump_hold_ms": 260}, prim)
    nav.steps = [{"op": "jump", "platform": plat_id, "to": to_id,
                  "from_x": from_x, "to_x": to_x, "edge": ("link", 0)}]
    nav.si, nav.state, nav.phase = 0, "JUMP", TO_X
    nav._attempts, nav._air = 0, False
    p = rm.platform(plat_id if on_plat is None else on_plat)
    t = 1000.0
    for i, x in enumerate(xs):
        t += 0.35
        nav.tick(t, (float(x), float(p.y)), p)
        if nav.phase == WAIT:
            return i, nav
    return None, nav


def test_jump_align():
    rm = _rm()
    # 贴住起跳点 / 已过起跳点(贴边、回弹) -> 立刻起跳
    assert _fire(rm, 0, 1, 100, 112, [100, 100])[0] == 0, "正常对位应第一 tick 起跳"
    assert _fire(rm, 0, 1, 100, 112, [106, 106])[0] == 0, "已过 6px 应立刻起跳"
    # 差 4px: 已在(画出来的)平台边沿容差内 -> 立刻起跳
    assert _fire(rm, 0, 1, 100, 112, [96, 96])[0] == 0, "贴到边沿应立刻起跳"
    # 差 5px 卡住: 在就地起跳半径(6px)内 -> 0.7s 没更近就地起跳
    assert _fire(rm, 0, 1, 100, 112, [95, 95, 95, 95])[0] is not None, \
        "差 5px 卡住应就地起跳"
    # 差 9px: 超出就地起跳半径 -> **不许硬跳**, 继续对位 (以前 10px 就跳 -> 落错平台)
    assert _fire(rm, 0, 1, 100, 112, [91, 91, 91, 91])[0] is None, \
        "差 9px 不该就地起跳 (硬跳必落错平台)"
    # 还差 30px (在正常走位) -> 不该乱跳
    assert _fire(rm, 0, 1, 100, 112, [70, 70, 70])[0] is None, "离得远不该起跳"
    print("[1] 起跳对位 (贴边/已过/5px就地/9px不跳/远不跳) PASS")

    # 没站在起跳平台上: x 已到位也不许跳 (站错平台) -> 不跳 + 软失败(不记边失败)
    i, nav = _fire(rm, 0, 1, 100, 112, [100, 100, 100], on_plat=1)
    assert i is None, "站错平台不该起跳"
    assert not nav._edge_fails, f"站错平台不该记边失败: {nav._edge_fails}"
    print("[2] 站错平台不许起跳 + 软失败不记账 PASS")

    # 走路到达也要"确实站在本步平台上": 人在邻台(x 够近) 不算到达
    nav2 = Navigator(rm, {"burst_ms": 100, "air_ms": 520, "tol_px": 5,
                          "step_timeout_s": 3.0, "max_retries": 2,
                          "jump_hold_ms": 260}, FakePrim())
    nav2.steps = [{"op": "walk", "platform": 0, "to_x": 100,
                   "edge": ("walk", 0, 100)},
                  {"op": "walk", "platform": 0, "to_x": 50,
                   "edge": ("walk", 0, 50)}]
    nav2.si, nav2.state = 0, "WALK"
    nav2.goal_i = 0
    nav2.goal = type("G", (), {"platform": 0, "x": 100})()
    nav2.tick(1000.0, (102.0, 96.0), rm.platform(1))   # x 差2px 但在平台1上
    assert nav2.si == 0, "站在邻台不该算到达 (si 应保持 0)"
    nav2.tick(1000.5, (99.0, 100.0), rm.platform(0))   # 回到平台0 -> 到达
    assert nav2.si == 1, "回到本步平台才算到达"
    print("[3] 走路到达需站对平台 PASS")

    # 站错平台 -> **不许走回去** (台阶间回去常是上坎 = 怼墙): 0.3s 后从当前位置
    # 重找路, 且不给这条边记账
    prim = FakePrim()
    nav3 = Navigator(rm, {"burst_ms": 100, "air_ms": 520, "tol_px": 5,
                          "step_timeout_s": 3.0, "max_retries": 2,
                          "jump_hold_ms": 260}, prim)
    nav3.steps = [{"op": "walk", "platform": 0, "to_x": 100,
                   "edge": ("walk", 0, 100)}]
    nav3.si, nav3.state = 0, "WALK"
    nav3.goal_i = 0
    nav3.goal = type("G", (), {"platform": 0, "x": 100})()
    t = 2000.0
    for _ in range(3):                       # 人在平台1上, 这一步属于平台0
        nav3.tick(t, (102.0, 96.0), rm.platform(1))
        t += 0.2
    assert not [o for o in prim.ops if o[0] == "wstart"], \
        f"站错平台不该往回走(怼墙): {prim.ops}"
    assert not nav3._edge_fails, f"站错平台不该记边失败: {nav3._edge_fails}"
    assert nav3.steps != [{"op": "walk", "platform": 0, "to_x": 100,
                           "edge": ("walk", 0, 100)}] or nav3.state != "WALK", \
        "应已重找路(换步/换状态)"
    print("[4] 站错平台不走回去(不怼墙) + 重找路不记账 PASS")


if __name__ == "__main__":
    test_jump_align()
    print("JUMP ALIGN TEST PASS")
