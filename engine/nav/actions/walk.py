# -*- coding: utf-8 -*-
"""走 执行器（Step 10b 从 Navigator 搬出，逐字符等价）。

约定: nav = Navigator 实例；本步不改任何判定/阈值/顺序。
"""


from nav.executor import _WALK_SEG_MS, _WALK_TIGHT_S, time

def clamp_walk_target(nav, plat, tx, final=False):
    """V4/05 safe_margin：平台内中间走位目标夹在 [x0+m, x1-m]。"""
    margin = max(0.0, float(getattr(nav, "safe_margin_px", 0.0) or 0.0))
    if margin <= 0.0 or plat is None or final:
        return tx
    x0 = float(getattr(plat, "x0", 0.0))
    x1 = float(getattr(plat, "x1", 0.0))
    if x1 - x0 <= margin * 2.0:
        return (x0 + x1) / 2.0
    return max(x0 + margin, min(x1 - margin, float(tx)))

def should_clamp_walk(nav, s) -> bool:
    """仅平台内纯走位才夹安全裕量；要接 跳/落/梯/平接 的走向边缘步不能夹。"""
    if s.get("op") != "walk":
        return False
    if nav.si + 1 >= len(nav.steps):
        return True
    nxt = nav.steps[nav.si + 1]
    return str((nxt or {}).get("op") or "") == "walk"


def exec_walk(nav, now, dot, plat, target=None, align_tol=None):
    s = nav.steps[nav.si]
    tx = target if target is not None else s["to_x"]
    if target is None and should_clamp_walk(nav, s):
        tx = clamp_walk_target(nav, plat, tx,
                               final=(nav.si >= len(nav.steps) - 1))
    atol = nav.tol if align_tol is None else align_tol
    _tight = nav._dot_src is not None
    _deadline = time.monotonic() + _WALK_TIGHT_S if _tight else 0.0
    while True:
        # V4/05 P3: 运动紧循环里的优先攻击中断（不经过主循环拍）
        _pic = getattr(nav, "priority_interrupt_checker", None)
        if callable(_pic):
            try:
                _interrupt = bool(_pic())
            except Exception:                      # noqa: BLE001
                _interrupt = False
            if _interrupt:
                nav._release_walk()
                _t = time.monotonic()
                if _t - float(getattr(nav, "_priority_log_t", 0.0) or 0.0) > 1.0:
                    nav._priority_log_t = _t
                    print("[nav] 攻击优先中断: 新鲜怪进入攻击盒 -> "
                          "松开方向键让行攻击")
                nav._t_next = _t + 0.05
                return None
        if nav._yield_to_movement_lock(now):
            return None
        x = dot[0]
        y = dot[1]
        # 站错平台 (人不在本步的平台上) -> **绝不走回去**: 台阶之间"回去"常是上一道坎
        # (猪的海岸 p2→p1 就是 3px 台阶), 走不上去就贴着坎一直按方向键 = "怼墙"。
        # 直接从当前位置重找路 (软失败, 不给这条边记账 —— 不是边跳不过去)。
        # 平接步(link, 用户画的「连接」): 意思就是"两个平台可以直接走过去" ——
        # **到达 = 已经走进 to 平台的 x 范围**(不是站在 from 平台上 x 接近就算到)。
        # 【实测 bug 修复】旧判定只认"站在 from 平台 + |x-to_x|<=tol": 用户把
        # from_x/to_x 画得只差 5px(≤tol) 时, 人还在 from 平台上就被判"到达" ->
        # 下一步重规划又推出同一条 link -> 无限刷 "平接p1→p2 / 到达 / 换边规划",
        # 角色原地卡死 (只能靠 watchdog 随机跳出来)。
        # 【台阶交界容差】黄点归属在相邻台阶交界会 ±1px 抖动 (p4 159..164,y64 与
        # p5 165..184,y68 交界 x=164: y 抖 3px 就从 p4 翻 p5) -> 直接比 id 会判
        # "站错平台" -> 软失败 -> 重规划又推回原路 = 在两级台阶之间来回乱走
        # (实测日志"站错平台"332 次 / "换路" 256 次)。见 _on_step_plat。
        _link = (s.get("op") == "link" and s.get("to") is not None)
        _to_p = nav.map.platform(s["to"]) if _link else None
        _in_to = bool(_to_p is not None and (_to_p.x0 - 1 <= x <= _to_p.x1 + 1))
        _okp = nav._on_step_plat(plat, s, x, y)
        if (target is None and plat is not None and s.get("platform") is not None
                and not _okp and not _in_to):
            if not nav._mis_t:
                nav._mis_t = now
            elif now - nav._mis_t >= 0.3:      # 持续 0.3s 才认 (黄点平台判定会抖 1px)
                nav._mis_t = 0.0
                return nav._fail_step(now, dot, plat,
                                       f"站错平台 p{plat.id}≠p{s['platform']} "
                                       f"(x={x:.0f}) -> 从这里重找路",
                                       count=False)
            nav._release_walk()
            nav._t_act = now
            nav._t_next = now + 0.05
            return None
        nav._mis_t = 0.0
        # 到达判定: target 模式(动作前对位)只看"离 tx 够近且在平台上";
        # 步模式统一走 _step_arrived —— **与 _replan_edge 的跳过判定同一函数**,
        # 防止"执行器判到了、重规划又推同一步"的活锁 (见 _step_arrived 注释)。
        if target is not None:
            _arrived = (abs(x - tx) <= atol and plat is not None)
        else:
            _arrived = nav._step_arrived(s, x, y, plat)
        if _arrived:
            nav._release_walk()   # 到位就停手: 否则按着方向键会冲过目标点
            if target is not None:
                return True
            print(f"[nav] 步 {nav.si + 1}/{len(nav.steps)} 到达 x={x:.0f} "
                  f"(目标{tx})")
            nav._next_step(now, dot, plat)
            return True
        if plat is None:
            nav._release_walk()
            nav._t_act = now
            # 丢定位/离平台导致停手: 不计入卡死 (否则恢复后误判卡死->乱跳)
            nav._bx, nav._bn, nav._unstuck, nav._t_stuck = None, 0, False, 0.0
            # 离平台超时: 下落/落点没被平台覆盖时别永久呆立 -> 重寻路
            if not nav._t_off:
                nav._t_off = now
            elif now - nav._t_off > nav.step_timeout:
                nav._t_off = 0.0
                return nav._fail_step(now, dot, plat,
                                       f"离平台超时 {nav.step_timeout:.0f}s "
                                       f"(落点未被平台覆盖?)")
            return None
        nav._t_off = 0.0
        if nav._yield_to_movement_lock(now):
            return None
        if nav._stuck(now, dot, plat, x, tx, target is not None):
            return None                 # 解卡跳/步失败 -> 下次再续
        dirn = "right" if tx > x else "left"
        if nav._yield_to_movement_lock(now):
            return None
        # 按住 (不是爆发)。direction_guard 在 Primitives._lk 内再校验一次:
        # 这里若被挡下(战斗刚抢到方向权)不当作失败, 直接交回主循环重新判让路
        if not nav._walk_start(dirn):
            if getattr(nav.prim, "last_direction_blocked", False):
                # 没按出去的方向绝不能回传朝向 (否则 _facing 反、下一刀背对怪)
                nav.last_dir = None
                nav._t_next = now + 0.02
                return None
        if not _tight:                  # 老行为: 交回主循环
            nav._t_next = now + 0.05
            return True
        # 走一小段 (Mdd: 30ms) -> 重读黄点 -> 回循环顶重新判定
        time.sleep(_WALK_SEG_MS / 1000.0)
        _fresh = nav._dot_src()
        if _fresh[0] is None:
            nav._t_next = time.monotonic() + 0.05
            return True                # 丢定位: 交回主循环等恢复
        dot, plat = _fresh
        now = time.monotonic()
        if time.monotonic() >= _deadline:
            nav._t_next = now + 0.05
            return True                # 预算用完: 交回主循环 (给战斗/喝药让路)
