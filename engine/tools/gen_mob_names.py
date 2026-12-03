# -*- coding: utf-8 -*-
"""生成 vision/templates/mob_id_names.json: {怪物ID: {"en": 英文名, "cn": 中文名}}

来源:
  - KING monster_data.yaml (英文名 -> id)  [可选, 传路径]
  - 本地 map_mobs.json 里的中文名 (id -> 中文)
用法: python tools/gen_mob_names.py [KING的monster_data.yaml路径]
"""
from __future__ import annotations

import io
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "vision", "templates", "mob_id_names.json")
MAP_MOBS = os.path.join(HERE, "vision", "templates", "map_mobs.json")
KING_DEFAULT = r"C:\Users\Administrator\Desktop\king\KING\_internal\config\monster_data.yaml"


def main(src: str):
    out: dict = {}
    if src and os.path.isfile(src):
        try:
            import yaml
            d = yaml.safe_load(io.open(src, encoding="utf-8")) or {}
            for en, v in (d.get("monsters") or {}).items():
                if isinstance(v, (list, tuple)) and len(v) >= 2:
                    out[str(v[1])] = {"en": str(en), "cn": ""}
            print(f"KING monster_data: {len(out)} 条")
        except Exception as e:  # noqa: BLE001
            print(f"读 KING 数据失败: {e}")
    if os.path.isfile(MAP_MOBS):
        db = json.load(io.open(MAP_MOBS, encoding="utf-8"))
        n = 0
        for v in db["maps"].values():
            for mo in v.get("mobs") or []:
                k = str(mo.get("id"))
                rec = out.setdefault(k, {"en": "", "cn": ""})
                if not rec.get("cn"):
                    rec["cn"] = mo.get("name") or ""
                    n += 1
        print(f"中文名补全: {n} 条")
    with io.open(OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1, sort_keys=True)
    print(f"共 {len(out)} 条 -> {OUT}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else KING_DEFAULT)
