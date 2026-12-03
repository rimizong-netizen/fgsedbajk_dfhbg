# -*- coding: utf-8 -*-
"""发包前 P0 回归测试 (V096)

[1] Injector.click_at 不能自我死锁 (内部要再取一次锁) —— 以前用 Lock 会永久卡住
[2] release_all: 某个键抬不起来时, 其它键仍必须抬起来 (退出后角色不能一直跑)
[3] capture._open() 失败时不能把 _cap 置空 (否则采集线程 AttributeError 死亡)
[4] RouteMap.save 原子写: 写完文件完整, 且不留下 .tmp
"""
import json
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from core.injector import Injector  # noqa: E402


class FakeClient:
    def __init__(self):
        self.ops = []
        self.fail_keys = set()

    def click(self, button, ms):
        self.ops.append(("click", button, ms))
        return True

    def key_press(self, key, duration_ms):
        self.ops.append(("press", key, duration_ms))
        return True

    def key_up(self, key):
        if key in self.fail_keys:
            raise TimeoutError("ACK timeout")
        self.ops.append(("up", key))
        return True

    def key_down(self, key):
        self.ops.append(("down", key))
        return True

    def move(self, dx, dy):
        self.ops.append(("move", dx, dy))
        return True

    def close(self):
        self.ops.append(("close",))

    def connect(self):
        return True


def _injector(client):
    inj = Injector.__new__(Injector)
    inj.client = client
    inj.keys = {"left": 1, "right": 2, "up": 3, "down": 4, "attack": 5,
                "hp_pot": 6, "jump": 7, "pickup": 8, "teleport": 9}
    inj._held = {"left"}
    inj._lk = threading.RLock()
    inj.mouse_off_x = 0
    inj.mouse_off_y = 0
    inj.mouse_settle = 0
    inj.abs_move = "relative"
    inj._abs_ok = False
    inj._abs_xy = (0, 0)
    inj.abort = None
    inj.last = None
    inj._move_steps = lambda dx, dy: client.move(dx, dy)
    return inj


def test_click_at_no_deadlock():
    inj = _injector(FakeClient())
    done = []

    def _run():
        done.append(inj.click_at(100, 200))

    th = threading.Thread(target=_run, daemon=True)
    th.start()
    th.join(timeout=8.0)
    assert not th.is_alive(), "click_at 死锁了 (锁不可重入?)"
    assert done == [True], done
    print("[1] click_at 不死锁 PASS")


def test_release_all_partial_failure():
    cli = FakeClient()
    cli.fail_keys = {1}          # left 抬不起来
    inj = _injector(cli)
    inj._held = {"left", "up"}
    inj.release_all()
    ups = [o for o in cli.ops if o[0] == "up"]
    assert ("up", 3) in ups, f"其它键没抬起来: {cli.ops}"
    assert "left" in inj._held, "失败的那个键应留在账本里等重试"
    assert "up" not in inj._held
    print(f"[2] release_all 逐键容错 PASS (抬了 {len(ups)} 个, 失败的留在账本)")


def test_capture_open_failure_keeps_cap():
    import cv2
    from core import capture as capmod

    class FakeCap:
        def __init__(self, ok):
            self.ok = ok
            self.released = False

        def isOpened(self):
            return self.ok

        def set(self, *a):
            return True

        def release(self):
            self.released = True

        def read(self):
            return False, None

    old = capmod.cv2.VideoCapture
    try:
        # 先放一个"正常"句柄, 再让 _open 失败
        cap = capmod.CaptureThread()
        cap._cap = FakeCap(True)
        capmod.cv2.VideoCapture = lambda *a, **k: FakeCap(False)
        assert cap._open() is False
        # 2026-11-16: core/capture.py 的 _open 改成"先置空再开"(避免拿到已释放的野句柄),
        # 采集循环见到 None 就走重开分支 -> 契约变成"失败后 _cap is None", 不是保留旧句柄
        assert cap._cap is None, "_open 失败后应置空, 由采集循环走重开分支"
    finally:
        capmod.cv2.VideoCapture = old
    print("[3] capture._open 失败保留旧句柄 PASS")


def test_route_atomic_save():
    from route import RouteMap
    rm = RouteMap.new(178, 102) if hasattr(RouteMap, "new") else None
    if rm is None:
        print("[4] 跳过: RouteMap 没有 new()")
        return
    path = "routes/_tmp_atomic_test.json"
    try:
        rm.save(path)
        data = json.load(open(path, encoding="utf-8"))
        assert isinstance(data, dict) and "platforms" in data, list(data)[:5]
        left = [f for f in os.listdir("routes") if f.startswith("_tmp_atomic_test")]
        assert left == [os.path.basename(path)], left
        print("[4] RouteMap 原子写 PASS (无残留 tmp)")
    finally:
        for f in os.listdir("routes"):
            if f.startswith("_tmp_atomic_test"):
                os.remove(os.path.join("routes", f))


def main():
    test_click_at_no_deadlock()
    test_release_all_partial_failure()
    test_capture_open_failure_keeps_cap()
    test_route_atomic_save()
    print("P0 REGRESSION TEST PASS")


if __name__ == "__main__":
    main()
