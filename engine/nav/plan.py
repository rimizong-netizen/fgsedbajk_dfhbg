# -*- coding: utf-8 -*-
"""规划层纯逻辑 (从 Navigator._pick_goal 抽出, 重构 Step 5b)

这里只做**不碰状态、不发按键**的计算, 便于单独推理与复用:
  · candidate_order()  选下一个站桩点的遍历顺序(round-robin + 跳过拉黑/已到达)
  · far_edge_x()       "无可达目标时本平台来回走"的目标端点
  · has_exit()         当前平台是否还有出口边(连接/起跳/下跳)

真正的寻路(find_route)、状态写入、日志仍留在 Naviagtor 里。
"""
from __future__ import annotations


def candidate_order(goals, cur_i, is_bad, plat_id, dot_x, tol):
    """按 round-robin 顺序产出候选下标。

    跳过两类:
      1) 被拉黑的目标 (is_bad(i))
      2) 就在当前平台且已经站在上面 (|dot_x - x| <= tol) —— 这一轮算它到过
    顺序与历史实现完全一致: start=(cur+1)%n, 然后 start+0 .. start+(n-1)。
    """
    n = len(goals)
    if n <= 0:
        return
    start = (int(cur_i) + 1) % n
    for k in range(n):
        i = (start + k) % n
        if is_bad(i):
            continue
        st = goals[i]
        try:
            if st.platform == plat_id and abs(int(dot_x) - int(st.x)) <= tol:
                continue
        except (TypeError, ValueError):
            pass
        yield i


def far_edge_x(plat, dot_x, tol):
    """无可达目标时的兜底端点: 取平台远端(x0/x1 里离人更远的那端); 不值得走则 None。"""
    if plat is None:
        return None
    try:
        _lo, _hi = int(getattr(plat, "x0", 0)), int(getattr(plat, "x1", 0))
    except (TypeError, ValueError):
        return None
    if _hi <= _lo:
        return None
    _far = _hi if abs(dot_x - _lo) < abs(dot_x - _hi) else _lo
    if abs(_far - int(dot_x)) <= tol:
        return None
    return _far


def has_exit(links, plat_id, auto_reverse: bool = True) -> bool:
    """该平台有没有出口边: 连接直接出, 或(允许自动掉头时)跳/下跳也回到本平台。"""
    for l in links:
        if l.from_p == plat_id:
            return True
        if l.kind == "walk" and l.to_p == plat_id:
            return True
        if auto_reverse and l.kind in ("jump", "drop") and l.to_p == plat_id:
            return True
    return False

def finish_goal(nav, now: float) -> None:
    """到站收尾: 不松方向键(松了=停一下), 立刻选下一站。"""
    st = nav.goal
    nav.stats["arrive"] += 1
    print(f"[nav] 到达目标#{nav.goal_i} p{st.platform}@{st.x} — 下一站")
    nav.goal, nav.steps, nav.si, nav.state = None, [], 0, "IDLE"
    nav.phase = None
    nav._t_next = now + 0.02               # 立刻选下一站 (不站桩)


def replan_edge(nav, now: float, dot, plat) -> bool:
    """每条边执行完 -> 用当前位置重算路线, 只执行新的首条边 (Mdd 同款闭环)。

    只有"新的首条边 != 旧计划的下一条"才打印 —— 正常前进时新旧一致(静默),
    只有真的过冲/被打退导致路线变了才刷一行, 避免每条边都刷屏。
    """
    from nav.executor import route_text
    st = nav.goal
    if st is None or plat is None or dot is None or nav._dot_src is None:
        return False                       # 离线测试路径保持老的"整条清单执行"
    _next = nav.steps[nav.si] if nav.si < len(nav.steps) else None
    res = nav._route(plat.id, int(dot[0]), st.platform, st.x)
    if res is None or not res["steps"]:
        return False                       # 算不出新路 -> 继续走旧的下一条
    steps = res["steps"]
    # 【活锁修复】跳过"已经到位"的首步(walk 与 link 都算), 判定用**与执行器同一个**
    # _step_arrived: 执行器说到了、重规划又推出同一步 -> 无限刷到达/换边规划却不按键。
    i = 0
    while i < len(steps) and nav._step_arrived(steps[i], dot[0], dot[1], plat):
        i += 1
    if i:
        steps = steps[i:]
        if not steps:
            finish_goal(nav, now)          # 人已经站到目标点上
            return True
    nav.steps, nav.si = steps, 0
    if _next != nav.steps[0]:
        print(f"[nav] 换边规划 (位置变了, 只执行首条): "
              f"{route_text({**res, 'steps': nav.steps})}")
    nav._begin_step(now)
    return True
