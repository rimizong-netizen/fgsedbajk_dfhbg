# -*- coding: utf-8 -*-
"""MobHudObserver 离线测试: 合成帧 (血条/死亡确认/伤害数字)"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402

from vision.observer import MobHudObserver  # noqa: E402

BOX = (80, 100, 40, 40)      # 目标框 (x,y,w,h)


def _frame(with_bar=True, damage=False):
    f = np.full((200, 200, 3), 20, np.uint8)
    if with_bar:             # 目标框上方一条红色血条 (高饱和)
        f[78:84, 76:124] = (0, 0, 230)
    if damage:               # 目标上方亮白文字像素
        f[40:56, 70:130] = (255, 255, 255)
    return f


def test_hp_bar():
    ob = MobHudObserver()
    ob.set_target(BOX)
    assert ob.hp_bar_present(_frame(True)) is True, "有血条应判 present"
    assert ob.hp_bar_present(_frame(False)) is False, "无血条应判 absent"
    print("[1] hp_bar PASS")


def test_death_confirm():
    ob = MobHudObserver({"death_confirm_frames": 4})
    ob.set_target(BOX)
    # 血条在: 不死亡
    assert ob.update_death(_frame(True)) is False
    # 血条消失: 连续 4 帧才判死
    for i in range(3):
        assert ob.update_death(_frame(False)) is False, f"第{i+1}帧不应判死"
    assert ob.update_death(_frame(False)) is True, "第4帧应判死"
    print("[2] death_confirm PASS")


def test_damage_number():
    ob = MobHudObserver({"damage_hold_sec": 0.6})
    ob.set_target(BOX)
    assert ob.damage_number_present(_frame(False, damage=True), now=1.0) is True
    # 保持期内仍 True
    assert ob.damage_number_present(_frame(False), now=1.3) is True
    # 超过保持期 -> False
    assert ob.damage_number_present(_frame(False), now=2.0) is False
    print("[3] damage_number PASS")


if __name__ == "__main__":
    test_hp_bar()
    test_death_confirm()
    test_damage_number()
    print("OBSERVER TEST PASS")
