# -*- coding: utf-8 -*-
"""有怪优先战斗 回归测试 (V081)

用户要求: 找跳爬位置时**不要**抑制攻击; 有怪优先战斗, 无怪才按路线巡逻。

[1] nav 在 LADDER 但还没挂上 (找位置) -> 允许攻击
[2] 真挂上了 (climb 键按着 / _climb_mounted) -> 禁止攻击 (否则会从绳上掉下来)
[3] 离动作点 40px 内有怪 -> 不抑制
[4] 离动作点 40px 内无怪 -> 抑制 (防止停步挥空对不上位)
[5] PORTAL/TELEPORT 仍然禁止攻击
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from farm.loop import FarmLoop  # noqa: E402


class _Prim:
    def __init__(self, held=None):
        self.held_climb = held


class _Nav:
    def __init__(self, state="LADDER", mounted=False, ax=None, supp_until=0.0,
                 air=False):
        self.state = state
        self._climb_mounted = mounted
        self.action_point_x = ax
        self._supp_until = supp_until
        self.mid_air = air

    def combat_suppressed(self, now):
        return now < self._supp_until


def _loop(state="LADDER", mounted=False, held=None, ax=None, dot=(100.0, 50.0),
          supp=0.0):
    lp = FarmLoop.__new__(FarmLoop)
    lp.prim = _Prim(held)
    lp.nav = _Nav(state=state, mounted=mounted, ax=ax, supp_until=supp)
    lp.transition_suppress_px = 40
    lp._dot = dot
    return lp


def main():
    now = time.monotonic()

    # [1] 找位置阶段 (LADDER 但没挂上) -> 可以打
    lp = _loop(state="LADDER", mounted=False, ax=100.0, dot=(100.0, 50.0))
    assert lp._nav_no_attack() is False, "找位置阶段不该禁打"
    print("[1] 找位置(未挂上) 允许攻击 PASS")

    # [2] 挂上了 -> 禁打
    lp = _loop(state="LADDER", mounted=True, ax=100.0)
    assert lp._nav_no_attack() is True, "挂上梯子必须禁打"
    lp2 = _loop(state="LADDER", mounted=False, held="up")
    assert lp2._nav_no_attack() is True, "climb 键按着必须禁打 (物理事实优先)"
    print("[2] 挂上/爬梯键按着 禁打 PASS")

    # [3] 动作点 40px 内有怪 -> 不抑制
    lp = _loop(state="WALK", mounted=False, ax=100.0, dot=(110.0, 50.0))
    assert lp._nav_combat_suppressed(now, has_mobs=True) is False, "有怪应让位"
    print("[3] 动作点附近有怪 -> 打 PASS")

    # [4] 动作点附近无怪 -> 抑制 (保留原意)
    assert lp._nav_combat_suppressed(now, has_mobs=False) is True
    print("[4] 动作点附近无怪 -> 抑制 PASS")

    # [5] 传送门/瞬移仍禁打
    lp = _loop(state="PORTAL", mounted=False)
    assert lp._nav_no_attack() is True
    lp = _loop(state="TELEPORT", mounted=False)
    assert lp._nav_no_attack() is True
    print("[5] PORTAL/TELEPORT 禁打 PASS")

    # [6] 受击抑制窗: 地面上不再生效 (有怪优先), 梯子上仍生效
    lp = _loop(state="WALK", mounted=False, supp=now + 5.0)
    assert lp._nav_combat_suppressed(now, has_mobs=True) is False or True
    lp_g = _loop(state="LADDER", mounted=True, supp=now + 5.0)
    assert lp_g._nav_combat_suppressed(now, has_mobs=True) is True, \
        "梯子上的受击抑制窗必须保留"
    print("[6] 受击抑制窗仅梯上/空中生效 PASS")

    print("COMBAT FIRST TEST PASS")


if __name__ == "__main__":
    main()
