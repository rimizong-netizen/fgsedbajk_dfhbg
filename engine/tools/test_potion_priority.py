# -*- coding: utf-8 -*-
"""回血优先级 回归测试 (V094)

用户: "回血的优先级最高"。
[1] 独立喝药线程: 血量低于阈值 -> 100ms 内按药 (不等主循环)
[2] 主循环被卡住 (模拟导航慢圈) 也照样按
[3] 冷却期内不重复按
[4] 门禁/暂停时按不了 (安全约束不破)
[5] 血量高于阈值 -> 不按
"""
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

from farm.loop import FarmLoop  # noqa: E402
from test_loop_pause import FakeInj, StubCap, _loop  # noqa: E402


def _ready(hp=0.3):
    loop = _loop()
    loop.st["gate"] = True
    loop.holds.resume("gate")
    loop.st["hp"] = hp
    loop.st["mp"] = 0.9
    loop._feat["potion"] = True
    return loop


def _run_thread(loop, secs=0.25):
    loop._pot_stop.clear()
    th = threading.Thread(target=loop._pot_loop, daemon=True)
    th.start()
    time.sleep(secs)
    loop._pot_stop.set()
    th.join(timeout=1.0)


def _pot_ops(loop, key="hp_pot"):
    return [o for o in loop.inj.ops if o[1] == key]


def main():
    # [1] 线程内 100ms 内按药
    loop = _ready(0.3)
    _run_thread(loop, 0.25)
    ops = _pot_ops(loop)
    assert ops, f"喝药线程没按药: {loop.inj.ops[:5]}"
    print(f"[1] 独立线程 0.25s 内按药 {len(ops)} 次 PASS")

    # [2] 模拟主循环卡住: 只跑线程, 主循环体完全不执行 -> 仍然按
    loop2 = _ready(0.10)
    loop2._pot_cd["hp"] = 0.0
    _run_thread(loop2, 0.3)
    assert _pot_ops(loop2), "主循环不跑时线程没补上喝药"
    print("[2] 主循环卡住时仍按药 PASS")

    # [3] 冷却期不重复 (pot_cd=1s, 只跑 0.3s -> 只应 1 次)
    loop3 = _ready(0.10)
    _run_thread(loop3, 0.3)
    n = len(_pot_ops(loop3))
    assert n == 1, f"冷却没生效, 按了 {n} 次"
    print("[3] 冷却期内只按 1 次 PASS")

    # [4] 暂停 (门禁/掉线) -> 不按
    loop4 = _ready(0.10)
    loop4.holds.pause("gate")
    _run_thread(loop4, 0.25)
    assert not _pot_ops(loop4), f"暂停时还按药: {loop4.inj.ops[:5]}"
    print("[4] 暂停/门禁时按不了 PASS")

    # [5] 血量正常 -> 不按
    loop5 = _ready(0.9)
    _run_thread(loop5, 0.2)
    assert not _pot_ops(loop5), "血量正常还按药"
    print("[5] 血量正常不按药 PASS")

    # [6] 主循环兜底: 线程没起时旧的路径仍可用
    loop6 = _ready(0.2)
    assert loop6._pot_alive() is False
    r = loop6._try_potion("hp", 0.2, loop6.hp_t, time.monotonic())
    assert r is True, r
    print("[6] 无线程时主循环兜底仍可喝药 PASS")

    print("POTION PRIORITY TEST PASS")


if __name__ == "__main__":
    main()
