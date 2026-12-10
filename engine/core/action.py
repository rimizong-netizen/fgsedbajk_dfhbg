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


def decide(nav, combat, paused: bool = False) -> ActionDecision:
    """决策表 (first-hit wins)。顺序即语义, 与现有行为一一对应。

    1 输入暂停(门禁/掉线/用户)          -> 全禁, 但保命喝药由 PotionUnit 白名单放行
    2 导航关键段(真空中/梯上/出边缘)     -> 导航独占移动, 禁转身, 禁出刀
    3 战斗过渡抑制(受击重试/动作点附近)  -> 导航走, 禁出刀
    4 停步打(可打)                      -> 战斗拿移动权; 地面边缘段禁转身
    5 停步打(不可打)                    -> **放行导航** (修"只冻导航不出刀"死区)
    6 其它                              -> 导航走, 允许转身/出刀
    """
    if paused:
        return ActionDecision("none", False, False, False, True, "input_paused")
    if getattr(nav, "edge_critical", False) or getattr(nav, "mid_air", False) \
            or getattr(nav, "on_ladder", False):
        return ActionDecision("nav", True, False, False, True,
                              f"nav_transition({getattr(nav, 'state', '?')}"
                              f"/{getattr(nav, 'phase', '-')})")
    if getattr(combat, "suppress_attack", False):
        return ActionDecision("nav", True, True, False, False, "combat_suppress")
    if getattr(combat, "wants_hold", False):
        if getattr(combat, "can_attack", False):
            return ActionDecision("combat", False, not getattr(nav, "ground_edge", False),
                                  getattr(combat, "face_ready", False), True,
                                  f"attack_hold({getattr(combat, 'hold_reason', '')})")
        return ActionDecision("nav", True, True, False, False, "hold_but_no_target")
    return ActionDecision("nav", True, True, True, False, "free")
