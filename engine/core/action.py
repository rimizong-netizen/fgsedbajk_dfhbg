# -*- coding: utf-8 -*-
"""统一行动仲裁层 (Action Arbiter)

目的: 把「能不能走 / 能不能打 / 要不要转身」三个开关从 loop/combat/nav 三边
互相读取, 收敛成**一张每帧只算一次的决策表**。

数据流(单向):
    Navigator      --intent()-->  NavIntent     ┐
    CombatController --intent()--> CombatIntent ├--> decide() --> ActionDecision
    输入层暂停                       paused      ┘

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
           turn_guard_active: bool | None = None) -> ActionDecision:
    """决策表 (first-hit wins)。顺序即语义, 与现有行为一一对应。

    1 输入暂停(门禁/掉线/用户)          -> 全禁, 但保命喝药由 PotionUnit 白名单放行
    2 导航关键段(真空中/梯上/出边缘)     -> 导航独占移动, 禁转身, 禁出刀
    3 战斗过渡抑制(受击重试/动作点附近)  -> 导航走, 禁出刀
    4 停步打(可打)                      -> 战斗拿移动权; 地面边缘段禁转身
    5 停步打(不可打)                    -> **放行导航** (修"只冻导航不出刀"死区)
    6 其它                              -> 导航走, 允许转身/出刀
    """
    _tg = bool(turn_guard_active if turn_guard_active is not None
               else getattr(combat, "turn_guard_active", False))
    _guard = guard_direction(paused, _tg, bool(getattr(combat, "wants_hold", False)))
    if paused:
        return ActionDecision("none", False, False, False, _guard, "input_paused")
    if getattr(nav, "edge_critical", False) or getattr(nav, "mid_air", False) \
            or getattr(nav, "on_ladder", False):
        return ActionDecision("nav", True, False, False, _guard,
                              f"nav_transition({getattr(nav, 'state', '?')}"
                              f"/{getattr(nav, 'phase', '-')})")
    if getattr(combat, "suppress_attack", False):
        return ActionDecision("nav", True, True, False, _guard, "combat_suppress")
    if getattr(combat, "wants_hold", False):
        if getattr(combat, "can_attack", False):
            return ActionDecision("combat", False, not getattr(nav, "ground_edge", False),
                                  getattr(combat, "face_ready", False), _guard,
                                  f"attack_hold({getattr(combat, 'hold_reason', '')})")
        return ActionDecision("nav", True, True, False, _guard, "hold_but_no_target")
    return ActionDecision("nav", True, True, True, _guard, "free")

def guard_direction(paused: bool = False, turn_guard_active: bool = False,
                    wants_hold: bool = False) -> bool:
    """方向键是否要拦下 (单一口径)。

    True 的来源只有三个 (与 FarmLoop._direction_guard 历史语义逐条等价):
      1) 输入层暂停 (门禁/掉线/用户暂停) —— 这时本来也不该发方向键
      2) 战斗刚转过身 (_turn_guard_active): 转身键按住期间导航抢回 -> 朝向乱
      3) 停步打窗口 (_stand_until / wants_hold): 角色被战斗定住, 导航按方向只会把怪走出框
    """
    return bool(paused or turn_guard_active or wants_hold)
