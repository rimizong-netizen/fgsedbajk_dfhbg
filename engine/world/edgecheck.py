# -*- coding: utf-8 -*-
"""G4-3 边自检：重新用"标定后的物理"验算每条动作边是否真的可达 / 几何自洽

检查项：
  DOWN_JUMP : ΔY 在下跳实测区间(48~864 世界 px)、触发点落在源平台 x 内、落点在目标平台 x 内、
              且触发点正下方**没有更近的平台**（遮挡）
  JUMP_L/R  : 按 vx=202 世界 px/s、g=2000、v0y=-555 重算落点，须落在目标平台 x 内、Δy 不高于上跳上限
  CLIMB     : 梯子 canvas x 落在下层/上层平台 x 范围内（±1.5）、两端平台都存在
  WALK_DROP : 边缘点落在源平台 x 内、落点在目标平台 x 内
输出：每类边 pass/fail 计数 + 前若干失败样例（供修图/修参）
"""
from __future__ import annotations

import json
import os

G = 2000.0
V0Y = -555.0
VX = 202.0          # 实测标定
UP_MAX = 77.0       # v0y^2/2g 世界 px
DOWN_MIN, DOWN_MAX = 48.0, 864.0


def _air_time(dy_world: float):
    disc = V0Y * V0Y + 2.0 * G * dy_world
    if disc < 0:
        return None
    return (-V0Y + disc ** 0.5) / G


def check(map_id: str, data_dir: str) -> dict:
    graph = json.load(open(os.path.join(data_dir, "graph", f"{map_id}.graph.json"),
                           encoding="utf-8"))
    edges = json.load(open(os.path.join(data_dir, "graph", f"{map_id}.edges.json"),
                           encoding="utf-8"))
    plats = {int(p["id"]): p for p in graph["platforms"]}
    mm = graph.get("miniMap") or {}
    # 世界 -> canvas
    cw, ch = 250.0, 99.0
    ww = float(mm.get("width") or 1.0)
    wh = float(mm.get("height") or 1.0)
    ccx = float(mm.get("centerX") or 0.0)
    ccy = float(mm.get("centerY") or 0.0)

    def w2c(wx, wy):
        return ((wx + ccx) * cw / ww, (wy + ccy) * ch / wh)

    for p in plats.values():
        c1 = w2c(float(p["x_min"]), float(p["y"]))
        c2 = w2c(float(p["x_max"]), float(p["y"]))
        p["_x0"], p["_x1"] = min(c1[0], c2[0]), max(c1[0], c2[0])
        p["_cy"] = (c1[1] + c2[1]) / 2.0

    res = {"down_jump": [0, 0, []], "jump": [0, 0, []],
           "climb": [0, 0, []], "walk_drop": [0, 0, []]}
    ae = edges.get("action_edges") or {}

    for e in ae.get("down_jump") or []:
        src, dst = plats.get(int(e["from"])), plats.get(int(e["to"]))
        ok, why = False, ""
        if src and dst:
            dy = float(dst["y"]) - float(src["y"])
            tx = float(e.get("canvas_trigger_x") or 0.0)
            in_src = src["_x0"] - 1.0 <= tx <= src["_x1"] + 1.0
            in_dst = dst["_x0"] - 1.0 <= tx <= dst["_x1"] + 1.0
            blocked = any(
                src["_cy"] + 0.5 < p["_cy"] < dst["_cy"] - 0.5
                and p["_x0"] - 0.5 <= tx <= p["_x1"] + 0.5
                for p in plats.values() if p["id"] not in (src["id"], dst["id"]))
            ok = (DOWN_MIN <= dy <= DOWN_MAX) and in_src and in_dst and not blocked
            why = ("" if ok else
                   f"dy={dy:.0f} in_src={in_src} in_dst={in_dst} blocked={blocked}")
        res["down_jump"][0 if ok else 1] += 1
        if not ok and len(res["down_jump"][2]) < 5:
            res["down_jump"][2].append(f"p{e['from']}->p{e['to']} {why}")

    for e in ae.get("jump") or []:
        src, dst = plats.get(int(e["from"])), plats.get(int(e["to"]))
        ok, why = False, ""
        if src and dst:
            dy_canvas = dst["_cy"] - src["_cy"]
            dy_world = dy_canvas * (wh / ch)
            air = _air_time(dy_world)
            if air is None or dy_world < -UP_MAX:
                why = f"上跳超上限 dy={dy_world:.0f}"
            else:
                tx = float(e.get("canvas_takeoff_x") or 0.0)
                d = "right" if e["action"] == "JUMP_RIGHT" else "left"
                land = tx + (1 if d == "right" else -1) * (VX / (ww / cw)) * min(0.60, air)
                in_src = src["_x0"] - 1.0 <= tx <= src["_x1"] + 1.0
                in_dst = dst["_x0"] - 1.0 <= land <= dst["_x1"] + 1.0
                ok = in_src and in_dst
                why = "" if ok else f"takeoff_in_src={in_src} land={land:.1f} in_dst={in_dst}"
        res["jump"][0 if ok else 1] += 1
        if not ok and len(res["jump"][2]) < 5:
            res["jump"][2].append(f"p{e['from']}->p{e['to']} {e['action']} {why}")

    for e in ae.get("climb") or []:
        src, dst = plats.get(int(e["from"])), plats.get(int(e["to"]))
        ok, why = False, ""
        if src and dst:
            lx = float(e.get("canvas_trigger_x") or 0.0)
            in_src = src["_x0"] - 1.5 <= lx <= src["_x1"] + 1.5
            in_dst = dst["_x0"] - 1.5 <= lx <= dst["_x1"] + 1.5
            ok = in_src and in_dst
            why = "" if ok else f"lx={lx:.1f} in_src={in_src} in_dst={in_dst}"
        res["climb"][0 if ok else 1] += 1
        if not ok and len(res["climb"][2]) < 5:
            res["climb"][2].append(f"p{e['from']}->p{e['to']} {e['action']} {why}")

    for e in ae.get("walk_drop") or []:
        src, dst = plats.get(int(e["from"])), plats.get(int(e["to"]))
        ok, why = False, ""
        if src and dst:
            tx = float(e.get("canvas_trigger_x") or 0.0)
            lx = float(e.get("canvas_landing_x") or 0.0)
            in_src = src["_x0"] - 1.0 <= tx <= src["_x1"] + 1.0
            in_dst = dst["_x0"] - 1.0 <= lx <= dst["_x1"] + 1.0
            ok = in_src and in_dst
            why = "" if ok else f"tx={tx:.1f} in_src={in_src} lx={lx:.1f} in_dst={in_dst}"
        res["walk_drop"][0 if ok else 1] += 1
        if not ok and len(res["walk_drop"][2]) < 5:
            res["walk_drop"][2].append(f"p{e['from']}->p{e['to']} {why}")

    return res


def main(map_id="101040000"):
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data = os.path.join(ROOT, "data", "world")
    res = check(map_id, data)
    print(f"边自检 {map_id}（vx={VX:.0f} 世界 px/s, 上跳上限 {UP_MAX:.0f}, "
          f"下跳 {DOWN_MIN:.0f}~{DOWN_MAX:.0f}）：")
    tot_ok = tot_bad = 0
    for k, (ok, bad, ex) in res.items():
        tot_ok += ok
        tot_bad += bad
        print(f"  {k:10s} pass={ok:<4} fail={bad:<4}"
              + ("" if not ex else "  例: " + "; ".join(ex[:2])))
    print(f"  合计 pass={tot_ok} fail={tot_bad}")
    return 0 if tot_bad == 0 else 1


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "101040000"))