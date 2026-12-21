# -*- coding: utf-8 -*-
"""过渡动作战斗协同 + 逐图字段 离线测试 (对齐麦嘟嘟)

[1] nav 抑制窗 API (set_combat_suppress / combat_suppressed)
[2] nav.clear_before_action: 跳/下跳/平接=True; 爬梯只在 TO_X=True; 走=False
[3] nav.action_point_x: 过渡步给出出发点 x, 普通走步 None
[4] 受击重试 -> 自动开抑制窗 (麦嘟嘟 *_HIT_RETRY_COMBAT_SUPPRESS)
[5] loop._nav_combat_suppressed: 抑制窗 + 动作点范围 都算"别打"
[6] loop._do_attack: 抑制期间不攻击
[7] loop._clear_wait_ok: 过渡前清怪有上限, 到点放行走
[8] loop.apply_route_combat_params: 逐图 attack_range 覆盖全局攻击框
[9] PlayerPoint.set_roi_rect: 逐图 minimap_rect 裁剪 (含 pad / 可回退)
"""
import os
import sys
import time
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import numpy as np  # noqa: E402

import test_navigator as T  # noqa: E402
from nav.executor import CLIMB, TO_X  # noqa: E402
from vision.marker import PlayerPoint  # noqa: E402

JUMP_STEP = {"op": "jump", "platform": 0, "from_x": 78, "to": 2, "to_x": 330}
DROP_STEP = {"op": "drop", "platform": 0, "from_x": 90, "to": 2, "to_x": 110}
LADDER_STEP = {"op": "ladder", "platform": 0, "to": 1, "x": 50,
               "y_range": (40, 60)}
WALK_STEP = {"op": "walk", "platform": 0, "to_x": 120}


def _nav():
    nav, _world = T.mk(T.map_two_path(), (10, 60))
    return nav


class _Combat:
    # 假 CombatController：只回答"还有没有怪"

    def __init__(self, in_box=0, nearby=0, engage=420.0, band=80):
        self._in_box = in_box
        self._nearby = nearby
        self.engage = engage
        self.band_y = band

    def perception_snapshot(self):
        return {"mobs": [{}] * self._in_box,
                "mobs_all": [{}] * (self._in_box + self._nearby)}

    def ref_pt(self, frame):
        return (100.0, 50.0)

    def _c(self, m):
        return (300.0, 50.0)

    def n_mobs_in_range(self, frame):
        return self._in_box


def _loop(cfg=None):
    from tools.test_loop_pause import _loop as mk_loop
    lp = mk_loop()
    if cfg:
        for k, v in cfg.items():
            setattr(lp, k, v)
    return lp


def test_suppress_api():
    nav = _nav()
    t = time.monotonic()
    assert not nav.combat_suppressed(t)
    nav.set_combat_suppress(t, 0.5)
    assert nav.combat_suppressed(t), "设置后应处于抑制窗"
    assert nav.combat_suppressed(t + 0.4)
    assert not nav.combat_suppressed(t + 0.6), "窗口到期应自动解除"
    # 取 max: 短窗口不能覆盖长窗口
    nav.set_combat_suppress(t, 2.0)
    nav.set_combat_suppress(t, 0.2)
    assert nav.combat_suppressed(t + 1.0), "后设的短窗口不该缩短长窗口"
    print("[1] 抑制窗 API PASS")


def test_clear_before_action():
    nav = _nav()
    nav.si = 0
    nav.phase = TO_X
    for step, want in (
            (JUMP_STEP, True), (DROP_STEP, True), (LADDER_STEP, True),
            (WALK_STEP, False)):
        nav.steps = [step]
        assert nav.clear_before_action is want, (step["op"], nav.clear_before_action)
    nav.steps = [LADDER_STEP]
    nav.phase = CLIMB
    assert nav.clear_before_action is False, "已挂上梯子后不能再清怪(会打断爬升)"
    print("[2] clear_before_action PASS")


def test_action_point():
    nav = _nav()
    nav.si = 0
    nav.steps = [JUMP_STEP]
    assert nav.action_point_x == 78
    nav.steps = [DROP_STEP]
    assert nav.action_point_x == 90
    nav.steps = [WALK_STEP]
    assert nav.action_point_x is None
    nav.steps = []
    assert nav.action_point_x is None
    print("[3] action_point_x PASS")


def test_hit_retry_suppress():
    nav = _nav()
    nav.steps = [LADDER_STEP]
    nav.si = 0
    nav.phase = CLIMB          # 受击检查在爬升阶段 (TO_X 阶段还在对位)
    nav._climb_ref_y = None
    nav._t_act = time.monotonic()
    now = time.monotonic()
    nav._last_damage_t = now          # 模拟"刚被打"
    rm = nav.map
    plat = rm.platform(0)
    nav._exec_ladder(now, (50.0, 60.0), plat)
    assert nav.combat_suppressed(now), "受击重试后必须自动抑制攻击"
    print("[4] 受击重试 -> 抑制窗 PASS")


def test_loop_suppress():
    loop = _loop()
    loop.st["gate"] = True
    loop.holds.resume("gate")
    loop._feat["attack"] = True
    loop.combat.attack_on_mob = True
    nav = _nav()
    nav.state = "WALK"
    nav.steps = [JUMP_STEP]
    nav.si = 0
    loop.nav = nav
    now = time.monotonic()
    # 抑制窗内
    nav.set_combat_suppress(now, 1.0)
    loop._dot = (60.0, 60.0)
    assert loop._nav_combat_suppressed(now), "抑制窗内应判定为不打"
    # 清掉窗口后: 离动作点 78 还有 18px (<40) -> 仍抑制
    nav.combat_suppress_until = 0.0
    loop._dot = (60.0, 60.0)
    assert loop._nav_combat_suppressed(now), "动作点 40px 内不该停下挥空"
    # 离动作点 38px 之外 -> 不抑制
    loop._dot = (30.0, 60.0)
    assert not loop._nav_combat_suppressed(now), "离动作点够远应正常打"
    print("[5] loop 抑制判定 (窗口 + 动作点范围) PASS")


def test_do_attack_suppressed():
    loop = _loop()
    loop.st["gate"] = True
    loop.holds.resume("gate")
    loop._feat["attack"] = True
    loop.combat.attack_on_mob = True
    nav = _nav()
    nav.state = "WALK"
    nav.steps = [JUMP_STEP]
    nav.si = 0
    loop.nav = nav
    frame = np.full((200, 200, 3), 20, np.uint8)
    now = time.monotonic()
    nav.set_combat_suppress(now, 1.0)
    loop._dot = (60.0, 60.0)
    n0 = loop.stats["atk"]
    loop.inj.ops.clear()
    loop._do_attack(now, frame)
    assert loop.stats["atk"] == n0, "抑制窗内不该攻击"
    assert not any(op == ("tap", "attack") for op in loop.inj.ops), loop.inj.ops
    print("[6] 抑制期间不攻击 PASS")


def test_clear_wait():
    print("\n[7] 过渡前清怪：新语义（不再 3s 硬超时，改为确认清空 / 无伤害兜底 / 绝对上限）")
    loop = _loop()
    loop.clear_wait_s = 1.0
    loop.clear_max_wait_s = 60.0
    loop.no_dps_release_s = 15.0
    loop.combat_first = True
    loop.confirm_kill_frames = 2
    loop._hold()._clear_t0 = 0.0
    loop._hold().mobs_clear_n = 0
    loop._hold()._dps_hp = None
    loop._hold()._dps_t = 0.0
    loop._hold().clear_gave_up = False
    loop._hold()._clear_logged = False
    loop.st = {"hp": 500.0}
    loop.log = lambda m: None
    loop._frame = object()
    t = time.monotonic()

    # 无怪：第一次进入建立计时，第二帧即确认清空 -> 放行
    loop.combat = _Combat(in_box=0)
    assert loop._clear_wait_ok(t) is True, "第一次应开始等待"
    assert loop._clear_wait_ok(t + 0.1) is False, "连续 2 帧无怪 -> 清空放行"

    # 有怪：超过 clear_wait_s 也必须继续等（新语义，旧实现这里会放行）
    loop2 = _loop()
    loop2.clear_wait_s = 1.0
    loop2.clear_max_wait_s = 60.0
    loop2.no_dps_release_s = 15.0
    loop2.combat_first = True
    loop2.confirm_kill_frames = 2
    loop2._hold()._clear_t0 = 0.0
    loop2._hold().mobs_clear_n = 0
    loop2._hold()._dps_hp = None
    loop2._hold()._dps_t = 0.0
    loop2._hold().clear_gave_up = False
    loop2._hold()._clear_logged = False
    loop2.st = {"hp": 500.0}
    loop2.log = lambda m: None
    loop2._frame = object()
    loop2.combat = _Combat(in_box=1)
    t2 = time.monotonic()
    assert loop2._clear_wait_ok(t2) is True, "有怪：开始等"
    assert loop2._clear_wait_ok(t2 + 1.2) is True, "超过 1s 仍然要等（关键变化）"
    assert loop2._clear_wait_ok(t2 + 5.0) is True, "5s 仍在等"
    assert loop2._hold()._clear_t0 != 0.0, "超时不再把计时清零"

    # 无伤害 15s -> 兜底放行
    loop2._hold()._dps_hp = 500.0
    loop2._hold()._dps_t = t2
    assert loop2._clear_wait_ok(t2 + 16.0) is False, "15s 无伤害 -> 兜底放行"
    assert loop2._hold().clear_gave_up is True

    # 绝对上限
    loop3 = _loop()
    loop3.clear_wait_s = 1.0
    loop3.clear_max_wait_s = 10.0
    loop3.no_dps_release_s = 999.0
    loop3.combat_first = True
    loop3.confirm_kill_frames = 2
    loop3._hold()._clear_t0 = 0.0
    loop3._hold().mobs_clear_n = 0
    loop3._hold()._dps_hp = None
    loop3._hold()._dps_t = 0.0
    loop3._hold().clear_gave_up = False
    loop3._hold()._clear_logged = False
    loop3.st = {"hp": 500.0}
    loop3.log = lambda m: None
    loop3._frame = object()
    loop3.combat = _Combat(in_box=1)
    t3 = time.monotonic()
    assert loop3._clear_wait_ok(t3) is True
    assert loop3._clear_wait_ok(t3 + 11.0) is False, "达绝对上限 10s -> 放行"

    # 关闭清怪（clear_wait_s = 0）-> 立即不等
    loop4 = _loop()
    loop4.clear_wait_s = 0.0
    loop4.combat = _Combat(in_box=1)
    assert loop4._clear_wait_ok(time.monotonic()) is False, "关闭时不等"
    print("[7] 清怪等待：持续等 + 15s 无伤害兜底 + 绝对上限 PASS")


def test_route_attack_range():
    loop = _loop()
    loop.use_route_attack_range = True
    loop.stand_band_y = 80.0
    loop.combat.engage = 150.0
    loop.combat.band_y = 80.0
    rmap = SimpleNamespace(params={"attack_range_pixels": 250,
                                   "attack_range_height_pixels": 70})
    chg = loop.apply_route_combat_params({"file": "测试地图"}, rmap)
    assert loop.combat.engage == 250.0, loop.combat.engage
    assert loop.combat.band_y == 70.0, loop.combat.band_y
    assert loop.stand_band_y == 70.0
    assert chg, "应有变更说明"
    # 离谱值被夹住
    rmap.params = {"attack_range_pixels": 9999,
                   "attack_range_height_pixels": 9999}
    loop.apply_route_combat_params({}, rmap)
    assert loop.combat.engage == 420.0 and loop.combat.band_y == 180.0
    # 关掉开关 -> 不覆盖
    loop.use_route_attack_range = False
    loop.combat.engage = 150.0
    rmap.params = {"attack_range_pixels": 250}
    assert loop.apply_route_combat_params({}, rmap) == []
    assert loop.combat.engage == 150.0
    print("[8] 逐图 attack_range PASS")


def test_map_rect_crop():
    pp = PlayerPoint({})
    frame = np.zeros((100, 200, 3), np.uint8)
    frame[20:50, 10:60] = 200                 # 标记出目标区域
    dec = SimpleNamespace(box=(0, 0, 200, 100))
    pp.set_roi_rect((10, 20, 50, 30), pad=4)
    crop = pp.crop(frame, dec)
    assert crop is not None
    assert crop.shape[:2] == (38, 58), crop.shape    # h=30+8, w=50+8
    assert int(crop.max()) == 200, "裁到的区域应包含标记像素"
    assert pp.map_rect_info() == (10, 20, 50, 30, 4)
    # 回退全局 ROI
    pp.clear_roi_rect()
    assert pp.map_rect_info() is None
    crop2 = pp.crop(frame, dec)
    assert crop2 is None or crop2.shape[:2] != crop.shape[:2], \
        "清掉逐图 rect 后应回到全局 ROI 尺寸"
    print("[9] 逐图 minimap_rect 裁剪 PASS")


if __name__ == "__main__":
    test_suppress_api()
    test_clear_before_action()
    test_action_point()
    test_hit_retry_suppress()
    test_loop_suppress()
    test_do_attack_suppressed()
    test_clear_wait()
    test_route_attack_range()
    test_map_rect_crop()
    print("TRANSITION COMBAT TEST PASS")
