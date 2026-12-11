# -*- coding: utf-8 -*-
"""G3-1 自检：用官方图+动作边做 A*，打印若干起点->目标 的动作链

用法: python -m world.navprobe <map_id> [from_canvas_x,from_canvas_y to_canvas_x,to_canvas_y ...]
不给坐标时用本图已知的两组：底部主台(p1 附近) -> 上层平台(p6 附近)、以及反向。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def main(argv):
    map_id = argv[1] if len(argv) > 1 else "101040000"
    data = os.path.join(ROOT, "data", "world")
    graph = _load(os.path.join(data, "graph", f"{map_id}.graph.json"))
    edges = _load(os.path.join(data, "graph", f"{map_id}.edges.json"))
    from world.navcore import Router, prepare_canvas, nearest_platform

    prepare_canvas(graph, 250.0, 99.0)
    r = Router(graph, edges)
    print(f"图: {map_id}  平台 {len(graph['platforms'])}   "
          f"边 {sum(len(v) for v in (edges.get('action_edges') or {}).values())}")
    print(f"动作边分布: {edges.get('counts')}")

    pairs = []
    if len(argv) >= 6:
        for i in range(2, len(argv) - 3, 4):
            pairs.append(tuple(float(x) for x in argv[i:i + 4]))
    if not pairs:
        pairs = [(70.0, 72.0, 90.0, 39.0),   # 底部主台 -> 上层(接近 p6)
                 (90.0, 39.0, 70.0, 72.0),   # 反向
                 (25.0, 66.0, 200.0, 61.0)]  # 左侧 -> 右侧

    for fx, fy, tx, ty in pairs:
        a = nearest_platform(graph, fx, fy)
        b = nearest_platform(graph, tx, ty)
        if not a or not b:
            print(f"\n({fx},{fy}) -> ({tx},{ty})  找不到平台")
            continue
        path = r.find_path(a[0], b[0])
        print(f"\n({fx:.0f},{fy:.0f}) p{a[0]}(dy={a[1]:.1f})  ->  "
              f"({tx:.0f},{ty:.0f}) p{b[0]}(dy={b[1]:.1f})")
        print("  ", Router.describe_path(path))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))