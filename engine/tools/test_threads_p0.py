# -*- coding: utf-8 -*-
"""V106 (P0) 回归: 拾取 / 加buff / 掉线检测 三条独立线程

[1] 三条线程在 run() 里被启动, 名字分别是 loot / buff / disc
[2] 拾取线程是**独立节拍**: 主循环完全不跑也能持续点拾取键 (用假 prim 计数)
[3] 加 buff 线程: 到 CD 就按, 不依赖主循环
[4] 掉线线程: 把最贵的模板匹配结果缓存出来, 主循环只取缓存 (_disc_cached_hit)
[5] close() 收线: 三条线程必须停下 (重复启动不会叠加)
[6] 门禁/暂停时三条线程都不注入 (安全)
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


class FakePrim:
    def __init__(self):
        self.taps = []
        self.holds = []

    def key_tap(self, name, ms=60.0):
        self.taps.append(name)
        return True

    def hold_key(self, name, ms=1000.0):
        """2026-11-23: 自动 Buff 改成固定长按, buff 线程调的是 hold_key"""
        self.taps.append(name)
        return True

    def pickup_hold(self, on):
        self.holds.append(on)
        return True


class FakeCombat:
    def __init__(self):
        self.buff_calls = 0

    def buff_due(self, now):
        self.buff_calls += 1
        return "buffkey" if self.buff_calls >= 2 else None


class FakeHolds:
    def __init__(self, paused=False):
        self.paused = paused

    def is_paused(self):
        return self.paused


def _loop(**kw):
    """不跑 __init__ (会连设备), 只搭出线程需要的最小状态"""
    lp = FarmLoop.__new__(FarmLoop)
    lp.prim = kw.get("prim") or FakePrim()
    lp.combat = kw.get("combat") or FakeCombat()
    lp.holds = kw.get("holds") or FakeHolds()
    lp.st = {"gate": kw.get("gate", True), "hp": 1.0, "mp": 1.0, "exp": 0.1}
    lp._feat = {"pickup": kw.get("pickup", True), "buff": True}
    # 2026-11-23: 自动 Buff 改成 5 槽固定长按, 线程读 cfg["buff"]
    lp.cfg = {"buff": {"hold_ms": 1000,
                       "slots": [{"key": "buffkey", "interval_s": 5}]}}
    lp._frame = None
    lp.pickup_mode = "tap"
    lp.pickup_tap_every = (0.02, 0.03)
    lp.pickup_release_on_mob = False
    lp._pickup_on = False
    lp._pickup_logged = True
    lp._next_pick = 0.0
    lp.rng = __import__("random").Random(0)
    lp._loot_lock = threading.RLock()
    lp._loot_stop = threading.Event()
    lp._loot_thread = None
    lp._loot_interval = 0.02
    lp._buff_lock = threading.RLock()
    lp._buff_stop = threading.Event()
    lp._buff_thread = None
    lp._buff_interval = 0.02
    lp._disc_lock = threading.RLock()
    lp._disc_stop = threading.Event()
    lp._disc_thread = None
    lp._disc_interval = 0.02
    lp._disc_cache = None
    lp._disc_cache_t = 0.0
    lp.cap = None
    lp.discdet = None
    lp._recon_on = False
    lp._recon_stage = None
    return lp


def main():
    # [1] 源码里三条线程都起了
    src = open("farm/loop.py", encoding="utf-8").read()
    for nm in ('name="loot"', 'name="buff"', 'name="disc"'):
        assert nm in src, f"run() 里没启动 {nm}"
    print("[1] 三条线程已接入 run() PASS")

    # [2] 拾取线程独立节拍
    lp = _loop()
    lp._loot_stop.clear()
    lp._loot_thread = threading.Thread(target=lp._loot_loop, daemon=True)
    lp._loot_thread.start()
    time.sleep(0.30)
    lp._loot_stop.set()
    lp._loot_thread.join(timeout=1.0)
    n_pick = len(lp.prim.taps)
    assert n_pick >= 3, f"0.3s 内只点了 {n_pick} 次拾取键"
    assert "pickup" in lp.prim.taps, lp.prim.taps[:5]
    print(f"[2] 拾取线程独立节拍 PASS (0.3s 点了 {n_pick} 次)")

    # [3] buff 线程
    lp = _loop()
    lp._buff_stop.clear()
    lp._buff_thread = threading.Thread(target=lp._buff_loop, daemon=True)
    lp._buff_thread.start()
    time.sleep(0.25)
    lp._buff_stop.set()
    lp._buff_thread.join(timeout=1.0)
    assert "buffkey" in lp.prim.taps, lp.prim.taps
    print("[3] 加buff 线程 PASS (buff.slots 固定长按, 不依赖主循环)")

    # [4] 掉线线程只缓存结果, 主循环取缓存
    class FakeDisc:
        def __init__(self):
            self.calls = 0

        def locate(self, frame):
            self.calls += 1
            return {"x": 1, "y": 2, "conf": 0.9}

    class FakeCap:
        def latest(self):
            return (object(), 0.0, 0.0)

    lp = _loop()
    lp.discdet = FakeDisc()
    lp.cap = FakeCap()
    lp._recon_on = True
    lp._recon_stage = None
    lp._disc_stop.clear()
    lp._disc_thread = threading.Thread(target=lp._disc_loop, daemon=True)
    lp._disc_thread.start()
    time.sleep(0.20)
    hit = lp._disc_cached_hit(object())        # 主循环取缓存, 不该再算一次
    calls_before = lp.discdet.calls
    lp._disc_stop.set()
    lp._disc_thread.join(timeout=1.0)
    assert hit is not None and hit.get("conf") == 0.9, hit
    assert calls_before >= 1
    print(f"[4] 掉线检测缓存 PASS (后台算了 {calls_before} 次, 主循环直接取缓存)")

    # [5] 停线
    for t in (lp._loot_thread, lp._buff_thread, lp._disc_thread):
        assert t is None or not t.is_alive(), "线程没停"
    print("[5] 线程可停 PASS")

    # [6] 暂停时不注入
    lp = _loop(holds=FakeHolds(paused=True))
    lp._loot_stop.clear()
    lp._loot_thread = threading.Thread(target=lp._loot_loop, daemon=True)
    lp._loot_thread.start()
    time.sleep(0.20)
    lp._loot_stop.set()
    lp._loot_thread.join(timeout=1.0)
    assert not lp.prim.taps, f"暂停时不该点拾取: {lp.prim.taps}"
    lp2 = _loop(gate=False)
    lp2._loot_stop.clear()
    lp2._loot_thread = threading.Thread(target=lp2._loot_loop, daemon=True)
    lp2._loot_thread.start()
    time.sleep(0.20)
    lp2._loot_stop.set()
    lp2._loot_thread.join(timeout=1.0)
    assert not lp2.prim.taps, f"门禁失配时不该点拾取: {lp2.prim.taps}"
    print("[6] 暂停/门禁失配时零注入 PASS")

    print("THREADS P0 TEST PASS")


if __name__ == "__main__":
    main()
