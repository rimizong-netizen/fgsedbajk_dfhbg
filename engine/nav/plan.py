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
