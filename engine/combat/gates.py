# -*- coding: utf-8 -*-
"""gates（Step 11b 从 FarmLoop 搬出，逐字符等价）。

约定: host = FarmLoop 实例；判定阈值/顺序原样保留。
"""


def nav_no_attack(host) -> bool:
    """导航正处在"一攻击就会崩"的动作里 (爬梯/传送/瞬移)。

    实机: 爬梯途中锁到怪会按攻击键 -> 游戏里攻击=松手 -> 从绳上掉下来 ->
    再跳抓 -> 再锁怪 -> 无限循环 (用户说的"在爬梯上也会锁怪攻击导致卡死")。
    除了看 nav.state, 还看**物理事实**: 只要爬梯键还按着 (held_climb),
    就绝不攻击 —— 防止状态标签短暂不同步时又去攻击。
    """
    if getattr(host.prim, "held_climb", None) is not None:
        return True
    if host.nav is None:
        return False
    st = str(getattr(host.nav, "state", "")).upper()
    if st in ("PORTAL", "TELEPORT"):
        return True
    if st == "LADDER":
        # 2026-10-27 有怪优先战斗: 只有**真的挂在梯子上**才禁打;
        # 在地面上找跳爬位置 (TO_X/对位) 时照打, 否则一有怪就白挨打。
        # V511: 进入 climb 阶段（跳抓/抓空/重抓窗口）也禁刀; 只禁 climb，
        # TO_X 对位仍允许攻击。抓梯瞬间被攻击/转身打断会导致爬梯无进展原地跳。
        return bool(getattr(host.nav, "_climb_mounted", False)
                    or str(getattr(host.nav, "phase", "")).upper() == "CLIMB"
                    or getattr(host.nav, "_climb_aligning", False))
    return False


def nav_combat_suppressed(host, now, has_mobs: bool = False) -> bool:
    """导航要求"这段时间别打" — 对齐麦嘟嘟 nav_combat_suppress_until。

    两个来源:
      1) 受击重试后的抑制窗 (nav.set_combat_suppress, 跳/爬各 0.9s);
      2) 过渡动作点附近 (TRANSITION_ACTION_POINT_ATTACK_SUPPRESS_RANGE):
         快走到起跳/爬梯/传送的出发点时停步挥空, 永远对不上位。
    """
    nav = host.nav
    if nav is None:
        return False
    st = str(getattr(nav, "state", "")).upper()
    _on_ladder = (getattr(host.prim, "held_climb", None) is not None
                  or bool(getattr(nav, "_climb_mounted", False)))
    _air = bool(getattr(nav, "mid_air", False)) or st in ("JUMP", "DROP")
    _cs = getattr(nav, "combat_suppressed", None)
    if callable(_cs):
        try:
            # 受击抑制窗只在"真在梯子上/空中"生效: 地面找位置时被打也照打
            # (有怪优先战斗; 否则一直被打断什么也干不成)
            if _cs(now) and (_on_ladder or _air):
                return True
        except Exception:  # noqa: BLE001
            pass
    # 动作点附近不攻击 (防止停步挥空对不上位): 但**有怪时让位给战斗**
    ax = getattr(nav, "action_point_x", None)
    if (ax is not None and host.transition_suppress_px > 0
            and host._dot is not None and not has_mobs):
        try:
            if abs(float(host._dot[0]) - float(ax)) <= host.transition_suppress_px:
                return True
        except (TypeError, ValueError):
            return False
    return False
