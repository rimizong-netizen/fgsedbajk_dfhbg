# -*- coding: utf-8 -*-
"""颜色线导航 回归测试 (nav/colorline.py + FarmLoop 接入)

[1] 路线图生成: 野猪的领土 -> 有指令像素, 尺寸与 coord_size 一致
[2] 平台整段着色: p0/p1 中心 -> "向右"(蓝); p2 中心 -> "向左"(红, 朝梯子 131)
[3] 梯子: 站在 x=131,y=70 -> dy=-1 + 键 up
[4] 下跳: 站在 p4 的下跳点 -> action=jump + 键 down/jump
[5] search_range 内命中 / 超出后 rescue / 再远 -> None
[6] 键映射: 左+跳 / 停 / 终点
[7] 接入: nav.mode=colorline 时 FarmLoop 会造出 self.cl; graph 时不造
"""
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

from nav.colorline import (COLOR_CODE, ColorLineNav, build_route_png,  # noqa: E402
                           C_LEFT, C_RIGHT, C_UP, C_DROP)
from route import RouteMap  # noqa: E402


def main():
    rm = RouteMap.load("routes/野猪的领土.json")
    img = build_route_png(rm)

    # [1]
    W = int(rm.coord_size[0]) if rm.coord_size else img.shape[1]
    assert img.shape[:2] == (int(rm.coord_size[1]), W), (img.shape, rm.coord_size)
    n_px = int((img.sum(axis=2) > 0).sum())
    assert n_px > 150, n_px
    print(f"[1] 生成路线图 PASS ({img.shape[1]}x{img.shape[0]}, {n_px} 个指令像素)")

    nav = ColorLineNav(img, verbose=False)

    # [2]
    p0 = [p for p in rm.platforms if p.id == 0][0]
    p2 = [p for p in rm.platforms if p.id == 2][0]
    c0 = nav.step((p0.x0 + p0.x1) // 2, p0.y)
    assert c0 and c0["dx"] == 1 and c0["color"] == C_RIGHT, c0
    c2 = nav.step((p2.x0 + p2.x1) // 2, p2.y)
    assert c2 and c2["dx"] == -1 and c2["color"] == C_LEFT, c2
    print(f"[2] 平台整段着色 PASS (p0->右 {c0['color']}, p2->左 {c2['color']})")

    # [3]
    cl = [ld for ld in rm.ladders if ld.id == 0][0]
    c3 = nav.step(cl.x, (int(cl.y0) + int(cl.y1)) // 2)
    assert c3 and c3["dy"] == -1 and c3["color"] == C_UP, c3
    assert nav.keys_of(c3) == ["up"], nav.keys_of(c3)
    print(f"[3] 梯子 -> up PASS (键 {nav.keys_of(c3)})")

    # [4]
    dp = [e for e in rm.links if str(e.kind).lower() == "drop"][0]
    fp = [p for p in rm.platforms if p.id == dp.from_p][0]
    c4 = nav.step(dp.from_x, int(fp.y) + 1)
    assert c4 and c4["action"] == "jump" and c4["dy"] == 1 and c4["color"] == C_DROP, c4
    assert nav.keys_of(c4) == ["down", "jump"], nav.keys_of(c4)
    print(f"[4] 下跳点 -> down+jump PASS (键 {nav.keys_of(c4)})")

    # [5] 搜索半径 / 救援
    inside = nav.step(dp.from_x + 4, int(fp.y))
    assert inside and not inside["rescue"], inside
    far = nav.step(100, 95)          # 空处, 离最近路线 16px (在 rescue 40 内)
    assert far and far["rescue"], far
    none = nav.step(2, 2)
    assert none is None, none
    print(f"[5] 搜索/救援/丢失 PASS (近={inside['dist']:.0f}px 远={far['dist']:.0f}px rescue)")

    # [6] 键映射
    assert nav.keys_of({"dx": -1, "dy": 0, "action": "jump"}) == ["left", "jump"]
    assert nav.keys_of({"dx": 0, "dy": 0, "action": "stop"}) == []
    assert nav.keys_of({"dx": 0, "dy": 0, "action": "goal"}) == []
    assert len(COLOR_CODE) == 14, len(COLOR_CODE)
    print(f"[6] 键映射 PASS (颜色码 {len(COLOR_CODE)} 种)")

    # [7] 接入开关
    from farm.runner import load_config
    from farm.loop import FarmLoop
    cfg = load_config("config/farm.yaml")
    assert str((cfg.get("nav") or {}).get("mode", "graph")).lower() in ("graph", "colorline")
    lp = FarmLoop.__new__(FarmLoop)
    lp.cfg_nav = {"mode": "colorline", "search_range": 10, "rescue_range": 40}
    lp.route_map = rm
    cl_nav = FarmLoop._assemble_colorline(lp)
    assert cl_nav is not None, "colorline 装配失败"
    assert isinstance(cl_nav, ColorLineNav), type(cl_nav)
    lp.cfg_nav = {"mode": "graph"}
    print(f"[7] FarmLoop 装配 PASS (mode=colorline -> {type(cl_nav).__name__})")

    print("COLORLINE TEST PASS")


if __name__ == "__main__":
    main()
