# -*- coding: utf-8 -*-
"""M8a 路线模型+寻路 离线自测 (不碰硬件/不碰 UI)

覆盖:
  [1] 模型增删 + map.json 同构存取 roundtrip
  [2] 吸附校验失败的明确报错 (端点无平台/同平台/绳梯错位/下跳方向/连接高差/空中站桩)
  [3] 寻路: 同平台直走、绳梯上楼、混合边最优、不可达、起点平台不存在
  [4] 连带删除 (平台 → 依赖边)
  [5] 性能 (83包最大规模 ~50 平台图)
  [6] M8b 麦嘟嘟 map.json 兼容导入 (未知键忽略/ladder顺序/coord_size/真包抽检)
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from route import RouteError, RouteMap, find_route, route_text  # noqa: E402


def _err(fn, *a, **kw):
    try:
        fn(*a, **kw)
    except RouteError as e:
        return str(e)
    raise AssertionError(f"应当抛 RouteError 未抛: {fn.__name__}{a}")


def build_sample():
    """三层测试图: 地面 y=90 / 中层 y=60 (绳梯x=50) / 高层 y=30 (绳梯x=120)
    + 左右分段平走连接 + 高层→地面起跳 + 中层右段→地面下跳
    """
    rm = RouteMap("t1")
    p0 = rm.add_platform(10, 200, 90)     # 地面
    p1 = rm.add_platform(20, 120, 60)     # 中层左
    p1b = rm.add_platform(140, 190, 62)   # 中层右 (与左段有小高差+缺口)
    p2 = rm.add_platform(90, 160, 30)     # 高层
    rm.add_ladder(50, 60, 50, 90)         # 地面 <-> 中左 (x=50 在两平台公共范围)
    rm.add_ladder(120, 30, 120, 60)       # 中左 <-> 高层 (x=120 ⊂ [20,120]∩[90,160])
    rm.add_link("walk", 120, 60, 140, 62)  # 中左 -> 中右 (高差2 <= tol14)
    rm.add_link("drop", 190, 62, 195, 90)  # 中右 -> 地面 (上→下)
    rm.add_link("jump", 90, 30, 60, 90)    # 高层 -> 地面 (有向跳)
    rm.add_station(180, 90)                # 地面站桩
    return rm, p0, p1, p1b, p2


def t1_model_roundtrip():
    rm, *_ = build_sample()
    c = rm.counts()
    assert c == {"平台": 4, "绳梯": 2, "站桩": 1, "连接": 1, "起跳": 1,
                 "下跳": 1, "传送门": 0, "瞬移": 0}, c
    d = rm.to_dict()
    # map.json 同构键 (麦嘟嘟格式对齐)
    for k in ("platforms", "ladders", "platform_links", "jump_links", "drop_links",
              "station_points"):
        assert k in d, k
    assert d["platforms"][0]["x_range"] == [10, 200]
    assert d["ladders"][0]["platform_ids"] == [1, 0], d["ladders"][0]
    path = os.path.join(tempfile.mkdtemp(), "t1.json")
    rm.save(path)
    rm2 = RouteMap.load(path)
    assert rm2.to_dict()["platforms"] == d["platforms"]
    assert rm2.counts() == c
    # 站桩 key = platform (麦嘟嘟同构)
    assert d["station_points"][0]["platform"] == 0
    print("[1] model roundtrip PASS  ", c)


def t2_validation():
    rm, p0, p1, p1b, p2 = build_sample()
    # 端点无平台
    m = _err(rm.add_ladder, 500, 60, 500, 90)
    assert "无平台可吸附" in m and "500" in m, m
    # 同平台两端
    m = _err(rm.add_link, "jump", 60, 90, 80, 90)
    assert "同一平台" in m, m
    # 绳梯同层
    rm2 = RouteMap("t2")
    a = rm2.add_platform(10, 100, 50)
    b = rm2.add_platform(10, 100, 50)
    m = _err(rm2.add_ladder, 50, 50, 50, 50)
    assert "同层" in m or "同一平台" in m, m
    assert a and b
    # 绳梯 x 不在公共范围 (错位防护): 两端各自吸附成功, 但中点越出上平台
    rm3 = RouteMap("t3")
    rm3.add_platform(10, 60, 60)
    rm3.add_platform(70, 130, 90)
    m = _err(rm3.add_ladder, 55, 60, 120, 90)   # 中点 x=88 超出上平台 [10,60]
    assert "公共范围" in m, m
    # 连接高差超容差
    rm4 = RouteMap("t4")
    rm4.add_platform(10, 100, 60)
    rm4.add_platform(10, 100, 30)
    m = _err(rm4.add_link, "walk", 50, 60, 50, 30)
    assert "高度差" in m and "起跳" in m, m
    # 下跳方向
    m = _err(rm4.add_link, "drop", 50, 60, 50, 30)  # 从低→高
    assert "上层→下层" in m, m
    # 空中站桩
    m = _err(rm4.add_station, 50, 45)
    assert "无平台可吸附" in m, m
    # 平台太短
    m = _err(rm4.add_platform, 50, 52, 45)
    assert "太短" in m, m
    print("[2] validation PASS (8 类报错全部命中)")


def t3_pathfind():
    rm, p0, p1, p1b, p2 = build_sample()
    # 同平台直走
    r = find_route(rm, p0.id, 20, p0.id, 180)
    assert len(r["steps"]) == 1 and r["steps"][0]["op"] == "walk", r
    assert abs(r["cost"] - 160) < 1e-6, r["cost"]
    # 地面 -> 高层: 最优 = 走到绳梯x50 爬中层 走到x120 爬高层
    r = find_route(rm, p0.id, 100, p2.id, 150)
    assert r is not None, "地面->高层应可达"
    ops = [s["op"] for s in r["steps"]]
    assert ops.count("ladder") == 2, ops
    assert route_text(r).count("绳梯") == 2
    # 高层 -> 地面站桩附近: 可直跳 (jump 55) 或下楼, 取成本低者 → 应含 jump 或 drop
    r2 = find_route(rm, p2.id, 95, p0.id, 180)
    assert r2 is not None
    ops2 = [s["op"] for s in r2["steps"]]
    assert "jump" in ops2 or "drop" in ops2 or "ladder" in ops2, ops2
    # 中左 -> 中右 (walk link)
    r3 = find_route(rm, p1.id, 100, p1b.id, 150)
    assert r3 and any(s["op"] == "link" for s in r3["steps"]), r3 and route_text(r3)
    # 不可达: 孤立平台
    rm2 = RouteMap("iso")
    rm2.add_platform(10, 50, 10)
    rm2.add_platform(10, 50, 80)
    assert find_route(rm2, 0, 20, 1, 20) is None
    # 起点平台不存在
    try:
        find_route(rm, 999, 10, p0.id, 10)
        raise AssertionError("应当抛 RouteError")
    except RouteError as e:
        assert "起点平台" in str(e), e
    # 步序列结构完整: 每个非 walk 步都落在合法平台
    for s in r["steps"]:
        if s["op"] == "ladder":
            assert rm.platform(s["to"]) is not None
        elif s["op"] in ("jump", "drop", "link"):
            assert rm.platform(s["to"]) is not None
    print("[3] pathfind PASS  地面->高层:", route_text(r))


def t4_cascade_delete():
    rm, p0, p1, p1b, p2 = build_sample()
    info = rm.remove("platform", p1.id)
    assert "连带删除" in info, info
    assert rm.platform(p1.id) is None
    assert all(p1.id not in (l.up, l.down) for l in rm.ladders)
    assert all(p1.id not in (k.from_p, k.to_p) for k in rm.links)
    assert rm.counts()["平台"] == 3
    print("[4] cascade delete PASS ", info.strip())


def t5_perf():
    import time
    rm = RouteMap("big")
    n = 40
    for i in range(n):
        rm.add_platform(10, 300, 10 + i * 3)   # 每 3px 一层, x 范围统一含全部动作点
    # 用「连接」而不是绳梯: 绳梯现在**只上不下** (route/pathfind.py, 用户要求下行走下跳),
    # 拿绳梯搭出来的链只有"往上"方向连通, 会把这条纯性能测试误判成"不可达"。
    # 连接是双向的, 3px 层高也在 walk_tol(14) 内 -> 图双向连通, 只考寻路耗时。
    for i in range(n - 1):
        rm.add_link("walk", 100, 10 + i * 3, 100, 10 + (i + 1) * 3)
    t0 = time.perf_counter()
    r = find_route(rm, 0, 50, n - 1, 150)
    dt = (time.perf_counter() - t0) * 1000
    assert r is not None
    assert dt < 50, f"寻路耗时 {dt:.1f}ms"
    print(f"[5] perf PASS  {n}平台 寻路 {dt:.2f}ms")


def t7_ladder_one_way():
    """绳梯**只上不下** (route/pathfind.py, 用户要求): 下→上 走绳梯; 上→下 不走绳梯。

    下行一律走「下跳」线 (drop)。把该语义钉住, 免得以后又被改回双向。
    """
    rm = RouteMap("ladder")
    lo = rm.add_platform(0, 200, 100)      # 下层 (y 大)
    hi = rm.add_platform(0, 200, 60)       # 上层 (y 小)
    rm.add_ladder(100, 60, 100, 100)       # 绳梯: hi(上) <-> lo(下)
    up = find_route(rm, lo.id, 100, hi.id, 100)
    assert up is not None, "下层 -> 上层 应能走绳梯"
    assert any(s["op"] == "ladder" for s in up["steps"]), up["steps"]
    down = find_route(rm, hi.id, 100, lo.id, 100)
    assert down is None or not any(s["op"] == "ladder" for s in down["steps"]), \
        f"上层 -> 下层 不该走绳梯 (只上不下): {down}"
    print("[7] 绳梯只上不下 PASS  下→上走绳梯; 上→下不走绳梯")


def t6_mdd_import():
    """M8b 麦嘟嘟格式兼容: 未知键忽略 / ladder platform_ids 顺序 / coord_size"""
    d = {
        "name": "样例图", "saved_at": "2026-07-30 09:55:19",
        "allow_implicit_down_jumps": True, "match_threshold": 0.78,
        "monster_color_corr_threshold": 0.82,
        "attack_range_pixels": 130, "attack_range_height_pixels": 90,
        "platforms": [{"id": 0, "x_range": [27, 99], "y": 102},
                      {"id": 1, "x_range": [40, 120], "y": 60}],
        "ladders": [{"id": 0, "x": 52, "y_range": [60, 102], "platform_ids": [1, 0]}],
        "platform_links": [{"id": 0, "from_platform": 0, "from_x": 98,
                            "to_platform": 1, "to_x": 106}],
        "jump_links": [], "drop_links": [],
        "portal_links": [], "teleport_links": [],
        "station_points": [{"id": 0, "platform": 0, "x": 90, "y": 102}],
        "minimap_rect": [5, 103, 138, 131], "minimap_rect_source": "auto",
    }
    rm = RouteMap.from_dict(d)
    assert rm.name == "样例图"
    assert rm.counts() == {"平台": 2, "绳梯": 1, "站桩": 1,
                           "连接": 1, "起跳": 0, "下跳": 0,
                           "传送门": 0, "瞬移": 0}, rm.counts()
    # coord_size = minimap_rect 的 [w,h] (坐标空间)
    assert rm.coord_size == (138, 131), rm.coord_size
    # ladder platform_ids[0] = 上平台 (y_range[0] 所属)
    ld = rm.ladders[0]
    assert (ld.up, ld.down) == (1, 0), (ld.up, ld.down)
    assert (ld.y0, ld.y1) == (60, 102)
    # 存取 roundtrip: coord_size 保留, 未知名键不回写 (只保留本库关心的键)
    path = os.path.join(tempfile.mkdtemp(), "mdd.json")
    rm.save(path)
    rm2 = RouteMap.load(path)
    assert rm2.coord_size == (138, 131)
    assert rm2.to_dict()["ladders"] == d["ladders"]
    _td = rm2.to_dict()
    for _k in ("match_threshold", "attack_range_pixels",
               "allow_implicit_down_jumps"):
        assert _td.get(_k) == d.get(_k), (_k, _td.get(_k), d.get(_k))
    # mapzip 结构导入 (zip 内层 map.json)
    import zipfile
    from tools.import_mdd_maps import load_one
    zp = path + ".mapzip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("map.json", json.dumps(d, ensure_ascii=False))
    rm3 = load_one(zp)
    assert rm3.counts() == rm.counts() and rm3.coord_size == (138, 131)
    print("[6] mdd import PASS  counts=", rm.counts(), "coord_size=", rm.coord_size)

    # 真包抽检 (素材目录经环境变量传入, 仓库内不写绝对路径)
    src = os.environ.get("MDD_SAVED_MAPS")
    if not (src and os.path.isdir(src)):
        print("     (MDD_SAVED_MAPS 未设, 跳过真包抽检)")
        return
    import zipfile as zf
    names = [f for f in sorted(os.listdir(src)) if f.endswith(".mapzip")]
    assert names, f"{src} 下无 mapzip"
    checked = 0
    for fn in names:
        with zf.ZipFile(os.path.join(src, fn)) as z:
            dd = json.loads(z.read("map.json").decode("utf-8"))
        rr = RouteMap.from_dict(dd)
        assert rr.platforms, f"{fn} 无平台"
        assert rr.coord_size, f"{fn} 缺 minimap_rect"
        pfs = {p.id: p.y for p in rr.platforms}
        for ld in rr.ladders:      # platform_ids[0] 应贴近 y0 (上端; 麦嘟嘟绳梯端点与平台 y 最大差 3px)
            if ld.up in pfs and ld.down in pfs:
                assert pfs[ld.up] < pfs[ld.down], (fn, ld, pfs[ld.up], pfs[ld.down])
                assert abs(pfs[ld.up] - ld.y0) <= 3, (fn, ld, pfs[ld.up])
                assert abs(pfs[ld.down] - ld.y1) <= 3, (fn, ld, pfs[ld.down])
        checked += 1
    print(f"     真包抽检 {checked}/{len(names)} PASS (ladder 顺序/坐标空间)")


if __name__ == "__main__":
    t1_model_roundtrip()
    t2_validation()
    t3_pathfind()
    t4_cascade_delete()
    t5_perf()
    t6_mdd_import()
    t7_ladder_one_way()
    print("ROUTE TEST PASS")
