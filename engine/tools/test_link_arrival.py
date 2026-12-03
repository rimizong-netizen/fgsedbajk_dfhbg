# -*- coding: utf-8 -*-
"""P1-6b 回归：平接(link)到达判定 —— "重叠 + 高差"不许提前判到

审查（2026-10-24）实测：野猪 p3[65,132] → p0[17,69] 两平台 x 重叠、y 差 11px，
旧判据"x 落在目标平台区间"在 x=65（人还在 p3 上）就判已到达 ->
提前清边失败并重规划 -> 下一步按 p0 走 -> 判"站错平台" -> 又推回这条 link
= 原地软失败活锁。

修法：只对"x 重叠 + y 差 > 9"这种歧义几何收紧（要求真的踩到目标平台或已离开
源平台）；同层重叠（2px 台阶）与真正的跨缝隙 link 保持原判据。

[1] 重叠+高差, 人在源台 -> 不算到达
[2] 重叠+高差, 已踩到目标台 -> 到达
[3] 同层重叠 2px 台阶, 走到 to_x -> 到达 (test_closedloop 的活锁场景不回归)
[4] 真跨缝隙(不重叠) -> 仍按原判据到达
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from route.model import RouteMap  # noqa: E402
from test_closedloop import FakePrim, _cfg  # noqa: E402

from nav.executor import Navigator  # noqa: E402


def _nav(rm):
    return Navigator(rm, _cfg(), FakePrim(None), dot_src=None)


def _link(rm, a, b, from_x, to_x):
    return {"op": "link", "platform": a.id, "from_x": from_x,
            "to": b.id, "to_x": to_x, "edge": ("link", 0)}


def test_overlap_with_height():
    rm = RouteMap("ov")
    p3 = rm.add_platform(65, 132, 100)
    p0 = rm.add_platform(17, 69, 111)          # 高差 11px, x 重叠 65..69
    nav = _nav(rm)
    s = _link(rm, p3, p0, 110, 66)
    assert nav._step_arrived(s, 65, 100, rm.platform(p3.id)) is False, \
        "重叠+高差时, 人还在源台不能算到达 (野猪 p3->p0 活锁)"
    assert nav._step_arrived(s, 60, 111, rm.platform(p0.id)) is True, \
        "已踩到目标平台应算到达"
    print("[1] 重叠+高差: 源台不算到 PASS")


def test_same_level_step():
    rm = RouteMap("sl")
    p2 = rm.add_platform(145, 153, 100)
    p3 = rm.add_platform(153, 170, 100)        # 同层, 2px 台阶
    nav = _nav(rm)
    s = _link(rm, p2, p3, 152, 154)
    assert nav._step_arrived(s, 152, 100, rm.platform(p2.id)) is True, \
        "同层重叠的小台阶仍应判到 (否则 test_closedloop 的活锁回归)"
    print("[2] 同层 2px 台阶仍算到 PASS")


def test_real_gap():
    rm = RouteMap("gp")
    a = rm.add_platform(10, 50, 100)
    b = rm.add_platform(70, 120, 100)          # 中间 20px 缝隙
    nav = _nav(rm)
    s = _link(rm, a, b, 49, 72)
    assert nav._step_arrived(s, 72, 100, rm.platform(a.id)) is True, \
        "真跨缝隙: x 已到目标点仍算到 (保持原判据)"
    assert nav._step_arrived(s, 40, 100, rm.platform(a.id)) is False
    print("[3] 真缝隙保持原判据 PASS")


if __name__ == "__main__":
    test_overlap_with_height()
    test_same_level_step()
    test_real_gap()
    print("LINK ARRIVAL TEST PASS")
