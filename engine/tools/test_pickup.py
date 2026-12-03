# -*- coding: utf-8 -*-
"""自动拾取 离线测试 (两种模式)

  tap (默认):  开启后每 tap_every_s 区间内**随机**点按一次拾取键 (默认 0.15~0.35s)
  hold (KING): 长按拾取键; 默认一直按, 只有 pickup.release_on_monster=true 才有怪松手

  两种模式共同的停止条件: 暂停 / 门禁失配 (注入级)。
  【2026-10-15 用户实测】拾取键不打断攻击/移动/跳跃 -> 绳梯/起跳/下落期间照常拾取。

用法: python tools/test_pickup.py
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
        self.held = set()

    def tap(self, name, ms=95.0):
        self.ops.append(("tap", name, ms))
        return True

    def key_down(self, name):
        self.ops.append(("down", name))
        self.held.add(name)
        return True

    def key_up(self, name):
        self.ops.append(("up", name))
        self.held.discard(name)
        return True

    def hold(self, name, ms):
        self.ops.append(("hold", name))
        return True


class StubCap:
    def latest(self):
        return None, 0, 0.0

    def stop(self):
        pass


def _loop(mode="tap", tap_every=(0.5, 0.5), pickup_on=True):
    cfg = {
        "potion": {"hp_threshold": 0.5, "mp_threshold": 0.3, "cooldown_ms": 1000},
        "macro": {"attack_interval_ms": 450, "attack_jitter": 0.18,
                  "jump_every_s": [2, 4], "walk_ms": 300,
                  "break_every_s": [600, 900], "break_s": [1, 2]},
        "safety": {}, "mob": {}, "route": {}, "watchdog": {},
        "pickup": {"mode": mode, "tap_every_s": list(tap_every)},
        "features": {"pickup": pickup_on},
    }
    lp = FarmLoop(FakeInj(), StubCap(), None, cfg)
    lp.st["gate"] = True
    lp.holds.resume("gate")
    lp._frame = np.full((200, 200, 3), 20, np.uint8)
    lp.combat._mobs = []
    return lp


def _taps(lp):
    return [o for o in lp.inj.ops if o[0] == "tap" and o[1] == "pickup"]


def test_tap_cadence():
    """固定区间 0.5s: 每 0.5s 点一次; 默认区间 0.3~0.7s: 间隔都在区间内且有随机性"""
    lp = _loop(tap_every=(0.5, 0.5))
    t = 1000.0
    for _ in range(20):                 # 2s @ 0.1s tick
        lp._tick_auto_pickup(t)
        t += 0.1
    ts = _taps(lp)
    assert 3 <= len(ts) <= 5, f"2s 内 0.5s 一次应约 4 次, 实际 {len(ts)}"

    # 用户要的默认区间 0.3~0.7s: 记时间戳看间隔
    lp3 = _loop(tap_every=(0.3, 0.7))
    t, last, gaps = 3000.0, None, []
    for _ in range(300):                # 30s @ 0.1s tick
        before = len(_taps(lp3))
        lp3._tick_auto_pickup(t)
        if len(_taps(lp3)) > before:
            if last is not None:
                gaps.append(round(t - last, 3))
            last = t
        t += 0.1
    assert gaps, "应该有点按发生"
    assert all(0.25 <= g <= 0.75 for g in gaps), f"间隔应在 0.3~0.7s (含tick粒度): {gaps}"
    assert len(set(gaps)) > 1, f"间隔应是随机的: {gaps}"
    print(f"[1] 点按节奏 PASS  固定0.5s≈4次/2s; 随机区间样例 {gaps[:6]}")


def test_tap_not_skipped_by_nav_or_combat():
    """【2026-10-15 用户实测】拾取键不打断攻击/移动/跳跃 -> 绳梯/起跳/下落期间照点;
    只有 暂停 / 门禁失配 (注入级) 才停。"""
    lp = _loop()
    t = 4000.0
    for st in ("LADDER", "JUMP", "DROP", "WALK"):
        lp.nav = type("N", (), {"state": st})()
        lp.inj.ops.clear()
        for _ in range(10):                 # 1s @ 0.5s 间隔 -> 至少 1 次
            lp._tick_auto_pickup(t)
            t += 0.1
        assert _taps(lp), f"{st} 期间应照常点按 (拾取不打断其它按键)"
    lp.inj.ops.clear()
    lp.holds.pause("gate")
    for _ in range(10):
        lp._tick_auto_pickup(t)
        t += 0.1
    assert not _taps(lp), "暂停期间不该点按"
    lp.holds.resume("gate")
    lp.inj.ops.clear()
    lp.st["gate"] = False
    for _ in range(10):
        lp._tick_auto_pickup(t)
        t += 0.1
    assert not _taps(lp), "门禁失配不该点按"
    print("[2] 绳梯/起跳/下落照点; 暂停/门禁才停 PASS")


def test_switch_off():
    """关掉勾选 -> 完全不点按"""
    lp = _loop(pickup_on=False)
    t = 5000.0
    for _ in range(20):
        lp._tick_auto_pickup(t)
        t += 0.1
    assert not _taps(lp) and "pickup" not in lp.inj.held, "开关关着不该有任何拾取动作"
    print("[3] 关开关不动 PASS")


def test_hold_mode_default_keeps_holding():
    """hold 模式: 默认**一直长按** (不因有怪/绳上/停步打松开);
    把 pickup.release_on_monster 设 true 才回到 KING 的"有怪就松手"老行为。"""
    lp = _loop(mode="hold")
    t = 6000.0
    lp._tick_auto_pickup(t)
    assert lp._pickup_on is True and "pickup" in lp.inj.held, "没怪应长按"
    lp.combat.mob_near = lambda f: True          # 攻击框内有怪
    lp._tick_auto_pickup(t + 0.2)
    assert lp._pickup_on is True, "默认不松手: 有怪也该保持长按"
    lp.nav = type("N", (), {"state": "LADDER"})()
    lp._stand_until = t + 10.0                   # 停步打窗口内
    lp._tick_auto_pickup(t + 0.4)
    assert lp._pickup_on is True, "绳上/停步打窗口也该保持长按"
    lp.pickup_release_on_mob = True              # 显式开回老行为
    lp._tick_auto_pickup(t + 0.6)
    assert lp._pickup_on is False and "pickup" not in lp.inj.held, "开了开关: 有怪应松开"
    lp.combat.mob_near = lambda f: False
    lp._tick_auto_pickup(t + 0.8)
    assert lp._pickup_on is True, "怪没了应恢复长按"
    print("[4] hold 模式 默认一直长按 / 开关可回老行为 PASS")


def test_custom_interval_from_config():
    """间隔由用户自设 (UI「战斗」页 -> farm.yaml pickup.tap_every_s):
    1.0s 固定 -> 2s 内约 2 次; 0.2s 固定 -> 2s 内约 10 次"""
    lp = _loop(tap_every=(1.0, 1.0))
    t = 7000.0
    for _ in range(20):                 # 2s @ 0.1s tick
        lp._tick_auto_pickup(t)
        t += 0.1
    assert 2 <= len(_taps(lp)) <= 3, f"1.0s 固定应约 2 次/2s, 实际 {len(_taps(lp))}"

    lp2 = _loop(tap_every=(0.2, 0.2))
    t = 8000.0
    for _ in range(20):
        lp2._tick_auto_pickup(t)
        t += 0.1
    assert 9 <= len(_taps(lp2)) <= 11, f"0.2s 固定应约 10 次/2s, 实际 {len(_taps(lp2))}"
    print("[5] 间隔用户自设 (1.0s≈2次 / 0.2s≈10次 每2s) PASS")


if __name__ == "__main__":
    test_tap_cadence()
    test_tap_not_skipped_by_nav_or_combat()
    test_switch_off()
    test_hold_mode_default_keeps_holding()
    test_custom_interval_from_config()
    print("PICKUP TEST PASS")
