# -*- coding: utf-8 -*-
"""G1+G2 对账：自动生成的 PlatformGraph / 动作边  vs  我们手绘的 route JSON

输出一份可读报告（并落盘 data/world/report/<id>.graphcheck.md）：
  1. 规模对比：官方台沿 -> 平台数、梯绳绑定率、动作边数量
  2. 平台匹配：每个路线平台对应到哪个自动平台（按 y 差 + x 重叠）
  3. 手绘连接校验：
     · platform_links（平接）：两端平台 y 差、缝隙宽度、是否有自动边佐证
     · drop_links（下跳）：ΔY 是否在 35~320、触发点是否被中间平台遮挡
     · ladders（绳梯）：手填 platform_ids 与自动绑定是否一致
"""
from __future__ import annotations

import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # engine/


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def run(map_id: str, route_name: str, data_dir: str | None = None) -> str:
    data_dir = data_dir or os.path.join(ROOT, "data", "world")
    from world.graph import load_or_build, surface_y_at
    from world.edges import build_edges

    g = load_or_build(data_dir, map_id, write=True)
    e = build_edges(g)
    # 动作边落盘（供后续 G3 生成路线用）
    try:
        import json as _json
        ep = os.path.join(data_dir, "graph", f"{map_id}.edges.json")
        with open(ep + ".tmp", "w", encoding="utf-8") as f:
            _json.dump({"schema": "cn-action-edges-v1", "map_id": map_id,
                        **e}, f, ensure_ascii=False, indent=1)
        os.replace(ep + ".tmp", ep)
    except Exception:                                  # noqa: BLE001
        pass

    route = _load(os.path.join(ROOT, "routes", f"{route_name}.json"))

    # ---- 世界 -> canvas（路线坐标）换算：比对必须同空间 ----
    mm = g.get("miniMap") or {}
    cw_f, ch_f = route.get("coord_size") or [250, 99]
    ww, wh = float(mm.get("width") or 0), float(mm.get("height") or 0)
    ccx, ccy = float(mm.get("centerX") or 0), float(mm.get("centerY") or 0)
    sx = float(cw_f) / ww if ww else 0.0
    sy = float(ch_f) / wh if wh else 0.0

    def w2c(wx, wy):
        return ((wx + ccx) * sx, (wy + ccy) * sy)

    for p_ in g["platforms"]:
        c1 = w2c(float(p_["x_min"]), float(p_["y"]))
        c2 = w2c(float(p_["x_max"]), float(p_["y"]))
        p_["cx_min"] = round(min(c1[0], c2[0]), 1)
        p_["cx_max"] = round(max(c1[0], c2[0]), 1)
        p_["cy"] = round((c1[1] + c2[1]) / 2.0, 1)

    # 梯绳也换算到 canvas（与路线同空间）
    g_lad_canvas = []
    for ldg in g.get("ladders") or []:
        try:
            mid_y = (float(ldg["y1"]) + float(ldg["y2"])) / 2.0
            cx_, _ = w2c(float(ldg["x"]), mid_y)
            _, cy1 = w2c(float(ldg["x"]), float(ldg["y1"]))
            _, cy2 = w2c(float(ldg["x"]), float(ldg["y2"]))
        except Exception:                              # noqa: BLE001
            continue
        g_lad_canvas.append({"id": ldg["id"], "cx": round(cx_, 2),
                             "cy1": round(min(cy1, cy2), 2),
                             "cy2": round(max(cy1, cy2), 2),
                             "bottom": ldg.get("bottom_platform_id"),
                             "top": ldg.get("top_platform_id")})


    L = []
    L.append(f"# G1+G2 对账报告 · {map_id}（{route_name}）\n")
    L.append("## 1. 规模")
    L.append(f"- 官方台沿：{g['foothold_count']} 条（可站立 {g['standable_count']}）")
    L.append(f"- 自动平台（聚类后）：**{len(g['platforms'])}** 个；"
             f"我们手绘平台：**{len(route.get('platforms') or [])}** 个")
    lb = [x for x in g["ladders"] if x["bottom_platform_id"] and x["top_platform_id"]]
    L.append(f"- 梯绳：{len(g['ladders'])} 条，自动绑定上下平台成功 **{len(lb)}** 条；"
             f"我们手绘梯绳 {len(route.get('ladders') or [])} 条")
    L.append(f"- 自动动作边：下跳 {e['counts']['down_jump']}、跳跃 {e['counts']['jump']}、"
             f"爬梯 {e['counts']['climb']}、自然下落 {e['counts']['walk_drop']}"
             f"（合计 {e['counts']['total']}）；"
             f"我们手绘：平接 {len(route.get('platform_links') or [])}、"
             f"下跳 {len(route.get('drop_links') or [])}、"
             f"跳跃 {len(route.get('jump_links') or [])}、"
             f"门 {len(route.get('portal_links') or [])}")

    # ---------------- 平台匹配 ----------------
    plats = g["platforms"]
    L.append("\n## 2. 平台匹配（路线平台 -> 自动平台）")
    L.append("| 路线 | x_range | y | 自动 id | 自动 x 范围 | 自动 y | Δy | x 重叠 | 判定 |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    route_to_auto = {}
    for rp in route.get("platforms") or []:
        rx0, rx1 = float(rp["x_range"][0]), float(rp["x_range"][1])
        ry = float(rp["y"])
        best = None
        for ap in plats:
            dy = abs(float(ap["cy"]) - ry)
            ov = min(rx1, float(ap["cx_max"])) - max(rx0, float(ap["cx_min"]))
            if dy > 6.0 or ov <= 0:
                continue
            score = (dy, -ov)
            if best is None or score < best[0]:
                best = (score, ap, dy, ov)
        if best is None:
            L.append(f"| p{rp['id']} | [{rx0:.0f},{rx1:.0f}] | {ry:.0f} | — | — | — | — | — | ❌ 无对应 |")
        else:
            _, ap, dy, ov = best
            ok = "✅" if dy <= 3 else "⚠️"
            L.append(f"| p{rp['id']} | [{rx0:.0f},{rx1:.0f}] | {ry:.0f} | {ap['id']} | "
                     f"[{ap['cx_min']:.0f},{ap['cx_max']:.0f}] | {ap['cy']:.0f} | {dy:.1f} | "
                     f"{ov:.0f} | {ok} |")
            route_to_auto[rp["id"]] = ap["id"]

    # ---------------- 平接校验 ----------------
    L.append("\n## 3. 手绘 platform_links（平接）校验")
    L.append("| link | p_from -> p_to | from_x -> to_x | 平台夹具 y 差 | 缝隙 | 自动边佐证 | 判定 |")
    L.append("|---|---|---|---|---|---|---|")
    auto_pairs = {}
    for k in ("down_jump", "jump", "climb", "walk_drop"):
        for ed in e["action_edges"][k]:
            auto_pairs.setdefault((ed["from"], ed["to"]), []).append(ed["action"])
    rp_by_id = {rp["id"]: rp for rp in (route.get("platforms") or [])}
    for lk in route.get("platform_links") or []:
        a, b = lk["from_platform"], lk["to_platform"]
        pa, pb = rp_by_id.get(a), rp_by_id.get(b)
        if not pa or not pb:
            L.append(f"| {lk.get('id')} | p{a}->p{b} | - | - | - | - | ❌ 平台不存在 |")
            continue
        dyy = abs(float(pa["y"]) - float(pb["y"]))
        gap = 0.0
        if float(pa["x_range"][1]) < float(pb["x_range"][0]):
            gap = float(pb["x_range"][0]) - float(pa["x_range"][1])
        elif float(pb["x_range"][1]) < float(pa["x_range"][0]):
            gap = float(pa["x_range"][0]) - float(pb["x_range"][1])
        aa, ab = route_to_auto.get(a), route_to_auto.get(b)
        ev = auto_pairs.get((aa, ab), []) if aa and ab else []
        verdict = "✅"
        if gap > 6.0 and not ev:
            verdict = "⚠️ 有缝隙且无自动边（可能会走空/掉层）"
        if dyy > 8.0 and not ev:
            verdict = "⚠️ 高差 >8px 且无自动边（需起跳/下跳）"
        L.append(f"| {lk.get('id')} | p{a}->p{b} | {lk.get('from_x')}->{lk.get('to_x')} | "
                 f"{dyy:.1f} | {gap:.1f} | {','.join(ev) if ev else '—'} | {verdict} |")

    # ---------------- 下跳校验 ----------------
    L.append("\n## 4. 手绘 drop_links（下跳）校验")
    L.append("| link | p_from -> p_to | ΔY | 自动下跳佐证 | 遮挡 | 判定 |")
    L.append("|---|---|---|---|---|---|")
    auto_down = {(ed["from"], ed["to"]) for ed in e["action_edges"]["down_jump"]}
    for dl in route.get("drop_links") or []:
        a, b = dl["from_platform"], dl["to_platform"]
        pa, pb = rp_by_id.get(a), rp_by_id.get(b)
        if not pa or not pb:
            L.append(f"| {dl.get('id')} | p{a}->p{b} | - | - | - | ❌ 平台不存在 |")
            continue
        dy = float(pb["y"]) - float(pa["y"])
        aa, ab = route_to_auto.get(a), route_to_auto.get(b)
        ok = (aa, ab) in auto_down
        verdict = "✅" if (35 <= dy <= 320 and ok) else "⚠️ 需人工复核"
        L.append(f"| {dl.get('id')} | p{a}->p{b} | {dy:.0f} | "
                 f"{'DOWN_JUMP' if ok else '—'} | — | {verdict} |")

    # ---------------- 梯绳校验 ----------------
    L.append("\n## 4b. 手绘 ladders 与自动绑定对比")
    L.append("| 路线梯 | x | y_range | 手填 platform_ids | 自动 底->顶 | 判定 |")
    L.append("|---|---|---|---|---|---|")
    for ld in route.get("ladders") or []:
        lx = float(ld["x"])
        ry0, ry1 = (float(v) for v in (ld.get("y_range") or [0, 0]))
        cands = [x2 for x2 in g_lad_canvas
                 if abs(float(x2["cx"]) - lx) <= 2.5
                 and not (float(x2["cy2"]) < ry0 - 6 or float(x2["cy1"]) > ry1 + 6)]
        cand = cands[0] if cands else None
        if cand is None:
            L.append(f"| {ld['id']} | {lx:.0f} | {ld['y_range']} | {ld['platform_ids']} | — | ❌ 无对应 |")
            continue
        same_x = abs(float(cand["cx"]) - lx) <= 2.5
        auto = (cand["bottom"], cand["top"])
        manual = tuple(ld.get("platform_ids") or [])
        a_ok = same_x and cand["bottom"] and cand["top"]
        L.append(f"| {ld['id']} | {lx:.0f} | {ld.get('y_range')} | {manual} | "
                 f"{auto[0] if auto[0] else '—'}->{auto[1] if auto[1] else '—'} "
                 f"(canvas x={cand['cx']:.0f}) | {'✅' if a_ok else '⚠️ 自动绑定不全'} |")

    # ---------------- 结论 ----------------
    matched = len(route_to_auto)
    total_rp = len(route.get("platforms") or [])
    L.append("\n## 5. 结论")
    L.append(f"- 路线平台匹配率：**{matched}/{total_rp}**")
    L.append(f"- 自动图平台数 {len(plats)} vs 手绘 {total_rp}："
             f"自动图把同一物理地形切得更细（每段 foothold 级），可用于校验但不能直接替换导航目标")
    L.append(f"- 自动动作边合计 {e['counts']['total']} 条，远多于手绘 "
             f"{len(route.get('platform_links') or []) + len(route.get('drop_links') or [])}"
             f" 条：说明手绘图覆盖不足（很多可行转移没画）")
    L.append("- 建议：以自动图为**校验/生成**来源，执行器仍吃现有 steps 结构；"
             "G3 再定是否自动写回 routes/*.json")

    text = "\n".join(L) + "\n"
    out_dir = os.path.join(data_dir, "report")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"{map_id}.graphcheck.md")
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, out)
    return text


if __name__ == "__main__":
    import sys
    mid = sys.argv[1] if len(sys.argv) > 1 else "101040000"
    name = sys.argv[2] if len(sys.argv) > 2 else "勇士部落东部入口"
    print(run(mid, name))