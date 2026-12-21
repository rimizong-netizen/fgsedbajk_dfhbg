# -*- coding: utf-8 -*-
"""地图 -> 怪物 数据库 (本地 vision/templates/map_mobs.json)

数据由 tools/fetch_map_mobs.py 从「游戏(怀旧服)小册子」(mxdc.dvg.cn) 抓取:
  map_mobs.json : {maps: {mapId: {name, street, mobs:[{id,name,level}]}}, by_name: {名字: [mapId]}}
  mob_id_names.json : {怪物ID: {en, cn}}

用途: 换了地图 -> 用游戏里的地图名直接查出"本图有哪些怪", 自动勾选模板库,
不用扫描画面 (对齐 KING load_monster_templates_for_map 的"按图选怪", 但数据来自攻略站)。
"""
from __future__ import annotations

import io
import json
import os

DB = os.path.join("vision", "templates", "map_mobs.json")
NAMES = os.path.join("vision", "templates", "mob_id_names.json")
# 手动给某张图补的怪 (攻略库会漏怪): {"地图名": ["怪名", ...]}
# 落到**共享怪物帧库**里 (mob/_frames/_map_extra.json), 跟 _selected.json/_thresholds.json 同处。
DEFAULT_EXTRA = os.path.join("mob", "_frames", "_map_extra.json")


def extra_path(cfg=None) -> str:
    """手动补怪数据的落盘位置 —— 走 moblib 唯一入口解析出的帧库目录。

    解析不到 (没装 mob/_frames) 才退回默认相对路径, 免得把数据写到不存在的地方。
    不 import 到模块顶层: mapmobs 被 moblib.ensure_selection 调用, 顶层 import 会成环。
    """
    try:
        from vision import moblib
        lib = moblib.lib_dir(cfg)
        if lib:
            return os.path.join(lib, "_map_extra.json")
    except Exception:  # noqa: BLE001
        pass
    return DEFAULT_EXTRA


def _load_extras(cfg=None):
    """读手动补怪表 -> (dict, 落盘路径)。"""
    p = extra_path(cfg)
    try:
        d = json.load(io.open(p, encoding="utf-8"))
        if isinstance(d, dict):
            return d, p
    except Exception:  # noqa: BLE001
        pass
    return {}, p


def mob_id_by_name(name: str) -> str:
    """怪名 -> 7 位编号 ("木妖" -> "0130100"); 查不到返回 ""

    先查 mob_id_names.json 的中文名, 再退回 map_mobs.json 的"地图->怪"表。
    """
    want = str(name or "").strip()
    if not want:
        return ""
    try:
        import json as _j
        d = _j.load(io.open(NAMES, encoding="utf-8")) or {}
        for mid, row in d.items():
            cn = str((row or {}).get("cn") or "").strip()
            if cn and cn == want and str(mid).isdigit():
                return str(int(mid)).zfill(7)
    except Exception:  # noqa: BLE001
        pass
    try:
        import json as _j
        d = _j.load(io.open(DB, encoding="utf-8")) or {}
        for mid, mp in (d.get("maps") or {}).items():
            for x in ((mp or {}).get("mobs") or []):
                if str(x.get("name") or "").strip() == want:
                    i = str(x.get("id") or "").strip()
                    if i.isdigit():
                        return str(int(i)).zfill(7)
    except Exception:  # noqa: BLE001
        pass
    return ""


def map_name_by_id(map_id) -> str:
    """地图代号 -> 攻略库官方地图名（查不到返回 ""）"""
    mid = str(map_id or "").strip()
    if not mid:
        return ""
    try:
        d = json.load(io.open(DB, encoding="utf-8")) or {}
        mp = (d.get("maps") or {}).get(mid) or {}
        return str(mp.get("name") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def map_id_for_name(name: str) -> str:
    """官方地图名 -> 地图代号（查不到/重名取第一个，返回 ""）"""
    nm = str(name or "").strip()
    if not nm:
        return ""
    try:
        d = json.load(io.open(DB, encoding="utf-8")) or {}
        ids = (d.get("by_name") or {}).get(nm)
        if ids:
            return str(ids[0])
        for mid, mp in (d.get("maps") or {}).items():
            if str((mp or {}).get("name") or "").strip() == nm:
                return str(mid)
    except Exception:  # noqa: BLE001
        pass
    return ""


def remove_extra(map_name: str, mob_name: str, cfg=None) -> bool:
    """从"手动补怪表"里删掉一条 (否则"移除本图怪"下次重建又回来)"""
    try:
        import io as _io
        import json as _j
        d, p = _load_extras(cfg)
        if not d or not map_name:
            return False
        cur = list(d.get(str(map_name)) or [])
        want = str(mob_name)
        new = [x for x in cur
               if not (str(x) == want or str(x).startswith(want + "_")
                       or want.startswith(str(x) + "_"))]
        if len(new) == len(cur):
            return False
        if new:
            d[str(map_name)] = new
        else:
            d.pop(str(map_name), None)
        tmp = p + ".tmp"
        with _io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
            _j.dump(d, f, ensure_ascii=False, indent=1)
            f.flush()
        os.replace(tmp, p)
        return True
    except Exception:  # noqa: BLE001
        return False


def get_extras(map_name: str, cfg=None) -> list:
    """该地图**手动补**的怪 -> ["怪名", ...] (没有则空)"""
    d, _ = _load_extras(cfg)
    return list(d.get(str(map_name or "").strip()) or [])


def add_extra(map_name: str, mob_name: str, cfg=None) -> bool:
    """给该地图**记住**一只怪 (攻略库漏了的) -> 之后换到这张图会自动带上它"""
    m, n = str(map_name or "").strip(), str(mob_name or "").strip()
    if not m or not n:
        return False
    try:
        d, p = _load_extras(cfg)
        lst = list(d.get(m) or [])
        if n in lst:
            return False
        lst.append(n)
        d[m] = lst
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        json.dump(d, io.open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        return True
    except Exception:  # noqa: BLE001
        return False



class MapMobs:
    def __init__(self, db_path: str = DB, names_path: str = NAMES):
        self.db = None
        self.names: dict = {}
        try:
            self.db = json.load(io.open(db_path, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            self.db = None
        try:
            self.names = json.load(io.open(names_path, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            self.names = {}

    @property
    def ok(self) -> bool:
        return bool(self.db and (self.db.get("maps")))

    def find(self, name: str, limit: int = 4) -> list:
        """按地图名查 -> [(mapId, {name,street,mobs})]  (精确 > 覆盖度相似)

        覆盖度 = 输入名字里的字有多少出现在库里的地图名 (勇士部落入口 -> 勇士部落东部入口 覆盖 100%)
        """
        if not self.ok or not name:
            return []
        bn = self.db["by_name"]
        if name in bn:
            keys = [name]
        else:
            ns = set(name)
            scored = []
            for k in bn:
                ks = set(k)
                if not ks:
                    continue
                cov = len(ns & ks) / max(len(ns), 1)      # 输入被覆盖多少
                if cov >= 0.75:
                    scored.append((cov, len(ks), k))
            scored.sort(key=lambda x: (-x[0], -x[1], x[2]))
            keys = [k for _c, _l, k in scored[:limit]]
        out = []
        for k in keys[:limit]:
            _ids = sorted(bn[k], key=lambda i: -len((self.db["maps"].get(i) or {}).get("mobs") or []))
            for mid in _ids:
                v = self.db["maps"].get(mid)
                if v:
                    out.append((mid, v))
        return out

    def suggest(self, name: str, limit: int = 8) -> list:
        """相近地图名 (找不到时给用户提示)"""
        if not self.ok:
            return []
        bn = self.db["by_name"]
        hit = [k for k in bn if name and (name in k or k in name)]
        if not hit and name:
            ns = set(name)
            scored = [(len(ns & set(k)) / max(len(ns), 1), k)
                      for k in bn if k]
            scored.sort(key=lambda x: (-x[0], x[1]))
            hit = [k for c, k in scored if c >= 0.5][:limit]
        return sorted(hit)[:limit]

    def lib_candidates(self, mob_id) -> list:
        """怪物ID -> 可能的模板库目录名 [中文名, ID, 英文名] (调用方挑存在的)

        帧库目录名统一成 "<编号>_<中文名>", 所以中文名放最前。
        """
        s = str(mob_id)
        rec = self.names.get(s) or {}
        out = []
        cn = str(rec.get("cn") or "").strip()
        if cn:
            out.append(cn)
        out.append(s)
        en = str(rec.get("en") or "").strip()
        if en and en != s:
            out.append(en)
        return out

    def cn_name(self, mob_id) -> str:
        return str((self.names.get(str(mob_id)) or {}).get("cn") or "")

    def select_for_map(self, lib_dir: str, map_name: str) -> list:
        """按地图名 -> 本图怪的模板库目录名列表 (只返回库里真实存在的)

        用途: 勾选为空时自动勾选本图怪 (否则会加载全部几百组 -> detect 139ms/次 -> 卡)
        """
        if not self.ok or not map_name or not os.path.isdir(lib_dir):
            return []
        hits = self.find(map_name)
        if not hits:
            return []
        dirs = {d for d in os.listdir(lib_dir)
                if os.path.isdir(os.path.join(lib_dir, d))}
        # 库里目录名可能是 "<编号>_<名字>" / 纯名字 / 纯编号 -> 与检测器同口径匹配
        from vision.mimi_mob import MimiMobDetector
        sel = []
        for mo in (hits[0][1].get("mobs") or []):
            for c in self.lib_candidates(mo.get("id")):
                hit_dir = next((d for d in dirs
                                if MimiMobDetector.dir_match(str(c), d)), None)
                if hit_dir is not None:
                    if hit_dir not in sel:
                        sel.append(hit_dir)
                    break
        return sel
