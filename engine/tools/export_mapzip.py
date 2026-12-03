# -*- coding: utf-8 -*-
"""M8b 导出: 本库 routes/<名>.json (+底图) -> 麦嘟嘟同构 .mapzip

用法: python tools/export_mapzip.py <路线名> [--dest <>]
产物 <名>.mapzip 内: manifest.json + map.json (+ 底图 png)。
map.json 与麦嘟嘟同构 (平台/绳梯/连接/起跳/下跳/传送门/瞬移/站桩 + 逐图参数)。
"""
import argparse
import datetime
import json
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from route import RouteMap  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name", help="路线名 (routes/<名>.json)")
    ap.add_argument("--dest", default="routes", help="输出目录")
    a = ap.parse_args()

    src = os.path.join("routes", f"{a.name}.json")
    if not os.path.exists(src):
        print(f"FAIL: {src} 不存在")
        sys.exit(2)
    rm = RouteMap.load(src)
    d = rm.to_dict(saved_at=datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    rect = rm.minimap_rect or ([5, 103] + list(rm.coord_size or [214, 95]))
    manifest = {
        "format": "madudu_map_package",
        "version": 1,
        "app_version": "kingsman",
        "map_name": rm.name,
        "exported_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "minimap_rect": [int(v) for v in rect],
        "minimap_rect_source": rm.params.get("minimap_rect_source", "manual"),
        "match_threshold": rm.params.get("match_threshold", 0.15),
        "monster_color_corr_threshold":
            rm.params.get("monster_color_corr_threshold", 0.55),
        "attack_range_pixels": rm.params.get("attack_range_pixels", 250),
        "attack_range_height_pixels":
            rm.params.get("attack_range_height_pixels", 70),
        "template_file_count": 0,
        "auto_sell_template_file_count": 0,
        "templates_anonymized": True,
    }
    out = os.path.join(a.dest, f"{a.name}.mapzip")
    os.makedirs(a.dest, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json",
                   json.dumps(manifest, ensure_ascii=False, indent=1))
        z.writestr("map.json", json.dumps(d, ensure_ascii=False, indent=1))
        if rm.base_image:
            bp = os.path.join("routes", rm.base_image)
            if os.path.exists(bp):
                z.write(bp, "base_image.png")
    print(f"OK -> {out}  {rm.counts_text()}")


if __name__ == "__main__":
    main()
