# -*- coding: utf-8 -*-
"""平台归属自检: 角色黄点 (x, y) -> snap_point -> p几, 到底准不准?

对每个平台, 沿它的 x 范围逐像素, 用"黄点站在平台上"的几种真实抖动高度
(与平台线齐 / 高 1~4px; 实机黄点在平台线上方 ~2px) 调 snap_point(marker=True),
统计归属正确的比例, 并列出**归属会翻到别的平台/无**的 x 区间。

用法: python tools\\route_attribution_check.py [路线名]
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from route.model import RouteMap  # noqa: E402

DYS = (0, -1, -2, -3, -4)      # 黄点在平台线之上 (实机 ~2px)


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "猪的海岸"
    rm = RouteMap.load(os.path.join("routes", name + ".json"))
    print(f"路线 {name}: 平台 {len(rm.platforms)}  snap={rm.snap}  "
          f"coord_size={rm.params.get('coord_size')}")
    print(f"黄点高度抖动测试: {DYS}\n")
    print(f"{'平台':>6} {'x范围':>12} {'y':>4} {'归属正确率':>10}  问题区间")
    tot_ok = tot = 0
    for p in sorted(rm.platforms, key=lambda q: q.id):
        ok = n = 0
        bad = {}
        for x in range(p.x0, p.x1 + 1):
            for dy in DYS:
                n += 1
                r = rm.snap_point(x, p.y + dy, marker=True)
                if r is not None and r.id == p.id:
                    ok += 1
                else:
                    key = (r.id if r is not None else None)
                    bad.setdefault(key, []).append(x)
        tot_ok += ok
        tot += n
        seg = ""
        for k, xs in sorted(bad.items(), key=lambda kv: -len(kv[1])):
            if not xs:
                continue
            rf = f"p{k}" if k is not None else "无"
            # 压缩成区间
            runs, s0, prev = [], xs[0], xs[0]
            for v in xs[1:]:
                if v == prev + 1:
                    prev = v
                    continue
                runs.append((s0, prev))
                s0 = prev = v
            runs.append((s0, prev))
            rr = ",".join(f"{a}" if a == b else f"{a}-{b}" for a, b in runs[:4])
            seg += f" →{rf}@{rr}"
        print(f"{'p' + str(p.id):>6} {f'{p.x0}..{p.x1}':>12} {p.y:>4} "
              f"{ok / n * 100:>9.1f}%  {seg.strip()}")
    print(f"\n总归属正确率: {tot_ok / tot * 100:.1f}%  ({tot_ok}/{tot})")


if __name__ == "__main__":
    main()
