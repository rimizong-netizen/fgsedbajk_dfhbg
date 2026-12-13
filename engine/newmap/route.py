# -*- coding: utf-8 -*-
"""新·手绘路线模型（平台/绳索来自官方图，连接/起跳/下跳/闭环由用户画）

格式（保存到 config/routes_new/<map_id>.json）：
{
  "map_id": "101040000",
  "canvas": [250, 99],
  "platforms": [{"id": 3, "gid": 3}],                 # 引用官方平台 id（坐标永远取官方真值）
  "ropes":     [{"rid": 7, "up": 12, "down": 2}],     # 引用官方绳索 id + 端点平台
  "links":     [{"id":0,"kind":"walk","a":3,"ax":95,"b":8,"bx":72}],
  "patrol":    [3, 8, 12]                             # 你选的巡逻平台顺序（可空）
}
没有"自己画坐标"的字段 —— 平台/绳索位置一律来自官方图，避免画歪。
"""
from __future__ import annotations

import json
import os

from .topology import Topology


class NewRoute:
    def __init__(self, topo: Topology, map_id: str | None = None):
        self.topo = topo
        self.map_id = str(map_id or topo.md.map_id)
        self.canvas = [topo.md.canvas_w, topo.md.canvas_h]
        self.platforms: list[int] = []                 # 官方平台 id
        self.ropes: list[dict] = []                    # {"rid","up","down"}
        self.links: list[dict] = []                    # {"id","kind","a","ax","b","bx"}
        self.patrol: list[int] = []
        self.patrol_auto: bool = True     # True=点亮平台即入巡逻；False=用户手排过
        self.lit_platforms: list[str] = []   # 点亮的平台（按点击顺序，字符串 ID）
        self.unreachable: list[tuple] = []   # [(a,b)] 自动串联失败的目标对
        # 禁↑避让区（隐藏传送门等）：[{"x","y","rx","ry"}]，canvas 坐标
        self.no_up_zones: list[dict] = []
        self._last_auto_added = 0
        self.stations: list[dict] = []       # 手绘站桩点 {"id","platform","x","y"}
        self.profile: str = self.DEFAULT_PROFILE
        self._next = 0
        self._next_st = 0

    # ---------------- 元素 ----------------
    def add_platform(self, gid: int):
        """点亮一个平台（加入路线平台池）；patrol_auto 时同时进入巡逻顺序"""
        gid = int(gid)
        if self.topo.plat(gid) is None:
            raise ValueError(f"官方平台 {gid} 不存在")
        if gid not in self.platforms:
            self.platforms.append(gid)
        if self.patrol_auto and gid not in self.patrol:
            self.patrol.append(gid)
        return gid

    def toggle_platform(self, gid: int) -> bool:
        """点亮/熄灭平台；返回操作后是否仍在路线里（自动模式下顺手补往返边）"""
        gid = int(gid)
        if gid in self.platforms:
            self.del_platform(gid, cascade=True)
            return False
        self.add_platform(gid)
        if self.patrol_auto:
            self.auto_link(closed=True)
        return True

    def _pair_kind(self, a: int, b: int) -> str:
        pa, pb = self.topo.plat(a), self.topo.plat(b)
        if pa is None or pb is None:
            return "walk"
        dy = float(pb.cy) - float(pa.cy)          # >0: b 更低
        if abs(dy) <= 2.0:
            return "walk"
        return "jump" if dy < 0 else "drop"

    def _has_edge(self, a: int, b: int) -> bool:
        for lk in self.links:
            if int(lk["a"]) == int(a) and int(lk["b"]) == int(b):
                return True
        for r in self.ropes:
            if int(r.get("up") or -1) in (int(a), int(b)) and \
                    int(r.get("down") or -1) in (int(a), int(b)):
                return True
        return False

    # ---------------- 点亮平台（快捷配图）----------------
    def lit_add(self, gid: int) -> bool:
        """点亮一个平台（去重、保持点击顺序），并自动串边"""
        gid = int(gid)
        if self.topo.plat(gid) is None:
            raise ValueError(f"官方平台 {gid} 不存在")
        if gid not in self.platforms:
            self.platforms.append(gid)
        key = str(gid)
        if key not in self.lit_platforms:
            self.lit_platforms.append(key)
        if self.patrol_auto and gid not in self.patrol:
            self.patrol.append(gid)
            self.auto_link(closed=True)
        return True

    def lit_remove(self, gid: int) -> bool:
        gid = int(gid)
        self.lit_platforms = [x for x in self.lit_platforms if str(x) != str(gid)]
        self.del_platform(gid, cascade=True)
        self.auto_link(closed=True)
        return True

    def lit_clear(self) -> None:
        self.lit_platforms = []
        self.platforms = []
        self.patrol = []
        self.patrol_auto = True
        self.links = []
        self.ropes = []
        self.stations = []
        self.unreachable = []

    def lit_toggle(self, gid: int) -> bool:
        return self.lit_remove(gid) if str(gid) in self.lit_platforms else self.lit_add(gid)

    # ---------------- 禁↑区（隐藏传送门避让）----------------
    def add_no_up_zone(self, x: float, y: float, rx: float = 5.0,
                       ry: float = 4.0) -> dict:
        z = {"x": round(float(x), 1), "y": round(float(y), 1),
             "rx": round(float(rx), 1), "ry": round(float(ry), 1)}
        self.no_up_zones.append(z)
        return dict(z)

    def del_no_up_zone(self, idx: int) -> bool:
        if 0 <= int(idx) < len(self.no_up_zones):
            self.no_up_zones.pop(int(idx))
            return True
        return False

    def clear_no_up_zones(self) -> None:
        self.no_up_zones = []

    def in_no_up_zone(self, x: float, y: float):
        """命中返回该区 dict，否则 None"""
        for z in self.no_up_zones:
            try:
                if (abs(float(x) - float(z["x"])) <= float(z.get("rx", 5.0))
                        and abs(float(y) - float(z["y"])) <= float(z.get("ry", 4.0))):
                    return z
            except Exception:                      # noqa: BLE001
                continue
        return None

    def lit_mode(self) -> str:
        n = len(self.lit_platforms)
        return "single" if n == 1 else ("multi" if n >= 2 else "none")

    def single_span(self, margin_ratio: float = 0.12,
                    margin_max: float = 8.0) -> tuple | None:
        """单平台挂机的左右端点（向内缩，防走下台沿）"""
        if len(self.lit_platforms) != 1:
            return None
        p = self.topo.plat(int(self.lit_platforms[0]))
        if p is None:
            return None
        w = float(p.cx1) - float(p.cx0)
        m = min(max(2.0, w * float(margin_ratio)), float(margin_max))
        return (round(float(p.cx0) + m, 1), round(float(p.cx1) - m, 1))

    # ---------------- 拓扑最短路（用于自动串联点亮平台）----------------
    def _topo_edges(self):
        """从官方拓扑构造邻接：平走 / 上跳 / 下跳 / 绳索"""
        plats = {p.id: p for p in self.topo.platforms}
        adj = {pid: [] for pid in plats}
        ids = sorted(plats)
        for i, a in enumerate(ids):
            pa = plats[a]
            for b in ids[i + 1:]:
                pb = plats[b]
                gap = max(0.0, max(pa.cx0, pb.cx0) - min(pa.cx1, pb.cx1))
                dy = float(pb.cy) - float(pa.cy)
                if abs(dy) <= 2.0 and gap <= 2.0:
                    c = abs((pa.cx0 + pa.cx1) / 2 - (pb.cx0 + pb.cx1) / 2) * 0.01
                    adj[a].append((b, "walk", c, None))
                    adj[b].append((a, "walk", c, None))
                elif gap <= 4.0 and abs(dy) > 2.0:
                    # 上跳能力：实测最高 ~7 canvas px（再高只能靠绳索）
                    up_ok = abs(dy) <= 7.0
                    c = 0.7 + abs(dy) * 0.01
                    if dy > 0:            # b 更低：跳下去（不限落差）
                        adj[a].append((b, "drop", c, None))
                        if up_ok:
                            adj[b].append((a, "jump", c, None))
                    else:                 # b 更高：只有够得着才连
                        if up_ok:
                            adj[a].append((b, "jump", c, None))
                        adj[b].append((a, "drop", c, None))
        for r in self.topo.ropes:
            if r.up is None or r.down is None:
                continue
            adj[r.down].append((r.up, "ladder", 2.2, r.id))
            adj[r.up].append((r.down, "drop", 2.0, r.id))
        return adj

    def _shortest(self, adj, a: int, b: int, limit: int = 4000):
        import heapq
        if a == b:
            return []
        best = {a: 0.0}
        prev = {}
        heap = [(0.0, a)]
        seen = 0
        while heap and seen < limit:
            c, cur = heapq.heappop(heap)
            seen += 1
            if c > best.get(cur, 1e18):
                continue
            if cur == b:
                break
            for nxt, kind, w, rope_id in adj.get(cur, ()):
                nc = c + w
                if nc < best.get(nxt, 1e18):
                    best[nxt] = nc
                    prev[nxt] = (cur, kind, rope_id)
                    heapq.heappush(heap, (nc, nxt))
        if b not in best:
            return None
        out = []
        cur = b
        while cur != a:
            p, kind, rope_id = prev[cur]
            out.append((p, cur, kind, rope_id))
            cur = p
        out.reverse()
        return out

    def _ensure_lit(self, pid: int) -> None:
        if int(pid) not in self.platforms:
            self.platforms.append(int(pid))

    def _takeoff_land(self, a: int, b: int):
        """(ax, bx)：跳/下跳用边沿起跳、落点略靠内；走用中点"""
        pa, pb = self.topo.plat(a), self.topo.plat(b)
        if pa is None or pb is None:
            return None, None
        right = (float(pb.cx0) + float(pb.cx1)) / 2.0 >= (float(pa.cx0) + float(pa.cx1)) / 2.0
        ax = (float(pa.cx1) - 2.5) if right else (float(pa.cx0) + 2.5)
        bx = (float(pb.cx0) + 3.0) if right else (float(pb.cx1) - 3.0)
        bx = min(max(bx, float(pb.cx0) + 1.5), float(pb.cx1) - 1.5)
        return round(ax, 1), round(bx, 1)

    def _materialize(self, a: int, b: int) -> bool:
        """把 a->b 的最短路物化成 links/ropes；返回是否成功"""
        if self._has_edge(a, b):
            return True
        adj = self._topo_edges()
        path = self._shortest(adj, int(a), int(b))
        if not path:
            return False
        for src, dst, kind, rope_id in path:
            self._ensure_lit(src)
            self._ensure_lit(dst)
            ps, pd = self.topo.plat(src), self.topo.plat(dst)
            if kind == "ladder" and rope_id is not None:
                # 运行期爬梯只上不下：向上 -> 记绳索；向下 -> 记一条下跳
                if float(pd.cy) > float(ps.cy):        # 目标更低 = 下行
                    if not self._has_edge(src, dst):
                        self.add_link("drop", src, (ps.cx0 + ps.cx1) / 2,
                                      dst, (pd.cx0 + pd.cx1) / 2)
                    continue
                if not any(int(r["rid"]) == int(rope_id) for r in self.ropes):
                    r = next((x for x in self.topo.ropes if x.id == int(rope_id)), None)
                    if r is not None:
                        self.ropes.append({"rid": int(r.id), "up": r.up, "down": r.down})
                continue
            if self._has_edge(src, dst):
                continue
            ax, bx = self._takeoff_land(src, dst)
            if kind == "walk" and ax is not None:
                # 走也走边沿：从靠目标那侧起步（内缩 1.5px），落点进对方台面 2px
                pa_right = ((float(pd.cx0) + float(pd.cx1)) / 2.0
                            >= (float(ps.cx0) + float(ps.cx1)) / 2.0)
                ax = (float(ps.cx1) - 1.5) if pa_right else (float(ps.cx0) + 1.5)
                bx = (float(pd.cx0) + 2.0) if pa_right else (float(pd.cx1) - 2.0)
            self.add_link(kind, src, ax, dst, bx)
        return True

    def auto_link(self, closed: bool = True) -> int:
        """按巡逻顺序给相邻平台补往返连接（点亮即能跑）；返回新增边数"""
        pts = [int(x) for x in (self.patrol or []) if self.topo.plat(x) is not None]
        if len(pts) < 2:
            return 0
        pairs = [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
        if closed and len(pts) >= 2:
            pairs.append((pts[-1], pts[0]))

        def mx(pid):
            p = self.topo.plat(pid)
            return (float(p.cx0) + float(p.cx1)) / 2.0

        added = 0
        self.unreachable = []
        for a, b in pairs:
            if a == b:
                continue
            for src, dst in ((a, b), (b, a)):
                if self._has_edge(src, dst):
                    continue
                n0 = len(self.links)
                ok = self._materialize(src, dst)
                if not ok:
                    # 拓扑串不通：只记录不可达，**不补假边**
                    # （补了假边会让画布"标红不可达"和"规划箭头指过去"互相矛盾）
                    _pair = (int(src), int(dst))
                    if _pair not in self.unreachable:
                        self.unreachable.append(_pair)
                added += max(1, len(self.links) - n0)
        self._last_auto_added = added
        return added

    def set_patrol_manual(self, order) -> None:
        """用户手排巡逻顺序（关闭自动），并保证这些平台都在路线里"""
        self.patrol_auto = False
        self.patrol = [int(x) for x in (order or [])]
        for pid in self.patrol:
            if pid not in self.platforms:
                self.platforms.append(pid)

    def add_rope(self, rid: int):
        rid = int(rid)
        r = next((x for x in self.topo.ropes if x.id == rid), None)
        if r is None:
            raise ValueError(f"官方绳索 {rid} 不存在")
        if not any(x["rid"] == rid for x in self.ropes):
            self.ropes.append({"rid": rid, "up": r.up, "down": r.down})
        return rid

    LINK_KINDS = ("walk", "jump", "drop", "portal", "teleport")

    def add_link(self, kind: str, a: int, ax: float, b: int, bx: float):
        if str(kind) not in self.LINK_KINDS:
            raise ValueError(f"未知连接类型: {kind}（可用 {self.LINK_KINDS}）")
        if int(a) == int(b):
            raise ValueError("两端是同一平台 —— 平台内直走不用画连接")
        if self.topo.plat(a) is None or self.topo.plat(b) is None:
            raise ValueError("平台不存在（先从官方图加入平台）")
        lk = {"id": self._next, "kind": str(kind), "a": int(a),
              "ax": round(float(ax), 1), "b": int(b), "bx": round(float(bx), 1)}
        self._next += 1
        self.links.append(lk)
        return lk

    def del_rope(self, rid: int) -> bool:
        """移除一条绳索（不动平台/连接），返回是否实际删除"""
        n = len(self.ropes)
        self.ropes = [r for r in self.ropes if int(r.get("rid", -1)) != int(rid)]
        return len(self.ropes) != n

    def del_platform(self, gid: int, cascade: bool = True) -> bool:
        """移除平台；cascade=True 时同时清掉巡逻点与引用它的连接（避免悬空引用）"""
        gid = int(gid)
        n = len(self.platforms)
        self.platforms = [p for p in self.platforms if int(p) != gid]
        removed = len(self.platforms) != n
        if cascade:
            self.patrol = [p for p in self.patrol if int(p) != gid]
            self.links = [lk for lk in self.links
                          if int(lk["a"]) != gid and int(lk["b"]) != gid]
            self.ropes = [r for r in self.ropes
                          if int(r.get("up") if r.get("up") is not None else -1) != gid
                          and int(r.get("down") if r.get("down") is not None else -1) != gid]
            self.stations = [x for x in self.stations if int(x.get("platform", -1)) != gid]
        return removed

    def update_link(self, lid: int, ax: float | None = None, bx: float | None = None,
                    kind: str | None = None) -> dict:
        """更新一条连接的起跳点/落点/类型；ax/bx 会夹紧到所属平台范围内"""
        lid = int(lid)
        lk = next((x for x in self.links if int(x["id"]) == lid), None)
        if lk is None:
            raise KeyError(f"连接 #{lid} 不存在")
        if kind is not None:
            k = str(kind)
            if k not in self.LINK_KINDS:
                raise ValueError(f"未知连接类型: {k}（可用 {self.LINK_KINDS}）")
            lk["kind"] = k

        def _clamp(v, pid):
            p = self.topo.plat(pid)
            if p is None:
                return round(float(v), 1)
            lo, hi = float(p.cx0), float(p.cx1)
            return round(min(max(float(v), lo), hi), 1)

        if ax is not None:
            lk["ax"] = _clamp(ax, lk["a"])
        if bx is not None:
            lk["bx"] = _clamp(bx, lk["b"])
        return dict(lk)

    def add_station(self, pid: int, x: float) -> dict:
        """在平台上加一个站桩点：x 夹紧到平台范围，y 取平台表面"""
        pid = int(pid)
        p = self.topo.plat(pid)
        if p is None:
            raise ValueError(f"平台 p{pid} 不在官方拓扑里")
        if pid not in self.platforms:
            self.platforms.append(pid)
        xx = round(min(max(float(x), float(p.cx0)), float(p.cx1)), 1)
        yy = round(float(p.surface_y(xx)), 1)
        st = {"id": self._next_st, "platform": pid, "x": xx, "y": yy}
        self._next_st += 1
        self.stations.append(st)
        return dict(st)

    def del_station(self, sid: int) -> bool:
        n = len(self.stations)
        self.stations = [x for x in self.stations if int(x["id"]) != int(sid)]
        return len(self.stations) != n

    def del_link(self, lid: int) -> bool:
        n = len(self.links)
        self.links = [x for x in self.links if x["id"] != int(lid)]
        return len(self.links) != n

    # ---------------- 闭环 ----------------
    def closed_loop(self) -> tuple[bool, list]:
        """闭环判定（宽松版，给 UI 标签用）：
        把 links/ropes 当无向边，要求巡逻点（或点亮平台）彼此连通且 ≥2 个。
        严格的有向可达性由 plan_patrol() 判定（含末点回首点）。
        """
        adj = {}
        for x in self.links:
            adj.setdefault(int(x["a"]), set()).add(int(x["b"]))
            adj.setdefault(int(x["b"]), set()).add(int(x["a"]))
        for r in self.ropes:
            if r.get("up") is not None and r.get("down") is not None:
                adj.setdefault(int(r["up"]), set()).add(int(r["down"]))
                adj.setdefault(int(r["down"]), set()).add(int(r["up"]))
        nodes = [int(x) for x in (self.lit_platforms or [])]
        if not nodes:
            nodes = [int(p) for p in (self.patrol or self.platforms or [])]
        if len(nodes) < 2:
            return False, nodes
        start = nodes[0]
        seen, stack = {start}, [start]
        want = set(nodes)
        while stack:
            cur = stack.pop()
            for nb in adj.get(cur, ()):
                if nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
        return (want <= seen), nodes

    # ---------------- 序列化 ----------------
    def to_dict(self) -> dict:
        return {"map_id": self.map_id, "profile": self.profile,
                "canvas": self.canvas,
                "platforms": [{"id": p} for p in self.platforms],
                "ropes": list(self.ropes), "links": list(self.links),
                "patrol": list(self.patrol), "stations": list(self.stations),
                "patrol_auto": bool(self.patrol_auto),
                "lit_platforms": [str(x) for x in self.lit_platforms],
                "no_up_zones": list(self.no_up_zones)}

    @classmethod
    def from_dict(cls, topo: Topology, d: dict) -> "NewRoute":
        r = cls(topo, d.get("map_id"))
        r.profile = str(d.get("profile") or cls.DEFAULT_PROFILE)
        r.canvas = d.get("canvas") or r.canvas
        r.platforms = [int(x["id"]) for x in (d.get("platforms") or [])]
        r.ropes = [dict(x) for x in (d.get("ropes") or [])]
        r.links = [dict(x) for x in (d.get("links") or [])]
        r.patrol = [int(x) for x in (d.get("patrol") or [])]
        r.stations = [dict(x) for x in (d.get("stations") or [])]
        r.patrol_auto = bool(d.get("patrol_auto", not r.patrol))
        r.no_up_zones = [dict(z) for z in (d.get("no_up_zones") or [])]
        lit = d.get("lit_platforms")
        if lit is not None:
            r.lit_platforms = [str(x) for x in lit]
            for x in r.lit_platforms:
                if int(x) not in r.platforms:
                    r.platforms.append(int(x))
        else:
            r.lit_platforms = [str(x) for x in r.platforms]   # 旧 JSON：整池当作点亮列表
        r._next_st = max([int(x.get("id", 0)) for x in r.stations] + [-1]) + 1
        r._next = max([int(x.get("id", 0)) for x in r.links] + [-1]) + 1
        return r

    # ---------------- 多方案（P0-3）----------------
    PROFILE_SEP = "__"
    DEFAULT_PROFILE = "default"
    _BAD_CHARS = set('/\\:*?"<>|' + chr(9) + chr(13) + chr(10))

    @staticmethod
    def _safe_profile(profile: str) -> str:
        """过滤文件名非法字符，空白/非法 -> default"""
        t = "".join(("_" if ch in NewRoute._BAD_CHARS else ch)
                    for ch in str(profile or "")).strip()
        t = t.replace("..", "_").strip(" .")
        return t or NewRoute.DEFAULT_PROFILE

    @classmethod
    def profile_filename(cls, map_id: str, profile: str | None = None) -> str:
        """(map_id, profile) -> 保存/读取用的 name（不含 .json）

        profile 为空 / default / 默认  ->  <map_id>        （兼容旧单文件）
        其它                          ->  <map_id>__<profile>
        """
        mid = str(map_id or "").strip()
        pf = str(profile or "").strip()
        if pf in ("", cls.DEFAULT_PROFILE, "默认", "默认方案"):
            return mid
        return f"{mid}{cls.PROFILE_SEP}{cls._safe_profile(pf)}"

    @classmethod
    def split_name(cls, name: str) -> tuple[str, str]:
        """name -> (map_id, profile)，用于 UI 回显"""
        n = str(name or "").strip()
        if cls.PROFILE_SEP in n:
            a, b = n.split(cls.PROFILE_SEP, 1)
            return a, (b or cls.DEFAULT_PROFILE)
        return n, cls.DEFAULT_PROFILE

    @classmethod
    def list_profiles(cls, map_id: str) -> list[str]:
        """列出该 map 下所有方案（含兼容的 <map_id>.json，显示为 default）"""
        mid = str(map_id or "").strip()
        out = []
        try:
            d = cls.dir_path()
            for fn in os.listdir(d):
                if not fn.endswith(".json"):
                    continue
                base = fn[:-5]
                if base == mid:
                    out.append(cls.DEFAULT_PROFILE)
                elif base.startswith(f"{mid}{cls.PROFILE_SEP}"):
                    out.append(base[len(mid) + len(cls.PROFILE_SEP):])
        except OSError:
            return []
        uniq = []
        for x in out:
            if x and x not in uniq:
                uniq.append(x)
        uniq.sort(key=lambda x: (x != cls.DEFAULT_PROFILE, x))
        return uniq

    def save_profile(self, profile: str | None = None) -> str:
        """按方案名保存（返回绝对路径）"""
        pf = str(profile or self.profile or self.DEFAULT_PROFILE).strip()
        self.profile = pf
        return self.save(self.profile_filename(self.map_id, pf))

    @classmethod
    def load_profile(cls, topo, map_id: str, profile: str | None = None):
        """按方案名加载；不存在抛 FileNotFoundError（调用方负责回退）"""
        return cls.load(topo, cls.profile_filename(map_id, profile))

    @classmethod
    def delete_profile(cls, map_id: str, profile: str | None = None) -> bool:
        """删除某方案文件（防路径穿越；只允许删除 dir_path 下的 .json）"""
        root = os.path.realpath(cls.dir_path())
        p = os.path.realpath(os.path.join(root, f"{cls.profile_filename(map_id, profile)}.json"))
        if os.path.dirname(p) != root:
            raise ValueError(f"拒绝删除不在路线目录内的文件: {p}")
        if not os.path.exists(p):
            return False
        os.remove(p)
        return True

    # ---------------- 文件 ----------------
    @staticmethod
    def dir_path() -> str:
        """路线目录（打包后也必须是磁盘上的真实目录，不能是 _MEI 临时目录）"""
        import sys as _sys
        cands = []

        def _add(base):
            if not base:
                return
            try:
                b = os.path.abspath(base)
            except Exception:                      # noqa: BLE001
                return
            if "_MEI" in b.upper():
                return                             # 跳过 PyInstaller 解包目录
            p = os.path.join(b, "config", "routes_new")
            if p not in cands:
                cands.append(p)

        try:
            _add(os.getcwd())
        except Exception:                          # noqa: BLE001
            pass
        exe = getattr(_sys, "executable", "") or ""
        if exe:
            exe_dir = os.path.dirname(exe)
            _add(exe_dir)
            _add(os.path.join(exe_dir, "engine"))  # 根目录 exe + engine 子目录
        _add(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        for p in cands:
            if os.path.isdir(p):
                return p
        for p in cands:
            try:
                os.makedirs(p, exist_ok=True)
                print(f"[route] 新建路线目录: {p}")
                return p
            except Exception:                      # noqa: BLE001
                continue
        p = os.path.join(os.getcwd(), "config", "routes_new")
        os.makedirs(p, exist_ok=True)
        return p

    def save(self, name: str | None = None) -> str:
        name = (name or self.map_id).strip()
        p = os.path.join(self.dir_path(), f"{name}.json")
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
        return p

    @classmethod
    def load(cls, topo: Topology, name: str) -> "NewRoute":
        p = os.path.join(cls.dir_path(), f"{name}.json")
        with open(p, encoding="utf-8") as f:
            return cls.from_dict(topo, json.load(f))