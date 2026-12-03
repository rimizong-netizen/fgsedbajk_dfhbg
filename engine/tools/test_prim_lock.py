# -*- coding: utf-8 -*-
"""P1-1 回归：Primitives 注入序列串行化（攻击线程 vs 主循环）

审查发现：攻击线程(20Hz)与主循环/导航共用同一个 Primitives，`_held_dir/_held_climb/
_held_pickup` 是无锁裸属性 —— 两线程交替 key_down/key_up 会让"账本"和真实按键失步，
攻击键与跳跃键也可能同时按住。

[1] 源码检查：公开注入序列都带 @_serialized
[2] 嵌套调用不死锁（walk_start -> _release_walk 等重入）
[3] 两线程并发跑 0.6s：不卡死、不抛异常、账本与按键一致
"""
import io
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from core.primitives import Primitives  # noqa: E402

NAMES = ["walk", "walk_tap", "jump", "down_jump", "climb", "climb_start",
         "climb_stop", "climb_mount", "key_tap", "attack", "walk_start",
         "walk_repress", "walk_stop", "pickup_hold", "release_direction",
         "jump_move"]


class FakeInj:
    def __init__(self):
        self.down = []
        self.up = []
        self.lk = threading.Lock()

    def key_down(self, name):
        with self.lk:
            self.down.append(name)
        return True

    def key_up(self, name):
        with self.lk:
            self.up.append(name)
        return True

    def tap(self, name, ms=60.0):
        with self.lk:
            self.down.append(name)
            self.up.append(name)
        return True

    def hold(self, name, ms):
        return self.tap(name, ms)


def _prim():
    return Primitives(FakeInj(), lambda: (True, 1.0))


def test_decorated():
    src = io.open(os.path.join(ROOT, "core", "primitives.py"), encoding="utf-8").read()
    for n in NAMES:
        # 允许 @_serialized + 可能的其它装饰器堆叠：只看 def 前 3 行内是否出现
        i = src.find(f"    def {n}(")
        assert i > 0, n
        head = src[max(0, i - 120):i]
        assert "@_serialized" in head, f"{n} 没加 @_serialized (P1-1 未生效)"
    print("[1] 所有公开注入序列已串行化 PASS")


def test_nested():
    p = _prim()
    done = []

    def _nest():
        with p._lk:                       # 模拟外层已持锁
            p.walk_start("left")
            p.walk_stop()
        done.append(1)

    th = threading.Thread(target=_nest, daemon=True)
    th.start()
    th.join(2.0)
    assert done, "嵌套调用死锁 (RLock 失效)"
    print("[2] 嵌套调用不死锁 PASS")


def test_concurrent():
    p = _prim()
    stop = threading.Event()
    errs = []

    def _walker():
        try:
            while not stop.is_set():
                p.walk_start("left")
                time.sleep(0.002)
                p.walk_start("right")
                time.sleep(0.002)
                p.walk_stop()
        except Exception as e:  # noqa: BLE001
            errs.append(("walker", e))

    def _attacker():
        try:
            while not stop.is_set():
                p.attack(1)
                time.sleep(0.003)
        except Exception as e:  # noqa: BLE001
            errs.append(("attacker", e))

    t1 = threading.Thread(target=_walker, daemon=True)
    t2 = threading.Thread(target=_attacker, daemon=True)
    t1.start()
    t2.start()
    time.sleep(0.6)
    stop.set()
    t1.join(2.0)
    t2.join(2.0)
    assert not t1.is_alive() and not t2.is_alive(), "并发下卡死 (疑似死锁)"
    assert not errs, errs
    # 结束时账本必须和"已松手"一致: stop 之后不应还认为方向键按着
    p.walk_stop()
    assert p.held_dir is None, p.held_dir
    print("[3] 两线程并发 0.6s 无死锁/无失步 PASS")


def test_climb_mount_really_injects():
    """climb_mount 必须在门禁正常时真的按 方向+跳+↑

    2026-10-25 实机 bug: 判断写成 if self._pass(): return False（写反了），
    门禁正常时反而直接返回 -> 爬梯只打日志、人既没跳也没抓。
    """
    p = _prim()
    ok = p.climb_mount("right", 20, climb_key="up", hold_ms=30)
    assert ok, "climb_mount 应返回 True"
    assert "right" in p.inj.down, f"没按方向: {p.inj.down}"
    assert "jump" in p.inj.down, f"没跳 (跳键=左Alt, 注入层应是 'jump'): {p.inj.down}"
    assert "up" in p.inj.down, f"没按 ↑: {p.inj.down}"
    # 门禁失败 -> 一次都不许注入
    p2 = Primitives(FakeInj(), lambda: (False, 0.0))
    n = len(p2.inj.down)
    assert p2.climb_mount("right", 20) is False
    assert len(p2.inj.down) == n, "门禁失败时不该注入"
    print("[4] climb_mount 真的按 方向+跳+↑ (门禁失败不注入) PASS")


if __name__ == "__main__":
    test_decorated()
    test_nested()
    test_concurrent()
    test_climb_mount_really_injects()
    print("PRIM LOCK TEST PASS")
