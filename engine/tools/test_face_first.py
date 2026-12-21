# -*- coding: utf-8 -*-
"""先转身再打（02 方案：朝向决定是否出刀 + 攻击动作锁）单元验证

不依赖采集/KMBOX。覆盖：
  1) 怪在身后（朝向不符）-> 本帧不打，只点方向键并记注入意图
  2) 同一方向在 face_retry_ms 内不重复按；超过后才重试
  3) 朝向已对准目标 -> 直接允许出刀，不再按方向键
  4) 贴脸死区（|dx|<=face_dead_zone_px）不转身
  5) 攻击动作锁期间不转身、不出刀
"""
import os
import sys
import threading
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

FAIL = []


def chk(cond, msg):
    print(("  [OK] " if cond else "  [!!] ") + msg)
    if not cond:
        FAIL.append(msg)


class FakePrim:
    def __init__(self):
        self.taps = []

    def walk_tap(self, d, ms):
        self.taps.append((d, ms))
        return True


def make_loop(locked=False):
    from farm.loop import FarmLoop
    o = FarmLoop.__new__(FarmLoop)
    o.face_turn_ms = 140.0
    o.face_dead_zone_px = 4.0
    o.face_retry_s = 0.12
    o._face_try_dir = None
    o._face_try_t = 0.0
    o._face_log_t = 0.0
    o._facing = "right"
    o._facing_lock = threading.Lock()
    o._turn_guard_until = 0.0
    o.prim = FakePrim()
    o.combat = SimpleNamespace(
        target_turn_guard_s=0.28,
        facing_snapshot=lambda: {"locked": bool(locked), "valid": True,
                                 "facing": o._facing})
    return o


def main():
    o = make_loop()
    now = 100.0
    skip = o._face_gate(now, "right", -80.0, "left")
    chk(skip is True, "① 朝向不符 -> 本帧不出刀")
    chk(o.prim.taps and o.prim.taps[-1] == ("left", 140.0),
        f"① 按 left 方向键 140ms（实际 {o.prim.taps[-1] if o.prim.taps else None}）")
    chk(o._facing == "left", "① 注入意图账本切到 left（无视觉模板时的回退）")
    chk(o._turn_guard_until >= now + 0.28, "① 转身方向保护窗 >= 0.28s")

    n = len(o.prim.taps)
    skip2 = o._face_gate(now + 0.05, "right", -80.0, "left")
    chk(skip2 is True and len(o.prim.taps) == n, "② 重试间隔内不再重复按方向键")
    skip3 = o._face_gate(now + 0.30, "right", -80.0, "left")
    chk(skip3 is True and len(o.prim.taps) == n + 1, "② 超过重试间隔后重按一次")

    o2 = make_loop()
    n2 = len(o2.prim.taps)
    ok = o2._face_gate(120.0, "left", -80.0, "left")
    chk(ok is False and len(o2.prim.taps) == n2, "③ 朝向已对准目标 -> 放行出刀")
    ok2 = o2._face_gate(121.0, "right", -3.0, "left")
    chk(ok2 is False and len(o2.prim.taps) == n2, "④ 贴脸死区内不转身")

    o3 = make_loop(locked=True)
    n3 = len(o3.prim.taps)
    ok3 = o3._face_gate(130.0, "right", -80.0, "left")
    chk(ok3 is True and len(o3.prim.taps) == n3, "⑤ 攻击动作锁期间不转身、不出刀")

    if FAIL:
        print(f"\n先转身再打 验证 FAIL ({len(FAIL)} 项)")
        return 1
    print("\n先转身再打 验证 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())