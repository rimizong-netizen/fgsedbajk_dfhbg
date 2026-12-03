# -*- coding: utf-8 -*-
"""路线自检 (route/audit.py) 回归测试

覆盖的每一条都对应一类实机故障:
[1] 叠层重叠 (11px) -> P0 platform_overlap
[2] 平接落点不在目标平台 -> P0 edge_bad_landing
[3] 下跳两侧出口都落空 -> P0 drop_no_exit
[4] 下跳只有一侧能落 -> P2 drop_side_flipped, 且给出的建议值真的可用
[5] 梯子端点没接到平台 -> P1 ladder_ends
[6] 孤立平台 -> P1 platform_isolated
[7] 干净的路线 -> 0 条
[8] 真实地图 (野猪的领土) -> 命中已知三处
[9] --fix-drops 能把下跳改到能用的那一侧
"""
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

from route import RouteMap  # noqa: E402
from route.audit import audit_route, audit_file  # noqa: E402


def _mk(plats, links=(), ladders=(), stations=()):
    from route.model import Platform, Link, Ladder, Station
    rm = RouteMap("t")
    rm.snap = 10
    rm.platforms = [Platform(*p) for p in plats]
    rm.links = [Link(*l) if not isinstance(l, Link) else l for l in links]
    rm.ladders = [Ladder(*l) if not isinstance(l, Ladder) else l for l in ladders]
    rm.stations = [Station(*s) if not isinstance(s, Station) else s for s in stations]
    return rm


def _codes(f):
    return [x["code"] for x in f]


def main():
    # [1] 叠层重叠
    rm = _mk([(0, 0, 100, 74), (3, 65, 132, 63)],
             links=[(0, "walk", 0, 60, 3, 70), (1, "walk", 3, 70, 0, 20)])
    f = audit_route(rm)
    assert "platform_overlap" in _codes(f), _codes(f)
    ov = [x for x in f if x["code"] == "platform_overlap"][0]
    assert ov["level"] == "P0", ov
    print(f"[1] 叠层重叠 PASS ({ov['msg'][:52]}...)")

    # [2] 平接落点出界
    rm = _mk([(0, 0, 60, 74), (1, 70, 120, 74)],
             links=[(0, "walk", 0, 58, 1, 130),
                    (1, "walk", 1, 100, 0, 30)])
    f = audit_route(rm)
    assert "edge_bad_landing" in _codes(f), _codes(f)
    print("[2] 平接落点出界 PASS")

    # [3] 下跳两侧都落空 (p4[65,121] -> p3[65,132] 但两侧出口都被推出去)
    rm = _mk([(4, 65, 121, 41), (3, 40, 60, 63)],
             links=[(0, "drop", 4, 80, 3, 70)])
    f = audit_route(rm)
    assert "drop_no_exit" in _codes(f), _codes(f)
    print("[3] 下跳两侧落空 PASS")

    # [4] 只有右侧能落 -> P2 + 建议值可用
    rm = _mk([(4, 65, 121, 41), (3, 65, 132, 63)],
             links=[(0, "drop", 4, 100, 3, 66)])
    f = audit_route(rm)
    codes = _codes(f)
    assert "drop_side_flipped" in codes, codes
    assert "drop_no_exit" not in codes, codes
    hint = [x for x in f if x["code"] == "drop_side_flipped"][0]
    assert hint["level"] == "P2"
    print(f"[4] 下跳单侧可用 PASS ({hint['fix'][:48]}...)")

    # [5] 梯子端点没接到平台
    rm = _mk([(0, 0, 100, 74), (3, 65, 132, 63)],
             ladders=[(0, 70, 50, 80, 3, 0)],
             links=[(0, "walk", 0, 60, 3, 70), (1, "walk", 3, 70, 0, 20)])
    f = audit_route(rm)
    assert "ladder_ends" in _codes(f), _codes(f)
    print("[5] 梯子端点 PASS")

    # [6] 孤立平台
    rm = _mk([(0, 0, 60, 74), (1, 200, 260, 74)],
             links=[(0, "walk", 0, 20, 0, 50)])
    f = audit_route(rm)
    assert "platform_isolated" in _codes(f), _codes(f)
    print("[6] 孤立平台 PASS")

    # [7] 干净路线
    rm = _mk([(0, 0, 60, 74), (1, 70, 120, 74)],
             links=[(0, "walk", 0, 58, 1, 71), (1, "walk", 1, 118, 0, 58)])
    f = audit_route(rm)
    assert not f, f
    print("[7] 干净路线 0 条 PASS")

    # [8] 真实地图: 已知三处 (两个重叠 + 一条下跳画错侧)
    name, f = audit_file("routes/野猪的领土.json")
    codes = _codes(f)
    assert codes.count("platform_overlap") >= 2, codes
    assert "drop_side_flipped" in codes, codes
    print(f"[8] 野猪的领土 PASS ({len(f)} 条: {codes})")

    # [9] --fix-drops
    from tools.route_audit import fix_drops
    tmp = tempfile.mkdtemp()
    try:
        src = os.path.join(ROOT, "routes", "野猪的领土.json")
        dst = os.path.join(tmp, "野猪的领土.json")
        shutil.copy2(src, dst)
        n = fix_drops(dst)
        assert n >= 1, n
        rm2 = RouteMap.load(dst)
        d = [e for e in rm2.links if str(e.kind).lower() == "drop"][0]
        fp = rm2.platform(d.from_p)
        tp = rm2.platform(d.to_p)
        # 修完之后: 落点必须还在目标平台内, 且不再有"画错侧/两侧落空"
        assert tp.x0 <= d.to_x <= tp.x1, (d.to_x, tp.x0, tp.x1)
        f2 = audit_route(rm2)
        assert "drop_side_flipped" not in _codes(f2), _codes(f2)
        assert "drop_no_exit" not in _codes(f2), _codes(f2)
        print(f"[9] --fix-drops PASS (修了 {n} 条, 修完无 drop_side_flipped)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("ROUTE AUDIT TEST PASS")


if __name__ == "__main__":
    main()
