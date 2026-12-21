# -*- coding: utf-8 -*-
"""drop 执行器（Step 10c 从 Navigator 搬出，逐字符等价）。

约定: nav = Navigator 实例；本步不改任何判定/阈值/顺序。
"""


from nav.executor import EDGE, TO_X, WAIT

def exec_drop(nav, now, dot, plat):
    s = nav.steps[nav.si]
    x = dot[0]
    if nav.phase == TO_X:
        # 2026-10-24 审查修 P1-6: 先确认站在**本步源平台**再走位。
        # 被怪打退/吸附到邻台时, 从错平台下跳 = 落错/空放 (jump/ladder 早就有这个检查)
        if (plat is not None and s.get("platform") is not None
                and plat.id != s["platform"]):
            if not nav._mis_t:
                nav._mis_t = now
            elif now - nav._mis_t >= 0.3:
                nav._mis_t = 0.0
                return nav._fail_step(
                    now, dot, plat,
                    f"下跳前站错平台 p{plat.id}≠p{s['platform']}",
                    count=False)
            nav._release_walk()
            nav._t_next = now + 0.05
            return None
        # 到位容差放宽到 8px: 下跳点常画在台阶交界/吸附带边缘, 卡 5px 会在
        # 附近来回微调直到 1.5s 判卡死 -> 迟迟不执行 ↓+跳
        if abs(x - s["from_x"]) <= max(nav.tol, 8.0):
            nav.phase, nav._t_act = EDGE, now
            nav._drop_bx, nav._drop_bt = float(x), now
            nav._air = True    # 走边缘段: 预期即将离平台 (放行 plat=None)
        else:
            r = nav._exec_walk(now, dot, plat, target=s["from_x"])
            if nav.steps[nav.si] is not s:
                return r
            return r     # 仍在走向边缘: 本 tick 结束, 勿落入 EDGE
    if nav.phase == EDGE:
        # 受击打断 (被打回/位移) -> 快速重试 (麦嘟嘟 DOWN_JUMP_HIT_ABORT)
        if (nav._recent_hit(now) and plat is not None
                and plat.id == s["platform"]):
            nav._last_damage_t = 0.0
            nav._release_walk()
            nav.phase, nav._t_act = TO_X, now
            nav._air = False        # 人在源平台上
            nav._bx, nav._bn, nav._unstuck, nav._repressed = None, 0, False, False
            nav._t_next = now + nav.hit_settle_s
            nav.stats["hit_retry"] += 1
            print("[nav] 下跳受击打断 -> 快速重试")
            nav.set_combat_suppress(now, nav.hit_retry_suppress_s)
            return None
        if plat is not None and plat.id == s["to"]:
            # 高差 ≤ 2*吸附: 直接吸附到下层平台 (从未显式离平台)
            print(f"[nav] 步 {nav.si + 1}/{len(nav.steps)} 落地 "
                  f"p{plat.id} x={x:.0f}")
            nav._release_walk()        # 落地立刻松方向, 免得继续顶边缘
            nav._air = False
            nav._drop_bx, nav._drop_bt = None, 0.0
            nav._next_step(now, dot, plat)
            return True
        if plat is None:
            nav.phase, nav._t_act = WAIT, now
            nav._t_grace = now           # 下落时刻 (宽限期基准, 不被慢 tick 顺延)
            nav._t_next = now + 0.05
            return None
        if plat.id != s["platform"]:
            nav._air = False
            return nav._fail_step(now, dot, plat,
                                   f"未按预期下落 (在 p{plat.id})")
        # 下跳 = ↓+跳 (对齐麦嘟嘟 `_execute_down_jump`): 从平台**任意位置**
        # 都能穿透落到下层。旧实现只会"朝 to_x 走出边缘" -> 画在平台中间的
        # 下跳点永远不触发 (用户: "下跳是↓+跳跃键, 你似乎没做进去")。
        if not nav._drop_jumped:
            nav._drop_jumped = True
            nav._release_walk()
            try:
                nav.prim.down_jump(
                    down_ms=float(getattr(nav, "down_jump_down_prep_ms", 60.0)
                                  or 60.0),
                    jump_ms=float(getattr(nav, "down_jump_jump_hold_ms", 90.0)
                                  or 90.0),
                    tail_ms=float(getattr(nav, "down_jump_post_down_hold_ms", 40.0)
                                  or 40.0),
                    pre_neutral_ms=float(
                        getattr(nav, "down_jump_pre_neutral_ms", 0.0) or 0.0),
                    retry_enabled=bool(
                        getattr(nav, "down_jump_retry_enabled", False)),
                    retry_jump_hold_ms=float(
                        getattr(nav, "down_jump_retry_jump_hold_ms", 100.0)
                        or 100.0),
                    post_neutral_ms=float(
                        getattr(nav, "down_jump_post_neutral_ms", 0.0) or 0.0),
                    wait_land_ms=float(
                        getattr(nav, "down_jump_wait_land_ms", 0.0) or 0.0))
            except TypeError:                  # 旧测试桩 down_jump(self)
                nav.prim.down_jump()
            # ★ 用"这一 tick 的 now"重记起跳: 主循环慢 tick 时 now 已过期,
            #   若沿用 EDGE 进入时刻, 起跳宽限会被提前耗掉 -> 误判"没穿透"
            #   (不用 time.monotonic: 离线测试走注入时钟, 混用会让超时判定失效)
            nav._t_grace = now
            nav._drop_bx, nav._drop_bt = None, 0.0
            nav.phase, nav._t_act = WAIT, now
            nav._t_next = now + 0.05
            return None
        fp = nav.map.platform(s["platform"])   # 已在 EDGE 时 fp 必在
        if now - nav._t_act > nav.step_timeout:
            nav._air = False
            return nav._fail_step(
                now, dot, plat,
                f"走不出边缘 {nav.step_timeout:.0f}s "
                f"(x={x:.0f}→{s['to_x']}, 平台[{fp.x0},{fp.x1}])")
        if fp.x0 <= s["to_x"] <= fp.x1:
            # to_x 落在起点平台范围内 = "上下叠放平台直落" (用户实测: 下跳 p14(67..85)
            # -> p0(35..121), to_x=67 就在 p14 自己范围内)。走到 to_x **不会**掉下去,
            # 但继续朝 to_x 那一侧**走出平台边缘**照样会落到下层 —— 所以不再一律判
            # "重画边失败" (旧逻辑把这种边直接判死 -> 目标被拉黑 -> 看起来"忘了路线")。
            # 只校验"走出边缘的位置"确实被 to 平台覆盖, 否则才是真画错。
            tp = nav.map.platform(s["to"])
            _dir_left = s["to_x"] < s["from_x"]
            _ = (fp.x0 - 1) if _dir_left else (fp.x1 + 1)
            # 走出边缘的位置允许一个吸附容差: 实测边缘点 64 与目标平台
            # x0=65 只差 1px, 严格区间会把整条边判死 (然后目标被拉黑 90s)。
            _tol = max(3.0, float(getattr(nav, "snap", 10.0) or 10.0))
            # 两侧边都算一遍, 选"落点确实在目标平台内"的那一侧:
            # 实测 p4[65,121] 下跳 p3[65,132] 画在左侧 (to_x=66), 走左边缘
            # x=64 会落空穿过 p3 掉到底层; 从右边缘 x=122 走反而正落在 p3 上。
            _pref = "left" if _dir_left else "right"
            _order = [_pref, "right" if _pref == "left" else "left"]
            _edge = {"left": fp.x0 - 1, "right": fp.x1 + 1}
            _pick = None
            for _d in _order:
                if tp is None or (tp.x0 - _tol <= _edge[_d] <= tp.x1 + _tol):
                    _pick = _d
                    break
            if _pick is None:
                nav._air = False
                return nav._fail_step(
                    now, dot, plat,
                    f"下跳落点不成立: to_x={s['to_x']} 在起点平台内 "
                    f"[{fp.x0},{fp.x1}], 两侧边缘 "
                    f"x={_edge['left']}/{_edge['right']} 都不在目标平台 "
                    f"[{getattr(tp, 'x0', '?')},{getattr(tp, 'x1', '?')}] "
                    f"— 重画边")
            nav._edge_dir = _pick        # 下面 EDGE 段按这一侧走出平台
        # 方向: 优先用"落点被目标平台覆盖"的那一侧 (见上), 否则退回按 to_x 判
        dirn = getattr(nav, "_edge_dir", None) or (
            "right" if s["to_x"] >= s["from_x"] else "left")
        nav._edge_dir = None
        nav._t_next = now + 0.05
        # ★ 撞墙/停滞: 顶着墙按方向 x 不变 (以前要等 step_timeout 3~6s)
        if nav._drop_bx is None:
            nav._drop_bx, nav._drop_bt = float(x), now
        elif abs(float(x) - nav._drop_bx) >= 2.0:
            nav._drop_bx, nav._drop_bt = float(x), now
        elif (nav.drop_stall_s > 0
              and now - nav._drop_bt >= nav.drop_stall_s):
            nav._release_walk()
            nav._drop_bx, nav._drop_bt = None, 0.0
            nav._air = False
            return nav._fail_step(
                now, dot, plat,
                f"走出边缘卡住 {nav.drop_stall_s:.1f}s (x={x:.0f} 没动, 可能顶墙)",
                count=False)
        # 连续按住方向走出边缘 (段式爆发走一停一顿 -> 肉眼蠕动)
        return nav._walk_start(dirn, force=True)
    # WAIT: 等落地确认
    if plat is None:
        if now - min(nav._t_act, nav._t_grace) > nav.step_timeout:
            if nav._drop_jumped and not nav._drop_walk_fb:
                # 下跳没落下去 (脚下不是可穿透平台/位置不对) -> 退回"走出边缘"
                print("[nav] 下跳未落地 -> 退回走出边缘")
                nav._release_walk()
                nav._drop_walk_fb = True
                nav.phase, nav._t_act = EDGE, now
                nav._drop_bx, nav._drop_bt = float(dot[0]), now
                return None
            nav._air = False
            return nav._fail_step(now, dot, plat,
                                   f"下落未落地 {nav.step_timeout:.0f}s")
        # 下落中保持朝落点方向 (保住水平动量跨过间隙落到 to_x)
        dirn = "right" if s["to_x"] >= s["from_x"] else "left"
        nav._t_next = now + 0.05
        nav._walk_start(dirn, force=True)
        return None
    if plat.id == s["to"]:
        nav._air = False
        print(f"[nav] 步 {nav.si + 1}/{len(nav.steps)} 落地 "
              f"p{plat.id} x={dot[0]:.0f}")
        nav._next_step(now, dot, plat)
        return True
    if (nav._drop_jumped and not nav._drop_walk_fb
            and plat.id == s["platform"]):
        # ★ 起跳宽限内 dot 还吸附源平台是正常现象: 这段时间不许判"没穿透"
        if (nav.drop_grace_s > 0 and now - float(getattr(nav, "_t_grace", 0.0))
                < nav.drop_grace_s):
            nav._t_next = now + 0.05
            return None
        # 下跳按了但没穿透 (脚下是实体平台/要站在边缘才行) -> 退回走出边缘
        print("[nav] 下跳没穿透 -> 退回走出边缘")
        nav._release_walk()          # 别带着方向键去撞边缘
        nav._drop_walk_fb = True
        nav.phase, nav._t_act = EDGE, now
        nav._drop_bx, nav._drop_bt = float(x), now
        return None
    nav._air = False
    return nav._fail_step(now, dot, plat,
                           f"下落落错 p{plat.id}≠p{s['to']}",
                           hard=True)
