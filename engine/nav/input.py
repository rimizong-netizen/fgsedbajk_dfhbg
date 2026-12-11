# -*- coding: utf-8 -*-
"""方向键注入原语（Step 10a 从 Navigator 搬出，逐字符等价）

搬入: release_walk / release_direction / notify_direction /
      walk_start / walk_repress / movement_allowed / yield_to_movement_lock

约定: nav = Navigator 实例；这里只管"按/松方向键与移动权"，不做任何路线判定。
"""


def release_walk(nav):
    try:
        nav.prim.walk_stop()
    except Exception:
        pass


def release_direction(nav):
    """只松开普通方向键，保留爬梯键（战斗占权时不能把角色拽下梯）。"""
    if not getattr(nav.prim, "held_dir", None):
        return
    # 必须走 Primitives 的加锁实现: 直接 inj.key_up + 改 _held_dir 会和
    # 20Hz 攻击线程 (walk_tap/walk_stop) 抢同一份账本 -> 按键与账本失步
    try:
        nav.prim.release_direction()
    except AttributeError:           # 测试桩没有该方法
        try:
            nav.prim.inj.key_up(nav.prim.held_dir)
        finally:
            nav.prim._held_dir = None


def notify_direction(nav, dirn) -> None:
    """按住/重按方向成功后把朝向同步给 loop (avoid _facing 账本与实际脱节)"""
    if dirn not in ("left", "right"):
        return
    if getattr(nav, "on_direction", None) is None:
        return
    try:
        nav.on_direction(dirn)
    except Exception:                              # noqa: BLE001
        pass


def walk_start(nav, dirn: str, force: bool = False) -> bool:
    try:
        ok = bool(nav.prim.walk_start(dirn, force=force))
    except TypeError:                  # 测试桩没有 force 形参
        ok = bool(nav.prim.walk_start(dirn))
    if ok:
        nav.last_dir = dirn
        nav._notify_direction(dirn)
    return ok


def walk_repress(nav, dirn: str, force: bool = False) -> bool:
    try:
        ok = bool(nav.prim.walk_repress(dirn, force=force))
    except TypeError:                  # 测试桩没有 force 形参
        ok = bool(nav.prim.walk_repress(dirn))
    if ok:
        nav.last_dir = dirn
        nav._notify_direction(dirn)
    return ok


def movement_allowed(nav):
    """外部（战斗）是否允许导航移动；跨平台动作由导航自己持有移动权。"""
    state = str(nav.state).upper()
    if state == "LADDER":
        return True
    # ★ 只有**真的离地**才由导航独占移动权; DROP/to_x|edge|wait 起跳宽限期内
    #   人还踩在平台上, 必须交回外部(can_move)判定, 否则会绕开战斗让路--
    #   - 表现为"刚按完下跳就抢着出刀/转身空挥"
    # JUMP/DROP 是导航自己的跨平台步：无论真空中还是地面边缘段，导航都要能走。
    # 战斗层另有门禁（loop.ground_edge_move 期间不出刀），两者互不冲突。
    if state in ("JUMP", "DROP") and (nav.airborne or nav.ground_edge_move):
        return True
    if nav._can_move is None:
        return True
    try:
        return bool(nav._can_move())
    except Exception:
        return True


def yield_to_movement_lock(nav, now: float) -> bool:
    """导航被战斗占权时只释放方向并冻结当前步，不推进 si / 不重规划。"""
    if nav._movement_allowed():
        return False
    nav._release_direction()
    nav._t_act = now
    nav._bx, nav._bn, nav._unstuck, nav._t_stuck = None, 0, False, 0.0
    nav._best_d = None
    return True
