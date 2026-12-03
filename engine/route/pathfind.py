# -*- coding: utf-8 -*-
"""M8a 平台图寻路 — Dijkstra (状态=平台+落点x近似) → 动作步序列

借鉴麦嘟嘟执行语义 (审计文档交叉验证):
  1. 平台图上最低成本路径 ("寻路器选择其他更低成本的路线")
  2. 动作前先走到 from_x, 执行后到达目标平台 ("先移动到起跳X坐标, 再按目标方向跳跃")
  3. 步序列只出原语 (walk/ladder/jump/drop/link), 实际按键与到达确认由 M7 执行层负责
"""
from __future__ import annotations

import heapq

from .model import RouteError

# 动作成本 (可调): walk 按像素, 其余为固定开销 + 高差项
COST = {
    "walk_per_px": 1.0,     # 平台内移动
    "link_extra": 8,        # 跨连接固定开销
    "ladder_base": 30,      # 绳梯固定
    "ladder_per_px": 0.35,  # 绳梯按攀爬高度
    "jump": 55,             # 起跳
    "drop": 25,             # 下跳
    "portal": 40,           # 传送门 (到点按上键)
    "teleport": 45,         # 瞬移 (技能键)
}

# 平接高差超过该值 = 视为上/下台阶 (px, 小地图坐标). 目标更高 -> 主动起跳
_STEP_TOL = 2


def find_route(rmap, start_p, start_x, goal_p, goal_x, penalties=None):
    """在平台图上找最低成本路线 → {'cost': float, 'steps': [...]}, 不可达返回 None

    step 形如:
      {'op': 'walk',  'platform': id, 'to_x': x}
      {'op': 'ladder','platform': id, 'to': pid, 'x': x}
      {'op': 'jump'|'drop'|'link', 'platform': id, 'from_x': x, 'to': pid, 'to_x': x}

    penalties: {("link"|"ladder", id): 附加成本} — 边失败惩罚 (麦嘟嘟
      navigation_edge_fail_counts 同款): 失败过的边加成本, A* 自动改走
      其他路径; 惩罚后仍唯一路径则照旧再试 (Navigator 负责兜底换目标)。
    """
    sp, gp = rmap.platform(start_p), rmap.platform(goal_p)
    if sp is None:
        raise RouteError(f"起点平台 {start_p} 不存在")
    if gp is None:
        raise RouteError(f"终点平台 {goal_p} 不存在")
    start_x = min(max(int(start_x), sp.x0), sp.x1)
    goal_x = min(max(int(goal_x), gp.x0), gp.x1)

    if start_p == goal_p:
        return {"cost": abs(goal_x - start_x) * COST["walk_per_px"],
                "steps": [{"op": "walk", "platform": sp.id, "to_x": goal_x}]}

    # 邻接表 (按数据的有向性): 绳梯双向, link 有向
    adj = {p.id: [] for p in rmap.platforms}
    for ld in rmap.ladders:
        cost = COST["ladder_base"] + (ld.y1 - ld.y0) * COST["ladder_per_px"]
        cost += (penalties or {}).get(("ladder", ld.id), 0.0)
        # 绳梯**只上不下** (用户要求): 下行一律走「下跳」线 (drop), 不用绳梯爬下去。
        # 所以只加 下层 -> 上层 一条有向边; 上层 -> 下层 请在路线页画下跳。
        adj[ld.down].append((ld.up, "ladder", ld.x, ld.x, cost, ld.id))
    _KIND_COST = {"walk": 0.0, "jump": COST["jump"], "drop": COST["drop"],
                  "portal": COST["portal"], "teleport": COST["teleport"]}

    def _edge_cost(opkind, ax, tx, eid):
        base = _KIND_COST[opkind]
        if opkind == "walk":
            base += abs(tx - ax) * COST["walk_per_px"] + COST["link_extra"]
        return base + (penalties or {}).get(("link", eid), 0.0)

    def _edge_x(src, dst, fallback):
        """起跳点吸附到源平台靠目标那侧的边沿 (麦嘟嘟/KING 都把 from_x 画在边沿)"""
        if src is None or dst is None:
            return fallback
        return src.x1 if (dst.x0 + dst.x1) >= (src.x0 + src.x1) else src.x0

    def _takeoff_x(src, dst, fallback):
        """起跳/下跳的起跳点: 吸附到源平台靠目标那侧的边沿, 再往平台内缩 2px。

        为什么必须贴边: 画的时候 from_x 常比真实边沿靠里几 px, 从里面起跳会
        "跳过去又掉回来"(实测 p5@181 起跳反复落回 p5, 贴边后一次过)。
        内缩 2px 是防"平台线画得比真实平台宽 -> 走向边沿时先掉下去"。
        """
        if src is None or dst is None:
            return fallback
        if (dst.x0 + dst.x1) >= (src.x0 + src.x1):
            return max(src.x0, src.x1 - 2)
        return min(src.x1, src.x0 + 2)

    # 已手画起跳的平台对 (有向) — 用于避免与无效平接冲突
    jump_pairs = {(l.from_p, l.to_p) for l in rmap.links if l.kind == "jump"}

    def _add_walk(src_p, dst_p, ax, tx, eid, upper, lower):
        """加一条"连接"方向。连接语义 (按用户要求, 对齐"画图直觉"):
        - 目标更高: **默认也走** (斜面/台阶能走上去) — 不再自动升级成上跳!
          需要上跳的地方请在路线页用「起跳」单独画 (用户明确要求: 连接只负责走路)
        - 目标更低: 走到源平台边缘后自动下落走向落点 (drop, 走路自然掉落)
        - 一样高  : 平走 (walk)
        想要旧的"自动升级"行为: route.walk_link_upgrade: true
        """
        if upper and rmap.params.get("walk_link_upgrade"):
            if (src_p, dst_p) in jump_pairs:
                return
            ax = _edge_x(rmap.platform(src_p), rmap.platform(dst_p), ax)
            op = "jump"
        elif lower:
            ax = _edge_x(rmap.platform(src_p), rmap.platform(dst_p), ax)
            op = "drop"
        else:
            op = "walk"
        adj[src_p].append((dst_p, op, ax, tx,
                           _edge_cost(op, ax, tx, eid), eid))

    for lk in rmap.links:
        pf, pt = rmap.platform(lk.from_p), rmap.platform(lk.to_p)
        if lk.kind == "walk" and pf is not None and pt is not None:
            # 连接双向: 正向 + 反向。容差用**编辑器同一个 walk_tol** (不是 _STEP_TOL=2):
            # 编辑器放行的连接(高差<=walk_tol)就该走, 不能编辑器说能走、寻路却改成跳。
            # 落差超过 walk_tol 才算 drop。
            _wt = float(getattr(rmap, "walk_tol", 14) or 14)
            _add_walk(lk.from_p, lk.to_p, lk.from_x, lk.to_x, lk.id,
                      pf.y - pt.y > _wt, pt.y - pf.y > _wt)
            _add_walk(lk.to_p, lk.from_p, lk.to_x, lk.from_x, lk.id,
                      pt.y - pf.y > _wt, pf.y - pt.y > _wt)
        else:
            # 起跳/下跳: 起跳点吸附到源平台靠目标那侧边沿 (画的 from_x 只当方向提示)
            if lk.kind in ("jump", "drop") and pf is not None and pt is not None:
                _fx = _takeoff_x(pf, pt, lk.from_x)
            else:
                _fx = lk.from_x
            adj[lk.from_p].append((lk.to_p, lk.kind, _fx, lk.to_x,
                                   _edge_cost(lk.kind, _fx, lk.to_x, lk.id),
                                   lk.id))
            # 起跳/下跳自动补回程边 (用户画图直觉: 只画"要跳上去"的那一侧,
            # 回程自然是走回边沿掉下去/往回跳)。不补的话, 上层平台就是死胡同:
            # 寻路找不到任何可达目标 -> 只能在本平台来回走 = "在地图右边打转"。
            # route.auto_reverse: false 可关 (想严格按手画方向执行时)。
            if (lk.kind in ("jump", "drop") and pf is not None and pt is not None
                    and rmap.params.get("auto_reverse", True)):
                _ax, _tx = lk.from_x, lk.to_x     # 正向 pf@_ax -> pt@_tx
                _dh = pf.y - pt.y                 # >0: 目标平台更高 (上跳)
                if _dh > _STEP_TOL:
                    # 上跳的回程 = 往下。优先"走边沿自然掉落"(便宜), 但要掉得到:
                    # 掉落点 = 源平台朝落点那侧的边沿, 必须落在目标平台 x 范围内;
                    # 掉不到(平台错开/有缺口) -> 改成往回跳 (镜像正向轨迹, 更稳)
                    _fall_x = pt.x0 if _ax < _tx else pt.x1
                    _ok_tox = not (pt.x0 <= _ax <= pt.x1)   # 下跳执行要求: 落点在源平台外
                    _lands = pf.x0 <= _fall_x <= pf.x1
                    _rop = "drop" if (_ok_tox and _lands) else "jump"
                elif _dh >= -_STEP_TOL:
                    _rop = "jump"                 # 平跳: 回程也是跳 (同一高度"走边沿"会掉空)
                else:
                    _rop = None                   # 往下跳/下跳: 回程要上跳, 不能想当然
                if _rop:
                    _reid = ("rev", lk.id)        # 独立边 id: 回程失败别连坐正向
                    _rfx = _takeoff_x(pt, pf, _tx)     # 回程起跳点也贴边沿
                    adj[lk.to_p].append((lk.from_p, _rop, _rfx, _ax,
                                         _edge_cost(_rop, _rfx, _ax, _reid), _reid))
    # 隐式下跳 (麦嘟嘟 allow_implicit_down_jumps): 上层平台可直接落到
    # 正下方 x 有重叠的下层平台, 无需显式 drop 边
    if rmap.params.get("allow_implicit_down_jumps"):
        for pa in rmap.platforms:
            for pb in rmap.platforms:
                if pb.id == pa.id or pb.y <= pa.y:
                    continue
                lo, hi = max(pa.x0, pb.x0), min(pa.x1, pb.x1)
                if lo > hi:
                    continue
                fx = lo
                tx = min(max(fx, pb.x0), pb.x1)
                adj[pa.id].append((pb.id, "drop", fx, tx,
                                   COST["drop"], -1))

    INF = float("inf")
    dist = {sp.id: (0.0, start_x)}          # pid -> (cost, 落点x)
    parent = {}                             # pid -> (prev_pid, prev_lx, action_step)
    heap = [(0.0, sp.id, start_x)]
    while heap:
        cost, pid, lx = heapq.heappop(heap)
        if cost > dist.get(pid, (INF, 0))[0]:
            continue
        if pid == gp.id:
            break
        for (np_, op, ax, tx, base, eid) in adj.get(pid, ()):
            total = cost + abs(lx - ax) * COST["walk_per_px"] + base
            if total < dist.get(np_, (INF, 0))[0]:
                if op == "ladder":
                    step = {"op": "ladder", "platform": pid, "to": np_,
                            "x": ax, "edge": ("ladder", eid)}
                else:
                    # walk 型连接动作步记为 'link', 与平台内普通走区分开
                    step = {"op": "link" if op == "walk" else op,
                            "platform": pid, "from_x": ax, "to": np_,
                            "to_x": tx, "edge": ("link", eid)}
                dist[np_] = (total, tx)
                parent[np_] = (pid, lx, step)
                heapq.heappush(heap, (total, np_, tx))

    if gp.id not in dist:
        return None

    # 重建: 从终点回溯, 逆序输出 (walk 由落点x → 下一动作 from_x)
    chain = []
    cur = gp.id
    while cur != sp.id:
        prev, prev_lx, step = parent[cur]
        chain.append((prev, prev_lx, step))
        cur = prev
    chain.reverse()

    steps = []
    landed = start_x
    for (prev, prev_lx, step) in chain:
        from_x = prev_lx if step["op"] == "ladder" else step.get("from_x", prev_lx)
        if step["op"] != "ladder" and abs(landed - from_x) > 0:
            steps.append({"op": "walk", "platform": prev, "to_x": from_x})
        elif step["op"] == "ladder" and abs(landed - step["x"]) > 0:
            steps.append({"op": "walk", "platform": prev, "to_x": step["x"]})
        steps.append(step)
        landed = step.get("to_x", step.get("x", landed))
    tail = abs(landed - goal_x) * COST["walk_per_px"]
    if tail > 0 or not steps:
        steps.append({"op": "walk", "platform": gp.id, "to_x": goal_x})
    return {"cost": dist[gp.id][0] + tail, "steps": steps}


def route_text(result):
    """步序列 → 一行可读摘要 (日志用)"""
    if not result:
        return "不可达"
    parts = []
    for s in result["steps"]:
        if s["op"] == "walk":
            parts.append(f"走p{s['platform']}→{s['to_x']}")
        elif s["op"] == "ladder":
            parts.append(f"绳梯p{s['platform']}→p{s['to']}")
        elif s["op"] == "link":
            parts.append(f"平接p{s['platform']}→p{s['to']}")
        else:
            _nm = {"jump": "跳", "drop": "落",
                   "portal": "门", "teleport": "瞬"}.get(s["op"], s["op"])
            parts.append(f"{_nm}p{s['platform']}→p{s['to']}")
    return " | ".join(parts) + f"  (cost={result['cost']:.0f})"
