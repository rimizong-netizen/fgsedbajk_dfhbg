# -*- coding: utf-8 -*-
"""M8a 路线图数据模型 — 平台图 (借鉴麦嘟嘟「地图路径规划」, 底图像素坐标系)

编辑模型 = 图, 不是轨迹 (用户决策 2026-10-08: 图编辑器为先):
  平台 = 角色可站立/水平移动的水平线段 (节点)
  边   = 吸附在平台上的连接 (端点必须贴近平台, 否则拒绝并给出明确原因 —
         修麦嘟嘟已知痛点"失败原因提示不足")
  坐标系 = 底图 (小地图) 像素, y 向下增大; 与其 map.json 同构 (key 名对齐),
  便于对照 83 包真实画像: 平台605/绳梯201/连接88/起跳209/下跳146/传送0/瞬移0/站桩37
  → 本版实现实战刚需四类边 (绳梯/连接/起跳/下跳) + 站桩点; 传送/瞬移零样本后置。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass

DEFAULT_SNAP = 10        # 端点吸附平台判定距离 (逻辑px)
DEFAULT_WALK_TOL = 14    # 连接平台允许的最大高度差 (平走可过的小高差)

# 链接 kind -> map.json 数组键 (与麦嘟嘟数据格式对齐)
LINK_KEYS = {"walk": "platform_links", "jump": "jump_links", "drop": "drop_links",
             "portal": "portal_links", "teleport": "teleport_links"}
PARAM_KEYS = ("allow_implicit_down_jumps", "match_threshold",
              "monster_color_corr_threshold", "attack_range_pixels",
              "attack_range_height_pixels", "minimap_rect_source",
              # 我们自己的逐图识别阈值 (对齐麦嘟嘟"每图一套参数"的做法,
              # 但**不套用**他们的 match_threshold —— 那是 SQDIFF 口径, 混用会误导)
              "detect_conf", "color_dist", "edge_min", "confirm_frames")


class RouteError(ValueError):
    """编辑校验失败 — 消息直接展示给用户 (要具体到坐标与原因)"""


@dataclass
class Platform:
    id: int
    x0: int
    x1: int
    y: int

    def to_dict(self):
        return {"id": self.id, "x_range": [self.x0, self.x1], "y": self.y}


@dataclass
class Ladder:
    id: int
    x: int
    y0: int          # 上端 (y 小)
    y1: int          # 下端 (y 大)
    up: int          # 上平台 id
    down: int        # 下平台 id

    def to_dict(self):
        return {"id": self.id, "x": self.x, "y_range": [self.y0, self.y1],
                "platform_ids": [self.up, self.down]}


@dataclass
class Link:
    id: int
    kind: str        # walk | jump | drop (有向: from -> to)
    from_p: int
    from_x: int
    to_p: int
    to_x: int

    def to_dict(self):
        return {"id": self.id, "from_platform": self.from_p, "from_x": self.from_x,
                "to_platform": self.to_p, "to_x": self.to_x}


@dataclass
class Station:
    id: int
    platform: int
    x: int
    y: int

    def to_dict(self):
        return {"id": self.id, "platform": self.platform, "x": self.x, "y": self.y}


class RouteMap:
    """一份地图的路线: 平台图 + 吸附边 + 站桩点 (可存取 map.json 同构文件)"""

    def __init__(self, name="untitled", snap=DEFAULT_SNAP, walk_tol=DEFAULT_WALK_TOL,
                 base_image=None, coord_size=None, minimap_rect=None):
        self.name = str(name)
        self.snap = int(snap)
        self.walk_tol = int(walk_tol)
        self.base_image = base_image      # 底图路径 (相对 routes/, 可 None)
        # 坐标空间 (w, h): 导入地图 (麦嘟嘟 map.json) 的坐标按其 minimap_rect
        # 尺寸给出 — 底图裁剪尺寸不一致说明坐标原点/范围没对上 (M8b)
        self.coord_size = (int(coord_size[0]), int(coord_size[1])) if coord_size else None
        # 完整小地图矩形 [x,y,w,h] (M7a): 导入保原样 (其原始像素, 仅元数据),
        # 我方截取存窗口相对归一 0~1 (与 rois.yaml 同约定) — 供运行期按图裁剪
        # 与尺寸一致性检查; 无截取记录则 None
        self.minimap_rect = (tuple(int(v) for v in minimap_rect)
                             if minimap_rect else None)
        self.platforms: list[Platform] = []
        self.ladders: list[Ladder] = []
        self.links: list[Link] = []
        self.stations: list[Station] = []
        self.params: dict = {}      # 麦嘟嘟逐图参数 (match_threshold/attack_range/...)
        self.auto_sell: dict = {}   # 逐图自动卖装 (categories/keep/interval)
        # 底图<->路线 仿射校准 (底图像素 = 路线坐标*scale + offset)
        self.base_scale = (1.0, 1.0)
        self.base_offset = (0.0, 0.0)

    # ---------- 查询 ----------
    def platform(self, pid):
        for p in self.platforms:
            if p.id == pid:
                return p
        return None

    def to_base(self, x, y):
        """路线坐标 -> 底图像素"""
        sx, sy = self.base_scale
        ox, oy = self.base_offset
        return (x * sx + ox, y * sy + oy)

    def to_route(self, bx, by):
        """底图像素 -> 路线坐标"""
        sx, sy = self.base_scale
        ox, oy = self.base_offset
        return ((bx - ox) / sx, (by - oy) / sy)

    def snap_point(self, x, y, marker=False):
        """吸附到平台: 先只在 x 严格落在 [x0,x1] 的平台里取竖直最近者;
        都没有才允许 ±snap 桥接 (小间隙)。防止相邻平台跨缝互相误判。

        marker=True (运行期黄点): 竖直容差非对称 —— 黄点检测的是角色标记
        中心, 标记通常悬在**地面线上方** (实机 ~15px, 见 测试地图 底图),
        故「黄点在平台线上方」容差放宽到 2*snap, 下方仍严格 snap。
        编辑器 (marker=False) 保持对称严格, 防止站桩/边被放到离平台过远处。
        """
        best, bd = None, None
        for strict in (True, False):
            for p in self.platforms:
                if strict:
                    if not (p.x0 <= x <= p.x1):
                        continue
                elif not (p.x0 - self.snap <= x <= p.x1 + self.snap):
                    continue
                dy = p.y - y                     # >0: 黄点在平台线上方 (标记悬空)
                tol = self.snap * 2 if (marker and dy > 0) else self.snap
                d = abs(dy)
                if d <= tol and (bd is None or d < bd):
                    best, bd = p, d
            if best is not None:
                return best
        return None

    def counts(self):
        c = {"平台": len(self.platforms), "绳梯": len(self.ladders), "站桩": len(self.stations)}
        for kind, cn in (("walk", "连接"), ("jump", "起跳"), ("drop", "下跳"),
                         ("portal", "传送门"), ("teleport", "瞬移")):
            c[cn] = sum(1 for l in self.links if l.kind == kind)
        return c

    def counts_text(self):
        c = self.counts()
        return "  ".join(f"{k}{v}" for k, v in c.items())

    # ---------- 编辑 (失败抛 RouteError, 消息可直接展示) ----------
    def _next_id(self, seq):
        return (max((x.id for x in seq), default=-1) + 1)

    def add_platform(self, x0, x1, y):
        x0, x1 = int(round(min(x0, x1))), int(round(max(x0, x1)))
        y = int(round(y))
        if x1 - x0 < 3:
            raise RouteError(f"平台太短 ({x1 - x0}px) — 按住左键水平拖出至少 3px")
        p = Platform(self._next_id(self.platforms), x0, x1, y)
        self.platforms.append(p)
        return p

    def _snap_or_err(self, x, y, which):
        p = self.snap_point(x, y)
        if p is None:
            raise RouteError(
                f"{which}端点 ({int(x)},{int(y)}) 无平台可吸附 — "
                f"端点须在平台范围内且相距 ≤{self.snap}px (先画平台或靠近平台)")
        return p

    def add_ladder(self, ax, ay, bx, by):
        pa = self._snap_or_err(ax, ay, "上")
        pb = self._snap_or_err(bx, by, "下")
        if pa.id == pb.id:
            raise RouteError(f"两端吸附到同一平台 {pa.id} — 绳梯必须连接上下两条平台")
        up, down = (pa, pb) if pa.y < pb.y else (pb, pa)
        if up.y == down.y:
            raise RouteError(f"平台 {up.id}/{down.id} 同层 (y={up.y}) — 绳梯只用于上下层")
        x = int(round((ax + bx) / 2))
        if not (min(up.x0, down.x0) <= x <= max(up.x1, down.x1)) or \
           not (up.x0 <= x <= up.x1) or not (down.x0 <= x <= down.x1):
            raise RouteError(
                f"绳梯 x={x} 不在两条平台的公共范围 — 上[{up.x0},{up.x1}] "
                f"下[{down.x0},{down.x1}] (两端点都落在平台上, 防'绳子错位跳不上去')")
        ld = Ladder(self._next_id(self.ladders), x, up.y, down.y, up.id, down.id)
        self.ladders.append(ld)
        return ld

    def add_link(self, kind, ax, ay, bx, by):
        if kind not in LINK_KEYS:
            raise RouteError(f"未知连接类型: {kind}")
        pa = self._snap_or_err(ax, ay, "起点")
        pb = self._snap_or_err(bx, by, "终点")
        if pa.id == pb.id:
            raise RouteError(
                f"两端吸附到同一平台 {pa.id} — 平台内直走不用画连接")
        if kind == "walk" and abs(pa.y - pb.y) > self.walk_tol:
            raise RouteError(
                f"高度差 {abs(pa.y - pb.y)}px 超过连接容差 {self.walk_tol}px — "
                f"需要跳请用「起跳」, 需要下落请用「下跳」")
        if kind == "drop" and pa.y >= pb.y:
            raise RouteError(
                f"下跳必须 上层→下层 (起点平台 {pa.id} y={pa.y} vs 终点 {pb.id} y={pb.y}) — "
                f"从上层平台的下跳位置开始点")
        fx = min(max(int(round(ax)), pa.x0), pa.x1)
        tx = min(max(int(round(bx)), pb.x0), pb.x1)
        lk = Link(self._next_id(self.links), kind, pa.id, fx, pb.id, tx)
        self.links.append(lk)
        return lk

    def add_station(self, ax, ay):
        p = self._snap_or_err(ax, ay, "站桩点")
        x = min(max(int(round(ax)), p.x0), p.x1)
        if any(s.platform == p.id and abs(s.x - x) <= 2 for s in self.stations):
            raise RouteError(f"平台 {p.id} 的 x≈{x} 已有站桩点 — 同位置不重复")
        st = Station(self._next_id(self.stations), p.id, x, p.y)
        self.stations.append(st)
        return st

    def remove(self, kind, eid):
        """删除元素; 删平台连带清依赖边 (返回连带信息)"""
        seq = {"platform": self.platforms, "ladder": self.ladders,
               "station": self.stations}.get(kind)
        if kind == "link":
            seq = self.links
        if seq is None:
            raise RouteError(f"未知元素类型: {kind}")
        hit = next((x for x in seq if x.id == eid), None)
        if hit is None:
            raise RouteError(f"{kind} #{eid} 不存在 (可能已被删除)")
        cascade = ""
        if kind == "platform":
            nl = len([x for x in self.ladders if eid in (x.up, x.down)])
            nk = len([x for x in self.links if eid in (x.from_p, x.to_p)])
            ns = len([x for x in self.stations if x.platform == eid])
            self.ladders[:] = [x for x in self.ladders if eid not in (x.up, x.down)]
            self.links[:] = [x for x in self.links if eid not in (x.from_p, x.to_p)]
            self.stations[:] = [x for x in self.stations if x.platform != eid]
            if nl or nk or ns:
                cascade = f", 连带删除 绳梯{nl} 连接{nk} 站桩{ns}"
        seq.remove(hit)
        return cascade

    # ---------- 存取 (map.json 同构) ----------
    def to_dict(self, saved_at=None):
        d = {"name": self.name,
             "snap_dist": self.snap,
             "walk_tol": self.walk_tol,
             "base_image": self.base_image,
             "platforms": [p.to_dict() for p in self.platforms],
             "ladders": [l.to_dict() for l in self.ladders],
             "platform_links": [], "jump_links": [], "drop_links": [],
             "portal_links": [], "teleport_links": [],
             "station_points": [s.to_dict() for s in self.stations]}
        if self.coord_size:
            d["coord_size"] = [int(self.coord_size[0]), int(self.coord_size[1])]
        if self.minimap_rect:
            d["minimap_rect"] = [int(v) for v in self.minimap_rect]
        for lk in self.links:
            d[LINK_KEYS[lk.kind]].append(lk.to_dict())
        for k in PARAM_KEYS:
            if k in self.params:
                d[k] = self.params[k]
        if self.auto_sell:
            d["auto_sell"] = self.auto_sell
        if self.base_scale != (1.0, 1.0):
            d["base_scale"] = [round(float(v), 6) for v in self.base_scale]
        if self.base_offset != (0.0, 0.0):
            d["base_offset"] = [round(float(v), 3) for v in self.base_offset]
        if saved_at:
            d["saved_at"] = saved_at
        return d

    @classmethod
    def from_dict(cls, d):
        # 坐标空间: 自带 coord_size 优先; 麦嘟嘟 map.json 用 minimap_rect [x,y,w,h]
        cs = d.get("coord_size")
        rect = d.get("minimap_rect")
        if isinstance(rect, (list, tuple)) and len(rect) < 4:
            rect = None                     # 非法 rect 当缺失 (只认四元组)
        if not cs and rect:
            cs = [rect[2], rect[3]]
        rm = cls(d.get("name", "untitled"),
                 snap=int(d.get("snap_dist", DEFAULT_SNAP)),
                 walk_tol=int(d.get("walk_tol", DEFAULT_WALK_TOL)),
                 base_image=d.get("base_image"), coord_size=cs,
                 minimap_rect=rect)
        for p in d.get("platforms") or []:
            x0, x1 = p["x_range"]
            rm.platforms.append(Platform(int(p["id"]), int(x0), int(x1), int(p["y"])))
        for l in d.get("ladders") or []:
            up, down = l["platform_ids"]
            y0, y1 = l["y_range"]
            rm.ladders.append(Ladder(int(l["id"]), int(l["x"]), int(y0), int(y1),
                                     int(up), int(down)))
        for kind, key in LINK_KEYS.items():
            for k in d.get(key) or []:
                rm.links.append(Link(int(k["id"]), kind, int(k["from_platform"]),
                                     int(k["from_x"]), int(k["to_platform"]),
                                     int(k["to_x"])))
        for s in d.get("station_points") or []:
            rm.stations.append(Station(int(s["id"]), int(s["platform"]),
                                       int(s["x"]), int(s["y"])))
        for k in PARAM_KEYS:
            if k in d:
                rm.params[k] = d[k]
        rm.auto_sell = d.get("auto_sell") or {}
        bs = d.get("base_scale")
        if isinstance(bs, (list, tuple)) and len(bs) == 2:
            rm.base_scale = (float(bs[0]), float(bs[1]))
        bo = d.get("base_offset")
        if isinstance(bo, (list, tuple)) and len(bo) == 2:
            rm.base_offset = (float(bo[0]), float(bo[1]))
        return rm

    def save(self, path):
        """原子写: 临时文件 + fsync + os.replace

        路线是手工建模成果 (平台/绳梯/连接上百条), 直接 "w" 截断再 dump 一旦
        中断就留下半截 JSON, 整张图打不开。
        """
        import datetime
        d = self.to_dict(saved_at=datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        path = os.path.abspath(path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.tmp{os.getpid()}"
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                json.dump(d, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return path

    @classmethod
    def load(cls, path):
        try:
            with open(path, encoding="utf-8-sig") as f:
                return cls.from_dict(json.load(f))
        except json.JSONDecodeError as e:
            raise RouteError(f"路线文件损坏(JSON 解析失败): {path}: {e}") from None
        except (KeyError, TypeError, ValueError) as e:
            raise RouteError(f"路线文件内容不合法: {path}: {e!r}") from None
