# -*- coding: utf-8 -*-
"""exec_action_edge: 从 Navigator._exec_action_edge 机械搬出 (重构 Step 5c)

语句逐字符等价, 只把 self. 换成 nav. 句柄; 生命周期独立成文件。
"""
from __future__ import annotations

import time



from nav.executor import TO_X, ACT, WAIT

def exec_action_edge(nav, now, dot, plat, key, label):
    """传送门/瞬移通用: TO_X 走到 from_x -> ACT 按键 -> WAIT 目标平台确认"""
    s = nav.steps[nav.si]
    x = dot[0]
    if nav.phase == TO_X:
        # 2026-10-24 审查修 P1-6: 站在错的平台上按传送键就是空放 (还可能误记边失败)
        if (plat is not None and s.get("platform") is not None
                and plat.id != s["platform"]):
            if not nav._mis_t:
                nav._mis_t = now
            elif now - nav._mis_t >= 0.3:
                nav._mis_t = 0.0
                return nav._fail_step(
                    now, dot, plat,
                    f"{label}前站错平台 p{plat.id}≠p{s['platform']}",
                    count=False)
            nav._release_walk()
            nav._t_next = now + 0.05
            return None
        if abs(x - s["from_x"]) <= nav.tol:
            nav.phase, nav._t_act = ACT, now
        else:
            r = nav._exec_walk(now, dot, plat, target=s["from_x"])
            if nav.steps[nav.si] is not s:
                return r
            return r     # 仍在走向动作起点: 本 tick 结束, 勿落入 WAIT
    if nav.phase == ACT:
        nav._t_next = now + 0.12
        nav._air = True
        nav._attempts += 1
        nav.phase, nav._t_act = WAIT, now
        print(f"[nav] {label} #{nav._attempts} key={key} "
              f"p{s['platform']}@{s['from_x']}→p{s['to']}@{s['to_x']}")
        return nav.prim.key_tap(key)
    # WAIT: 等到达目标平台
    if plat is None:
        if now - nav._t_act > nav.step_timeout:
            nav._air = False
            return nav._fail_step(now, dot, plat,
                                   f"{label}未到达 {nav.step_timeout:.0f}s")
        nav._t_next = now + 0.05
        return None
    if plat.id == s["to"]:
        nav._air = False
        print(f"[nav] 步 {nav.si + 1}/{len(nav.steps)} {label}到达 "
              f"p{plat.id} x={dot[0]:.0f}")
        nav._next_step(now, dot, plat)
        return True
    if now - nav._t_act < nav.air_grace:
        nav._t_next = now + 0.05
        return None
    nav._air = False
    return nav._fail_step(now, dot, plat,
                           f"{label}落错 p{plat.id}≠p{s['to']}")
