# -*- coding: utf-8 -*-
"""战斗控制逻辑 离线测试 (选目标/朝向锁/走杀反向)"""
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402

from combat.controller import CombatController  # noqa: E402


class FakeInj:
    def tap(self, name, ms=95.0):
        return True

    def key_down(self, name):
        return True

    def key_up(self, name):
        return True

    def hold(self, name, ms):
        return True


def _cc():
    cfg = {"macro": {"attack_interval_ms": 450, "attack_jitter": 0.18},
           "features": {}, "mob": {}}
    cc = CombatController(cfg, FakeInj(), None, random.Random(0))
    cc.engage = 170
    cc._center_coords = False          # 模板式: 左上角
    return cc


def test_select_target_front():
    cc = _cc()
    # 前(右)一只 + 后(左)一只 -> 应选前面
    cc._mobs = [{"x": 70, "y": 90, "w": 30, "h": 30, "name": "back", "conf": .9},
                {"x": 120, "y": 90, "w": 30, "h": 30, "name": "front", "conf": .9}]
    f = np.full((200, 200, 3), 20, np.uint8)
    t = cc.select_target(f, "right")
    assert t is not None and t["name"] == "front", t
    print("[1] select front PASS", t["name"])


def test_direction_lock():
    cc = _cc()
    cc._mobs = [{"x": 60, "y": 90, "w": 30, "h": 30, "name": "back", "conf": .9}]
    f = np.full((200, 200, 3), 20, np.uint8)
    side = cc.try_turn(f, "right", now=2.0)     # 背后有怪 -> 转身 (越过 turn_gap)
    assert side == "left", side
    assert cc.can_turn(2.0 + cc.dir_lock_s * 0.5) is False, "朝向锁期内不应可转"
    assert cc.can_turn(2.0 + cc.dir_lock_s + 0.01) is True
    print("[2] direction_lock PASS side=", side, "lock=", cc.dir_lock_s)


def test_reverse_after_attack():
    cc = _cc()
    # 目标在右且很近 -> 攻击后往左退
    mob = {"x": 120, "y": 90, "w": 30, "h": 30, "name": "near", "conf": .9}
    cc._mobs = [mob]
    cc._target = mob
    cc._locked_target = mob
    cc._target_status = "locked"
    f = np.full((200, 200, 3), 20, np.uint8)
    rv = cc.note_attack(now=1.0, frame=f, facing="right")
    assert rv == "left", rv
    # 冷却期内不再退
    assert cc.note_attack(now=1.0 + cc.reverse_cd_s * 0.5, frame=f, facing="right") is None
    assert cc.observing(1.0 + cc.post_observe_s * 0.5) is True
    print("[3] walk_attack_reverse PASS rv=", rv)


def test_target_state_machine():
    cc = _cc()
    assert cc.route_first_attack is True
    cc.target_lock_radius = 160
    cc.target_acquire_scans = 2
    cc.target_lost_scans = 5
    anchor = (100.0, 100.0)
    mob_a = {"x": 120, "y": 90, "w": 30, "h": 30,
             "name": "A", "conf": .9}

    assert cc.owns_movement is False, cc.target_status
    # 新目标必须连续两个真实扫描帧确认；同一 scan_id 重复消费不推进。
    cc._target_unreachable_since = 99.0
    assert cc._update_target_from_scan([mob_a], anchor, 1) is None
    assert cc._target_acquire_n == 1
    assert cc._target_status == "acquiring"
    assert cc.owns_movement is False
    assert cc._update_target_from_scan([mob_a], anchor, 1) is None
    assert cc._target_acquire_n == 1
    assert cc._update_target_from_scan([mob_a], anchor, 2) is mob_a
    assert cc.has_active_target is True
    assert cc._target_status == "locked"
    assert cc.owns_movement is False
    assert cc._target_unreachable_since is None

    # 同名目标水平移动 100px 仍在 160px 找回半径内。
    mob_a2 = dict(mob_a, x=220)
    assert cc._update_target_from_scan([mob_a2], anchor, 3) is mob_a2
    assert cc.has_active_target is True

    # 中途出现异名怪不能偷走已锁目标。
    mob_b = dict(mob_a, name="B")
    assert cc._update_target_from_scan([mob_b], anchor, 4) is None
    assert cc.has_active_target is True
    assert cc._target_status == "missing"
    assert cc.owns_movement is False

    # 连续丢失 4 帧仍保留，第 5 帧才释放。
    for scan_id in range(5, 8):
        assert cc._update_target_from_scan([], anchor, scan_id) is None
        assert cc.has_active_target is True
    assert cc._update_target_from_scan([], anchor, 8) is None
    assert cc.has_active_target is False
    assert cc._target_status == "lost"
    assert cc.owns_movement is False
    for terminal in ("searching", "lost", "unreachable", "killed"):
        cc._target_status = terminal
        assert cc.owns_movement is False, terminal
    print("[4] 路线优先目标锁 2帧获取/同名160px找回/5帧丢失 PASS")


def test_route_first_rejects_outside_attack_rect():
    cc = _cc()
    cc.engage = 150
    cc.band_y = 80
    anchor = (100.0, 100.0)

    far = {"x": 300, "y": 90, "w": 30, "h": 30,
           "name": "far", "conf": .9}       # 中心 (315,105), dx=215
    assert cc._update_target_from_scan([far], anchor, 1) is None
    assert cc._target_acquire_n == 0
    assert cc._target_status == "searching"

    high = {"x": 90, "y": 220, "w": 30, "h": 30,
            "name": "high", "conf": .9}     # 中心 (105,235), dy=135
    assert cc._update_target_from_scan([high], anchor, 2) is None
    assert cc._target_acquire_n == 0
    assert cc._target_status == "searching"
    assert cc.has_active_target is False
    assert cc.owns_movement is False

    # 左右都在框内时都可锁; 背后的近距离目标同样有资格。
    behind = {"x": 55, "y": 90, "w": 30, "h": 30,
              "name": "behind", "conf": .9}  # 中心 (70,105), dx=-30
    assert cc._update_target_from_scan([behind], anchor, 3) is None
    assert cc._target_status == "acquiring"
    assert cc._update_target_from_scan([behind], anchor, 4) is behind
    assert cc._target_status == "locked"
    assert cc.owns_movement is False
    print("[5] 路线优先只锁攻击框内目标/远处和上下层忽略 PASS")


def test_live_target_not_killed_by_observer_or_attack_count():
    cc = _cc()
    target = {"x": 120, "y": 90, "w": 30, "h": 30,
              "name": "live", "conf": .9}
    cc._target = target
    cc._locked_target = target
    cc._target_status = "locked"
    cc._target_atk = 99
    f = np.full((200, 200, 3), 20, np.uint8)

    def _must_not_call(_frame):
        raise AssertionError("ensure_target 不应调用血条死亡判定")

    cc.observer.update_death = _must_not_call
    assert cc.ensure_target(f, "right", 1.0) is True
    assert cc.has_active_target is True
    print("[6] 活目标不因血条/攻击次数被判死 PASS")


def test_mob_near():
    cc = _cc()
    f = np.full((200, 200, 3), 20, np.uint8)
    cc._mobs = [{"x": 120, "y": 90, "w": 30, "h": 30, "name": "n", "conf": .9}]
    assert cc.mob_near(f) is True
    cc._mobs = [{"x": 400, "y": 90, "w": 30, "h": 30, "name": "far", "conf": .9}]
    assert cc.mob_near(f) is False
    print("[4] mob_near PASS")


def test_min_mobs():
    cc = _cc()
    cc.attack_on_mob = True
    cc.attack_min_mobs = 2
    f = np.full((200, 200, 3), 20, np.uint8)
    cc._mobs = [{"x": 120, "y": 90, "w": 30, "h": 30, "name": "a", "conf": .9}]
    assert cc.in_range(f) is False                 # 只有 1 只, 需 ≥2
    cc._mobs.append({"x": 130, "y": 90, "w": 30, "h": 30, "name": "b", "conf": .9})
    assert cc.in_range(f) is True
    print("[5] min_mobs PASS")


def test_sides_in_range():
    cc = _cc()
    f = np.full((200, 200, 3), 20, np.uint8)     # 参考点 = 画面中心 (100,100)
    cc._mobs = [{"x": 60, "y": 90, "w": 30, "h": 30, "name": "L", "conf": .9},
                {"x": 120, "y": 90, "w": 30, "h": 30, "name": "R", "conf": .9}]
    nl, nr = cc.sides_in_range(f)
    assert (nl, nr) == (1, 1), (nl, nr)          # 左右各一只 -> 夹怪
    cc._mobs = [{"x": 120, "y": 90, "w": 30, "h": 30, "name": "R", "conf": .9}]
    assert cc.sides_in_range(f) == (0, 1), cc.sides_in_range(f)
    cc._mobs = []
    assert cc.sides_in_range(f) == (0, 0)
    print("[7] sides_in_range PASS")


def test_travel():
    cc = _cc()
    cc.travel_keys = ["shift", "space"]
    cc.travel_gap_s = 0.5
    f = np.full((200, 200, 3), 20, np.uint8)
    cc._mobs = [{"x": 100, "y": 90, "w": 30, "h": 30, "name": "m", "conf": .9}]
    assert cc.travel_due(f, 10.0) is None          # 有怪不赶路
    cc._mobs = []
    assert cc.travel_due(f, 10.0) == "shift"
    assert cc.travel_due(f, 10.6) == "space"
    assert cc.travel_due(f, 10.7) is None          # 间隔内不重复
    print("[6] travel PASS")


def test_mob_crop_attack_range():
    """[8] 怪物**扫描区 = 攻击范围**(+余量), 不再是 ±220 方块 (用户要求)

    攻击范围 = 横向 ±engage_range × 纵向 ±engage_band_y; 旧方块会在上下多扫 ~70px,
    识别到"够不着"的怪 (站着挥空/追怪绕远)。detect_range=square 可回旧行为。
    """
    cc = _cc()
    cc.detector = object()               # 非 None 即可 (只测裁剪几何)
    cc.engage = 170
    cc.band_y = 150
    cc.detect_margin = 40
    cc._player_xy = (500, 400)
    f = np.full((1080, 1920, 3), 20, np.uint8)
    cc.detect_range = "attack"
    sub, ox, oy = cc._mob_crop(f)
    assert (ox, oy) == (290, 210), (ox, oy)          # 500-(170+40), 400-(150+40)
    assert sub.shape[:2] == (380, 420), sub.shape    # 高 2*(150+40), 宽 2*(170+40)
    cc.detect_range = "square"                        # 旧行为: ±min(max(200,engage+margin),420)=±220
    sub2, ox2, oy2 = cc._mob_crop(f)
    assert (ox2, oy2) == (280, 180), (ox2, oy2)
    assert sub2.shape[:2] == (440, 440), sub2.shape
    print("[8] 怪物扫描区=攻击范围 PASS  attack 420x380 / square 440x440")


if __name__ == "__main__":
    test_select_target_front()
    test_direction_lock()
    test_reverse_after_attack()
    test_target_state_machine()
    test_route_first_rejects_outside_attack_rect()
    test_live_target_not_killed_by_observer_or_attack_count()
    test_mob_near()
    test_min_mobs()
    test_sides_in_range()
    test_travel()
    test_mob_crop_attack_range()
    print("COMBAT TEST PASS")
