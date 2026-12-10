# -*- coding: utf-8 -*-
"""统一行动仲裁层 (Action Arbiter)

目的: 把「能不能走 / 能不能打 / 要不要转身」三个开关从 loop/combat/nav 三边
互相读取, 收敛成**一张每帧只算一次的决策表**。

数据流(单向):
    Navigator      --intent()-->  NavIntent     ┐
    CombatController --intent()--> CombatIntent ├--> decide() --> ActionDecision
    输入层暂停 / 移动权归属标志        paused 等   ┘

约定:
  · 只有本模块可以决定"本帧移动控制权归谁 / 是否允许转身 / 是否抑制攻击"
  · Primitives 的 direction_guard 由 ActionDecision.guard_direction 驱动 (Step 3 接线)
  · 朝向账本只由"方向键真的发送成功"时写入 (Step 3 接线)
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ActionDecision:
    move_owner: str = "nav"        # 'nav' | 'combat' | 'none'
    allow_move: bool = True
    allow_turn: bool = True
    allow_attack: bool = True
    guard_direction: bool = False  # True = 拦下方向键 (旧 direction_guard 语义)
    why: str = ""


def decide(nav, combat, paused: bool = False,
           turn_guard_active: bool | None = None,
           owns_movement: bool | None = None,
           route_first_attack: bool | None = None,
           attack_forbidden: bool | None = None) -> ActionDecision:
    """决策表 (first-hit wins)。顺序即语义, 与现有行为逐条对应。

    移动权归属 (allow_move) 的行顺序 = FarmLoop._nav_can_move 的历史顺序:
    1 输入暂停(门禁/掉线/用户)          -> 全禁 (保命喝药走 PotionUnit 白名单)
    2 导航关键段(梯上/真空中/出边缘)     -> 导航独占移动, 禁转身, 禁出刀
    3 刚转身 或 停步打窗口               -> 战斗拿移动权(allow_move=False), 拦方向键
    4 路线优先/战斗不管移动              -> 放行导航
    5 地面边缘段                        -> 放行导航
    6 战斗拥有移动权                     -> 冻结导航 (combat_owns_movement)
    """
    _tg = bool(turn_guard_active if turn_guard_active is not None
               else getattr(combat, "turn_guard_active", False))
    _own = bool(owns_movement if owns_movement is not None
                else getattr(combat, "owns_movement", False))
    _rfa = bool(route_first_attack if route_first_attack is not None
                else getattr(combat, "route_first_attack", True))
    _hold = bool(getattr(combat, "wants_hold", False))
    _guard = guard_direction(paused, _tg, _hold)
    # ---- 出刀许可 (与旧 _do_attack 顶部四个早期出口逐条等价) ----
    # paused                 -> 输入层暂停
    # combat.suppress_attack -> 保命窗口 / 过渡协同(受击重试、动作点附近)
    # nav.edge_critical      -> 下跳关键瞬间
    # attack_forbidden       -> 爬梯已挂上 / 传送 / 瞬移 / 爬梯键仍按着
    _afb = bool(attack_forbidden if attack_forbidden is not None
                else getattr(nav, "attack_forbidden", False))
    _atk = not (paused or bool(getattr(combat, "suppress_attack", False))
                or bool(getattr(nav, "edge_critical", False)) or _afb)
    if paused:
        return ActionDecision("none", False, False, False, _guard, "input_paused")
    # 与旧 _nav_can_move 逐条等价: state=="LADDER" / airborne(严格离地) / edge_critical
    if (str(getattr(nav, "state", "")).upper() == "LADDER"
            or getattr(nav, "airborne", False)
            or getattr(nav, "edge_critical", False)):
        return ActionDecision("nav", True, False, _atk, _guard,
                              f"nav_transition({getattr(nav, 'state', '?')}"
                              f"/{getattr(nav, 'phase', '-')})")
    if _tg or _hold:
        _why = "turn_guard" if _tg else f"attack_hold({getattr(combat, 'hold_reason', '')})"
        return ActionDecision("combat", False, not getattr(nav, "ground_edge", False),
                              _atk and bool(getattr(combat, "face_ready", False)),
                              _guard, _why)
    if _rfa or not _own:
        return ActionDecision("nav", True, True, _atk, _guard, "route_first")
    if getattr(nav, "ground_edge", False):
        return ActionDecision("nav", True, True, _atk, _guard, "ground_edge")
    return ActionDecision("combat", False, True, _atk, _guard, "combat_owns_movement")

def guard_direction(paused: bool = False, turn_guard_active: bool = False,
                    wants_hold: bool = False) -> bool:
    """方向键是否要拦下 (单一口径)。

    True 的来源只有三个 (与 FarmLoop._direction_guard 历史语义逐条等价):
      1) 输入层暂停 (门禁/掉线/用户暂停) —— 这时本来也不该发方向键
      2) 战斗刚转过身 (_turn_guard_active): 转身键按住期间导航抢回 -> 朝向乱
      3) 停步打窗口 (_stand_until / wants_hold): 角色被战斗定住, 导航按方向只会把怪走出框
    """
    return bool(paused or turn_guard_active or wants_hold)
