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
        self._next = 0

    # ---------------- 元素 ----------------
    def add_platform(self, gid: int):
        gid = int(gid)
        if self.topo.plat(gid) is None:
            raise ValueError(f"官方平台 {gid} 不存在")
        if gid not in self.platforms:
            self.platforms.append(gid)
        return gid

    def add_rope(self, rid: int):
        rid = int(rid)
        r = next((x for x in self.topo.ropes if x.id == rid), None)
        if r is None:
            raise ValueError(f"官方绳索 {rid} 不存在")
        if not any(x["rid"] == rid for x in self.ropes):
            self.ropes.append({"rid": rid, "up": r.up, "down": r.down})
        return rid

    def add_link(self, kind: str, a: int, ax: float, b: int, bx: float):
        if int(a) == int(b):
            raise ValueError("两端是同一平台 —— 平台内直走不用画连接")
        if self.topo.plat(a) is None or self.topo.plat(b) is None:
            raise ValueError("平台不存在（先从官方图加入平台）")
        lk = {"id": self._next, "kind": str(kind), "a": int(a),
              "ax": round(float(ax), 1), "b": int(b), "bx": round(float(bx), 1)}
        self._next += 1
        self.links.append(lk)
        return lk

    def del_link(self, lid: int) -> bool:
        n = len(self.links)
        self.links = [x for x in self.links if x["id"] != int(lid)]
        return len(self.links) != n

    # ---------------- 闭环 ----------------
    def closed_loop(self) -> tuple[bool, list]:
        """平台级闭环检查：把 links/ropes 当无向边，看巡逻点是否连成一圈"""
        adj = {}
        for x in self.links:
            adj.setdefault(x["a"], set()).add(x["b"])
            adj.setdefault(x["b"], set()).add(x["a"])
        for r in self.ropes:
            if r.get("up") is not None and r.get("down") is not None:
                adj.setdefault(r["up"], set()).add(r["down"])
                adj.setdefault(r["down"], set()).add(r["up"])
        nodes = [p for p in self.patrol if p in adj]
        if len(nodes) < 3:
            return False, nodes
        # 逐点连通 + 每个点度数 >= 2（能进能出）
        seen = {nodes[0]}
        stack = [nodes[0]]
        while stack:
            cur = stack.pop()
            for nb in adj.get(cur, ()):
                if nb in set(nodes) and nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
        connected = seen == set(nodes)
        deg_ok = all(len(adj.get(n, ()) & set(nodes)) >= 2 for n in nodes)
        return bool(connected and deg_ok), nodes

    # ---------------- 序列化 ----------------
    def to_dict(self) -> dict:
        return {"map_id": self.map_id, "canvas": self.canvas,
                "platforms": [{"id": p} for p in self.platforms],
                "ropes": list(self.ropes), "links": list(self.links),
                "patrol": list(self.patrol)}

    @classmethod
    def from_dict(cls, topo: Topology, d: dict) -> "NewRoute":
        r = cls(topo, d.get("map_id"))
        r.canvas = d.get("canvas") or r.canvas
        r.platforms = [int(x["id"]) for x in (d.get("platforms") or [])]
        r.ropes = [dict(x) for x in (d.get("ropes") or [])]
        r.links = [dict(x) for x in (d.get("links") or [])]
        r.patrol = [int(x) for x in (d.get("patrol") or [])]
        r._next = max([int(x.get("id", 0)) for x in r.links] + [-1]) + 1
        return r

    # ---------------- 文件 ----------------
    @staticmethod
    def dir_path() -> str:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        p = os.path.join(root, "config", "routes_new")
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