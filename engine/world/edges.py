# -*- coding: utf-8 -*-
"""G2: 动作转移边自动生成（下跳 / 跳跃 / 爬梯），含可达性与遮挡校验

对应《04_拓扑地图建模与路径规划》第 4 节：
  · DOWN_JUMP: ΔY 35~320px、水平重叠 >= 50px、触发区两端各收缩 10px；
               深层下跳若被"更近的平台"在 trigger_x 处遮挡则丢弃
  · JUMP_L/R : v_y0=-555, g=2000, vx=125, 空中水平推进 <= 0.5s
               起跳点按源平台安全区采样（留 15px 边距），落点须在目标安全区（留 8px），
               轨迹中间不得被其它平台截获
  · CLIMB_UP/DOWN: 来自 graph 的梯绳上下绑定
  · WALK_DROP: 边缘自然下落（ΔY>300 且边缘不被中间平台截获）

只读 graph，输出边列表；不参与运行时。
"""
from __future__ import annotations

# ---- 世界坐标 -> canvas（小地图像素）换算：边里同时保留两套坐标 ----
CANVAS_W = 250.0
CANVAS_H = 99.0


def _mini(graph):
    mm = graph.get("miniMap") or {}
    return (float(mm.get("centerX") or 0.0), float(mm.get("centerY") or 0.0),
            float(mm.get("width") or 1.0), float(mm.get("height") or 1.0))


def w2c(graph, wx, wy):
    cx, cy, ww, wh = _mini(graph)
    return ((wx + cx) * CANVAS_W / ww, (wy + cy) * CANVAS_H / wh)



def cx_range(graph, p):
    """平台在 canvas 空间的 x_range。"""
    c1 = w2c(graph, float(p["x_min"]), float(p["y"]))
    c2 = w2c(graph, float(p["x_max"]), float(p["y"]))
    return (min(c1[0], c2[0]), max(c1[0], c2[0]))


def portal_zones(graph):
    """-> [(cx, cy)] 传送门在 canvas 空间的中心。"""
    out = []
    for p in graph.get("portals") or []:
        try:
            c = w2c(graph, float(p["x"]), float(p["y"]))
            out.append((c[0], c[1]))
        except Exception:                              # noqa: BLE001
            continue
    return out


GRAVITY = 2000.0
VY0 = -555.0
# vx 用**实测标定值**：62 条已跑通 jump_links 最大水平跨度 7.0 canvas px ≈ 112 世界 px，
# 按空中 0.555s 反推 ≈ 202 世界 px/s（文档的 125 明显偏小，只是它那台客户端）。
VX = 202.0
AIRTIME_CAP = 0.60

# 传送门禁区（canvas px）：附近禁止跳跃/下跳/爬梯，避免按上键被传走
PORTAL_DX = 26.0
PORTAL_DY = 18.0

# 下跳：119 条已跑通 drop_links 实测高差 3~54 canvas px ≈ 48~864 世界 px
DOWN_MIN = 48.0
DOWN_MAX = 864.0
DOWN_OVERLAP_MIN = 50.0
DOWN_SHRINK = 10.0

TAKEOFF_MARGIN = 15.0
LANDING_MARGIN = 8.0

COST = {
    "DOWN_JUMP": lambda dy: 0.18 + dy / 1000.0,
    "JUMP": lambda dy: 0.55 + abs(dy) / 800.0,
    "CLIMB_UP": lambda ln: 2.0 + ln / 80.0,
    "CLIMB_DOWN": lambda ln: 1.5 + ln / 100.0,
    "WALK_DROP": lambda dy: 0.45 + dy / 900.0,
}


def _landing_x(launch_x: float, src_y: float, dst_y: float, direction: str):
    dy = dst_y - src_y
    disc = VY0 * VY0 + 2.0 * GRAVITY * dy
    if disc < 0:
        return None
    air = (-VY0 + disc ** 0.5) / GRAVITY
    travel = VX * min(AIRTIME_CAP, air)
    return launch_x + (travel if direction == "right" else -travel), air


def _x_at(launch_x: float, src_y: float, direction: str, t: float) -> float:
    return launch_x + (VX * t if direction == "right" else -VX * t)


def _intercepted(platforms, src_id, dst_id, launch_x, src_y, dst_y, direction, air):
    """轨迹是否被中间平台截获（按每个中间平台高度处的 x 判定）。"""
    for p in platforms:
        if p["id"] in (src_id, dst_id):
            continue
        py = float(p["y"])
        if not (min(src_y, dst_y) < py < max(src_y, dst_y)):
            continue
        dy = py - src_y
        disc = VY0 * VY0 + 2.0 * GRAVITY * dy
        if disc < 0:
            continue
        t = (-VY0 + disc ** 0.5) / GRAVITY
        if t > air:
            continue
        x = _x_at(launch_x, src_y, direction, t)
        if float(p["x_min"]) - 1.0 <= x <= float(p["x_max"]) + 1.0:
            return True
    return False


def build_edges(graph: dict) -> dict:
    plats = sorted(graph["platforms"], key=lambda p: p["id"])
    edges = []

    # ---------- DOWN_JUMP ----------
    for up in plats:
        for lo in plats:
            if lo["id"] == up["id"]:
                continue
            drop = float(lo["y"]) - float(up["y"])
            if not (DOWN_MIN <= drop <= DOWN_MAX):
                continue
            lo_x = max(float(up["x_min"]), float(lo["x_min"]))
            hi_x = min(float(up["x_max"]), float(lo["x_max"]))
            if hi_x - lo_x < DOWN_OVERLAP_MIN:
                continue
            s_lo, s_hi = lo_x + DOWN_SHRINK, hi_x - DOWN_SHRINK
            if s_hi <= s_lo:
                continue
            tx = (s_lo + s_hi) / 2.0
            edges.append({
                "from": up["id"], "to": lo["id"], "action": "DOWN_JUMP",
                "trigger_x_range": (round(s_lo, 1), round(s_hi, 1)),
                "trigger_x": round(tx, 1), "landing_x": round(tx, 1),
                "dy": round(drop, 1), "cost": round(COST["DOWN_JUMP"](drop), 3),
                "canvas_trigger_x_range": (round(w2c(graph, s_lo, up["y"])[0], 1),
                                           round(w2c(graph, s_hi, up["y"])[0], 1)),
                "canvas_trigger_x": round(w2c(graph, tx, up["y"])[0], 1),
            })

    # ---------- 下跳遮挡过滤（深层下跳被中间平台挡住则丢弃）----------
    kept = []
    for e in edges:
        up = next(p for p in plats if p["id"] == e["from"])
        lo = next(p for p in plats if p["id"] == e["to"])
        blocked = False
        for p in plats:
            if p["id"] in (up["id"], lo["id"]):
                continue
            if not (float(up["y"]) < float(p["y"]) < float(lo["y"])):
                continue
            _p0, _p1 = cx_range(graph, p)
            _tx_c = e.get("canvas_trigger_x")
            _tx = float(_tx_c) if _tx_c is not None else \
                w2c(graph, float(e["trigger_x"]), float(up["y"]))[0]
            if _p0 - 1.0 <= _tx <= _p1 + 1.0:
                blocked = True
                break
        if not blocked:
            kept.append(e)
    drop_edges = kept

    # ---------- JUMP_L / JUMP_R ----------
    jump_edges = []
    for src in plats:
        for dst in plats:
            if dst["id"] == src["id"]:
                continue
            # 收敛：只考虑水平距离 <= 260 canvas px（≈4160 世界 px 的相邻台）
            if not (float(src["x_max"]) + 260.0 >= float(dst["x_min"])
                    and float(dst["x_max"]) + 260.0 >= float(src["x_min"])):
                continue
            if (float(dst["y"]) - float(src["y"])) < -77.0:
                continue                    # 上跳上限 = vy0^2/(2g) ≈ 77 世界 px（≈4.8 canvas px）
            for direction in ("left", "right"):
                # 起跳安全区（源平台两端各留 15px）
                lo = float(src["x_min"]) + TAKEOFF_MARGIN
                hi = float(src["x_max"]) - TAKEOFF_MARGIN
                if hi <= lo:
                    continue
                best = None
                x = lo
                while x <= hi:
                    res = _landing_x(x, float(src["y"]), float(dst["y"]), direction)
                    if res is not None:
                        land, air = res
                        dst_lo = float(dst["x_min"]) + LANDING_MARGIN
                        dst_hi = float(dst["x_max"]) - LANDING_MARGIN
                        if dst_lo <= land <= dst_hi:
                            if not _intercepted(plats, src["id"], dst["id"], x,
                                                float(src["y"]), float(dst["y"]),
                                                direction, air):
                                if best is None or abs(land - (dst_lo + dst_hi) / 2) < best[2]:
                                    best = (x, land, abs(land - (dst_lo + dst_hi) / 2), air)
                    x += 5.0
                if best is not None:
                    jump_edges.append({
                        "from": src["id"], "to": dst["id"],
                        "action": "JUMP_LEFT" if direction == "left" else "JUMP_RIGHT",
                        "takeoff_x": round(best[0], 1), "landing_x": round(best[1], 1),
                        "dy": round(float(dst["y"]) - float(src["y"]), 1),
                        "air_time": round(min(AIRTIME_CAP, best[3]), 3),
                        "cost": round(COST["JUMP"](float(dst["y"]) - float(src["y"])), 3),
                        "canvas_takeoff_x": round(w2c(graph, best[0], src["y"])[0], 1),
                        "canvas_landing_x": round(w2c(graph, best[1], dst["y"])[0], 1),
                        "canvas_dy": round(w2c(graph, 0, dst["y"])[1]
                                           - w2c(graph, 0, src["y"])[1], 1),
                    })

    # ---------- CLIMB ----------
    climb_edges = []
    for ld in graph.get("ladders") or []:
        bottom, top = ld.get("bottom_platform_id"), ld.get("top_platform_id")
        ln = float(ld["y2"]) - float(ld["y1"])
        if bottom and top and bottom != top:
            _bp = next((p for p in graph["platforms"] if int(p["id"]) == int(bottom)), None)
            # 绳底与下平台表面的竖直距离（>20 世界 px 说明要跳起抓梯）
            _gap = None
            if _bp is not None:
                try:
                    _gap = round(float(ld["y2"]) - float(_bp["y"]), 1)
                except Exception:                      # noqa: BLE001
                    _gap = None
            _tp = next((p for p in graph["platforms"] if int(p["id"]) == int(top)), None)
            _lx = w2c(graph, float(ld["x"]), float(ld.get("y1") or 0))[0]
            _ok = False
            if _bp is not None and _tp is not None:
                b0, b1 = cx_range(graph, _bp)
                t0, t1 = cx_range(graph, _tp)
                _ok = ((b0 - 1.5 <= _lx <= b1 + 1.5) and (t0 - 1.5 <= _lx <= t1 + 1.5))
            if not _ok:
                continue
            climb_edges.append({
                "from": bottom, "to": top, "action": "CLIMB_UP",
                "trigger_x": ld["x"], "ladder_id": ld["id"],
                "ladder_bottom_gap": _gap,
                "canvas_trigger_x": round(w2c(graph, float(ld["x"]),
                                              float(graph["platforms"][0]["y"]))[0], 1),
                "cost": round(COST["CLIMB_UP"](ln), 3),
            })
            climb_edges.append({
                "from": top, "to": bottom, "action": "CLIMB_DOWN",
                "trigger_x": ld["x"], "ladder_id": ld["id"],
                "ladder_bottom_gap": _gap,
                "canvas_trigger_x": round(w2c(graph, float(ld["x"]),
                                              float(graph["platforms"][0]["y"]))[0], 1),
                "cost": round(COST["CLIMB_DOWN"](ln), 3),
            })

    # ---------- WALK_DROP（边缘自然下落，ΔY>300）----------
    walk_drops = []
    for src in plats:
        for dst in plats:
            if dst["id"] == src["id"]:
                continue
            drop = float(dst["y"]) - float(src["y"])
            if drop <= 300 or drop > 1200:
                continue
            if not (float(src["x_max"]) + 220.0 >= float(dst["x_min"])
                    and float(dst["x_max"]) + 220.0 >= float(src["x_min"])):
                continue
            for direction in ("left", "right"):
                exit_x = (float(src["x_max"]) + 4.0) if direction == "right" \
                    else (float(src["x_min"]) - 4.0)
                land = (float(dst["x_min"]) + LANDING_MARGIN) if direction == "right" \
                    else (float(dst["x_max"]) - LANDING_MARGIN)
                if not (float(dst["x_min"]) <= land <= float(dst["x_max"])):
                    continue
                blocked = any(
                    float(src["y"]) < float(p["y"]) < float(dst["y"])
                    and float(p["x_min"]) - 1 <= exit_x <= float(p["x_max"]) + 1
                    for p in plats if p["id"] not in (src["id"], dst["id"]))
                if blocked:
                    continue
                walk_drops.append({
                    "from": src["id"], "to": dst["id"],
                    "action": "WALK_RIGHT_DROP" if direction == "right" else "WALK_LEFT_DROP",
                    "trigger_x": round(exit_x, 1), "landing_x": round(land, 1),
                    "dy": round(drop, 1), "cost": round(COST["WALK_DROP"](drop), 3),
                    "canvas_trigger_x": round(w2c(graph, exit_x, src["y"])[0], 1),
                    "canvas_landing_x": round(w2c(graph, land, dst["y"])[0], 1),
                })

    # ---- 传送门禁区过滤 ----
    zones = portal_zones(graph)

    def _in_portal(cx, cy):
        for zx, zy in zones:
            if abs(float(cx) - zx) <= PORTAL_DX and abs(float(cy) - zy) <= PORTAL_DY:
                return True
        return False

    def _keep(edges_, cx_key, cy_key):
        out = []
        for e in edges_:
            cxv = e.get(cx_key)
            if cxv is None:
                out.append(e)
                continue
            try:
                # 用"该边所属平台"的 y 近似判断竖直距离
                pid = int(e.get("from"))
                py = None
                for p in graph["platforms"]:
                    if int(p["id"]) == pid:
                        py = w2c(graph, float(p["x_min"]), float(p["y"]))[1]
                        break
                if py is not None and _in_portal(float(cxv), py):
                    continue
            except Exception:                          # noqa: BLE001
                pass
            out.append(e)
        return out

    # 只有"按上键"的爬梯会和传送门冲突；跳跃/下跳/自然下落不按上键，保持不动

    # 爬梯：梯子 canvas x 落在传送门 x 附近就整条去掉（按上键会被传走）
    climb_edges = [e for e in climb_edges
                   if not any(abs(float(e.get("canvas_trigger_x") or 999) - zx) <= PORTAL_DX
                              for zx, _zy in zones)]

    return {
        "action_edges": {
            "down_jump": drop_edges,
            "jump": jump_edges,
            "climb": climb_edges,
            "walk_drop": walk_drops,
        },
        "counts": {
            "down_jump": len(drop_edges),
            "jump": len(jump_edges),
            "climb": len(climb_edges),
            "walk_drop": len(walk_drops),
            "total": len(drop_edges) + len(jump_edges) + len(climb_edges) + len(walk_drops),
        },
    }