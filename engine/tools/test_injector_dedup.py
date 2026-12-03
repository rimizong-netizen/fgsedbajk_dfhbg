# -*- coding: utf-8 -*-
"""Injector.abs_move_to 去重回归测试（2026-10-24 全量审查发现）

老问题：`abs_move_to` 在 injector.py 里定义了**两次**，后一个（老的"每次撞角"版）
把前一个（只撞角一次 + 相对位移记账）覆盖掉了。结果是自动重连每次点击都：
  ① 先 home_cursor() 撞角 8 次（1.2s）
  ② 又被老 abs_move_to 再撞 4 次角 + 直接 move 到目标
既慢又容易被丢步（连发会被盒子丢），还会把 `_abs_xy` 记账搞乱。

本测试锁定：
[1] 源码里只有一份 abs_move_to
[2] 相对模式：只发"相对步进"，不发撞角
[3] 连续两次移动 = 差值（记账生效）
[4] auto 模式走 move_to
"""
import io
import os
import sys
import threading
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from core.injector import Injector  # noqa: E402


def _fake():
    inj = Injector.__new__(Injector)
    inj.mouse_off_x = 0
    inj.mouse_off_y = 0
    inj.mouse_settle = 0
    inj.abs_move = "relative"
    inj._lk = threading.Lock()
    inj._abs_xy = (0, 0)
    inj._abs_ok = True
    calls = []
    inj.client = types.SimpleNamespace(
        move=lambda dx, dy: calls.append(("move", dx, dy)) or True,
        move_to=lambda x, y: calls.append(("move_to", x, y)) or True)
    inj._move_steps = lambda dx, dy: calls.append(("steps", dx, dy))
    return inj, calls


def test_single_definition():
    src = io.open(os.path.join(ROOT, "core", "injector.py"), encoding="utf-8").read()
    n = src.count("def abs_move_to(")
    assert n == 1, f"abs_move_to 定义了 {n} 次（重复定义会让后者覆盖前者）"
    print("[1] 只有一份 abs_move_to PASS")


def test_relative_no_corner_slam():
    inj, calls = _fake()
    assert inj.abs_move_to(10, 20) is True
    assert calls == [("steps", 10, 20)], calls
    assert all(c[0] != "move" for c in calls), "不该再发撞角相对移动"
    print("[2] 相对模式不撞角 PASS")


def test_bookkeeping():
    inj, calls = _fake()
    inj.abs_move_to(10, 20)
    inj.abs_move_to(30, 20)
    assert calls == [("steps", 10, 20), ("steps", 20, 0)], calls
    print("[3] 连续移动按差值 PASS")


def test_auto_mode():
    inj, calls = _fake()
    inj.abs_move = "auto"
    inj.abs_move_to(7, 9)
    assert calls == [("move_to", 7, 9)], calls
    print("[4] auto 模式走固件定位 PASS")


if __name__ == "__main__":
    test_single_definition()
    test_relative_no_corner_slam()
    test_bookkeeping()
    test_auto_mode()
    print("INJECTOR ABS TEST PASS")
