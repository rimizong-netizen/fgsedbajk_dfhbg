# -*- coding: utf-8 -*-
"""路线体检 CLI: 扫 routes/*.json, 列出"画歪了"的地方

用法:
    python tools/route_audit.py                # 全部路线, 只报有问题
    python tools/route_audit.py 野猪的领土      # 只看一张图
    python tools/route_audit.py --all           # 连没问题的也列
    python tools/route_audit.py --fix-drops     # 自动修正"下跳画错侧"(写回 json)
"""
import glob
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from route.audit import audit_route, format_findings  # noqa: E402


def _iter_routes(only=None):
    for p in sorted(glob.glob("routes/*.json")):
        name = os.path.splitext(os.path.basename(p))[0]
        if name.startswith("_"):
            continue
        if only and only not in name:
            continue
        yield p, name


def fix_drops(path) -> int:
    """把"只有另一侧出口能落到目标平台"的下跳边改到能用的那一侧"""
    import json
    import io
    from route import RouteMap
    rm = RouteMap.load(path)
    plats = {p.id: p for p in rm.platforms}
    n = 0
    for e in rm.links:
        if str(getattr(e, "kind", "")).lower() != "drop":
            continue
        fp, tp = plats.get(e.from_p), plats.get(e.to_p)
        if fp is None or tp is None:
            continue
        if not (fp.x0 <= e.to_x <= fp.x1):
            continue
        ok_l = tp.x0 <= (fp.x0 - 1) <= tp.x1
        ok_r = tp.x0 <= (fp.x1 + 1) <= tp.x1
        if ok_l == ok_r:                     # 两侧都行或都不行 -> 不自动改
            continue
        if ok_l:
            e.from_x, e.to_x = int(fp.x0 + 2), int(fp.x0 - 2)
        else:
            e.from_x, e.to_x = int(fp.x1 - 2), int(fp.x1 + 2)
        n += 1
    if n:
        rm.save(path)
    return n


def main(argv):
    only = None
    show_all = False
    do_fix = False
    for a in argv[1:]:
        if a == "--all":
            show_all = True
        elif a == "--fix-drops":
            do_fix = True
        else:
            only = a

    tot = {"routes": 0, "bad": 0, "P0": 0, "P1": 0, "P2": 0, "fixed": 0}
    lines = []
    for path, name in _iter_routes(only):
        tot["routes"] += 1
        if do_fix:
            k = fix_drops(path)
            if k:
                tot["fixed"] += k
                lines.append(f"  [fixed] {name}: 修正 {k} 条下跳边")
        try:
            from route import RouteMap
            rm = RouteMap.load(path)
            f = audit_route(rm)
        except Exception as e:  # noqa: BLE001
            lines.append(f"  [ERR] {name}: {e!r}")
            tot["bad"] += 1
            continue
        if f:
            tot["bad"] += 1
            for x in f:
                tot[x["level"]] = tot.get(x["level"], 0) + 1
            if show_all or any(x["level"] == "P0" for x in f):
                lines.append(format_findings(name, f, limit=6))
        elif show_all:
            lines.append(f"  [OK] {name}")
    print("\n".join(lines))
    print(f"\n合计: {tot['routes']} 张图, {tot['bad']} 张有问题 | "
          f"P0={tot['P0']} P1={tot['P1']} P2={tot['P2']}"
          + (f" | 自动修正下跳 {tot['fixed']} 条" if do_fix else ""))
    return 1 if tot["P0"] else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
