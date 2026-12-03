# -*- coding: utf-8 -*-
"""平台巡逻点序 离线测试

规则:
  - 短平台(<=30px): 一个点 = 朝下一个平台那侧的"顺路端点";
  - 长平台(> 30px): **两端各一个点** (先进入侧, 再扫到离开侧),
    否则长平台的远端永远走不到 (用户实测: p8 左端不巡逻就回头)。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from route.model import Ladder, Link, Platform, RouteMap  # noqa: E402
from route.patrol import platform_patrol_points, platform_visit_order  # noqa: E402


def _rm(*objs):
    rm = RouteMap("t")
    for o in objs:
        if isinstance(o, Platform):
            rm.platforms.append(o)
        elif isinstance(o, Link):
            rm.links.append(o)
        elif isinstance(o, Ladder):
            rm.ladders.append(o)
    return rm


def test_patrol_order_fixed_id():
    """patrol_order=id: 按平台编号固定循环 (用户要求: p0→p1→…→pN→p0), 与几何/连通无关"""
    rm = _rm(Platform(0, 100, 200, 100), Platform(1, 0, 50, 100),
             Platform(2, 300, 400, 100),
             Link(0, "walk", 0, 100, 2, 300))
    assert platform_visit_order(rm, "id") == [0, 1, 2], platform_visit_order(rm, "id")
    assert platform_visit_order(rm, "auto")[0] == 1     # auto: 从最左平台 (p1) 起
    pts = platform_patrol_points(rm, mode="id")
    # 三个平台都 >30px -> 每个两端各一点; 关键是**平台按 0,1,2 编号顺序**
    assert [p.platform for p in pts] == [0, 0, 1, 1, 2, 2], [p.platform for p in pts]
    print("[1c] patrol_order=id 固定编号序 PASS",
          [(p.platform, p.x) for p in pts])


def test_patrol_order():
    rm = _rm(Platform(0, 0, 100, 100), Platform(1, 120, 220, 100),
             Link(0, "walk", 0, 100, 1, 120))
    assert platform_visit_order(rm) == [0, 1]
    pts = platform_patrol_points(rm, margin=6)
    # 两平台都是长平台(100px) -> 各两端: 先进入侧, 再扫到离开侧
    assert [(p.platform, p.x) for p in pts] == [(0, 6), (0, 94), (1, 126), (1, 214)], \
        [(p.platform, p.x) for p in pts]
    print("[1] patrol_order PASS", [(p.platform, p.x) for p in pts])


def test_long_platform_two_ends():
    """长平台两端都巡逻到 (用户实测: p8 左端不走就回头)"""
    rm = _rm(Platform(0, 36, 122, 56), Platform(1, 122, 147, 53),
             Link(0, "jump", 0, 119, 1, 124))
    pts = platform_patrol_points(rm)
    p0x = [p.x for p in pts if p.platform == 0]
    assert p0x == [42, 116], p0x          # 左端(进入侧) -> 右端(离开侧)
    p1x = [p.x for p in pts if p.platform == 1]
    assert len(p1x) == 1, p1x             # 短平台(25px): 单点
    print("[1b] 长平台两端 PASS", [(p.platform, p.x) for p in pts])


def test_patrol_ladder():
    rm = _rm(Platform(0, 0, 100, 100), Platform(1, 0, 100, 60),
             Ladder(0, 50, 60, 100, up=1, down=0))
    pts = platform_patrol_points(rm)
    assert set(p.platform for p in pts) == {0, 1}
    assert len(pts) == 4, [(p.platform, p.x) for p in pts]   # 两长平台各 2 点
    print("[2] patrol_ladder PASS", [(p.platform, p.x) for p in pts])


def test_short_platform_no_dup():
    """长平台两端 + 短台阶单点 -> 无重复点 (不会"原地到达"空步 + 左右微调)"""
    rm = _rm(Platform(0, 100, 200, 60),          # 长平台(100px): 两端
             Platform(1, 201, 206, 60), Platform(2, 207, 212, 60),
             Link(0, "jump", 0, 197, 1, 203), Link(1, "jump", 1, 205, 2, 209))
    pts = platform_patrol_points(rm)
    xs = [(p.platform, p.x) for p in pts]
    assert len(pts) == 4, xs                          # 长平台2 + 短平台1 + 短平台1
    assert len(set(xs)) == len(xs), xs                # 无重复点
    assert [p.platform for p in pts] == [0, 0, 1, 2], xs   # 顺路
    print("[3] 长平台两端/短平台单点 无重复 PASS", xs)


if __name__ == "__main__":
    test_patrol_order()
    test_patrol_order_fixed_id()
    test_long_platform_two_ends()
    test_patrol_ladder()
    test_short_platform_no_dup()
    print("PATROL TEST PASS")
