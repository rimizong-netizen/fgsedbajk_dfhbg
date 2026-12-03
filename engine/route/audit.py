# -*- coding: utf-8 -*-
"""路线自检 (route audit) —— 移植麦嘟嘟/上游的「先验路线」思路

为什么要有它 (实机血泪):
  · p0[17,69] 与 p3[65,132] 的 x 范围**重叠 5px**, y 只差 11px
    -> 黄点抖 1~2px 就"站错平台", 导航每 0.3s 重规划一次 (日志刷屏, 主循环 0.8s/圈)
  · 下跳边 to_x 落在**起点平台内部**, 两侧出口又都不在目标平台
    -> 每次落到最底层, 走 3 次后整条边判死 + 目标拉黑 90s
  · 上游的 route_audit.py 就是干这个的: 跑之前先把"画歪了"的地方量出来

检查项 (每条都对应一类实测故障):
  P0 越界/错边 : 平接/跳/下跳的落点不在目标平台; 下跳两侧出口都落空
  P0 重叠平台  : 两平台 x 重叠且 |dy| 小 -> 归属必然抖动
  P1 梯子端点  : 梯子 y_range 端点没接到两端平台高度 / 梯子 x 不在平台范围内
  P1 平台过窄  : 平台宽度 < 站桩所需
  P1 孤立平台  : 没有任何边的平台 (永远走不到)
  P2 站桩点    : 站桩点不在任何平台上 / 站桩点贴边
  P2 间隙过大  : 平接两端 x 相距过远 (人要走过去, 超过 80px 建议加梯/跳)
"""
from __future__ import annotations

# 判定阈值 (都可调)
OVERLAP_DY = 16.0      # 平台 x 重叠时, |dy| 小于这个值 = 危险 (黄点归属会抖)
LADDER_END_TOL = 6.0   # 梯子端点与平台高度允许的偏差
MIN_PLAT_W = 12.0      # 平台最小宽度
LINK_MAX_GAP = 80.0    # 平接两端最大水平距离


def _p(rm, pid):
    try:
        return rm.platform(pid)
    except Exception:  # noqa: BLE001
        return None


def _overlap(a0, a1, b0, b1) -> float:
    return min(a1, b1) - max(a0, b0)


def audit_route(rm) -> list:
    """-> [{level, code, msg, fix, ids}] (按 level 排序)"""
    out = []

    def add(level, code, msg, fix="", ids=None):
        out.append({"level": level, "code": code, "msg": msg,
                    "fix": fix, "ids": list(ids or [])})

    plats = list(getattr(rm, "platforms", []) or [])
    if not plats:
        add("P0", "no_platform", "路线里没有任何平台", "在路线页至少画一条平台")
        return out

    # ---------- 1) 平台 x 重叠 + y 太近 (归属抖动) ----------
    for i in range(len(plats)):
        for j in range(i + 1, len(plats)):
            a, b = plats[i], plats[j]
            ov = _overlap(a.x0, a.x1, b.x0, b.x1)
            dy = abs(float(a.y) - float(b.y))
            if ov > 0 and dy > 0 and dy < OVERLAP_DY:
                # 分级: 高度差 <=12px = 归属必然抖 (P0); 12~16px = 只在黄点抖得厉害时
                # 才会错 (P2, 提示性)。上游(麦嘟嘟)的同图平台之间是**留空隙**的,
                # 我们这张表里大量浮台压在长平台上方属于正常关卡地形 -> 不升级成 P0。
                lvl = "P0" if dy <= 12.0 else "P2"
                add(lvl, "platform_overlap",
                    f"p{a.id}[{a.x0},{a.x1}]y={a.y} 与 p{b.id}[{b.x0},{b.x1}]y={b.y} "
                    f"x 重叠 {ov:.0f}px, 高度只差 {dy:.0f}px",
                    f"把 p{a.id} 或 p{b.id} 的 x 端点各缩 3~5px 留出空隙 "
                    f"(重叠处黄点归属会来回跳 -> 站错平台)",
                    [a.id, b.id])

    # ---------- 2) 平台过窄 ----------
    for p in plats:
        w = float(p.x1) - float(p.x0)
        if w < MIN_PLAT_W:
            add("P1", "platform_narrow",
                f"p{p.id} 宽度只有 {w:.0f}px (x=[{p.x0},{p.x1}])",
                f"宽度 <{MIN_PLAT_W:.0f}px 站不稳, 建议放宽或删掉", [p.id])

    # ---------- 3) 边: 落点必须在目标平台上 ----------
    for kind in ("walk", "jump", "drop"):
        for e in (getattr(rm, "links", []) or []):
            if str(getattr(e, "kind", "")).lower() != kind:
                continue
            tp = _p(rm, getattr(e, "to_p", None))
            fp = _p(rm, getattr(e, "from_p", None))
            if tp is None or fp is None:
                add("P0", "edge_dangling",
                    f"{kind}#{getattr(e, 'id', '?')} 指向不存在的平台 "
                    f"(from={getattr(e, "from_p", None)} to={getattr(e, "to_p", None)})",
                    "删掉这条边或补上平台")
                continue
            if not (tp.x0 - 1 <= e.to_x <= tp.x1 + 1):
                add("P0", "edge_bad_landing",
                    f"{kind}#{getattr(e, 'id', '?')} 落点 x={e.to_x} 不在目标平台 "
                    f"p{tp.id}[{tp.x0},{tp.x1}]",
                    f"把 to_x 改到 [{tp.x0},{tp.x1}] 内", [fp.id, tp.id])

            # 下跳特判: 落点在起点平台内部 + 两侧出口都不在目标平台 -> 必然落空
            if kind == "drop" and fp.x0 <= e.to_x <= fp.x1:
                # 严格判定: 走出边缘的**落点必须真落在目标平台内**
                # (实测 p4[65,121]->p3[65,132]: 左出口 x=64 差 1px 就落空掉到最底层)
                ok_l = tp.x0 <= (fp.x0 - 1) <= tp.x1
                ok_r = tp.x0 <= (fp.x1 + 1) <= tp.x1
                _pref_left = float(e.to_x) < float(e.from_x)
                if ok_l != ok_r:
                    _good = "left" if ok_l else "right"
                    add("P2", "drop_side_flipped",
                        f"下跳#{getattr(e, 'id', '?')} 画在{'左' if _pref_left else '右'}侧, "
                        f"但只有{'左' if ok_l else '右'}侧出口能落到 p{tp.id}[{tp.x0},{tp.x1}] "
                        f"(运行时会自动换边兜住, 但建议改对)",
                        f"把这条下跳改成从 {_good} 侧离开: "
                        f"from_x={fp.x0 + 2 if ok_l else fp.x1 - 2}, "
                        f"to_x={(fp.x0 - 2) if ok_l else (fp.x1 + 2)}",
                        [fp.id, tp.id])
                if not (ok_l or ok_r):
                    add("P0", "drop_no_exit",
                        f"下跳#{getattr(e, 'id', '?')}: to_x={e.to_x} 在起点平台 "
                        f"p{fp.id}[{fp.x0},{fp.x1}] 内部, 两侧出口 "
                        f"x={fp.x0 - 1}/{fp.x1 + 1} 都落不到 p{tp.id}[{tp.x0},{tp.x1}]",
                        "把这条下跳画到目标平台真正覆盖的那一侧 (通常是平台的另一端)",
                        [fp.id, tp.id])
            elif kind in ("walk", "jump"):
                gap = abs(float(e.to_x) - float(e.from_x))
                if kind == "walk" and gap > LINK_MAX_GAP:
                    add("P2", "link_too_far",
                        f"平接#{getattr(e, 'id', '?')} 两端相距 {gap:.0f}px "
                        f"({e.from_x}->{e.to_x})",
                        f">{LINK_MAX_GAP:.0f}px 人要走很久, 确认不是漏了梯子/跳", )

    # ---------- 4) 梯子 ----------
    for ld in (getattr(rm, "ladders", []) or []):
        up, dn = _p(rm, ld.up), _p(rm, ld.down)
        if up is None or dn is None:
            add("P0", "ladder_dangling",
                f"梯子#{ld.id} 指向不存在的平台 (up={ld.up} down={ld.down})",
                "删掉或修正梯子两端的平台")
            continue
        y0, y1 = sorted((float(ld.y0), float(ld.y1)))
        hi_p, lo_p = (up, dn) if float(up.y) <= float(dn.y) else (dn, up)
        d_hi = abs(float(hi_p.y) - y0)
        d_lo = abs(float(lo_p.y) - y1)
        if d_hi > LADDER_END_TOL or d_lo > LADDER_END_TOL:
            add("P1", "ladder_ends",
                f"梯子#{ld.id} y={y0:.0f}~{y1:.0f}, 上端离 p{hi_p.id}(y={hi_p.y}) "
                f"{d_hi:.0f}px, 下端离 p{lo_p.id}(y={lo_p.y}) {d_lo:.0f}px",
                f"把梯子 y_range 改成 [{hi_p.y}, {lo_p.y}] 或按实际画面重画")
        for p in (up, dn):
            if not (float(p.x0) - 2 <= float(ld.x) <= float(p.x1) + 2):
                add("P1", "ladder_x_outside",
                    f"梯子#{ld.id} x={ld.x} 不在 p{p.id}[{p.x0},{p.x1}] 范围内",
                    "梯子 x 必须落在它连接的两个平台的 x 范围内",
                    [p.id])

    # ---------- 5) 连通性 (孤立平台) ----------
    adj = {}
    for p in plats:
        adj.setdefault(p.id, set())
    for e in (getattr(rm, "links", []) or []):
        a, b = getattr(e, "from_p", None), getattr(e, "to_p", None)
        if a in adj and b in adj:
            adj[a].add(b)
            adj[b].add(a)          # 导航会自动补回程, 视为双向
    for ld in (getattr(rm, "ladders", []) or []):
        if ld.up in adj and ld.down in adj:
            adj[ld.up].add(ld.down)
            adj[ld.down].add(ld.up)
    if plats:
        seen, stack = {plats[0].id}, [plats[0].id]
        while stack:
            cur = stack.pop()
            for nxt in adj.get(cur, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        for p in plats:
            if p.id not in seen:
                add("P1", "platform_isolated",
                    f"p{p.id} 没有任何边能到达 (孤立平台)",
                    "给它加一条平接/梯子/跳, 或删掉", [p.id])

    # ---------- 6) 站桩点 ----------
    for st in (getattr(rm, "stations", []) or []):
        pid = getattr(st, "platform", None)
        x = getattr(st, "x", None)
        if pid is None or x is None:
            continue
        p = _p(rm, pid)
        if p is None or not (p.x0 <= x <= p.x1):
            add("P2", "station_off_platform",
                f"站桩点 p{pid}@{x} 不落在平台范围内",
                "站桩点要在自己要站的平台 x 区间内")
        elif min(abs(x - p.x0), abs(p.x1 - x)) < 4:
            add("P2", "station_at_edge",
                f"站桩点 p{pid}@{x} 贴着平台边缘 (距边 {min(abs(x - p.x0), abs(p.x1 - x)):.0f}px)",
                "往里挪 5~10px, 贴边容易被卡/掉下去")

    _order = {"P0": 0, "P1": 1, "P2": 2}
    out.sort(key=lambda d: _order.get(d["level"], 9))
    return out


def audit_file(path):
    """对一个 route json 做体检 -> (name, findings)"""
    from route import RouteMap
    rm = RouteMap.load(path)
    return getattr(rm, "name", path), audit_route(rm)


def format_findings(name, findings, limit=0) -> str:
    if not findings:
        return f"[route-audit] {name}: OK (没有发现问题)"
    lines = [f"[route-audit] {name}: {len(findings)} 条"]
    for f in (findings[:limit] if limit else findings):
        lines.append(f"  {f['level']} {f['code']}: {f['msg']}")
        if f.get("fix"):
            lines.append(f"        -> {f['fix']}")
    return "\n".join(lines)
