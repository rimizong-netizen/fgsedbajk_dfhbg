# -*- coding: utf-8 -*-
"""规划层纯逻辑 (从 Navigator._pick_goal 抽出, 重构 Step 5b)

这里只做**不碰状态、不发按键**的计算, 便于单独推理与复用:
  · candidate_order()  选下一个站桩点的遍历顺序(round-robin + 跳过拉黑/已到达)
  · far_edge_x()       "无可达目标时本平台来回走"的目标端点
  · has_exit()         当前平台是否还有出口边(连接/起跳/下跳)

真正的寻路(find_route)、状态写入、日志仍留在 Naviagtor 里。
"""
from __future__ import annotations


from nav.executor import _BAD_GOAL_RETRY_S

import time

from nav.executor import _step_edge, route_text

from nav.executor import SimpleNamespace, route_text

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

def fail_step(nav, now, dot, plat, reason: str, count=True, hard=False):
    nav._release_walk()
    """步失败 -> 记边失败+惩罚 -> 重寻路/换站 (逻辑失败, 不算 ACK)

    记账规则 (2026-10-13 "寻路又变蠢" 回归):
      - count=False (软失败) 不记账;
      - **人不在本步的起跳/出发平台上也不记账** —— 那是定位/计划对不上(被怪打退到
        邻台、台阶重叠处 1px 之差判成别的平台), 不是"这条边跳不过去"。以前这种
        误判会把好边罚到寻路绕开, 最后"无可达目标 -> 本平台来回蹭"。
      - 人在原平台上仍没跳过去 (落回原平台) 才是这条边的锅 -> 照常记账/惩罚。
    """
    nav.stats["step_fail"] += 1
    print(f"[nav] 步 {nav.si + 1}/{len(nav.steps)} 失败: {reason}")
    nav._air = False
    s = nav.steps[nav.si] if nav.si < len(nav.steps) else {}
    key = _step_edge(s) if s else None
    _misplaced = (plat is not None and s.get("platform") is not None
                  and plat.id != s["platform"])
    # 软失败活锁保护: 同一位置/同一步连续 3 次"站错平台"类软失败 = 计划与定位对不上
    # (台阶重叠/画偏) -> 无限重规划 = 用户看到的"在一个平台来回走"。升级成真失败,
    # 让边失败计数/惩罚生效, 寻路换一条路 (或目标拉黑换点)。
    if not count:
        _sk = (int((dot[0] if dot else 0) // 4), int((dot[1] if dot else 0) // 4),
               nav.si, s.get("op"))
        if _sk == nav._soft_key:
            nav._soft_n += 1
        else:
            nav._soft_key, nav._soft_n = _sk, 1
        if nav._soft_n >= 3:
            print(f"[nav] 同一位置连续软失败 {nav._soft_n} 次 -> 升级为边失败换路")
            count, _misplaced = True, False
            nav._soft_key, nav._soft_n = None, 0
    else:
        nav._soft_key, nav._soft_n = None, 0
    # ★ 同一失败原因高频重复 = 计划/定位死循环 (实测 2026-12-10: "下跳前站错平台
    #   p1≠p2" 连续几十次, 每次换路都生成不同的步序 -> 上面"同一位置连续 3 次软失败"
    #   永远凑不齐, 角色被钉在台阶交界处十几分钟打不到怪)。
    #   这里按"原因签名(数字归一)"计数: 6 次升级硬失败, 10 次拉黑当前目标 + 简易巡逻。
    _sig = "".join(ch if not ch.isdigit() else "#" for ch in str(reason))[:60]
    _tn = now if isinstance(now, (int, float)) else time.monotonic()
    if _sig == getattr(self, "_rep_sig", None) and _tn - getattr(self, "_rep_t", 0.0) <= 20.0:
        nav._rep_n = int(getattr(self, "_rep_n", 0)) + 1
    else:
        nav._rep_sig, nav._rep_n, nav._rep_t = _sig, 1, _tn
    if nav._rep_n >= 6 and not count:
        print(f"[nav] 同一失败原因连续 {nav._rep_n} 次 -> 升级为硬失败 (换路/惩罚)")
        count, _misplaced = True, False
    if nav._rep_n >= 10:
        _gi = int(getattr(self, "goal_i", -1) or -1)
        _goals = getattr(self, "_goals", None) or []
        if 0 <= _gi < len(_goals):
            nav._pen.blacklist_goal(_gi, _tn + _BAD_GOAL_RETRY_S)
            print(f"[nav] 目标#{_gi} 反复失败({nav._rep_n} 次) -> 拉黑 "
                  f"{_BAD_GOAL_RETRY_S:.0f}s 换点")
        nav.degraded_until = max(float(getattr(self, "degraded_until", 0.0) or 0.0),
                                  _tn + 30.0)
        nav._rep_sig, nav._rep_n = None, 0
    if key is not None and count and (hard or not _misplaced):
        n, _pen_cost = nav._pen.add_edge_fail(key, nav.penalty_cost,
                                               nav.max_edge_fails)
        if n >= nav.max_edge_fails:
            print(f"[nav] 边{key} 失败{n}次 -> 惩罚+{_pen_cost:.0f} "
                  f"换路 (麦嘟嘟边失败计数)")
        else:
            print(f"[nav] 边{key} 失败{n}/{nav.max_edge_fails} 次 -> 重寻路重试")
        # 2026-10-25 修"经常卡在跳爬、在梯下发呆": 梯子连续失败 = 画偏了/这个角色
        # 抓不上。只加 +1200 的话寻路还可能绕回来再试 (每次 10~20s 站在梯下)。
        # 达到上限就把它压到极高成本, 本次会话优先绕开 (惩罚每 60s 减半, 会自愈)。
        if n == nav.max_edge_fails and key[0] == "ladder":
            # key[1] 是 Ladder.id, 不是列表下标 (删过梯子后 id 会稀疏)
            _lx = next((l.x for l in nav.map.ladders
                        if getattr(l, "id", None) == key[1]), None)
            nav._pen.mark_ladder_dead(key[1])
            print(f"[nav] 梯子 x={_lx} 连续失败{n}次 -> 本次会话优先绕开 "
                  f"(抓不上/画偏了, 到路线页用微调工具核对)")
        if n >= nav.max_edge_fails + 1:
            # 同一条边反复失败 (多半是画错了/这条跳根本过不去): 别再死循环,
            # 降级为"简易巡逻"兜底 (至少还在打怪), 并提示去检查/重画这条连接
            nav.degraded_until = now + 30.0
            print(f"[nav] 边{key} 累计失败{n}次 -> 改用简易巡逻兜底 30s "
                  f"(这条连接多半跳不过去/画错了, 请到路线页检查)")
    nav._replan(now, dot, plat, reason)
    return None

def pick_goal(nav, now, dot, plat):
    """round-robin 选下一个可达站桩点并寻路 (惩罚生效); 全不可达 False"""
    n = len(nav._goals)
    # 拉黑**带期限**: 过期自动重新纳入巡逻。
    # 【实测 2026-10-14】以前只在"全部拉黑"时才清 -> 少数目标一旦拉黑就永久跳过:
    # 日志里 目标#2..#10 各走了 19~20 次, 而 #0/#1/#11..#17 只走了 1~3 次就被拉黑
    # (下跳落点判定太严/爬梯超时/卡死), 巡逻序越走越少 -> 用户看到"挂久了忘了路线,
    # 只在几级台阶上来回走"。现在每个目标拉黑 N 秒后自动重试。
    for i in nav._pen.expire_goals(now):
        _st = nav._goals[i] if 0 <= i < n else None
        print(f"[nav] 目标#{i} 拉黑到期 -> 重新纳入巡逻"
              + (f" (p{_st.platform}@{_st.x})" if _st is not None else ""))
    if nav._pen.goals_all_bad(n):
        print(f"[nav] {n} 个目标都失败过 — 拉黑重置再试 (惩罚保留)")
        nav._pen.reset_goals()
    # 选点轮转(跳过拉黑/已站在脚下) 交给 nav/plan.py; 寻路与状态写入仍在这里
    from nav.plan import candidate_order
    for i in candidate_order(nav._goals, nav.goal_i, nav._pen.is_goal_bad,
                             plat.id, int(dot[0]), nav.tol):
        st = nav._goals[i]
        res = nav._route(plat.id, int(dot[0]), st.platform, st.x)
        if res is None:
            continue
        nav.goal, nav.goal_i = st, i
        nav.steps, nav.si = res["steps"], 0
        nav._warned_noreach = False
        # 目标落在当前平台 = 该平台无出口边(死胡同): 提示并节流
        from nav.plan import has_exit
        _ar = nav.map.params.get("auto_reverse", True)
        _has_exit = has_exit(nav.map.links, plat.id, _ar)
        if len(nav._goals) > 1 and not _has_exit:
            if now - nav._dead_end_t.get(plat.id, 0.0) > 20.0:
                nav._dead_end_t[plat.id] = now
                print(f"[nav] 平台 p{plat.id} 无出口边(死胡同) — "
                      f"编辑器补一条出去的 连接/起跳")
            nav._t_next = now + 2.0
        print(f"[nav] 规划 → 目标#{i} p{st.platform}@{st.x}: {route_text(res)}")
        nav._begin_step(now)
        return True
    # 兜底: 没有可达目标(路线断/全拉黑) 也绝不站桩 -> 就在本平台来回走
    # (巡逻优先: 站着不动 = 完全没输出)
    if dot is not None and plat is not None:
        from nav.plan import far_edge_x
        _far = far_edge_x(plat, int(dot[0]), nav.tol)
        # far_edge_x 已把"平台没有宽度/不值得走"折成 None
        if _far is not None:
            _res = nav._route(plat.id, int(dot[0]), plat.id, int(_far))
            if _res is not None:
                if not nav._warned_noreach:
                    nav._warned_noreach = True
                    print(f"[nav] 无可达目标 (共{n}个) -> 本平台来回走 "
                          f"p{plat.id} {int(dot[0])}→{int(_far)}")
                nav.goal = SimpleNamespace(platform=plat.id, x=int(_far))
                nav.goal_i = -1
                nav.steps, nav.si = _res["steps"], 0
                nav._begin_step(now)
                return True
    if not nav._warned_noreach:
        nav._warned_noreach = True
        _hint = ""
        if nav.map.ladders and not any(l.kind == "drop" for l in nav.map.links):
            _hint = " — 绳梯只上不下: 下行请在路线页画「下跳」线"
        print(f"[nav] 无可达目标 (共{n}个, 拉黑{len(nav._bad_goals)}个) "
              f"— 原地待命{_hint}")
    nav._t_next = now + 2.0                # 2s 后再试 (防日志刷屏)
    return False
