"""「先转身再打」开关的单元验证（不依赖采集/KMBOX）

覆盖: 
  ① face_first=true + 怪在身后(dx=-80) -> 应转身(left)、本帧不打
  ② 转身后 0.05s（未到 settle 90ms）-> 仍不打；过了 90ms -> 正常打
  ③ face_first=false + dx=-10（小于 dead_zone 24）-> 不转身（保持老行为）
  ④ face_first=false + dx=-80 -> 转身且本帧就出手（老行为）
"""
import os
import sys
import threading
import time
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


def make_loop(face_first: bool):
    from farm.loop import FarmLoop
    o = FarmLoop.__new__(FarmLoop)
    o.face_first = face_first
    o.face_turn_ms = 140.0
    o.face_settle_s = 0.09
    o._face_settle_until = 0.0
    o._face_log_t = 0.0
    o._facing = "right"
    o._facing_lock = threading.Lock()
    o._turn_guard_until = 0.0
    o.prim = FakePrim()
    o.combat = SimpleNamespace(target_facing_dead_zone=24.0,
                              target_turn_tap_ms=100.0,
                              target_turn_guard_s=0.28)
    return o


def main():
    # ① 怪在身后 + 开关开
    o = make_loop(True)
    now = 100.0
    skip = o._face_gate(now, "right", -80.0, "left")
    chk(skip is True, "① 怪在身后 -> 本帧不打（先转身）")
    chk(o.prim.taps and o.prim.taps[-1][0] == "left", "① 按了 left 方向键")
    chk(o.prim.taps[-1][1] == 140, f"① 转身按键 140ms（实际 {o.prim.taps[-1][1]}）")
    chk(o._facing == "left", "① 内部朝向已切到 left")
    chk(o._turn_guard_until >= now + 0.35, "① 转身保护窗 >= 0.35s")

    # ② settle 期内不打，过期后打
    skip2 = o._face_gate(now + 0.03, "left", -80.0, "left")
    chk(skip2 is True, "② 转身后 30ms 仍不出手（等客户端生效）")
    skip3 = o._face_gate(now + 0.20, "left", -80.0, "left")
    chk(skip3 is False, "② 90ms 之后正常出手")

    # ③ 开关关 + 小位移（<dead_zone）-> 不转身
    o2 = make_loop(False)
    skip4 = o2._face_gate(50.0, "right", -10.0, "left")
    chk(skip4 is False and not o2.prim.taps, "③ 开关关 + dx 小 -> 不转身（老行为不变）")

    # ④ 开关关 + 大位移 -> 转身且本帧出手
    skip5 = o2._face_gate(51.0, "right", -80.0, "left")
    chk(skip5 is False, "④ 开关关 + dx 大 -> 转身后本帧即出手（老行为）")
    chk(o2.prim.taps and o2.prim.taps[-1] == ("left", 100.0),
        f"④ 老行为用 target_turn_tap_ms=100（实际 {o2.prim.taps[-1] if o2.prim.taps else None}）")

    if FAIL:
        print(f"\n先转身再打 验证 FAIL ({len(FAIL)} 项)")
        return 1
    print("\n先转身再打 验证 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())