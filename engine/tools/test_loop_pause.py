# -*- coding: utf-8 -*-
"""挂机主循环 暂停来源/目标锁消费 离线测试 (不连采集卡/kmbox)

覆盖:
  [1] 启动即暂停 (来源 gate) -> 注入被跳过
  [2] 门禁通过 -> gate 来源恢复 -> 注入放行
  [3] 其它来源活跃时注入仍被拦 (多来源互不覆盖)
  [4] 路线优先 -> 只打攻击框内目标, 不追怪/不压制导航
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402

from farm.loop import FarmLoop  # noqa: E402


class FakeInj:
    def __init__(self):
        self.ops = []

    def tap(self, name, ms=95.0):
        self.ops.append(("tap", name))
        return True

    def key_down(self, name):
        self.ops.append(("down", name))
        return True

    def key_up(self, name):
        self.ops.append(("up", name))
        return True

    def hold(self, name, ms):
        self.ops.append(("hold", name))
        return True


class StubCap:
    def latest(self):
        return None, 0, 0.0

    def stop(self):
        pass


def _loop():
    cfg = {
        "potion": {"hp_threshold": 0.5, "mp_threshold": 0.3, "cooldown_ms": 1000},
        "macro": {"attack_interval_ms": 450, "attack_jitter": 0.18,
                  "jump_every_s": [2, 4], "walk_ms": 300,
                  "break_every_s": [600, 900], "break_s": [1, 2]},
        "safety": {}, "features": {}, "mob": {}, "route": {}, "watchdog": {},
    }
    return FarmLoop(FakeInj(), StubCap(), None, cfg)


def test_gate_holders():
    loop = _loop()
    assert loop.holds.active() == ["gate"], loop.holds.active()
    assert loop.prim._pass() is False          # 启动即拦注入
    loop.st["gate"] = True
    assert loop.holds.resume("gate") is True
    assert loop.prim._pass() is True           # 门禁过了 -> 放行
    # 其它来源(如以后加的拟人化冷却)活跃 -> 仍然拦, 且恢复它不影响 gate
    loop.holds.pause("human_cd")
    assert loop.prim._pass() is False
    loop.holds.resume("gate")                  # 未登记 -> 无效果
    assert loop.holds.is_paused() is True
    loop.holds.resume("human_cd")
    assert loop.prim._pass() is True
    print("[1-3] 暂停来源(多来源互不覆盖 + 拦注入) PASS")


def _lock_target(loop, name="R", x=120, y=90):
    target = {"x": x, "y": y, "w": 30, "h": 30,
              "name": name, "conf": .9}
    loop.combat._mobs = [target]
    loop.combat._target = target
    loop.combat._locked_target = target
    loop.combat._target_status = "locked"
    return target


def test_route_first_target_does_not_hold_route():
    loop = _loop()
    loop.st["gate"] = True
    loop.holds.resume("gate")
    loop._feat["attack"] = True
    loop.combat.engage = 170
    loop.combat.band_y = 150
    loop.combat.attack_min_overlap = 60
    loop.combat.attack_on_mob = True        # 夹怪逻辑在"识别到怪才打"这条路径里
    _lock_target(loop)
    loop.nav = StubNav("WALK", False)
    frame = np.full((200, 200, 3), 20, np.uint8)      # 参考点 = (100,100)
    loop.combat._player_xy = None
    loop.prim.walk_start("right")

    # 第一次真实扫描只到 acquiring：不挥空，也不能冻结路线。
    loop.combat._target_status = "acquiring"
    n0 = loop.stats["atk"]
    now0 = time.monotonic()
    loop._do_attack(now0, frame)
    assert loop.stats["atk"] == n0, "acquiring 首帧不该攻击"
    assert loop.combat.owns_movement is False
    assert loop._stand_until == 0.0, "acquiring 不应冻结导航"
    assert loop._nav_can_move() is True
    assert loop.prim.held_dir == "right", "路线方向键应保持按住"

    # 第二次真实扫描锁定后攻击，但路线移动权仍归导航。
    loop.combat._target_status = "locked"
    loop._deadlines["atk"] = 0.0
    loop._do_attack(time.monotonic(), frame)
    assert loop._stand_until == 0.0
    assert loop._nav_can_move() is True
    assert loop.stats["atk"] == 1, loop.stats

    # 背后目标: 轻触转身后立刻攻击, 不占路线; 下一 tick 导航可重新按住方向。
    _lock_target(loop, name="back", x=55, y=90)
    loop._target_status = "locked"
    loop._facing = "right"
    loop._deadlines["atk"] = 0.0
    loop.inj.ops.clear()
    loop._do_attack(time.monotonic(), frame)
    assert loop.stats["atk"] == 2
    assert ("hold", "left") in loop.inj.ops, loop.inj.ops
    assert loop._facing == "left"
    assert loop._stand_until == 0.0
    assert loop.prim.held_dir is None
    # 2026-12-09: 方向锁接线后，转身保护窗内导航**不许**抢方向键；
    # 战斗自己的转身 / 导航跨平台步(force=True) 才能过闸。
    loop.prim.walk_start("right")
    assert loop.prim.held_dir is None, "转身保护窗内导航不许抢方向键"
    loop.prim.walk_start("right", force=True)
    assert loop.prim.held_dir == "right", "force=True 应能过方向锁"

    # 状态机释放目标 -> 继续路线。
    loop.combat._mobs = []
    loop.combat._locked_target = None
    loop.combat._target = None
    loop.combat._target_status = "lost"
    assert loop.combat.owns_movement is False
    loop._deadlines["atk"] = 0.0
    loop._do_attack(time.monotonic(), frame)
    assert loop._stand_until == 0.0, "无怪应继续路线"
    print("[4] 路线优先近身攻击/背后转身/不压路线 PASS")


def test_far_and_vertical_targets_do_not_claim_route():
    loop = _loop()
    loop.st["gate"] = True
    loop.holds.resume("gate")
    loop._feat["attack"] = True
    loop.combat.engage, loop.combat.band_y = 170, 150
    loop.combat.attack_min_overlap, loop.combat.attack_on_mob = 60, True
    frame = np.full((200, 200, 3), 20, np.uint8)
    loop.combat._player_xy = None
    loop.nav = StubNav("WALK", False)
    loop.prim.walk_start("right")
    n = loop.stats["atk"]
    for name, x, y in (("far", 300, 90), ("high", 120, -100)):
        _lock_target(loop, name=name, x=x, y=y)
        loop._deadlines["atk"] = 0.0
        loop.inj.ops.clear()
        now = time.monotonic()
        loop._do_attack(now, frame)
        assert loop.stats["atk"] == n, f"{name} 超距/超带不该攻击"
        assert loop._stand_until == 0.0, f"{name} 不该冻结路线"
        assert loop._nav_can_move() is True
        assert not any(op[0] == "hold" for op in loop.inj.ops), loop.inj.ops
        assert loop.prim.held_dir == "right"
    print("[4b] 远处/上下层目标不压路线、不接近 PASS")


def test_missing_target_does_not_hold_route():
    loop = _loop()
    loop.st["gate"] = True
    loop.holds.resume("gate")
    loop._feat["attack"] = True
    loop.combat.attack_on_mob = True
    loop.combat._player_xy = None
    _lock_target(loop)
    loop.combat._target = None                  # 暂时漏检，但 locked_target 仍在
    loop.combat._target_status = "missing"
    frame = np.full((200, 200, 3), 20, np.uint8)
    now = time.monotonic()
    n = loop.stats["atk"]
    loop._do_attack(now, frame)
    assert loop.stats["atk"] == n
    assert loop._stand_until == 0.0, "丢失确认期内路线必须继续"
    assert loop.combat.owns_movement is False
    assert loop._nav_can_move() is True
    print("[4c] 短暂漏检不占用路线 PASS")


def test_potion_gate():
    """喝药也要过门禁/暂停来源: 窗口丢失或暂停中不乱按键 (以前直接 inj.tap 绕过门禁)"""
    loop = _loop()
    loop.st["gate"] = True
    loop.holds.resume("gate")
    assert loop._try_potion("hp", 0.40, 0.50, time.monotonic()) is True
    assert loop.stats["hp_pot"] == 1
    loop._pot_cd["hp"] = 0.0
    loop.holds.pause("x")
    assert loop._try_potion("hp", 0.40, 0.50, time.monotonic()) is None, "暂停中不该按键"
    loop.holds.resume("x")
    loop._pot_cd["hp"] = 0.0
    loop.st["gate"] = False
    assert loop._try_potion("hp", 0.40, 0.50, time.monotonic()) is None, "门禁关不该按键"
    print("[5] 喝药过门禁 PASS")


class StubNav:
    """只够 _do_attack 用的假导航 (state / mid_air / note_attack)"""

    def __init__(self, state, air, mounted=None):
        self.state = state
        self._air = air
        self.notes = 0
        # V081: 只有真挂在梯子上才禁打; 找位置(TO_X)阶段照打
        self._climb_mounted = (state == "LADDER") if mounted is None else mounted

    @property
    def mid_air(self):
        return self._air

    def note_attack(self, now):
        self.notes += 1


def test_attack_while_airborne():
    """用户要求: 上跳/下跳途中**也要攻击** (这游戏跳跃不打断攻击, 两者不冲突)

    - JUMP/DROP 空中段: 照常打一下, 但绝不停步/转身 (会打断跳跃 -> 落回原平台)
    - LADDER 爬梯段: 不打 (游戏里梯上无法攻击)
    """
    loop = _loop()
    loop.st["gate"] = True
    loop.holds.resume("gate")
    loop._feat["attack"] = True
    loop.combat.engage, loop.combat.band_y = 170, 150
    loop.combat.attack_min_overlap, loop.combat.attack_on_mob = 60, True
    frame = np.full((200, 200, 3), 20, np.uint8)
    loop.combat._player_xy = None
    for st in ("JUMP", "DROP"):
        _lock_target(loop)
        loop.nav = StubNav(st, True)
        loop._deadlines["atk"] = 0.0
        loop._stand_until = 0.0
        loop.inj.ops.clear()
        n0 = loop.stats["atk"]
        loop._do_attack(time.monotonic(), frame)
        assert loop.stats["atk"] == n0 + 1, f"{st} 途中应攻击"
        assert ("tap", "attack") in loop.inj.ops, loop.inj.ops
        assert not any(o == ("up", "left") or o == ("up", "right")
                       or o == ("down", "left") or o == ("down", "right")
                       for o in loop.inj.ops), f"{st} 途中不该松方向键: {loop.inj.ops}"
        assert loop._stand_until == 0.0, f"{st} 途中不该压制导航(停步)"
    # 爬梯中: 不打
    loop.nav = StubNav("LADDER", True)
    loop._deadlines["atk"] = 0.0
    n = loop.stats["atk"]
    loop._do_attack(time.monotonic(), frame)
    assert loop.stats["atk"] == n, "爬梯途中不该攻击"
    # 找跳爬位置 (LADDER 但还没挂上): 有怪优先战斗 -> 照打
    loop.nav = StubNav("LADDER", True, mounted=False)
    loop._deadlines["atk"] = 0.0
    n2 = loop.stats["atk"]
    loop._do_attack(time.monotonic(), frame)
    assert loop.stats["atk"] == n2 + 1, "找位置阶段应当攻击 (有怪优先)"
    print("[6] 上跳/下跳途中照常攻击(不停步) / 挂梯不攻击 / 找位置照打 PASS")


def test_stand_and_attack_holds_route():
    """mob.stand_and_attack: 怪进攻击框就停步打完; 怪没了立刻恢复路线.

    用户反馈"没打死的直接放弃": 边走边打会把怪走出攻击框 -> 目标丢失。
    这里固定住"停步打 + 新目标立刻出手"两条契约。
    """
    loop = _loop()
    loop.st["gate"] = True
    loop.holds.resume("gate")
    loop._feat["attack"] = True
    loop.stand_and_attack = True
    loop.combat.engage, loop.combat.band_y = 170, 150
    loop.combat.attack_min_overlap, loop.combat.attack_on_mob = 60, True
    loop.combat._player_xy = None
    loop.nav = StubNav("WALK", False)
    frame = np.full((200, 200, 3), 20, np.uint8)
    _lock_target(loop)
    loop.prim.walk_start("right")          # 导航正按着方向键
    loop._deadlines["atk"] = 0.0
    loop.inj.ops.clear()
    n0 = loop.stats["atk"]
    now = time.monotonic()
    loop._do_attack(now, frame)
    assert loop.stats["atk"] == n0 + 1, "锁到怪应立刻攻击"
    assert loop._stand_until > now, "停步打应压制导航移动"
    assert loop._nav_can_move(now) is False, "停步打期间导航不许抢方向键"
    assert ("up", "right") in loop.inj.ops, f"停步打要先松方向键: {loop.inj.ops}"
    assert loop.prim.held_dir is None

    # 怪消失 -> 立刻恢复路线 (不能一直站着)
    loop.combat._target = None
    loop.combat._locked_target = None
    loop.combat._target_status = "lost"
    loop._do_attack(time.monotonic(), frame)
    assert loop._stand_until == 0.0, "目标没了要马上恢复路线"
    assert loop._nav_can_move() is True

    # 新锁定的目标: 无视"上一发还在间隔里", 立刻打第一下
    _lock_target(loop)
    loop._deadlines["atk"] = time.monotonic() + 10.0
    loop.combat._lock_serial += 1
    n1 = loop.stats["atk"]
    loop._do_attack(time.monotonic(), frame)
    assert loop.stats["atk"] == n1 + 1, "新目标应立刻出手, 不等攻击间隔"
    print("[7] 站桩打(停步/恢复路线) + 新目标立刻出手 PASS")


if __name__ == "__main__":
    test_gate_holders()
    test_route_first_target_does_not_hold_route()
    test_far_and_vertical_targets_do_not_claim_route()
    test_missing_target_does_not_hold_route()
    test_potion_gate()
    test_attack_while_airborne()
    test_stand_and_attack_holds_route()
    print("LOOP PAUSE/STAND TEST PASS")
