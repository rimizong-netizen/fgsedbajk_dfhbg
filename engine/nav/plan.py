# -*- coding: utf-8 -*-
"""路线规划/步进（Step 9 从 Navigator 搬出，逐字符等价）

已搬入:
  · on_step_plat(nav, plat, s, x, y)   黄点归属是否可算作"在本步平台"(台阶交界容差 9px)
  · finish_goal(nav, now)              目标到达收尾
  · next_step(nav, now, dot, plat)     推进到下一步
  · begin_step(nav, now)               开始当前步(日志/相位初始化)

约定: nav = Navigator 实例；本步不改任何判定/顺序/阈值。
"""


import time

from nav.executor import TO_X, _step_edge, _step_text

from nav.executor import SimpleNamespace, _BAD_GOAL_RETRY_S, route_text

def begin_step(nav, now: float):
    s = nav.steps[nav.si]
    # 只有爬梯步先松方向 (段式微调对位); 其余步保持按住 ->
    # 走路方向不变时不松开, 消除步与步之间的停顿
    if s["op"] == "ladder":
        nav._release_walk()
    nav.state = {"walk": "WALK", "link": "WALK", "ladder": "LADDER",
                  "jump": "JUMP", "drop": "DROP", "portal": "PORTAL",
                  "teleport": "TELEPORT"}.get(s["op"], "WALK")
    nav.phase = TO_X
    nav._t_act = now
    nav._t_next = now                      # 新步立即开始
    nav._attempts = 0
    nav._climb_hits = 0          # 同一步内"挂梯被打断"次数 (>=2 绕开该梯)
    nav._bx, nav._bn, nav._unstuck = None, 0, False
    nav._best_d = None
    nav._t_stuck = 0.0
    nav._t_off = 0.0
    # 软失败判定必须**以步为界**: 跨步累积会把一条好边误升级成真失败
    nav._soft_key, nav._soft_n = None, 0
    nav._mis_t = 0.0
    nav._ladder_tries = 0
    nav._jx_best, nav._jx_t = None, 0.0
    nav._air = False
    # 下跳: ↓+跳 (麦嘟嘟 _execute_down_jump)。先下跳, 不落地再退回"走出边缘"
    nav._drop_jumped = False
    nav._drop_walk_fb = False
    print(f"[nav] 步 {nav.si + 1}/{len(nav.steps)} {_step_text(s)}")


def next_step(nav, now, dot, plat):
    # 成功走完一步 -> 这条边是好的: 清掉它的失败计数与惩罚
    # (以前只加不减 -> 时间久了梯子/跳跃边被罚死 = "久了不再攀爬")
    if nav.si < len(nav.steps):
        key = _step_edge(nav.steps[nav.si])
        if key is not None:
            nav._edge_fails.pop(key, None)
            nav.penalties.pop(key, None)
    nav.si += 1
    if nav.si >= len(nav.steps):
        nav._finish_goal(now)
        return
    # 每条边做完就重新规划 (对齐 Mdd: plan_path -> 只执行首条边 -> 重新观察):
    # 计划永远从"人现在实际在哪"出发, 不会拿着过期清单继续走。
    if nav._replan_edge(now, dot, plat):
        return                              # 已切到新计划并 _begin_step
    nav._begin_step(now)


def finish_goal(nav, now):
    # 到站: 不再松方向键 (松了 = 停一下; 巡逻要连贯, 下一步的 walk_start 会接管)
    st = nav.goal
    nav.stats["arrive"] += 1
    print(f"[nav] 到达目标#{nav.goal_i} p{st.platform}@{st.x} — 下一站")
    nav.goal, nav.steps, nav.si, nav.state = None, [], 0, "IDLE"
    nav.phase = None
    nav._t_next = now + 0.02               # 立刻选下一站 (不站桩)


def on_step_plat(nav, plat, s, x, y) -> bool:
    """黄点归属是否可算作"在本步的平台上" (带**台阶交界容差**)。

    相邻台阶交界处黄点归属会 ±1px 抖动 (p4 159..164,y64 与 p5 165..184,y68 交界
    x=164: 黄点 y 抖 3px 就从 p4 翻到 p5), 直接比 id 会判"站错平台" -> 软失败 ->
    重规划又推回原路 -> 在两级台阶之间来回乱走 (实测"站错平台"332 次)。
    容差: x 落在本步平台 x 范围(±1px) **且** 归属平台与本步平台同层 (|dy|<=9,
    排除"上下叠放"的平台: 如 p9 y=26 与 p8 y=57 差 31px 仍严格分开)。
    9px 是为了 7~8px 的真实台阶 (地铁图 p1/p2 只差 7px, 6px 容差下永远判"站错平台"
    -> 同一位置无限重规划 -> 用户看到的"在一个平台来回走")。
    """
    pid = s.get("platform") if s else None
    if plat is None or pid is None:
        return True
    if plat.id == pid:
        return True
    # 刚爬完梯子: 小地图平台归属会滞后, 先信 ladder 的 to 平台 (1.0s)
    if (nav._trust_plat_id is not None and pid == nav._trust_plat_id
            and time.monotonic() < nav._trust_plat_until):
        return True
    p = nav.map.platform(pid)
    if p is None:
        return False
    if not (p.x0 - 1 <= x <= p.x1 + 1):
        return False
    return abs(float(y) - float(p.y)) <= 9


def pick_goal(nav, now, dot, plat) -> bool:
    """round-robin 选下一个可达站桩点并寻路 (惩罚生效); 全不可达 False"""
    n = len(nav._goals)
    # 拉黑**带期限**: 过期自动重新纳入巡逻。
    # 【实测 2026-10-14】以前只在"全部拉黑"时才清 -> 少数目标一旦拉黑就永久跳过:
    # 日志里 目标#2..#10 各走了 19~20 次, 而 #0/#1/#11..#17 只走了 1~3 次就被拉黑
    # (下跳落点判定太严/爬梯超时/卡死), 巡逻序越走越少 -> 用户看到"挂久了忘了路线,
    # 只在几级台阶上来回走"。现在每个目标拉黑 N 秒后自动重试。
    _expired = [i for i, t in nav._bad_until.items() if t <= now]
    for i in _expired:
        nav._bad_until.pop(i, None)
        nav._bad_goals.discard(i)
        _st = nav._goals[i] if 0 <= i < n else None
        print(f"[nav] 目标#{i} 拉黑到期 -> 重新纳入巡逻"
              + (f" (p{_st.platform}@{_st.x})" if _st is not None else ""))
    if len(nav._bad_goals) >= n:
        print(f"[nav] {n} 个目标都失败过 — 拉黑重置再试 (惩罚保留)")
        nav._bad_goals.clear()
        nav._bad_until.clear()
    start = (nav.goal_i + 1) % n
    for k in range(n):
        i = (start + k) % n
        if i in nav._bad_goals:
            continue
        st = nav._goals[i]
        # 目标就在当前平台上且已经站在上面 -> 这一轮算它到过, 直接看下一个目标
        # (以前是"改去本平台另一端": 用户只画 2 个站桩点时, 到站后还会莫名横穿
        #  整张平台 -> 看起来"不按我画的路线走"; 全都在脚下时才由下面的
        #  "本平台来回走" 兜底, 不会站桩)
        if st.platform == plat.id and abs(int(dot[0]) - st.x) <= nav.tol:
            continue
        res = nav._route(plat.id, int(dot[0]), st.platform, st.x)
        if res is None:
            continue
        nav.goal, nav.goal_i = st, i
        nav.steps, nav.si = res["steps"], 0
        nav._warned_noreach = False
        # 目标落在当前平台 = 该平台无出口边(死胡同): 提示并节流
        _ar = nav.map.params.get("auto_reverse", True)
        _has_exit = any(
            l.from_p == plat.id
            or (l.kind == "walk" and l.to_p == plat.id)
            or (_ar and l.kind in ("jump", "drop") and l.to_p == plat.id)
            for l in nav.map.links)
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
        _lo, _hi = int(getattr(plat, "x0", 0)), int(getattr(plat, "x1", 0))
        if _hi > _lo:
            _far = _hi if abs(dot[0] - _lo) < abs(dot[0] - _hi) else _lo
            if abs(_far - int(dot[0])) > nav.tol:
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


def replan(nav, now, dot, plat, why: str):
    """步失败后同目标重寻路; 仍绕不开失败边 -> 拉黑该站换目标"""
    key = _step_edge(nav.steps[nav.si]) if nav.si < len(nav.steps) else None
    nav.steps, nav.si = [], 0
    if nav.goal is None:
        return
    if plat is None:
        # 悬空 (落地超时/落错后仍在空中): 没法算路 -> 回 IDLE 等落地,
        # 边失败计数与惩罚已在 _fail_step 记下, 落地后重新选路生效
        print(f"[nav] 位置未知 (悬空) — 等落地后重新选路 ({why})")
        nav.goal = None
        nav.state, nav.phase = "IDLE", None
        return
    res = nav._route(plat.id, int(dot[0]), nav.goal.platform, nav.goal.x)
    loop_edge = (key is not None
                 and nav._edge_fails.get(key, 0) >= nav.max_edge_fails
                 and res is not None
                 and any(_step_edge(s) == key for s in res["steps"]))
    if res is None or loop_edge:
        if nav.goal_i is not None and nav.goal_i >= 0:
            nav._bad_goals.add(nav.goal_i)
            nav._bad_until[nav.goal_i] = now + _BAD_GOAL_RETRY_S
            print(f"[nav] 换目标: 目标#{nav.goal_i} {why} — 拉黑跳过 "
                  f"({_BAD_GOAL_RETRY_S:.0f}s 后自动重试)")
        else:
            # 兜底伪目标(-1, 本平台往返) 不进站桩点黑名单: 否则会污染
            # 索引空间, 让"所有目标都失败过"的判定提前成立, 90s 退避失效
            print(f"[nav] 本平台往返失败 ({why}) -> 重新挑目标")
        nav.goal = None
        nav.steps, nav.si = [], 0
        nav.state, nav.phase = "IDLE", None
        nav._pick_goal(now, dot, plat)
        return
    nav.stats["reroute"] += 1
    print(f"[nav] 换路 ({why}): {route_text(res)}")
    nav.steps, nav.si = res["steps"], 0
    nav._begin_step(now)


def step_arrived(nav, s, x, y, plat) -> bool:
    """本步是否已到位 —— **与 _exec_walk 的到达判定同源** (活锁根治)。

    重规划时用同一个判定跳过"已经到位"的首步: 两边口径一旦不一致
    (执行器判到了、重规划又推出同一步) 就会无限刷 "到达/换边规划", 人原地卡死。
    2026-10-14 实机: 平接 p2→p3 (152→154) 在 x=152(±1 台阶容差) 就判到达, 而
    重规划只跳 walk 不跳 link -> 又推同一条 link -> 刷屏卡死 (只能靠打怪把角色
    挤过去)。target 模式(动作前对位)不走这里。
    """
    if s.get("op") == "link" and s.get("to") is not None:
        # 2026-10-24 审查修 P1-6b: 只看"x 落在目标区间"在**两块平台 x 重叠且
        # 有高差**时会把"人还站在上层/下层、只是走到重叠区"判成已到达 ->
        # 提前清计数并重规划 -> 下一步按目标平台走 -> 判"站错平台" -> 又推回
        # 这条 link = 原地软失败活锁 (野猪 p3[65,132]→p0[17,69], x=65)。
        # 只在这种"重叠+高差"的歧义几何上收紧；真正的跨缝隙 link 保持原判据。
        sp = nav.map.platform(s.get("platform"))
        tp = nav.map.platform(s["to"])
        if (plat is not None and sp is not None and tp is not None
                and plat.id == s.get("platform")):
            _ov = min(sp.x1, tp.x1) - max(sp.x0, tp.x0)
            if _ov > 1 and abs(sp.y - tp.y) > 9:
                return False
        if tp is not None and (tp.x0 - 1 <= x <= tp.x1 + 1):
            return True
        return plat is not None and plat.id == s["to"]
    if s.get("op") != "walk":
        return False
    if abs(x - s["to_x"]) > nav.tol:
        return False
    if plat is None:
        return False
    if s.get("platform") is None:
        return True
    return nav._on_step_plat(plat, s, x, y)


def replan_edge(nav, now, dot, plat) -> bool:
    """每条边执行完 -> 用当前位置重算路线, 只执行新的首条边 (Mdd 同款闭环)。

    只有"新的首条边 != 旧计划的下一条"才打印 —— 正常前进时新旧一致(静默),
    只有真的过冲/被打退导致路线变了才刷一行, 避免每条边都刷屏。
    """
    st = nav.goal
    if st is None or plat is None or dot is None or nav._dot_src is None:
        return False                       # 离线测试路径保持老的"整条清单执行"
    _next = nav.steps[nav.si] if nav.si < len(nav.steps) else None
    res = nav._route(plat.id, int(dot[0]), st.platform, st.x)
    if res is None or not res["steps"]:
        return False                       # 算不出新路 -> 继续走旧的下一条
    steps = res["steps"]
    # 【活锁修复, 2026-10-14 实机 p8→203 / 平接 p2→p3 原地不动】: 跳过"已经到位"的
    # 首步 (walk 与 link 都算), 判定用 **与执行器同一个** _step_arrived:
    # 执行器说"到了"、重规划又推出同一步 -> 无限刷 到达/换边规划, 一个键都不按。
    # (walk: 规划器要求落点精确等于锚点 px, 执行器容差 5px; link: 执行器带 ±1 台阶
    #  容差, 重规划此前只跳 walk -> 平接必卡。) 后面的 jump/ladder/drop/门/瞬 都自带
    # 同容差的自主对位, 这段粗走/平接不需要精确补足。
    i = 0
    while i < len(steps) and nav._step_arrived(steps[i], dot[0], dot[1], plat):
        i += 1
    if i:
        steps = steps[i:]
        if not steps:
            # 唯一的 goal walk/link 也已在容差内 = 人已经站到目标点上
            nav._finish_goal(now)
            return True
    nav.steps, nav.si = steps, 0
    if _next != nav.steps[0]:
        print(f"[nav] 换边规划 (位置变了, 只执行首条): "
              f"{route_text({**res, 'steps': nav.steps})}")
    nav._begin_step(now)
    return True
