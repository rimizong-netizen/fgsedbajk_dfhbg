# -*- coding: utf-8 -*-
"""统一行动仲裁层（Action Arbiter）—— 契约定义（Step 1：只定义，暂不接线）

目的：把「能不能走 / 能不能打 / 要不要转身」这三个开关，从 loop / combat / nav
三边互相读私有字段，收敛成**一张每帧只算一次的决策表**。

数据流（单向）：
    Navigator.intent()        -> NavIntent      ┐
    CombatController.intent() -> CombatIntent   ├→ decide() → ActionDecision
    输入层暂停 / 移动权标志                      ┘

约定：
  · 只有本模块决定"本帧移动控制权归谁 / 是否允许转身 / 是否抑制攻击"
  · 四个开关各只有一份实现：allow_move / allow_turn / allow_attack / guard_direction
  · 朝向账本只由"方向键真的发出去"时写入（由调用方保证）

注意：本步**没有任何调用点**；接线在后续步骤逐个落地。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ActionDecision:
    move_owner: str = "nav"        # 'nav' | 'combat' | 'none'
    allow_move: bool = True        # 本帧是否放行导航移动
    allow_turn: bool = True        # 是否允许转身
    allow_attack: bool = True      # 是否允许出刀
    guard_direction: bool = False  # True = 拦下方向键（旧 direction_guard 语义）
    why: str = ""                  # 裁决原因（一行日志用）


def guard_direction(paused: bool = False, turn_guard_active: bool = False,
                    wants_hold: bool = False) -> bool:
    """方向键是否要拦下（单一口径）。

    三个来源（与历史 _direction_guard 语义逐条等价）：
      1) 输入层暂停（门禁/掉线/用户）—— 这时本来也不该发方向键
      2) 战斗刚转过身（turn_guard）：转身键按住期间导航抢回 -> 朝向乱
      3) 停步打窗口（wants_hold）：角色被战斗定住，导航按方向只会把怪走出框
    """
    return bool(paused or turn_guard_active or wants_hold)


def decide(nav, combat, paused: bool = False,
           turn_guard_active: bool | None = None,
           owns_movement: bool | None = None,
           route_first_attack: bool | None = None,
           attack_forbidden: bool | None = None) -> ActionDecision:
    """决策表（first-hit wins）。行顺序即语义，与现有行为逐条对应。

    1 输入暂停(门禁/掉线/用户)        -> 全禁（保命喝药走独立白名单）
    2 导航关键段(梯上/真离地/出边缘)   -> 导航独占移动, 禁转身, 禁出刀
    3 刚转身 或 停步打窗口             -> 战斗持有移动权, 拦方向键
    4 路线优先 / 战斗不管移动          -> 放行导航
    5 地面边缘段                      -> 放行导航
    6 其它                            -> 战斗持有移动权
    """
    _tg = bool(turn_guard_active if turn_guard_active is not None
               else getattr(combat, "turn_guard_active", False))
    _own = bool(owns_movement if owns_movement is not None
                else getattr(combat, "owns_movement", False))
    _rfa = bool(route_first_attack if route_first_attack is not None
                else getattr(combat, "route_first_attack", True))
    _hold = bool(getattr(combat, "wants_hold", False))
    _guard = guard_direction(paused, _tg, _hold)
    _afb = bool(attack_forbidden if attack_forbidden is not None
                else getattr(nav, "attack_forbidden", False))
    _atk = not (paused or bool(getattr(combat, "suppress_attack", False))
                or bool(getattr(nav, "edge_critical", False)) or _afb)

    if paused:
        return ActionDecision("none", False, False, False, _guard, "input_paused")
    if (str(getattr(nav, "state", "")).upper() == "LADDER"
            or getattr(nav, "airborne", False)
            or getattr(nav, "edge_critical", False)):
        return ActionDecision("nav", True, False, _atk, _guard,
                              "nav_transition(%s/%s)" % (getattr(nav, "state", "?"),
                                                         getattr(nav, "phase", "-")))
    if _tg or _hold:
        _why = "turn_guard" if _tg else "attack_hold(%s)" % getattr(combat, "hold_reason", "")
        return ActionDecision("combat", False,
                              not getattr(nav, "ground_edge", False),
                              _atk and bool(getattr(combat, "face_ready", False)),
                              _guard, _why)
    if _rfa or not _own:
        return ActionDecision("nav", True, True, _atk, _guard, "route_first")
    if getattr(nav, "ground_edge", False):
        return ActionDecision("nav", True, True, _atk, _guard, "ground_edge")
    return ActionDecision("combat", False, True, _atk, _guard, "combat_owns_movement")
