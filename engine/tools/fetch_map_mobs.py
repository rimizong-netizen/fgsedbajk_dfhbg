# -*- coding: utf-8 -*-
"""抓「游戏(怀旧服)小册子」(mxdc.dvg.cn) 的 地图 -> 怪物 数据, 落库到本地

用法:
  python tools/fetch_map_mobs.py            # 全量抓取 (约 1~3 分钟, 有缓存)
  python tools/fetch_map_mobs.py --map 勇士部落入口   # 只查某张图的怪 (打印)

产物: vision/templates/map_mobs.json
  {
    "generated": "...",
    "maps": {"100000002": {"name":"蘑菇村","street":"射手村",
                            "mobs":[{"id":1210102,"name":"橘色蘑菇","level":"8"}]}},
    "by_name": {"蘑菇村": ["100000002"], ...}
  }
数据源: https://mxdc.dvg.cn/tools/maptools-v2/api/  (dataset=cms-mxdc)
"""
from __future__ import annotations

import io
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

API = "https://mxdc.dvg.cn/tools/maptools-v2/api"
DS = "cms-mxdc"
UA = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "vision", "templates", "map_mobs.json")


def get(ep, **kw):
    kw.setdefault("dataset", DS)
    url = f"{API}/{ep}?{urllib.parse.urlencode(kw)}"
    req = urllib.request.Request(url, headers=UA)
    for _try in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            if _try == 2:
                raise
            time.sleep(0.6)


def fetch_all():
    wm = get("worldmaps.php")
    wmaps = wm.get("maps") or []
    print(f"世界图 {len(wmaps)} 张")
    detail: dict = {}
    for w in wmaps:
        try:
            d = get("worldmap.php", mapfile=w["mapfile"])
        except Exception as e:  # noqa: BLE001
            print(f"  世界图 {w.get('mapfile')} 失败: {e}")
            continue
        for sp in d.get("spots", []):
            for dm in sp.get("detailMaps", []):
                detail[dm["id"]] = {"name": dm.get("name") or "",
                                    "street": dm.get("streetName") or "",
                                    "world": w.get("name") or ""}
    print(f"明细地图 {len(detail)} 张 -> 抓每图怪物…")

    ids = sorted(detail)
    maps: dict = {}
    done = [0]

    def one(mid):
        try:
            m = get("map.php", id=mid)
        except Exception:  # noqa: BLE001
            return None
        mobs = []
        seen = set()
        for mo in (m.get("mobs") or []):
            k = mo.get("id")
            if k in seen:
                continue
            seen.add(k)
            mobs.append({"id": k, "name": mo.get("name") or "",
                         "level": str(mo.get("level") or "")})
        done[0] += 1
        if done[0] % 200 == 0:
            print(f"  …{done[0]}/{len(ids)}")
        return mid, {"name": detail[mid]["name"], "street": detail[mid]["street"],
                     "world": detail[mid]["world"], "mobs": mobs}

    with ThreadPoolExecutor(max_workers=12) as ex:
        for r in ex.map(one, ids):
            if r:
                maps[str(r[0])] = r[1]

    by_name: dict = {}
    for mid, v in maps.items():
        for key in {v["name"], v["street"]}:
            if key:
                by_name.setdefault(key, []).append(mid)
    out = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"),
           "source": API, "dataset": DS, "maps": maps, "by_name": by_name}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    nmob = sum(1 for v in maps.values() if v["mobs"])
    print(f"完成: {len(maps)} 张图 (其中 {nmob} 张有怪) -> {OUT}")
    return out


def query(name: str):
    if not os.path.isfile(OUT):
        print("还没有本地库, 先跑: python tools/fetch_map_mobs.py")
        return 1
    db = json.load(io.open(OUT, encoding="utf-8"))
    bn = db["by_name"]
    keys = [name] if name in bn else [k for k in bn
                                      if name and (name in k or k in name)]
    if not keys:
        print(f"没找到地图「{name}」")
        return 1
    for k in keys[:6]:
        for mid in bn[k][:3]:
            v = db["maps"].get(mid) or {}
            mobs = v.get("mobs") or []
            print(f"[{k}] 地图 {mid} {v.get('name')} / {v.get('street')} "
                  f"-> {len(mobs)} 种怪")
            for mo in mobs:
                print(f"    {mo['id']}  {mo['name']}  lv{mo['level']}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--map":
        sys.exit(query(sys.argv[2]))
    fetch_all()
