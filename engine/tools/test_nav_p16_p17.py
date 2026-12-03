# -*- coding: utf-8 -*-
"""P1-6 / P1-7 回归

P1-6：下跳/传送门/瞬移的 TO_X 以前不校验"是否站在本步源平台"（jump/ladder 都校验）。
      被怪打退到邻台时会从错平台下跳/按传送键 -> 落错/空放，还可能误记边失败。
P1-7：导航以前只要 tick 间隔 >1.2s 就重置 _t_act/卡死窗口 —— 主循环**持续**慢
      （调试图/扫描/注入阻塞）时超时永远攒不满。现在要求主循环显式给 paused_hint。

[1] 下跳前站错平台 -> 软失败(不记边失败)，不会走边缘
[2] 传送门前站错平台 -> 软失败
[3] 慢 tick(>1.2s) + paused_hint=False -> 计时不被重置
[4] 真暂停(paused_hint=True) -> 计时重置(冻结期不计超时)
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from route.model import RouteMap  # noqa: E402
from test_closedloop import FakePrim, _cfg  # noqa: E402

from nav.executor import Navigator, TO_X  # noqa: E402


def _nav():
    rm = RouteMap("t")
    p0 = rm.add_platform(0, 200, 100)
    p1 = rm.add_platform(0, 200, 120)
    p2 = rm.add_platform(0, 200, 140)
    nav = Navigator(rm, _cfg(), FakePrim(None), dot_src=None)
    nav.map = rm if nav.map is None else nav.map
    nav._goals = []
    return nav, rm, p0, p1, p2


def test_drop_wrong_platform():
    nav, rm, p0, p1, p2 = _nav()
    step = {"op": "drop", "platform": p0.id, "from_x": 80,
            "to": p1.id, "to_x": 80, "edge": ("drop", 0)}
    nav.steps, nav.si = [step], 0
    nav.phase = TO_X
    nav._mis_t = 0.0
    nav._edge_fails = {}
    t0 = 10.0
    nav._exec_drop(t0, (80.0, 140.0), rm.platform(p2.id))       # 站在 p2, 不是源台 p0
    nav._exec_drop(t0 + 0.4, (80.0, 140.0), rm.platform(p2.id))
    assert nav.stats["step_fail"] >= 1, "应软失败重规划"
    assert not nav._edge_fails, f"软失败不该记边失败: {nav._edge_fails}"
    print("[1] 下跳前站错平台 -> 软失败 PASS")


def test_portal_wrong_platform():
    nav, rm, p0, p1, p2 = _nav()
    step = {"op": "portal", "platform": p0.id, "from_x": 80,
            "to": p1.id, "to_x": 80, "edge": ("portal", 0)}
    nav.steps, nav.si = [step], 0
    nav.phase = TO_X
    nav._mis_t = 0.0
    nav._edge_fails = {}
    nav._exec_action_edge(10.0, (80.0, 140.0), rm.platform(p2.id), "up", "传送门")
    nav._exec_action_edge(10.4, (80.0, 140.0), rm.platform(p2.id), "up", "传送门")
    assert nav.stats["step_fail"] >= 1, "应软失败重规划"
    assert not nav._edge_fails, f"软失败不该记边失败: {nav._edge_fails}"
    print("[2] 传送门前站错平台 -> 软失败 PASS")


def test_slow_tick_keeps_timer():
    nav, *_ = _nav()
    nav._t_act = 100.0
    nav._t_last_tick = 100.0
    nav.paused_hint = False
    nav.tick(103.0, None, None)        # 间隔 3s > 1.2s, 但不是暂停
    assert nav._t_act == 100.0, f"慢循环不该重置计时: {nav._t_act}"
    print("[3] 慢 tick 不重置计时 PASS")


def test_paused_resets_timer():
    nav, *_ = _nav()
    nav._t_act = 100.0
    nav._t_last_tick = 100.0
    nav.paused_hint = True
    nav.tick(104.0, None, None)        # 真暂停(门禁) -> 顺延
    assert nav._t_act == 104.0, f"暂停后应重置到 now: {nav._t_act}"
    print("[4] 真暂停重置计时 PASS")


if __name__ == "__main__":
    test_drop_wrong_platform()
    test_portal_wrong_platform()
    test_slow_tick_keeps_timer()
    test_paused_resets_timer()
    print("NAV P16/P17 TEST PASS")
