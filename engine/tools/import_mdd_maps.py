# -*- coding: utf-8 -*-
"""M8b 批量导入麦嘟嘟预置地图 -> 本库 routes/<名>.json

只读参考素材 (分析功能/数据格式, 不反编译不修改其程序); 每个 .mapzip 取内层
map.json, 按 map.json 同构键载入 RouteMap 后转存本库。麦嘟嘟多余键
(portal_links/teleport_links/阈值等) 自动忽略; minimap_rect [x,y,w,h] 的
[2],[3] 记为 coord_size (坐标空间) — 底图需手动框选到同一小地图范围,
原点偏差用路线页「整体偏移」校准。

用法:
  python tools/import_mdd_maps.py --src <麦嘟嘟saved_maps目录> [--dest routes] [--force]

重复名默认跳过; --force 覆盖。源码不含任何绝对路径 (换机零修改), --src 必填。
"""
import argparse
import json
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from route import RouteMap  # noqa: E402


def _name_ok(name):
    import re
    return bool(re.fullmatch(r"[\w一-龥-]+", name or ""))


def load_one(path):
    """mapzip/json -> RouteMap (失败抛异常, 由调用方归入 skipped)"""
    if path.lower().endswith(".mapzip"):
        with zipfile.ZipFile(path) as z:
            d = json.loads(z.read("map.json").decode("utf-8"))
    else:
        with open(path, encoding="utf-8-sig") as f:
            d = json.load(f)
    return RouteMap.from_dict(d)


def main():
    ap = argparse.ArgumentParser(description="批量导入麦嘟嘟预置地图")
    ap.add_argument("--src", required=True,
                    help="麦嘟嘟 saved_maps 目录 (或单个 .mapzip/.json)")
    ap.add_argument("--dest", default="routes", help="本库目录 (默认 routes)")
    ap.add_argument("--force", action="store_true", help="覆盖已存在的同名地图")
    a = ap.parse_args()

    if os.path.isdir(a.src):
        files = [os.path.join(a.src, f) for f in sorted(os.listdir(a.src))
                 if f.lower().endswith((".mapzip", ".json"))]
    else:
        files = [a.src]
    if not files:
        print(f"FAIL: {a.src} 下没有 .mapzip/.json")
        return 1
    os.makedirs(a.dest, exist_ok=True)

    ok, skipped = [], []
    for path in files:
        stem = os.path.splitext(os.path.basename(path))[0]
        try:
            rm = load_one(path)
        except Exception as e:  # noqa: BLE001
            skipped.append(f"{stem}: 解析失败 {e}")
            continue
        name = str(rm.name or "").strip() or stem
        if not _name_ok(name):
            name = stem
        if not _name_ok(name):
            skipped.append(f"{stem}: 名字非法")
            continue
        if not rm.platforms:
            skipped.append(f"{stem}: 空地图 (无平台)")
            continue
        rm.name = name
        dst = os.path.join(a.dest, f"{name}.json")
        if os.path.isfile(dst) and not a.force:
            skipped.append(f"{name}: 已存在 (加 --force 覆盖)")
            continue
        rm.save(dst)
        ok.append((name, rm.counts_text(), rm.coord_size))

    for name, cnt, cs in ok:
        space = f"  坐标空间 {cs[0]}x{cs[1]}" if cs else ""
        print(f"  OK   {name:<18} {cnt}{space}")
    for s in skipped:
        print(f"  SKIP {s}")
    print(f"导入 {len(ok)} / 跳过 {len(skipped)} (源 {len(files)}) -> {a.dest}/")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
