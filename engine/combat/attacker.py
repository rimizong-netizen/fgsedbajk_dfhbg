# -*- coding: utf-8 -*-
"""出刀执行链（Step 11 从 FarmLoop 搬出，逐字符等价）。

搬入: do_attack / attack_target / combat_hold / aoe_due / attack_decide
约定: host = FarmLoop 实例；判定阈值/顺序原样保留。
"""


def attack_decide(host, now: float, nav_block: bool = False, suppressed: bool = False):
    """把"爬梯禁刀/过渡协同"折成 CombatIntent+NavIntent 交给 decide()。

    返回 ActionDecision 或 None(没有 nav 时)。只读，不改任何状态；
    本次调用把 edge_critical 置 False（下跳关键瞬间由 _do_attack 后面的旧分支处理，
    这样 ground_edge 清中间态 -> return 的顺序保持原样）。
    """
    from dataclasses import replace
    from core.action import decide
    from combat.intent import CombatIntent
    if getattr(host, "nav", None) is None:
        return None
    ni = replace(host.nav.intent(), edge_critical=False)
    ci = CombatIntent(
        suppress_attack=bool(suppressed),
        wants_hold=bool(now < float(getattr(host, "_stand_until", 0.0) or 0.0)),
        turn_guard_active=bool(host._turn_guard_active(now)),
        owns_movement=bool(host.combat.owns_movement),
        route_first_attack=bool(host.combat.route_first_attack),
    )
    d = decide(ni, ci, paused=False,
               attack_forbidden=bool(nav_block),
               turn_guard_active=ci.turn_guard_active,
               owns_movement=ci.owns_movement,
               route_first_attack=ci.route_first_attack)
    host._last_attack_decision = d
    return d


def do_attack(host, now, frame):
    """路线优先: 只消费攻击矩形内的目标, 转身攻击后立即交还导航。"""
    # ★ 低血保命: 这窗口里不出刀 (攻击后摇会拖住撤离), 让路线把人带走
    if now < float(getattr(host, "_survive_hold_until", 0.0) or 0.0):
        host._stand_until = 0.0
        return
    with host._atk_lock:
        # ★ Step 5: 前两个"不许出刀"的门 -> decide().allow_attack（副作用逐条保留）
        _nav_block = host._nav_no_attack()      # 爬梯已挂/传送/瞬移
        _has_mob = False
        _supp = False
        if not _nav_block:
            try:
                _has_mob = host.combat.n_mobs_in_range(frame) > 0
            except Exception:                   # noqa: BLE001
                _has_mob = False
            _supp = host._nav_combat_suppressed(now, has_mobs=_has_mob)
        _dec = host._attack_decide(now, nav_block=_nav_block, suppressed=_supp)
        if _dec is not None and not _dec.allow_attack:
            if _nav_block:
                host._stand_until = 0.0
                host._hold_t = 0.0
                return
            host._stand_until = 0.0
            host._hold_t = 0.0
            host._supp_n += 1
            if now - host._supp_log_t > 2.0:
                host._supp_log_t = now
                print(f"[atk] 过渡协同: 抑制攻击 "
                      f"({host._supp_n} 次, 受击重试/动作点附近)")
            return
        if not host.combat.attack_on_mob:      # 关掉"识别到怪才打" -> 固定计时盲打
            if now < host._deadlines.get("atk", 0.0):
                return
            host._deadlines["atk"] = now + host.combat.next_attack_ms() / 1000.0
            host.prim.attack(1)
            host.stats["atk"] += 1
            host._last_atk_t = now
            if host.nav is not None:
                host.nav.note_attack(now)
            return

        _nav_state = str(getattr(host.nav, "state", "")).upper()
        _nav_air = bool(host.nav is not None and host.nav.mid_air)
        # 下跳/走边缘的前半段人还在地面上（见 nav.ground_edge_move），
        # 不能当"空中"处理 —— 否则先转身逻辑会被绕过（反向空挥）
        _ground_edge = bool(getattr(host.nav, "ground_edge_move", False))
        _drop_crit = bool(getattr(host.nav, "drop_critical", False))
        _cross_air = (_nav_air and _nav_state in ("JUMP", "DROP")
                      and not _ground_edge)
        if _ground_edge:
            # 地面边缘段（含走向边缘 TO_X 与退回边缘）：不抢移动权，避免破坏走位
            host._stand_until = 0.0
            host._hold_t = 0.0
        if _drop_crit:
            # 只有"走出边缘 / 刚按完 ↓+跳 的起跳宽限"这两个关键瞬间才全禁刀
            # （转身会把人拽回平台中间、破坏下跳轨迹）
            if now - getattr(host, "_ge_log_t", 0.0) > 1.0:
                host._ge_log_t = now
                print("[atk] 下跳关键瞬间 -> 本帧不出刀（落地后先转身再打）")
            return

        # 纵向够不着(隔层/隔墙)的目标: 超时释放并冷却 (2026-10-24 P0-A)
        # 以前这个方法没有任何调用者 -> target_unreachable_timeout_s 完全失效,
        # 够不着的怪一直占着锁, 旁边能打的选不上, 只能空挥到它消失。
        host.combat.tick_unreachable(frame, now)

        # 爬梯中无法攻击；不要松方向键或转身，否则会把角色从梯上拽下来。
        # 但"找位置"阶段 (还没挂上) 照打: 有怪优先战斗。
        if _nav_state == "LADDER" and (
                getattr(host.prim, "held_climb", None) is not None
                or bool(getattr(host.nav, "_climb_mounted", False))):
            return

        _snap = host.combat.target_snapshot()
        _target = _snap["target"]
        if not _snap["actionable"] or _target is None:
            # 漏检/待确认期: 立刻在攻击框内补锁, 别让"冻结导航但不打"的空窗发呆
            _prom = None
            try:
                _prom = host.combat.promote_in_range(frame, now)
            except Exception:                  # noqa: BLE001
                _prom = None
            if _prom is None:
                host._stand_until = 0.0
                host._stand_logged = False
                host._hold_t = 0.0
                return
            host._prom_n = int(getattr(host, "_prom_n", 0)) + 1
            if now - getattr(host, "_prom_log_t", 0.0) > 1.5:
                print(f"[atk] 目标不可用({_snap.get('status')}) -> 快速切换攻击框内目标"
                      f" (本轮累计 {host._prom_n} 次)")
                host._prom_log_t = now
                host._prom_n = 0
            _target = _prom
            _snap = host.combat.target_snapshot()

        # 超距/上下层目标不追也不等; 路线继续, 下一次扫描会重新选范围内目标。
        _facing = host._get_facing()
        if not host.combat.ensure_target(
                frame, _facing, now, target=_target):
            host._stand_until = 0.0     # 目标不在攻击框 -> 放行导航去接近
            host._hold_t = 0.0
            return

        # 最低攻击怪物数 (2026-10-24 P0-B): 以前 attack_min_mobs 只被死函数
        # in_range() 消费, 感知页设 3 也照样 1 只就打。这里按"攻击框内怪数"落地。
        _min_m = int(getattr(host.combat, "attack_min_mobs", 1) or 1)
        if _min_m > 1 and host.combat.n_mobs_in_range(frame) < _min_m:
            host._stand_until = 0.0
            host._hold_t = 0.0
            return

        # 新锁定的目标: 立刻打第一下, 不等上一次攻击的 300ms 间隔。
        _serial = _snap.get("lock_serial")
        if _serial is not None and _serial != host._last_lock_serial:
            host._last_lock_serial = _serial
            host._deadlines["atk"] = 0.0
            host._hold_t = 0.0      # 换目标 -> 停步打的 4s 上限重新计时

        # 站桩打 (mob.stand_and_attack): 怪已在攻击框内就松方向键停步,
        # 避免"边走边打"把怪走出攻击框 -> 目标丢失 -> 看起来像打一半放弃。
        # 4s 上限: 打不着的怪 (被地形挡住/在另一层) 不能让它永远站着。
        if (host.stand_and_attack and not _cross_air
                and not (_nav_state == "LADDER" and (
                    getattr(host.prim, "held_climb", None) is not None
                    or bool(getattr(host.nav, "_climb_mounted", False))))):
            if host._hold_t == 0.0:
                host._hold_t = now
            if now - host._hold_t <= 4.0:
                host._combat_hold(now, host.combat_nav_hold)
            else:
                host._stand_until = 0.0

        # JUMP/DROP 中照常攻击，但绝不 stop/turn，避免破坏跳跃轨迹。
        if _cross_air:
            if now >= host._deadlines.get("atk", 0.0):
                host._attack_target(
                    now, frame, allow_reverse=False, target=_target)
            return

        if now < host._deadlines.get("atk", 0.0):
            return

        # AOE 群攻: 攻击框内怪数达标就放群攻键 (代替这一下普攻)
        if host._aoe_due(now, host.combat.n_mobs_in_range(frame)):
            if host.inj.tap(host.aoe_key, host.rng.uniform(80, 120)):
                host._next_aoe = now + host.aoe_cd
                host.stats["aoe"] = host.stats.get("aoe", 0) + 1
                host._deadlines["atk"] = now + max(
                    0.12, host.combat.next_attack_ms() / 1000.0)
                host._last_atk_t = now
                host._lock_facing_during_attack(host._get_facing())
                if host.nav is not None:
                    host.nav.note_attack(now)
                return

        _delta = host.combat.target_delta(frame, target=_target)
        if _delta is None:
            return
        _dx, _ = _delta
        _dir = host.combat.target_dir(frame, target=_target)
        if host._face_gate(now, _facing, _dx, _dir):
            return          # 本帧只转身/等朝向生效，下一帧再出手
        _in_box = getattr(host.combat, "in_attack_box", None)
        if callable(_in_box) and not _in_box(_target, frame, _facing):
            return          # 02 主攻击盒：背向/超出当前朝向的攻击盒，不出刀

        host._attack_target(
            now, frame, allow_reverse=(host.nav is None), target=_target)


def combat_hold(host, now: float, seconds: float,
                 allow_stop: bool = True) -> None:
    """战斗占用移动权；只有地面状态允许松开方向/爬梯键。"""
    if host._nav_no_attack():
        # 爬梯/传送中: 绝不能 walk_stop —— 它会 climb_stop() 把爬梯键一起松开,
        # 角色直接从绳上掉下来 (实机"爬梯途中锁怪 -> 掉下来 -> 再抓"循环的根因)
        return
    if allow_stop and now >= host._stand_until:
        # 只在"刚进入停步"时松一次方向键; 之后每 50ms 刷新不必重复发命令
        try:
            host.prim.walk_stop()
        except Exception:  # noqa: BLE001
            pass
    host._stand_until = max(host._stand_until, now + max(0.05, seconds))
    if not host._stand_logged:
        host._stand_logged = True
        print("[atk] 锁定目标 -> 停步打 (怪离开攻击框/死亡后立刻恢复路线)")


def aoe_due(host, now: float, n_in_range) -> bool:
    """AOE 群攻判定: 配了群攻键 + 冷却到了 + 攻击框内怪数达标"""
    try:
        return (bool(host.aoe_key) and now >= host._next_aoe
                and int(n_in_range) >= host.aoe_min_mobs)
    except (TypeError, ValueError):
        return False


def attack_target(host, now: float, frame, allow_reverse: bool,
                   target=None) -> bool:
    """注入一次攻击，并同步 controller/nav 的战斗状态。"""
    ok = host.prim.attack(1)
    if not ok:
        return False
    # 02 攻击动作保护锁：攻击动画/光效期间锁住朝向，防止视觉伪翻转
    host._lock_facing_during_attack(host._get_facing())
    host._deadlines["atk"] = now + host.combat.next_attack_ms() / 1000.0
    host.stats["atk"] += 1
    host._last_atk_t = now
    if host.nav is not None:
        host.nav.note_attack(now)       # 攻击定住角色: 这段时间别判卡死
    _rv = host.combat.note_attack(
        now, frame, host._get_facing(), target=target)
    if allow_reverse and _rv:
        host.prim.walk(_rv, host.combat.reverse_hold_ms)
        host._set_facing(_rv)
        host._lock_facing_during_attack(_rv)      # 反向走位后锁的朝向跟着更新
    return True
