# -*- coding: utf-8 -*-
"""P0 修复回归：目标纵向不可达释放（P0-A）+ 最低攻击怪物数（P0-B）

审查（2026-10-24）发现：
  · `note_target_vertical_unreachable` / `_release_unreachable_target`
    **全项目没有调用者** -> mob.target_unreachable_timeout_s/cooldown_s 形同虚设，
    隔层/隔墙的怪一直占着锁；
  · `attack_min_mobs` 只被死函数 `in_range()` 消费，感知页设了不生效。

[1] tick_unreachable: 纵向超带持续 timeout -> 释放目标并进入冷却
[2] 冷却期内同名同位置的怪不会被重新锁定
[3] 纵向回到带内 -> 计时清零, 不释放
[4] 接线检查: _do_attack 里真的调了 tick_unreachable / attack_min_mobs
"""
import io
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
    cc.band_y = 80
    cc._center_coords = False
    cc.target_unreachable_timeout = 3.0
    cc.target_unreachable_cooldown = 2.0
    cc._player_xy = (100, 100)      # 角色参考点 (frame=None 时用 _player_xy)
    return cc


def test_release_after_timeout():
    cc = _cc()
    target = {"x": 90, "y": 300, "w": 30, "h": 30, "name": "far", "conf": .9}
    cc._locked_target = target
    cc._target = target
    t0 = 10.0
    cc.tick_unreachable(None, t0)                 # frame None -> 直接跳过
    assert cc._locked_target is not None, "frame 为空时不该动目标"
    cc.tick_unreachable(None, t0)
    # 用 frame=None 的路径拿不到 target_delta -> 用假 frame 走正常路径
    frame = np.full((400, 400, 3), 20, np.uint8)
    cc._player_xy = (100, 100)
    cc.tick_unreachable(frame, t0)                # 开始计时
    assert cc._locked_target is not None
    cc.tick_unreachable(frame, t0 + 1.0)          # 未到 3s
    assert cc._locked_target is not None, "超时前不该释放"
    cc.tick_unreachable(frame, t0 + 3.2)          # 超过 3s -> 释放
    assert cc._locked_target is None, "纵向超带 3s 应释放目标"
    print("[1] 纵向不可达超时释放 PASS")


def test_cooldown_blocks_relock():
    cc = _cc()
    target = {"x": 90, "y": 300, "w": 30, "h": 30, "name": "far", "conf": .9}
    cc._locked_target = target
    cc._target = target
    frame = np.full((400, 400, 3), 20, np.uint8)
    cc._player_xy = (100, 100)
    cc.tick_unreachable(frame, 10.0)
    cc.tick_unreachable(frame, 13.2)
    assert cc._locked_target is None
    now = 13.2
    assert cc._ignored_target(target, now) is True, "冷却期内应拉黑同名同位目标"
    assert cc._ignored_target(target, now + 2.1) is False, "冷却到期应解禁"
    print("[2] 释放后冷却拉黑 PASS")


def test_reset_when_back_in_band():
    cc = _cc()
    near = {"x": 90, "y": 120, "w": 30, "h": 30, "name": "near", "conf": .9}
    cc._locked_target = near
    cc._target = near
    cc._player_xy = (100, 100)
    frame = np.full((400, 400, 3), 20, np.uint8)
    cc.tick_unreachable(frame, 10.0)
    assert cc._target_unreachable_since is None, "带内不该开始计时"
    print("[3] 带内不计时 PASS")


def test_wiring():
    src = io.open(os.path.join(ROOT, "farm", "loop.py"), encoding="utf-8").read()
    assert "tick_unreachable(" in src, "_do_attack 没调 tick_unreachable (P0-A 未接线)"
    assert "attack_min_mobs" in src, "_do_attack 没落地 attack_min_mobs (P0-B 未接线)"
    assert "n_mobs_in_range(frame) < _min_m" in src, "最低怪数判定没写进攻击路径"
    print("[4] 接线检查 PASS")


if __name__ == "__main__":
    test_release_after_timeout()
    test_cooldown_blocks_relock()
    test_reset_when_back_in_band()
    test_wiring()
    print("COMBAT WIRING TEST PASS")
