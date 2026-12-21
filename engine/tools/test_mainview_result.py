# -*- coding: utf-8 -*-
"""V4/02 攻击盒 + MainViewResult 自检（离线）"""
import os
import random
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from combat.controller import CombatController  # noqa: E402


class FakeInj:
    def tap(self, *a, **k):
        return True


def _cc():
    cfg = {
        "macro": {"attack_interval_ms": 450, "attack_jitter": 0.18},
        "features": {}, "mob": {"attack_behind_x": 40,
                                "reverse_max_distance": 40},
        "player": {"multipart_enabled": False},
    }
    cc = CombatController(cfg, FakeInj(), None, random.Random(0))
    cc.engage, cc.band_y = 150.0, 80.0
    cc.reverse_max_dist = 40.0
    return cc


def _mob(cx, cy):
    return {"x": cx - 10, "y": cy - 10, "w": 20, "h": 20,
            "name": "m", "conf": 0.9}


def main():
    cc = _cc()
    cc._player_xy = (500.0, 400.0)
    cc._name_box = {"x": 480, "y": 430, "w": 88, "h": 29, "conf": 0.9}
    tgt = _mob(580, 400)
    cc._mobs = [tgt]
    cc._target = tgt
    cc.set_facing_intent("right")

    r = cc.main_view_result()
    assert r.player_found and r.player_pos == (500, 400)
    assert r.player_bbox == (470, 350, 60, 100), r.player_bbox
    assert r.feature_bbox == (480, 430, 88, 29), r.feature_bbox
    assert r.facing_direction == "right", r.facing_direction
    assert r.attack_box == (460, 320, 190, 160), r.attack_box
    assert r.rear_attack_box == (350, 320, 190, 160), r.rear_attack_box
    assert r.front_skirmish_box == (500, 320, 40, 160), r.front_skirmish_box
    assert r.rear_skirmish_box == (460, 320, 40, 160), r.rear_skirmish_box
    assert r.monsters and r.locked_target and r.locked_target["name"] == "m"
    assert r.proc_time_ms >= 0.0 and r.timestamp > 0.0
    print("[1] MainViewResult 字段/攻击盒公式 PASS")

    cc.set_facing_intent("left")
    r2 = cc.main_view_result()
    assert r2.facing_direction == "left"
    assert r2.attack_box == (350, 320, 190, 160), r2.attack_box
    assert r2.rear_attack_box == (460, 320, 190, 160), r2.rear_attack_box
    assert r2.front_skirmish_box == (460, 320, 40, 160), r2.front_skirmish_box
    assert r2.rear_skirmish_box == (500, 320, 40, 160), r2.rear_skirmish_box
    print("[2] 朝左镜像攻击盒/回身盒/游击盒 PASS")

    front = _mob(580, 400)
    behind = _mob(420, 400)
    cc.set_facing_intent("right")
    assert cc.in_attack_box(front, None, "right") is True
    assert cc.in_attack_box(behind, None, "right") is False
    assert cc.in_attack_box(behind, None, "left") is True
    assert cc._center_in_engage_at(behind, (500, 400)) is True  # union 保持旧左右可锁
    assert cc._center_in_engage_at(_mob(700, 400), (500, 400)) is False
    print("[3] 主攻击盒方向性 + 交战并集(旧对称范围) PASS")

    fr = np.zeros((1080, 1920, 3), np.uint8)
    cc._player_xy = (960.0, 540.0)
    near2 = _mob(980, 540)
    far2 = _mob(1020, 540)
    cc._reverse_cd_until = 0.0
    assert cc.note_attack(100.0, fr, "right", target=near2) == "left"
    cc._reverse_cd_until = 0.0
    assert cc.note_attack(100.0, fr, "right", target=far2) is None
    print("[4] 游击近身盒驱动反向走位 PASS")

    try:
        r.player_pos = (0, 0)          # type: ignore[misc]
        raise AssertionError("MainViewResult 应不可变")
    except Exception as e:             # noqa: BLE001
        assert e.__class__.__name__ == "FrozenInstanceError", e
    print("[5] MainViewResult frozen PASS")
    print("MAINVIEW RESULT PASS")


if __name__ == "__main__":
    main()