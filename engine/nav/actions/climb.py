# -*- coding: utf-8 -*-
"""climb 执行器（Step 10c 从 Navigator 搬出，逐字符等价）。

约定: nav = Navigator 实例；本步不改任何判定/阈值/顺序。
"""


import os, time
from nav.executor import CLIMB, TO_X, _CLIMB_ARRIVE_TOL, _CLIMB_DISMOUNT_S, _CLIMB_JUMP_FORCE, _CLIMB_JUMP_RANGE, _CLIMB_MOUNT_HOLD_S, _CLIMB_MOUNT_MAX, _CLIMB_MOUNT_PX, _CLIMB_RISE_PX, _CLIMB_STABLE_S, _CLIMB_STALL_MAX, _CLIMB_STALL_S, _CLIMB_STAND_TRIES, _CLIMB_TICK_S, _CLIMB_TOP_BAND, _LADDER_ALIGN_TOL, _LADDER_CLIMB_PER_PX_MS, _LADDER_POLL_S, _LADDER_REGRAB_MAX, _LADDER_TIMEOUT_S, _STUCK_BURSTS, _STUCK_PX


def exec_ladder(nav, now, dot, plat):
    s = nav.steps[nav.si]
    ld = next((l for l in nav.map.ladders
               if l.x == s["x"] and s["platform"] in (l.up, l.down)), None)
    if ld is None:
        return nav._fail_step(now, dot, plat, f"绳梯 x={s['x']} 已被删除")
    goal_p = nav.map.platform(s["to"])
    if goal_p is None:
        return nav._fail_step(now, dot, plat, f"目标平台 {s['to']} 不存在")

    if nav.phase == TO_X:
        x = dot[0]
        # 梯前近身对位窗口禁止攻击，防止攻击/转身把对位反复打折
        nav._climb_aligning = abs(float(x) - float(ld.x)) <= 12.0
        # ★ N3: 走向梯位要有时间预算(被墙挡住时否则无限等; 实测 9 分钟原地不动)
        _to0 = float(getattr(nav, "_lad_to_x0", 0.0) or 0.0)
        if _to0 <= 0.0:
            nav._lad_to_x0 = now
        elif now - _to0 > 8.0:
            nav._lad_to_x0 = 0.0
            nav._release_walk()
            return nav._fail_step(now, dot, plat,
                                   f"爬梯前走不到梯位 x={x:.0f}→{s['x']:.0f} "
                                   f"{now - _to0:.0f}s 无进展", count=False)
        # 站错平台 (被怪打退/脱离重抓后掉到别层): 继续朝梯位走 = 怼墙 ——
        # 实测 p8 的梯子 (x=201) 在 p6 上按右按了 3.6s 一动不动, 只能等卡死超时。
        # 直接从当前位置重找路 (软失败, 不给这条边记账 —— 不是梯子爬不上去)。
        if (plat is not None and s.get("platform") is not None
                and not nav._on_step_plat(plat, s, x, dot[1])):
            if not nav._mis_t:
                nav._mis_t = now
            elif now - nav._mis_t >= 0.3:      # 持续 0.3s 才认 (归属会抖 1px)
                nav._mis_t = 0.0
                nav._air = False
                return nav._fail_step(now, dot, plat,
                                       f"爬梯前站错平台 p{plat.id}≠p{s['platform']} "
                                       f"(x={x:.0f}) -> 从这里重找路",
                                       count=False)
            nav._release_walk()
            nav._t_act = now
            nav._t_next = now + 0.05
            return None
        nav._mis_t = 0.0
        # 连贯跳爬: 路过梯口 (trigger 内) 就**保持方向键**直接跳, 不停下对位
        _trig = max(float(_LADDER_ALIGN_TOL),
                    float(getattr(nav, "ladder_trigger_px", 0.0) or 0.0))
        if abs(x - ld.x) <= _trig:
            if _trig > _LADDER_ALIGN_TOL:
                _d = ("right" if ld.x > x + 0.5 else
                      ("left" if ld.x < x - 0.5 else None))
                if _d is not None:
                    # 只记方向, 不当场按住: 按住会继续往前走 -> 起跳点过冲
                    # (climb_mount 内部会按方向 320ms, 效果就是边走边跳)
                    nav._climb_mom = _d
            nav.phase, nav._t_act = CLIMB, now
            nav._lad_to_x0 = 0.0
            nav._bx, nav._bn = None, 0
            nav._air = True                # 抓梯即视为空中段 (离平台预期)
            return None                     # 下 tick 起爬
        if nav._stuck(now, dot, plat, x, ld.x, aligning=True):
            return None
        dirn = "right" if ld.x > x else "left"
        # 微调短爆发 (对齐用 60% 段长, 防过冲振荡)
        nav._t_next = now + nav.burst_s * 0.6
        ok = nav.prim.walk(dirn, max(45.0, nav.burst_s * 600.0))
        if ok:                       # 只在真的按出去之后才写朝向
            nav.last_dir = dirn
            nav._notify_direction(dirn)
        return ok

    # CLIMB —— 抓梯 (实测姿势): 游戏(怀旧服)**站着按住 ↑ 不抓梯** ——
    #    必须"在梯子下方左侧/右侧, 朝梯子方向跳 + 同时按 ↑"才挂得上。
    #    ① 挂上后 (y 开始变化) 按住 ↑/↓ ② **到达判定按高度** (麦嘟嘟: 到目标
    #    平台高度才 break; 梯顶附近平台归属会误报 -> 早停会挂在梯上"原地呆住")
    #    ③ 挂上后滑落/停滞 -> 重新跳抓
    # 到达判定统一在内层 0.04s 轮询里做 (需 y 稳定判定; 见下)
    # 受击打断: 松手重对齐再爬 (麦嘟嘟 LADDER_HIT_RETRY)
    climb_timeout = max(nav.step_timeout, _LADDER_TIMEOUT_S)
    if nav._recent_hit(now):
        if nav._climb_hit_should_reset():
            _s0 = nav.steps[nav.si]
            nav._climb_release()
            nav._last_damage_t = 0.0
            nav._air = False
            nav.phase, nav._t_act = TO_X, now
            nav._bx, nav._bn = None, 0
            nav.stats["hit_retry"] += 1
            nav._climb_hits = int(getattr(nav, "_climb_hits", 0) or 0) + 1
            # ★ 同一条梯连续被打断 >=2 次: 别再来回撞梯了, 本次会话绕开它换目标
            if nav._climb_hits >= 2:
                _eid = (_s0.get("edge") or (None, None))[1]
                if _eid is not None:
                    nav._dead_ladders.add(int(_eid))
                    # find_route 只认 penalties: 不压成本的话重规划还会选这条梯
                    nav.penalties[("ladder", int(_eid))] = 1e6
                return nav._fail_step(
                    now, dot, plat,
                    f"爬梯连续受击 {nav._climb_hits} 次 -> 本次会话绕开该梯",
                    hard=True)
            # ★ 先退一步再抓: 刚被打断就贴着梯子抓 = 再被打 (实测梯下反复挨打)
            _lx = None
            _eid = (_s0.get("edge") or (None, None))[1]
            if _eid is not None:
                _lx = next((l.x for l in nav.map.ladders
                            if getattr(l, "id", None) == _eid), None)
            if _lx is not None:
                _side = "right" if float(dot[0]) >= float(_lx) else "left"
                try:
                    nav.prim.walk(_side, 140.0)
                    nav._notify_direction(_side)
                except Exception:              # noqa: BLE001
                    pass
                nav._climb_side = 1 - int(getattr(nav, "_climb_side", 0))
            print(f"[nav] 爬梯受击打断 -> 先退一步({nav._climb_hits}次) 再重新对齐")
            # 刚被打断又立刻锁怪 = 再打再掉 (麦嘟嘟 LADDER_HIT_RETRY_COMBAT_SUPPRESS)
            nav.set_combat_suppress(now, nav.hit_retry_suppress_s)
            return None
        # 还没挂上/还在站定扫描: 吃下这次受击继续扫 —— 梯下挨打是常态,
        # 每挨一下就重来 => 永远扫不完 (用户"经常卡在跳爬"的根因之一)
        nav._last_damage_t = 0.0
        # 但"抑制攻击"照旧: 刚挨打又立刻锁怪 = 再打再掉
        nav.set_combat_suppress(now, nav.hit_retry_suppress_s)
        if not nav._hit_mount_ignore:
            nav._hit_mount_ignore = True
            print("[nav] 挂梯未上时挨打 -> 忽略, 继续扫描 (不重来)")
    if now - nav._t_act > climb_timeout:
        nav._climb_release()
        nav._air = False
        return nav._fail_step(now, dot, plat,
                               f"爬梯超时 {climb_timeout:.0f}s "
                               f"y={dot[1]:.0f}→{goal_p.y}")
    # ★ N3: 爬梯段被推离梯位/走错 -> 判失败, 不再傻走
    _ladd = abs(float(dot[0]) - float(ld.x))
    if _ladd > 24.0:
        _far0 = float(getattr(nav, "_lad_far0", 0.0) or 0.0)
        if _far0 <= 0.0:
            nav._lad_far0 = now
        elif now - _far0 > 3.0:
            nav._lad_far0 = 0.0
            nav._climb_release()
            nav._air = False
            return nav._fail_step(now, dot, plat,
                                   f"爬梯中离梯位 {_ladd:.0f}px -> 重新找路")
    else:
        nav._lad_far0 = 0.0
    y = dot[1]
    # **方向锁**: 一旦开始朝目标爬 (up_t 有值) 或已确认挂上, 就固定方向, 不再按
    # 当前 y 重算 —— 短梯子黄点会越过目标 y, 一重算就翻成 "down" -> 人自己往下
    # 爬 (用户实测"爬到一半自己下跳"), 然后 y 回到目标下方 -> 翻回 up -> 震荡。
    # 注意不能只锁"已确认挂上": 短梯子 0.6s 内就爬到顶, 确认还没来, 方向就先翻了。
    # 2026-10-26 加强: 这一步定过方向就**整段不变**。
    # 以前要"mounted / up_t 有值"才锁 -> 还没确认挂上时, 黄点只要越过目标 1~2px
    # 就翻成 "down" -> 人开始往下爬 ("爬完绳梯又自己退回来一段", 日志里的
    # [climb] down 就是这一下)。梯子这一步的上下由 from/to 平台高度唯一决定。
    _locked = nav._climb_dir if nav._climb_dir in ("up", "down") else None
    dirn = _locked or ("up" if goal_p.y < y else "down")
    # 对齐麦嘟嘟 `pathfinder.is_ladder_action_available(action, curr_y)`:
    # 到了梯子端点之外, 这个方向已经"爬不动" —— 他会直接拒绝/改路, 不要硬按。
    _ly0, _ly1 = sorted((float(ld.y0), float(ld.y1)))
    # 刚做过跳抓 (climb_mount 是 300ms 跳 + 640ms 滞空) 时人本来就在梯顶上方,
    # 这时判"已在梯顶上方"会把每一次正常跳抓都算失败 (实测日志反复出现)。
    _jump_win = now - float(getattr(nav, "_t_mount", 0.0) or 0.0) < 1.1
    if not nav._climb_mounted and not _jump_win:
        if dirn == "up" and y < _ly0 - 2:
            # 已经爬到梯顶(甚至更高): **这步的目的已经达到了**。
            # 以前一律判失败 -> 人明明上去了却被拉回重走 (实测日志
            # "已在梯顶上方 y=29 (梯 63~74) -> 改路" 反复出现)。
            # 黄点会跳跃采样 (爬梯动作是阻塞的 0.3~0.9s), ±2px 的到达窗口
            # 很容易被一跳跨过, 所以这里必须按"越顶"判定成功。
            nav._climb_release()
            nav._air = False
            _reached = (plat is not None and plat.id == s["to"]) \
                or abs(float(goal_p.y) - float(y)) <= 15.0   # 已在目标高度附近
            if _reached:
                print(f"[nav] 步 {nav.si + 1}/{len(nav.steps)} 到达爬梯"
                      f"(越顶) y={y:.0f} (梯 {_ly0:.0f}~{_ly1:.0f}) "
                      f"-> 视为到顶, 继续下一步")
                nav._next_step(now, dot, plat)
                return True
            return nav._fail_step(now, dot, plat,
                                   f"已在梯顶上方 y={y:.0f} (梯 {_ly0:.0f}~{_ly1:.0f}) "
                                   f"但目标平台更低 -> 改路", count=False)
        if dirn == "down" and y > _ly1 + 2:
            nav._climb_release()
            nav._air = False
            return nav._fail_step(now, dot, plat,
                                   f"已在梯底下方 y={y:.0f} (梯 {_ly0:.0f}~{_ly1:.0f}) "
                                   f"-> 改路", count=False)
    # 阈值按梯子高度缩放: 7px 的短梯子用 6px 判"挂上"= 几乎整条梯子, 永远判不到
    _ladder_h = abs(float(ld.y1) - float(ld.y0))
    # 原来算出来没用 (值是历史遗留); 保留表达式作为"可上梯高度"的说明
    _ = max(2.0, min(float(_CLIMB_MOUNT_PX), _ladder_h * 0.5))
    # 顶端区带宽: 至少 9px (黄点比平台线低 5~7px 是系统性偏移), 短梯子按 1.2 倍梯高放宽
    top_band = min(float(_CLIMB_TOP_BAND), max(9.0, _ladder_h * 1.2))

    # —— 无闭环坐标源 (离线/老路径): 退回段式爆发 ——
    if nav._dot_src is None:
        # 到目标高度就算到达 (老路径没有 0.04s 轮询)。**没有这个判定会一直
        # 上/下振荡**: y 一到目标 dirn 就翻转 (60→down→100→up→60...),
        # 只能等 6s 超时 -> 偶发"悬空重找路" -> 离线回归随机失败。
        if nav._bx is not None and abs(y - goal_p.y) <= _CLIMB_ARRIVE_TOL:
            nav._climb_release()
            nav._air = False
            print(f"[nav] 步 {nav.si + 1}/{len(nav.steps)} 到达爬梯 "
                  f"y={y:.0f} p{goal_p.id}")
            nav._trust_plat_id = goal_p.id
            nav._trust_plat_until = now + 2.0
            nav._next_step(now, dot, plat)
            return True
        if nav._bx is not None and abs(y - nav._bx) < _STUCK_PX:
            nav._bn += 1
        else:
            nav._bn = 0
        nav._bx = y
        if nav._bn >= _STUCK_BURSTS + 2:
            return nav._climb_regrab(now, dot, plat, s, ld, y, goal_p)
        rem = abs(goal_p.y - y)
        ms = max(280.0, min(500.0, rem * _LADDER_CLIMB_PER_PX_MS))
        nav._t_next = now + ms / 1000.0
        ok = nav.prim.climb(dirn, ms)
        nav.last_dir = None
        return ok

    # —— 抓梯 (实测姿势): 游戏(怀旧服)**站着按住 ↑ 不抓梯** ——
    #    必须"在梯子下方左侧/右侧, 朝梯子方向跳 + 同时按 ↑"才挂得上。
    #    ① 挂上后 (y 开始变化) 按住 ↑/↓ 到目标高度 (跨 tick 保持)
    #    ② 未挂上则按间隔重复"跳抓" (方向+↑+跳), 超上限 -> 脱离重抓
    if nav._climb_ref_y is None:
        nav._climb_ref_y = y
        nav._climb_mounted = False
        nav._climb_mounts = 0
        nav._climb_stalls = 0
        nav._t_mount = 0.0
        nav._climb_up_t = 0.0
        nav._climb_best_y = None
        nav._climb_dir = None      # 新的一段爬梯: 方向锁作废 (否则沿用上条梯的方向)
        nav._hit_mount_ignore = False
        nav._climb_side = 0
        nav._aside_n = 0
        nav._gap = 0.20            # 下一次抓梯动作的最短间隔 (按动作类型设)
    x = dot[0]
    # 同上: 只认朝目标方向的位移 (往上爬=y 变小), 免得原地小跳被当成"已挂上"
    _up0 = goal_p.y < nav._climb_ref_y
    _d0 = (nav._climb_ref_y - y) if _up0 else (y - nav._climb_ref_y)
    # 挂上判定 (2026-10-26 "只跳不爬"): 以前"上升判据"用的是 mount_px(≥4~6px),
    # 而跳抓间隔 0.3s < 保持确认 0.6s —— 就算真挂上了、正在慢慢爬, 也来不及确认,
    # 0.3s 后又跳一次 -> 把刚挂上的自己踹下来, 表现就是"只跳不爬"。
    # 现在: 只要有 2px 的向上位移就先按住 ↑ 等确认 (不再跳), 间隔也拉长到
    # air + 确认时间 + 余量。
    if _d0 >= float(getattr(nav, 'climb_rise_px', _CLIMB_RISE_PX) or _CLIMB_RISE_PX):
        if not nav._climb_up_t:
            nav._climb_up_t = now
    else:
        nav._climb_up_t = 0.0
    if (nav._climb_mounted
            or (nav._climb_up_t and now - nav._climb_up_t >= _CLIMB_MOUNT_HOLD_S)):
        nav._climb_mounted = True
        nav._climb_mounts = 0                  # 已挂上: 重置跳抓预算
        if nav._climb_dir != dirn or nav.prim.held_climb != dirn:
            if dirn == "up" and _blocked_up(nav, x, y):
                return None                    # 禁↑区：不按 ↑
            nav.prim.climb_start(dirn)         # 挂上后: 按住升降 (门禁松手则重按)
            nav._climb_dir = dirn
        nav._climb_last_y = y
    elif _d0 >= float(getattr(nav, 'climb_rise_px', _CLIMB_RISE_PX) or _CLIMB_RISE_PX):
        # 正在上升 (可能已挂上, 还没确认): **继续按住等确认, 绝不跳**
        if nav.prim.held_climb != dirn:
            nav.prim.climb_start(dirn)
            nav._climb_dir = dirn
    elif now - nav._t_mount >= nav._gap:
        nav._t_mount = now
        if not nav._climb_mounted:
            _dz0 = abs(float(x) - float(ld.x))
            _near0 = _dz0 <= max(
                float(getattr(nav, "climb_jump_range", _CLIMB_JUMP_RANGE)
                      or _CLIMB_JUMP_RANGE), _CLIMB_JUMP_RANGE) + 1.0
            if nav._climb_mounts >= _CLIMB_MOUNT_MAX and not (
                    nav._climb_mounts == _CLIMB_MOUNT_MAX and _near0):
                nav._climb_release()
                return nav._climb_regrab(
                    time.monotonic(), dot, plat, s, ld, y, goal_p)
        if not nav._climb_mounted:
            nav._climb_mounts += 1
        nav._climb_dir = dirn
        # 2026-10-26 流畅性: 之前"站定/退到一侧/跳"共用 1.0s 间隔 -> 到位后还要
        # 干等 ~4s 才跳 (用户: "跳爬前要呆很久")。现在按动作给不同间隔:
        #   走位 0.2s / 站定 0.55s / 跳完 air+确认 (约 1.0s, 防把自己踹下来)。
        _dz = abs(x - ld.x)
        if os.environ.get("KS_CLIMB_DBG"):
            try:
                _upd = (now - nav._climb_up_t) if nav._climb_up_t else 0.0
                print(f"[climb-dbg] x={x:.0f} y={y:.0f} ld.x={ld.x:.0f} dz={_dz:.1f} "
                      f"dir={dirn} mounted={nav._climb_mounted} "
                      f"held={getattr(nav.prim, 'held_climb', None)} "
                      f"mounts={nav._climb_mounts} up_t={_upd:.2f} "
                      f"goal_y={goal_p.y:.0f}")
            except Exception:                # noqa: BLE001
                pass
        _ = float(getattr(nav, "climb_jump_offset", 6.0) or 6.0)
        if nav._climb_mom is not None:
            # 连贯跳抓 (用户要求): 方向键**还按着**, 直接跳 + ↑, 不停不找位置
            _jd, nav._climb_mom = nav._climb_mom, None
            nav._release_walk()       # 只松一次 (随后 climb_mount 自己按住方向)
            try:
                nav.prim.climb_mount(_jd, nav.air_ms + 120, climb_key=dirn,
                                      hold_ms=nav.climb_jump_hold_ms,
                                      jitter=0)
            except TypeError:      # 兼容老签名 (测试桩)
                if dirn == "up" and _blocked_up(nav, x, y):
                    return None
                try:
                    nav.prim.climb_mount(_jd, nav.air_ms, climb_key=dirn,
                                          hold_ms=nav.climb_jump_hold_ms)
                except TypeError:
                    nav.prim.climb_mount(_jd, nav.air_ms, climb_key=dirn)
            if _jd in ("left", "right"):
                nav._notify_direction(_jd)
            nav._gap = nav._mount_interval()
            print(f"[nav] 爬梯连贯跳抓 #{nav._climb_mounts} {_jd}+{dirn} "
                  f"(x={x:.0f} 梯x={ld.x} Δ{_dz:.0f} y={y:.0f}→{goal_p.y} "
                  f"方向键未松)")
        elif _dz <= 1.0 and nav._climb_mounts <= _CLIMB_STAND_TRIES:
            # ① 正对梯子: 站定按住 ↑ 试一次 (有的梯子直接挂)
            nav._release_walk()
            if dirn == "up" and _blocked_up(nav, x, y):
                return None
            nav.prim.climb_start(dirn)
            nav._gap = 0.55
            print(f"[nav] 爬梯站定按{dirn} #{nav._climb_mounts}/"
                  f"{_CLIMB_MOUNT_MAX} (x={x:.0f} 梯x={ld.x} Δ{_dz:.0f} "
                  f"y={y:.0f}→{goal_p.y})")
        elif abs(float(x) - float(ld.x)) > max(
                float(_LADDER_ALIGN_TOL),
                float(getattr(nav, "ladder_trigger_px", 0.0) or 0.0)) \
                and nav._climb_mounts < _CLIMB_MOUNT_MAX \
                and int(getattr(nav, "_aside_n", 0)) < 2:
            # ★ 横向没对齐（>trigger）就先走近，绝不歪着跳+按↑（隐藏门就在旁边）
            _d = "right" if float(ld.x) > float(x) else "left"
            nav._t_next = now + nav.burst_s * 0.5
            # _climb_mounts 已在动作入口统一 +1；这里不要再重复计数
            # (旧实现每次走近扣 2 次预算，3 次对位就把 6 次抓梯预算耗尽，
            #  日志表现为“爬梯靠近 #6 -> 立即 无进展 -> 脱离重抓”的死循环)
            # 对位步长按距离缩放：固定 60ms 在 3px 误差时会把角色走到梯子
            # 另一侧，日志表现为左右 walk 交替、永远对不准。
            _err = abs(float(ld.x) - float(x))
            _ms = max(20.0, min(float(nav.burst_s) * 600.0, _err * 12.0))
            # 横向对位不是抓梯尝试：退回入口刚扣的预算，并记录对位次数；
            # 对位 2 次还走不动（被梯位/连招挡住）就不再耗预算，直接强跳。
            nav._climb_mounts = max(0, int(nav._climb_mounts) - 1)
            nav._aside_n = int(getattr(nav, "_aside_n", 0)) + 1
            ok = nav.prim.walk(_d, _ms)
            if ok:
                nav.last_dir = _d
                nav._notify_direction(_d)
            return ok
        elif _dz <= max(nav.climb_jump_range, _CLIMB_JUMP_RANGE) or \
                (nav._climb_mounts >= _CLIMB_JUMP_FORCE
                 and _dz <= max(nav.climb_jump_range, _CLIMB_JUMP_RANGE) + 1.0) or \
                int(getattr(nav, "_aside_n", 0)) >= 2:
            # ③ 朝梯子跳抓 + 按住 ↑ (Δ<0.5 时原地跳)。
            #    2026-10-27: 去掉"退到一侧"—— 多走一步反而把起跳点拉远,
            #    实测同一梯子"有时一次挂上, 有时连跳 6 次不挂"。
            #    跳高改用固定值 (climb_mount(jitter=0)), 不再随机。
            jump_dir = ("right" if ld.x > x + 0.5
                        else ("left" if ld.x < x - 0.5 else None))
            nav._release_walk()
            if jump_dir is None:
                # 人物正压在梯子中心时原地 jump+up 实测抓不上（游戏要求从一侧
                # 朝梯子跳）。先退 offset 到一侧，下一拍变成侧位跳抓。
                # 必须先松掉已经按住的爬梯键：按住 ↑ 时横向 walk 会被游戏拒绝，
                # 日志会连续出现“退到一侧 #2/#3”但 x 始终不动。
                try:
                    nav.prim.climb_stop()
                except Exception:       # noqa: BLE001
                    pass
                nav._climb_dir = None
                _off = max(1.0, min(3.0, float(
                    getattr(nav, "climb_jump_offset", 2.0) or 2.0)))
                if nav._climb_mounts <= 1:
                    nav._step_aside(x, ld, _off)
                    nav._gap = 0.18
                    print(f"[nav] 爬梯正对中心 -> 退一侧再跳 "
                          f"(x={x:.0f} 梯x={ld.x} Δ{_dz:.0f})")
                    return None
                # 已经退过一次仍回到梯心（角色可能其实挂在梯上/横向被挡）：
                # 不再原地反复 walk，改为交替侧向跳抓，下一拍由 y 位移确认。
                nav._climb_side = 1 - int(getattr(nav, "_climb_side", 0))
                jump_dir = "left" if nav._climb_side == 0 else "right"
                print(f"[nav] 爬梯退侧无效 -> 强制侧向跳抓 "
                      f"{jump_dir} (x={x:.0f} 梯x={ld.x})")
            try:
                nav.prim.climb_start(dirn)
            except Exception:       # noqa: BLE001 — 测试桩可能没有
                pass
            if jump_dir is not None and nav._climb_mounts % 3 == 2:
                # 双保险: 每隔一次换成"按住 ↑ 朝梯子走进去"
                # (有的梯子跳抓死活挂不上, 走进去反而直接挂)
                try:
                    # 走近抓用短步: 旧 320ms 在 Δ3~6 时直接冲过梯子另一侧,
                    # 引发来回对位/跳抓失败循环 (日志 x=41→32 后反向)。
                    nav.prim.walk(
                        jump_dir, max(45.0, nav.burst_s * 0.6))
                    nav._notify_direction(jump_dir)
                except Exception:   # noqa: BLE001
                    nav.prim.climb_mount(jump_dir, nav.air_ms,
                                          climb_key=dirn)
                    if jump_dir in ("left", "right"):
                        nav._notify_direction(jump_dir)
                nav._gap = 0.45
                print(f"[nav] 爬梯走近抓 #{nav._climb_mounts} "
                      f"{jump_dir}+{dirn} (x={x:.0f} 梯x={ld.x} "
                      f"Δ{_dz:.0f} y={y:.0f}→{goal_p.y})")
            else:
                try:
                    nav.prim.climb_mount(jump_dir, nav.air_ms + 120,
                                          climb_key=dirn,
                                          hold_ms=nav.climb_jump_hold_ms,
                                          jitter=0)
                except TypeError:      # 兼容老签名 (测试桩)
                    try:
                        nav.prim.climb_mount(jump_dir, nav.air_ms,
                                              climb_key=dirn,
                                              hold_ms=nav.climb_jump_hold_ms)
                    except TypeError:
                        nav.prim.climb_mount(jump_dir, nav.air_ms,
                                              climb_key=dirn)
                if jump_dir in ("left", "right"):
                    nav._notify_direction(jump_dir)
                # 跳完必须给 air + 挂上确认的时间, 否则刚挂上就被下一跳踹下来
                nav._gap = nav._mount_interval()
                print(f"[nav] 爬梯跳抓 #{nav._climb_mounts} "
                      f"{jump_dir or '原地'}+{dirn} (x={x:.0f} 梯x={ld.x} "
                      f"Δ{_dz:.0f} y={y:.0f}→{goal_p.y})")
        else:
            # ④ 还太远: 朝梯子走一步
            nav._step_aside(x, ld, None)
            nav._gap = 0.20
    # 本 tick 内 0.04s 轮询: 检测挂上 / 到达 / 受击 / 超时 / 跳抓上限
    tick_deadline = min(time.monotonic() + _CLIMB_TICK_S,
                        nav._t_act + climb_timeout)
    while time.monotonic() < tick_deadline:
        time.sleep(_LADDER_POLL_S)
        if nav._recent_hit(time.monotonic()):
            if nav._climb_hit_should_reset():
                nav._climb_release()
                nav._last_damage_t = 0.0
                nav._air = False
                nav.phase, nav._t_act = TO_X, time.monotonic()
                nav._bx, nav._bn = None, 0
                nav.stats["hit_retry"] += 1
                print("[nav] 爬梯受击打断 -> 重新对齐")
                nav.set_combat_suppress(time.monotonic(),
                                         nav.hit_retry_suppress_s)
                return None
            nav._last_damage_t = 0.0      # 未挂上时挨打: 吃掉继续扫
            continue
        fr = nav._dot_src()
        if fr is None or fr[0] is None:
            continue
        dot2, plat2 = fr
        y2 = dot2[1]
        # 爬梯期间: 离梯子 x 很远的"黄点"是误检 (实测 (78,56) 平台=8 会把爬梯
        # 判成"停滞/到达" -> 整段乱套), 直接忽略, 继续按住
        if abs(dot2[0] - ld.x) > 25:
            continue
        # 最远爬到过哪 (朝向目标): 顶端宽限只看"曾经到过", 防止滑回底部被当成到顶
        if (nav._climb_best_y is None
                or (dirn == "up" and y2 < nav._climb_best_y)
                or (dirn == "down" and y2 > nav._climb_best_y)):
            nav._climb_best_y = y2
        # —— 到达/顶端判定 (对齐"黄点站立位置=平台 y"的画法) ——
        # 到位: |y - 平台y| <= 2 (吸收黄点抖动); 再要求 y 稳定 _CLIMB_STABLE_S
        # (还在爬不算); 顶端区(<=6px)停滞时**绝不跳抓** —— 跳 = 从梯顶掉下来。
        near_goal = abs(y2 - goal_p.y) <= _CLIMB_ARRIVE_TOL
        if near_goal:
            if nav._climb_top_y is None or abs(y2 - nav._climb_top_y) > 1:
                nav._climb_top_y = y2
                nav._climb_top_t = time.monotonic()      # 还在动 -> 重置稳定计时
            elif time.monotonic() - nav._climb_top_t >= _CLIMB_STABLE_S:
                time.sleep(_CLIMB_DISMOUNT_S)             # 再按住 ↑: 完成梯顶下梯
                nav._climb_release()
                nav._air = False
                print(f"[nav] 步 {nav.si + 1}/{len(nav.steps)} 到达爬梯 "
                      f"y={y2:.0f} p{goal_p.id}")
                nav._trust_plat_id = goal_p.id
                nav._trust_plat_until = time.monotonic() + 2.0
                nav._next_step(time.monotonic(), dot2, plat2)
                return True
            continue        # 顶端区: 不判滑落/不跳抓
        nav._climb_top_y = None
        nav._climb_top_t = 0.0
        if not nav._climb_mounted:
            # ⚠ 只认"**朝着目标方向**"的位移: 往上爬必须 y **变小**。
            # 原来用 abs(y2-ref) >= 6 -> **原地小跳**也会让 y 变 ≥6px, 被误判成
            # "已挂上" -> 傻按 ↑(其实人还在平台上) -> 1.2s 后判停滞 -> 又跳 ->
            # 反复几轮才碰巧真抓上 (用户实测"爬到绳上了又跳下来重试")。
            _up = goal_p.y < nav._climb_ref_y
            _delta = (nav._climb_ref_y - y2) if _up else (y2 - nav._climb_ref_y)
            # 2026-10-26 "只跳不爬": 判据从 mount_px(4~6px) 降到 2px ——
            # 刚挂上的头 0.3s 只爬 1~2px, 用 6px 判会判不到, 然后在间隔到点时
            # 又跳一次, 把已经挂上的人踹下来。
            if _delta >= float(getattr(nav, 'climb_rise_px', _CLIMB_RISE_PX) or _CLIMB_RISE_PX):
                if not nav._climb_up_t:
                    nav._climb_up_t = time.monotonic()
                if time.monotonic() - nav._climb_up_t >= _CLIMB_MOUNT_HOLD_S:
                    nav._climb_mounted = True      # 挂上了 (位移保持住了)
                    if nav.prim.held_climb != dirn:
                        nav.prim.climb_start(dirn)
                    nav._climb_dir = dirn
                    nav._climb_last_y = y2
                    nav._climb_progress_t = time.monotonic()
                    nav._climb_mounts = 0          # 挂上成功 -> 重置跳抓预算
                    print(f"[nav] 爬梯已挂上 y={y2:.0f} -> 按住{dirn}到 {goal_p.y}")
            else:
                nav._climb_up_t = 0.0
        else:
            # 挂上后: **只按住升降, 绝不跳** (实测: 在梯顶跳抓会直接跳出梯外摔下去)
            # 进度精度 1px (4px 会把慢爬误判成停滞 -> 触发重跳抓 -> 摔)
            improved = (y2 <= nav._climb_last_y - 1) if dirn == "up" \
                else (y2 >= nav._climb_last_y + 1)
            regressed = (y2 >= nav._climb_last_y + 8) if dirn == "up" \
                else (y2 <= nav._climb_last_y - 8)
            if improved:
                nav._climb_last_y = y2
                nav._climb_progress_t = time.monotonic()
            elif regressed:
                # 真掉下去了 (回退 >=8px): 允许重新跳抓 (此时在低处, 跳是安全的)
                print(f"[nav] 爬梯滑落 y={y2:.0f} (目标 {goal_p.y}) -> 重新跳抓")
                nav._climb_mounted = False
                nav._climb_ref_y = y2
                nav._climb_up_t = 0.0
                nav._t_mount = 0.0
            elif (time.monotonic() - nav._climb_progress_t > _CLIMB_STALL_S):
                # 顶端宽限: 必须"曾经爬到过顶端区"且现在没滑回去 >3px; 否则是滑落/假挂
                _best = nav._climb_best_y if nav._climb_best_y is not None else y2
                _at_top = (abs(_best - goal_p.y) <= top_band
                           and abs(y2 - _best) <= 3)
                if _at_top:
                    # 顶端停滞 (多半是画线比实际黄点高几 px): **不跳**, 按到达处理,
                    # 接着正常巡逻 (用户实测: 在梯顶跳 = 直接掉下去)
                    time.sleep(_CLIMB_DISMOUNT_S)
                    nav._climb_release()
                    nav._air = False
                    print(f"[nav] 步 {nav.si + 1}/{len(nav.steps)} 到达爬梯(顶端宽限) "
                          f"y={y2:.0f} p{goal_p.id}")
                    nav._trust_plat_id = goal_p.id
                    nav._trust_plat_until = time.monotonic() + 2.0
                    nav._next_step(time.monotonic(), dot2, plat2)
                    return True
                # 还没到顶就停滞/滑回来了: 多半是"假挂上"(跳抓弧线)或抓空 ——
                # **重新跳抓**。终结"软失败->换路->走开再走回来"的"爬梯很呆"。
                if nav._climb_stalls < _CLIMB_STALL_MAX:
                    nav._climb_stalls += 1
                    print(f"[nav] 爬梯停滞 y={y2:.0f}→{goal_p.y} (未到顶, "
                          f"最好 {_best:.0f}) -> 重新跳抓 "
                          f"({nav._climb_stalls}/{_CLIMB_STALL_MAX})")
                    nav._climb_release()
                    nav._climb_dir = None
                    nav._climb_mounted = False
                    nav._climb_ref_y = y2
                    nav._climb_up_t = 0.0
                    nav._t_mount = 0.0
                else:
                    nav._climb_release()
                    nav._air = False
                    return nav._fail_step(
                        time.monotonic(), dot2, plat2,
                        f"爬梯停滞 y={y2:.0f}→{goal_p.y} (抓空/黄点误检?)")
        if time.monotonic() - nav._t_act > climb_timeout:
            nav._climb_release()
            nav._air = False
            return nav._fail_step(time.monotonic(), dot2, plat2,
                                   f"爬梯超时 {climb_timeout:.0f}s "
                                   f"y={y2:.0f}→{goal_p.y}")
    nav.last_dir = None
    nav._t_next = time.monotonic() + 0.02    # 保持按住/继续跳抓, 下一 tick 继续
    return None


def _blocked_up(nav, x, y) -> bool:
    """当前坐标是否落在"禁↑避让区"（隐藏传送门），是则不允许按 ↑"""
    try:
        zones = (getattr(nav, "map", None) and getattr(nav.map, "params", {}) or {}
                 ).get("no_up_zones") or []
        if not zones:
            return False
        for z in zones:
            if (abs(float(x) - float(z.get("x", 0.0))) <= float(z.get("rx", 5.0))
                    and abs(float(y) - float(z.get("y", 0.0))) <= float(z.get("ry", 4.0))):
                return True
    except Exception:                                  # noqa: BLE001
        return False
    return False


def climb_release(nav):
    """松开爬梯键 + 复位跳抓状态 (到达/受击/超时/重抓/换路 任一退出路径都必须调)"""
    if nav._climb_dir is not None:
        nav.prim.climb_stop()
        nav._climb_dir = None
    nav._climb_last_y = None
    nav._climb_progress_t = 0.0
    nav._climb_mounted = False
    nav._climb_ref_y = None
    nav._climb_mounts = 0
    nav._climb_stalls = 0
    nav._t_mount = 0.0
    nav._climb_top_y = None
    nav._climb_top_t = 0.0
    nav._aside_n = 0


def climb_hit_should_reset(nav) -> bool:
    """挂梯中挨打要不要"松手重来" (2026-10-25)。

    抓梯阶段只"对齐 + 按住 ↑"(对齐麦嘟嘟 `_execute_climb`, 全程不跳),
    没挂上时挨打继续按住即可; 只有**已挂上**被打断 (会掉下来) 才值得松手重对齐。
    """
    return bool(nav._climb_mounted)


def climb_regrab(nav, now, dot, plat, s, ld, y, goal_p):
    """爬梯无进展 -> 脱离重抓 (麦嘟嘟 DETACH_REGRAB); 超上限才判失败"""
    if nav._ladder_tries < _LADDER_REGRAB_MAX:
        nav._ladder_tries += 1
        nav._air = False
        nav.phase, nav._t_act = TO_X, now
        nav._bx, nav._bn = None, 0
        nav._climb_up_t = 0.0
        nav._climb_best_y = None
        nav._aside_n = 0
        p = nav.map.platform(s["platform"])
        if p is not None:                   # 朝远离梯子方向走点, 脱离后重对齐
            away = "left" if ld.x <= (p.x0 + p.x1) / 2 else "right"
            try:
                nav.prim.walk(away, max(80.0, nav.burst_s * 800.0))
                nav._notify_direction(away)
            except Exception:
                pass
        nav._climb_side = 1 - int(getattr(nav, "_climb_side", 0))
        print(f"[nav] 爬梯无进展 -> 脱离重抓(换边) "
              f"({nav._ladder_tries}/{_LADDER_REGRAB_MAX})")
        return None
    nav._air = False
    return nav._fail_step(now, dot, plat,
                           f"爬梯无进展 y={y:.0f}→{goal_p.y} (受击/抓空?)")
