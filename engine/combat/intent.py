# -*- coding: utf-8 -*-
"""CombatIntent —— CombatController 对外的**只读**快照（Step 1：只定义契约）"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CombatIntent:
    target_status: str = "searching"   # locked/missing/acquiring/searching
    has_target: bool = False
    can_attack: bool = False           # 当前目标可否出刀(actionable)
    desired_face: str | None = None    # 期望朝向
    face_ready: bool = False           # 转身已完成可出刀
    wants_hold: bool = False           # 请求停步打
    hold_reason: str = ""
    suppress_attack: bool = False      # 过渡协同/受击抑制
    unreachable: bool = False          # 目标纵向不可达
    turn_guard_active: bool = False    # 刚转身, 方向键仍要拦
    owns_movement: bool = False        # 战斗是否持有移动权
    route_first_attack: bool = True    # 路线优先: 战斗不冻结导航
